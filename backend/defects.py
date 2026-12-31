"""失败一键建缺陷单：本地缺陷单 + 可配置推送通道（Jira / 禅道 / 通用 Webhook）与回执。

离线默认不推送：未配置通道或通道未启用时，缺陷单保存在本地 `defects` 记录里
（status=open），不丢证据；配置通道后建单即推送并回执（status=pushed，带
externalKey 与 HTTP 状态），推送失败保留本地缺陷单（status=push-failed）并可重推。
推送内容是缺陷单摘要 + 执行上下文（runId/resultId/caseId/batchNo/复现命令），
不包含环境密钥与用例请求头。只读回执、不改执行结果，也不改缺陷单之外的数据。
"""
from __future__ import annotations

import time
from urllib.parse import urlsplit

from backend.store import timestamp

PROVIDERS = ('jira', 'zentao', 'webhook')
PROVIDER_LABELS = {'jira': 'Jira', 'zentao': '禅道', 'webhook': '通用 Webhook'}
SEVERITIES = ('high', 'medium', 'low')
SEVERITY_LABELS = {'high': '高', 'medium': '中', 'low': '低'}
PUSH_TIMEOUT_SECONDS = 10.0
_RECEIPT_BODY_LIMIT = 200


def validate_webhook_url(value: str) -> str:
    """推送地址必须是 http(s) URL，不允许内嵌账号密码、查询串或片段。"""
    text = (value or '').strip()
    if not text:
        return ''
    try:
        parsed = urlsplit(text)
    except ValueError:
        raise ValueError('推送地址格式无效，必须是 http:// 或 https:// 开头的 URL。') from None
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('推送地址必须是 http:// 或 https:// 开头的 URL，且不能内嵌账号密码。')
    if parsed.query or parsed.fragment:
        raise ValueError('推送地址不能带查询串或片段，请只填到接收推送的接口路径。')
    return text.rstrip('/')


def public_channel(channel):
    """通道公开视图：令牌只回显 hasToken，不回传明文。"""
    channel = channel or {}
    return {
        'provider': channel.get('provider') or 'webhook',
        'name': channel.get('name') or '',
        'webhookUrl': channel.get('webhookUrl') or '',
        'projectKey': channel.get('projectKey') or '',
        'issueType': channel.get('issueType') or '',
        'enabled': bool(channel.get('enabled', bool(channel.get('webhookUrl')))),
        'hasToken': bool(channel.get('token')),
        'configured': bool(channel.get('webhookUrl')),
        'updatedAt': channel.get('updatedAt'),
    }


def default_repro(defect):
    if defect.get('repro'):
        return defect['repro']
    parts = ['bin/radarctl run', '--case', defect.get('caseId') or '<caseId>']
    if defect.get('environmentId'):
        parts += ['--env', defect['environmentId']]
    batch = 'REPRO-' + str(defect.get('runId') or '')[:8]
    if str(defect.get('runId') or ''):
        parts += ['--batch', batch]
    return ' '.join(parts)


def build_payload(defect, channel):
    """外部系统推送体：Jira 兼容字段 / 禅道字段 / 通用 Webhook，统一附带 radar 上下文。"""
    provider = channel.get('provider') or 'webhook'
    severity = defect.get('severity') or 'medium'
    context = {
        'defectId': defect.get('id'), 'runId': defect.get('runId'), 'resultId': defect.get('resultId'),
        'stepId': defect.get('stepId'), 'caseId': defect.get('caseId'), 'batchNo': defect.get('batchNo'),
        'environmentId': defect.get('environmentId'), 'repro': default_repro(defect),
        'severity': severity, 'operator': defect.get('operator'),
    }
    if provider == 'jira':
        fields = {
            'project': {'key': channel.get('projectKey') or ''},
            'summary': defect.get('title') or '',
            'description': defect.get('description') or '',
            'issuetype': {'name': channel.get('issueType') or 'Bug'},
            'priority': {'name': {'high': 'High', 'medium': 'Medium', 'low': 'Low'}[severity]},
        }
        if defect.get('assignee'):
            fields['assignee'] = {'name': defect['assignee']}
        return {'fields': fields, 'radar': context}
    if provider == 'zentao':
        return {
            'product': channel.get('projectKey') or '',
            'title': defect.get('title') or '',
            'steps': defect.get('description') or '',
            'severity': {'high': 1, 'medium': 2, 'low': 3}[severity],
            'type': 'bug',
            'radar': context,
        }
    return {
        'event': 'radar.defect.created',
        'projectKey': channel.get('projectKey') or '',
        'title': defect.get('title') or '',
        'description': defect.get('description') or '',
        'severity': severity,
        'assignee': defect.get('assignee') or '',
        'radar': context,
    }


