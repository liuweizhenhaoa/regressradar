"""套件报告推送订阅：执行终态后把结论推送到 Webhook 或邮件。

复用缺陷单通道的 Webhook 推送 + 回执模式（超时、HTTP 状态、回执时间、失败可重推）；
邮件通道在未配置 SMTP 时落到本地投递记录（delivered=local），可在设置页查看正文，
不伪称已投递到外部邮箱。所有推送失败仅记回执，绝不影响执行结果或 worker 循环。
"""
from __future__ import annotations

import asyncio
import re
import smtplib
import time
from email.message import EmailMessage

from backend.defects import PUSH_TIMEOUT_SECONDS, validate_webhook_url
from backend.store import timestamp

KINDS = ('webhook', 'email')
ON_RESULTS = ('always', 'failed', 'success')
ON_RESULT_LABELS = {'always': '每次执行', 'failed': '仅失败时', 'success': '仅通过时'}
_EMAIL = re.compile(r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
_MAX_FAILURE_LINES = 20
_BODY_LIMIT = 12000


def validate_target(kind, value):
    text = (value or '').strip()
    if kind == 'webhook':
        return validate_webhook_url(text)
    if kind == 'email':
        if not text or len(text) > 200 or not _EMAIL.fullmatch(text):
            raise ValueError('邮件地址格式无效，请填写收件人邮箱（如 qa@example.com）。')
        return text
    raise ValueError('推送方式仅支持 webhook 或 email。')


def public_subscription(record):
    record = record or {}
    return {
        'id': record.get('id'), 'name': record.get('name') or '', 'suiteId': record.get('suiteId') or '',
        'suiteName': record.get('suiteName') or '', 'kind': record.get('kind') or 'webhook',
        'target': record.get('target') or '', 'onResult': record.get('onResult') or 'always',
        'enabled': bool(record.get('enabled', True)),
        'hasToken': bool(record.get('token')), 'configured': bool(record.get('target')),
        'lastReceipt': record.get('lastReceipt'), 'createdAt': record.get('createdAt'),
        'updatedAt': record.get('updatedAt'),
    }


def public_smtp(record):
    record = record or {}
    return {
        'host': record.get('host') or '', 'port': int(record.get('port') or 465),
        'user': record.get('user') or '', 'fromAddr': record.get('fromAddr') or '',
        'useTls': bool(record.get('useTls', True)), 'enabled': bool(record.get('enabled', False)),
        'hasPassword': bool(record.get('password')),
    }


def _repro(run, case_id):
    parts = ['bin/radarctl run']
    if case_id:
        parts += ['--case', case_id]
    if run.get('environmentId'):
        parts += ['--env', run['environmentId']]
    parts += ['--batch', 'REPRO-' + str(run.get('id') or '')[:8]]
    return ' '.join(parts)


def build_report(store, run, suite=None, base_url=''):
    """组装报告内容与邮件正文：结论、失败摘要、复现命令、门禁与运行链接。"""
    from backend.attribution import attribute_results, failure_message
    results = run.get('results') or []
    events, attr_summary = attribute_results(results)
    stats = run.get('stats') or {}
    status = run.get('status') or 'unknown'
    verdict = '通过' if status == 'passed' else '失败' if status == 'failed' else '已取消' if status == 'cancelled' else '异常'
    base = (base_url or '').rstrip('/')
    run_link = (base + '/runs/' + str(run.get('id') or '')) if base else ('/runs/' + str(run.get('id') or ''))
    gate_link = (base + '/ci/gate') if base else '/ci/gate'
    failures = []
    for result in results:
        entries = result.get('steps') if isinstance(result.get('steps'), list) else [result]
        for entry in entries or []:
            if entry.get('status') in ('failed', 'error', 'blocked'):
                failures.append({
                    'name': entry.get('name') or entry.get('caseId') or '未命名用例',
                    'status': entry.get('status'),
                    'message': failure_message(entry)[:500],
                    'repro': _repro(run, entry.get('caseId')),
                })
    lines = [
        '【RegressRadar 套件报告】%s' % ((suite or {}).get('name') or run.get('name') or '未命名套件'),
        '结论：%s（通过 %s / 失败 %s / 阻塞 %s / 共 %s）' % (
            verdict, stats.get('passed', 0), stats.get('failed', 0), stats.get('blocked', 0), stats.get('total', 0)),
        '任务：%s（%s）' % (run.get('name') or '', run.get('id') or ''),
        '批次：%s' % (run.get('batchNo') or '未指定'),
        '失败归因：%d 条失败收敛为 %d 个事件（疑似环境事件 %d 个）' % (
            attr_summary.get('failedCount', 0), attr_summary.get('eventCount', 0),
            attr_summary.get('environmentEventCount', 0)),
        '运行详情：%s' % run_link,
        '门禁页面：%s' % gate_link,
    ]
    if failures:
        lines.append('失败摘要（前 %d 条）：' % min(len(failures), _MAX_FAILURE_LINES))
        for index, item in enumerate(failures[:_MAX_FAILURE_LINES], 1):
            lines.append('%d. %s：%s' % (index, item['name'], item['message']))
        lines.append('复现命令：%s' % failures[0]['repro'])
    body = '\n'.join(lines)[:_BODY_LIMIT]
    return {
        'event': 'radar.suite.report',
        'runId': run.get('id'), 'suiteId': run.get('suiteId') or (suite or {}).get('id'),
        'suiteName': (suite or {}).get('name') or run.get('name') or '',
        'status': status, 'verdict': verdict, 'stats': stats,
        'batchNo': run.get('batchNo'), 'environmentId': run.get('environmentId'),
        'failedCount': attr_summary.get('failedCount', 0), 'eventCount': attr_summary.get('eventCount', 0),
        'environmentEvents': attr_summary.get('environmentEventCount', 0),
        'failures': failures[:_MAX_FAILURE_LINES],
        'repro': failures[0]['repro'] if failures else '',
        'links': {'run': run_link, 'gate': gate_link},
        'subject': '[RegressRadar] %s · %s' % (verdict, (suite or {}).get('name') or run.get('name') or ''),
        'body': body,
    }


def _smtp_send(smtp, subject, body, to):
    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = smtp.get('fromAddr') or smtp.get('user') or 'radar@localhost'
    msg['To'] = to
    msg.set_content(body)
    port = int(smtp.get('port') or 465)
    use_tls = bool(smtp.get('useTls', True))
    if use_tls:
        with smtplib.SMTP_SSL(smtp['host'], port, timeout=PUSH_TIMEOUT_SECONDS) as server:
            if smtp.get('user'):
                server.login(smtp['user'], smtp.get('password') or '')
            server.send_message(msg)
    else:
        with smtplib.SMTP(smtp['host'], port, timeout=PUSH_TIMEOUT_SECONDS) as server:
            if use_tls is False and smtp.get('useStartTls', False):
                server.starttls()
            if smtp.get('user'):
                server.login(smtp['user'], smtp.get('password') or '')
            server.send_message(msg)


async def deliver(subscription, report, smtp=None):
    """向单个订阅推送报告，返回统一回执（不抛异常）。"""
    started = time.monotonic()
    elapsed = lambda: int((time.monotonic() - started) * 1000)
    kind = subscription.get('kind') or 'webhook'
    target = subscription.get('target') or ''
    headers = {'Accept': 'application/json', 'User-Agent': 'RegressRadar-Report/1.0'}
    if kind == 'email':
        if smtp and smtp.get('enabled') and smtp.get('host'):
            try:
                await asyncio.to_thread(_smtp_send, smtp, report['subject'], report['body'], target)
            except Exception as exc:  # noqa: BLE001
                return {'ok': False, 'delivered': 'smtp', 'statusCode': None, 'at': timestamp(),
                        'durationMs': elapsed(), 'message': '邮件发送失败（%s），可在设置页查看本地报告正文。' % type(exc).__name__}
            return {'ok': True, 'delivered': 'smtp', 'statusCode': 250, 'at': timestamp(),
                    'durationMs': elapsed(), 'message': '已通过 SMTP 发送至 %s。' % target}
        return {'ok': True, 'delivered': 'local', 'statusCode': None, 'at': timestamp(),
                'durationMs': elapsed(),
                'message': '未配置 SMTP，邮件报告已保存在本地投递记录（可在设置页查看正文）。'}
    if subscription.get('token'):
        headers['Authorization'] = 'Bearer ' + subscription['token']
    payload = {key: report[key] for key in (
        'event', 'runId', 'suiteId', 'suiteName', 'status', 'verdict', 'stats', 'batchNo',
        'environmentId', 'failedCount', 'eventCount', 'environmentEvents', 'failures', 'repro', 'links', 'body')}
    try:
        import httpx
        async with httpx.AsyncClient(timeout=PUSH_TIMEOUT_SECONDS, trust_env=False, follow_redirects=False) as client:
            response = await client.post(target, json=payload, headers=headers)
    except httpx.TimeoutException:
        return {'ok': False, 'delivered': 'webhook', 'statusCode': None, 'at': timestamp(),
                'durationMs': elapsed(), 'message': '推送超时（%.0f 秒内未收到回执）。' % PUSH_TIMEOUT_SECONDS}
    except httpx.HTTPError as exc:
        return {'ok': False, 'delivered': 'webhook', 'statusCode': None, 'at': timestamp(),
                'durationMs': elapsed(), 'message': '无法连接推送地址（%s）。' % type(exc).__name__}
    if 200 <= response.status_code < 300:
        return {'ok': True, 'delivered': 'webhook', 'statusCode': response.status_code, 'at': timestamp(),
                'durationMs': elapsed(), 'message': '已推送并收到回执（HTTP %d）。' % response.status_code}
    return {'ok': False, 'delivered': 'webhook', 'statusCode': response.status_code, 'at': timestamp(),
            'durationMs': elapsed(), 'message': '推送被拒绝（HTTP %d）。' % response.status_code}


def _scrub_report(store, run, report):
    """推送正文复用全局脱敏口径，避免把环境密钥或 Bearer 令牌带出系统。"""
    try:
        from backend.app import _known_secrets, _redact, _run_snapshot_secrets
        secrets = _known_secrets(store) | _run_snapshot_secrets(run)
        return _redact(report, secrets)
    except Exception:  # noqa: BLE001
        return report


async def dispatch_suite_notifications(store, run, base_url='', smtp=None):
    """仅套件执行（run.suiteId 非空）终态后触发；异常只影响当次推送，不影响 run。"""
    suite_id = run.get('suiteId')
    if not suite_id or run.get('status') in ('queued', 'running'):
        return []
    subscriptions = [item for item in store.list('reportSubscriptions')
                     if item.get('enabled') and (not item.get('suiteId') or item.get('suiteId') == suite_id)]
    if not subscriptions:
        return []
    suite = store.get('suites', suite_id)
    report = build_report(store, run, suite, base_url)
    report = _scrub_report(store, run, report)
    if smtp is None:
        smtp = store.get('smtpSettings', 'default')
    sent = []
    for sub in subscriptions:
        on_result = sub.get('onResult') or 'always'
        if on_result == 'failed' and run.get('status') == 'passed':
            continue
        if on_result == 'success' and run.get('status') != 'passed':
            continue
        receipt = await deliver(sub, report, smtp)
        delivery = {
            'subscriptionId': sub['id'], 'subscriptionName': sub.get('name') or '',
            'kind': sub.get('kind') or 'webhook', 'target': sub.get('target') or '',
            'suiteId': suite_id, 'runId': run.get('id'), 'status': run.get('status'),
            'subject': report['subject'], 'body': report['body'], 'receipt': receipt,
            'at': timestamp(),
        }
        store.put('notificationDeliveries', delivery)
        sub['lastReceipt'] = receipt
        store.put('reportSubscriptions', sub)
        sent.append(delivery)
    return sent