def extract_external_key(status_code, headers, body_text):
    """尽量从回执里取外部单号：Jira 用 key，禅道用 id/bugID，或响应头 X-Issue-Key。"""
    for name in ('x-issue-key', 'x-radar-issue-key', 'x-bug-id'):
        value = (headers or {}).get(name)
        if value:
            return str(value)[:100]
    try:
        import json
        data = json.loads(body_text or '')
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    candidates = [data.get('key'), data.get('issueKey'), data.get('bugID'), data.get('id')]
    for container in ('issue', 'bug', 'data', 'result'):
        nested = data.get(container)
        if isinstance(nested, dict):
            candidates.extend([nested.get('key'), nested.get('id'), nested.get('issueKey')])
    for value in candidates:
        if isinstance(value, (str, int)) and str(value).strip():
            return str(value).strip()[:100]
    return None


def _short(text):
    cleaned = ' '.join(str(text or '').split())
    return cleaned[:_RECEIPT_BODY_LIMIT]


async def push_defect(channel, defect, timeout=PUSH_TIMEOUT_SECONDS):
    """推送缺陷单到外部通道并返回回执：{ok, statusCode, externalKey, message, at, durationMs}。"""
    import httpx
    url = channel.get('webhookUrl') or ''
    headers = {'Accept': 'application/json', 'User-Agent': 'RegressRadar-Defect/1.0'}
    if channel.get('token'):
        headers['Authorization'] = 'Bearer ' + channel['token']
        headers['X-Radar-Token'] = channel['token']
    payload = build_payload(defect, channel)
    started = time.monotonic()

    def elapsed():
        return int((time.monotonic() - started) * 1000)

    try:
        async with httpx.AsyncClient(timeout=timeout, trust_env=False, follow_redirects=False) as client:
            response = await client.post(url, json=payload, headers=headers)
    except httpx.TimeoutException:
        return {'ok': False, 'statusCode': None, 'externalKey': None, 'at': timestamp(),
                'durationMs': elapsed(), 'message': '推送超时（%.0f 秒内未收到回执），缺陷单已保留在本地，可稍后重推。' % timeout}
    except httpx.HTTPError as exc:
        return {'ok': False, 'statusCode': None, 'externalKey': None, 'at': timestamp(),
                'durationMs': elapsed(), 'message': '无法连接推送地址（%s），缺陷单已保留在本地，可稍后重推。' % type(exc).__name__}
    body_text = response.text or ''
    if 200 <= response.status_code < 300:
        key = extract_external_key(response.status_code, response.headers, body_text)
        message = '已推送并收到回执' + ('，外部单号 %s' % key if key else '（外部系统未返回单号）')
        return {'ok': True, 'statusCode': response.status_code, 'externalKey': key, 'at': timestamp(),
                'durationMs': elapsed(), 'message': message}
    snippet = _short(body_text)
    message = '推送被拒绝（HTTP %d）%s' % (response.status_code, '：' + snippet if snippet else '')
    return {'ok': False, 'statusCode': response.status_code, 'externalKey': None, 'at': timestamp(),
            'durationMs': elapsed(), 'message': message}
