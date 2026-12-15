"""闭环 R4：Check/Mock 反馈翻译层（契约 closedloop-v1.3 §5，B1 落地）。

消费 R3 机器可读产物（check-<batch>.json：recon.diffs/orphan/逐单预期）与
R2 场景报告（scenarios-<batch>.json：失败场景），按 §5.2 映射自动生成：
  1. feedback-<batch>.json   closedloop-feedback-v1 信封（items 默认 status=proposed）
  2. todo-<batch>.md/.json   修复待办清单（场景、批次、差异明细、建议动作、证据）
  3. mock-scenarios-<batch>.json  seed 格式（§3.1）mock 场景提案，可被造数入口直接复用

约束（§5.3 冻结）：默认只提案；--apply 才落地，且**只允许 rule_create（只增不改）**——
按 method+path+matchHeaders 判重，绝不 PUT/删除已有规则；新规则 permanent=true、
priority=100、真实路径+场景头，应用后运行时探针双验证（带场景头命中新规则 +
无头请求仍命中基础规则）才置 applied。mock 日志按 tradeBatch 关联，0 命中标注
「关联置信度低」。白名单外新场景键以 Mock 直连重放验证（B13 边界，§5.3.6）。

用法：
    .venv/bin/python scripts/feedback_loop.py --batch <逻辑批次> \
        [--report-dir artifacts] [--check-file F] [--scenarios-file F] [--apply] [--out-dir DIR]
集成：run_trade_scenarios.py 失败时自动调用 generate_for_report()（§7.6 第 5.5 步，只提案）。
退出码：0 生成/应用成功；1 应用验证失败；2 输入/环境错误。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from urllib import error, request

ROOT = Path(__file__).resolve().parent.parent
CONTRACT = 'closedloop-v1.3'
FEEDBACK_CONTRACT = 'closedloop-feedback-v1'
AMOUNT_FIELDS = ('payment_amount', 'refund_amount')


def http_json(base, method, path, body=None, headers=None, timeout=40):
    data = json.dumps(body).encode() if body is not None else None
    req = request.Request(base.rstrip('/') + path, data=data, method=method,
                          headers={'Content-Type': 'application/json', 'Accept': 'application/json',
                                   **(headers or {})})
    try:
        with request.urlopen(req, timeout=timeout) as resp:
            status, raw, resp_headers = resp.status, resp.read().decode(), dict(resp.headers)
    except error.HTTPError as exc:
        status, raw, resp_headers = exc.code, exc.read().decode(), dict(exc.headers)
    try:
        parsed = json.loads(raw) if raw else None
    except json.JSONDecodeError:
        parsed = {'_raw': raw[:500]}
    return status, parsed, resp_headers


def norm_headers(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            value = {}
    return value or {}


class MockClient:
    """mock 管理面 + 运行时探针（全部现有公开 API，不改引擎）。"""

    def __init__(self, base, project_code, env_code):
        self.base = base.rstrip('/')
        _, projects, _ = http_json(self.base, 'GET', '/api/projects')
        project = next((p for p in projects or [] if p.get('code') == project_code), None)
        if not project:
            raise RuntimeError('mock 项目 %s 不存在' % project_code)
        self.project_id = project['id']
        _, envs, _ = http_json(self.base, 'GET', '/api/projects/%s/environments' % self.project_id)
        env = next((e for e in envs or [] if e.get('code') == env_code), None)
        if not env:
            raise RuntimeError('mock 环境 %s 不存在' % env_code)
        self.env_id = env['id']
        self.env_code = env_code
        self.project_code = project_code

    def rules(self):
        _, rules, _ = http_json(self.base, 'GET', '/api/projects/%s/http-rules' % self.project_id)
        rules = rules if isinstance(rules, list) else (rules or {}).get('content') or []
        return [r for r in rules if r.get('environmentId') == self.env_id]

    def logs(self, batch):
        _, page, _ = http_json(self.base, 'GET',
                               '/api/projects/%s/logs?type=HTTP&tradeBatch=%s&size=200'
                               % (self.project_id, batch))
        return (page or {}).get('content') or []

    def find(self, rules, method, path, match_headers):
        return next((r for r in rules
                     if str(r.get('method', '')).upper() == method.upper()
                     and r.get('path') == path
                     and norm_headers(r.get('matchHeaders')) == (match_headers or {})), None)

    def create_rule(self, spec):
        payload = {'name': spec['name'], 'method': spec['method'], 'path': spec['path'],
                   'matchHeaders': spec.get('matchHeaders') or {}, 'matchQuery': {},
                   'bodyMatchType': 'NONE', 'bodyMatchValue': None,
                   'statusCode': spec.get('statusCode', 200), 'contentType': 'application/json',
                   'responseBody': spec['responseBody'], 'responseHeaders': {},
                   'delayMs': spec.get('delayMs', 0), 'priority': spec.get('priority', 100),
                   'enabled': True, 'environmentId': self.env_id, 'permanent': True}
        status, saved, _ = http_json(self.base, 'POST', '/api/projects/%s/http-rules' % self.project_id, payload)
        if status not in (200, 201):
            raise RuntimeError('创建规则失败 %s %s -> %s %s' % (spec['method'], spec['path'], status, saved))
        return (saved or {}).get('id')

    def probe(self, path, batch, scenario_key=None):
        """运行时直连重放（§3.2）：返回 (httpStatus, ruleIdHeader, body)。"""
        headers = {'X-Mock-Env': self.env_code, 'X-Trade-Batch': batch}
        if scenario_key:
            headers['X-Mock-Scenario'] = scenario_key
        status, body, resp_headers = http_json(
            self.base, 'POST', '/mock/%s%s' % (self.project_code, path),
            {'probe': 'closedloop-r4', 'batchNo': batch}, headers)
        rule_id = resp_headers.get('X-Mock-Rule-Id') or resp_headers.get('x-mock-rule-id')
        return status, str(rule_id) if rule_id is not None else None, body


# ---------------------------------------------------------------- 翻译（§5.2）

def _item(seq, diff_type, key, detail, hypothesis, action, source, evidence=None):
    return {'seq': seq, 'diff_type': diff_type, 'key': key, 'detail': detail,
            'hypothesis': hypothesis, 'proposed_action': action,
            'evidence': evidence or {}, 'status': 'proposed', 'source': source}


def _status_drift_rule(batch, seq, observed_status):
    """复现场景提案：/query 返回观察到的错误状态（新场景键，无头行为不变）。"""
    key = 'fb-status-drift'
    return {'type': 'rule_create',
            'target': {'project_code': 'trade', 'environment': 'dev', 'method': 'POST', 'path': '/query'},
            'change': {'name': 'closedloop-r4 %s #%d' % (batch, seq), 'method': 'POST', 'path': '/query',
                       'matchHeaders': {'X-Mock-Scenario': key}, 'priority': 100, 'statusCode': 200,
                       'delayMs': 0, 'permanent': True,
                       'responseBody': json.dumps({'code': 'SUCCESS', 'status': observed_status,
                                                   'paid': observed_status == 'SUCCESS'},
                                                  ensure_ascii=False)},
            'replay_scenario': None, 'scenario_key': key}


def _mismatch_fields(expected, left, right):
    fields = {}
    for field in ('payment_amount', 'refund_amount', 'payment_status'):
        ev = expected.get(field)
        lv = (left or {}).get(field)
        rv = (right or {}).get(field)
        if lv != ev or rv != ev:
            fields[field] = {'expected': ev, 'left': lv, 'right': rv}
    return fields


def translate(check, scenarios, batch):
    """把校验/场景失败翻译成信封 items（含复现场景提案）。纯函数，不做网络调用。"""
    items = []
    check = check or {}
    recon = check.get('recon') or {}
    src_check = 'check-%s.json' % batch
    src_scen = 'scenarios-%s.json' % batch

    def add(diff_type, key, detail, hypothesis, action, source):
        items.append(_item(len(items) + 1, diff_type, key, detail, hypothesis, action, source))

    # 1) Check recon diffs（§5.2 主表）
    for diff in recon.get('diffs') or []:
        dtype = diff.get('diff_type')
        key = diff.get('key') or {}
        detail = diff.get('detail') or {}
        order_no = str(key.get('order_no', ''))
        if dtype == 'value_mismatch':
            fields = detail.get('fields') or {}
            if any(f in fields for f in AMOUNT_FIELDS):
                add(dtype, key, detail,
                    '金额列不一致：疑似回调造数金额或 mock 响应金额语义错误（mock 响应无金额字段，优先核对回调/造数）',
                    {'type': 'data_fix', 'target': {'order_no': order_no},
                     'change': {'steps': '核对回调 rawBody 金额与造数金额；修正后重放场景（新批次）'},
                     'replay_scenario': None}, src_check)
            if 'payment_status' in fields:
                wrong = (fields['payment_status'] or {}).get('right') or (fields['payment_status'] or {}).get('left')
                add(dtype, key, detail,
                    '状态不一致：状态推进缺失（回调/审核未执行）或 mock 状态字段错误',
                    {'type': 'data_fix', 'target': {'order_no': order_no},
                     'change': {'steps': '补回调/审核步骤推进状态；核对 mock /query 响应 status 字段'},
                     'replay_scenario': None}, src_check)
                add(dtype, key, detail,
                    '把观察到的状态漂移（%s）固化为受控回归场景，验证检测能力可复现该差异' % wrong,
                    _status_drift_rule(batch, len(items) + 1, wrong), src_check)
        elif dtype == 'missing_in_right':
            add(dtype, key, detail, '回调流水缺失：回调未发/验签失败/防重放拒绝',
                {'type': 'data_fix', 'target': {'order_no': order_no},
                 'change': {'steps': '重放支付回调（必须换新 nonce）；核对验签与 rawBody'},
                 'replay_scenario': 'S1'}, src_check)
        elif dtype == 'missing_in_left':
            add(dtype, key, detail, '台账缺单：创单/支付未落库或被批次过滤排除',
                {'type': 'manual', 'target': {'order_no': order_no},
                 'change': {'steps': '先核对批次口径与造数步骤，再决定是否补造数'}}, src_check)
        else:
            add(dtype, key, detail, '聚合/其他口径差异',
                {'type': 'manual', 'target': {'order_no': order_no},
                 'change': {'steps': '人工核对聚合口径'}}, src_check)
    # 2) 护栏 fail 且无 diffs（R3 扩展）
    if recon and recon.get('status') not in (None, 'pass') and not (recon.get('diffs') or []):
        add('guard_fail', {'batch_no': batch},
            {'status': recon.get('status'), 'leftRows': recon.get('leftRows'),
             'rightRows': recon.get('rightRows'), 'minRowsExpected': recon.get('minRowsExpected'),
             'errorKind': recon.get('errorKind')},
            '对账未通过且无行级差异：min_rows 护栏或执行错误（绝不从结果反推 min_rows）',
            {'type': 'manual', 'target': {'batch_no': batch, 'run_id': recon.get('runId')},
             'change': {'steps': '核对批次口径与造数行数；error 态先查 Check 会话/数据源'}}, src_check)
    # 3) 孤儿探针 fail（R3 扩展）
    orphan = check.get('orphan') or {}
    if orphan and orphan.get('status') not in (None, 'pass'):
        add('orphan_diff', {'batch_no': batch},
            {'status': orphan.get('status'), 'leftRows': orphan.get('leftRows'),
             'diffCount': orphan.get('diffCount')},
            '批次孤儿行：支付/退款单无主订单或口径异常',
            {'type': 'data_fix', 'target': {'batch_no': batch, 'run_id': orphan.get('runId')},
             'change': {'steps': '按孤儿行单号核对造数序列；补齐主订单或修正批次标记'}}, src_check)
    # 4) 逐单预期不符（R3 扩展）
    expectations = check.get('expectations') or {}
    for row in expectations.get('rows') or []:
        if row.get('ok'):
            continue
        fields = _mismatch_fields(row.get('expected') or {}, row.get('left'), row.get('right'))
        key = {'order_no': row.get('orderNo'), 'scenario': row.get('scenarioKey')}
        detail = {'expected': row.get('expected'), 'left': row.get('left'), 'right': row.get('right'),
                  'fields': fields}
        if 'payment_status' in fields:
            wrong = fields['payment_status'].get('right') or fields['payment_status'].get('left')
            add('expectation_mismatch', key, detail,
                '逐单预期状态不符：状态推进缺失或 mock 状态字段错误（场景 %s）' % row.get('scenarioKey'),
                {'type': 'data_fix', 'target': {'order_no': row.get('orderNo')},
                 'change': {'steps': '补回调/审核步骤；核对 mock /query 响应 status'},
                 'replay_scenario': row.get('scenarioKey')}, src_check)
            add('expectation_mismatch', key, detail,
                '把观察到的状态漂移（%s）固化为受控回归场景，验证检测能力可复现该差异' % wrong,
                _status_drift_rule(batch, len(items) + 1, wrong), src_check)
        else:
            add('expectation_mismatch', key, detail,
                '逐单预期金额不符：疑似回调/造数金额错误（场景 %s）' % row.get('scenarioKey'),
                {'type': 'data_fix', 'target': {'order_no': row.get('orderNo')},
                 'change': {'steps': '核对回调 rawBody 与造数金额；修正后重放场景（新批次）'},
                 'replay_scenario': row.get('scenarioKey')}, src_check)
    for row in expectations.get('absent') or []:
        if row.get('ok'):
            continue
        add('expectation_absent', {'order_no': row.get('orderNo'), 'scenario': row.get('scenarioKey')},
            {'expected': '不在对账行集'},
            '应缺席订单出现在行集（如未付关单出现支付单）：造数步骤或口径异常',
            {'type': 'manual', 'target': {'order_no': row.get('orderNo')},
             'change': {'steps': '核对该场景造数序列与批次行集口径（契约 §7.7 冻结表）'}}, src_check)
    # 5) 场景失败（R2 报告）
    for sc in (scenarios or {}).get('scenarios') or []:
        if sc.get('verdict') == 'pass':
            continue
        failed = [{'step': s.get('step'), 'label': c.get('label'), 'actual': c.get('actual'),
                   'expected': c.get('expected')}
                  for s in sc.get('steps') or [] for c in s.get('checks') or [] if not c.get('ok')]
        add('scenario_failure', {'scenario': sc.get('key'), 'order_no': (sc.get('anchors') or {}).get('orderNo')},
            {'verdict': sc.get('verdict'), 'error': sc.get('error'), 'failedChecks': failed[:20]},
            '场景步骤断言失败（%s）' % sc.get('key'),
            {'type': 'scenario_replay', 'target': {'scenario': sc.get('key')},
             'change': {'steps': '修复后以新批次重放该场景（run_trade_scenarios.py --scenario %s）'
                                 % str(sc.get('key', '')).split('.')[0]},
             'replay_scenario': sc.get('key')}, src_scen)
    return items


def correlate(mock_client, batch, items):
    """tradeBatch 关联 mock 日志（§5.3.5：0 命中标注低置信度，不虚构 rule_id）。"""
    try:
        logs = mock_client.logs(batch)
    except Exception as exc:
        logs = []
        correlation_error = '%s: %s' % (type(exc).__name__, exc)
    else:
        correlation_error = None
    rule_versions = {}
    for entry in logs:
        if entry.get('ruleId') is not None:
            rule_versions[str(entry['ruleId'])] = entry.get('ruleVersion')
    correlation = {'trade_orders': sorted({str(i['key'].get('order_no')) for i in items
                                           if i.get('key', {}).get('order_no')}),
                   'mock_log_filter': {'projectId': mock_client.project_id, 'type': 'HTTP', 'batch': batch},
                   'trace_ids': [e.get('traceId') for e in logs if e.get('traceId')][:20],
                   'rule_versions': [{'rule_id': int(k), 'version': v} for k, v in sorted(rule_versions.items())],
                   'mock_log_count': len(logs)}
    if correlation_error:
        correlation['error'] = correlation_error
    for item in items:
        order_no = str(item.get('key', {}).get('order_no') or '')
        matched = [e for e in logs if order_no and order_no in (e.get('requestBody') or '')]
        picked = matched or logs
        item['evidence'] = {'mock_log_ids': [e.get('id') for e in picked[:10]],
                            'trace_ids': [e.get('traceId') for e in picked if e.get('traceId')][:10],
                            'matched_by': 'order_no' if matched else ('batch' if logs else 'none')}
        if not logs:
            item['hypothesis'] += '【关联置信度低：该批次无 mock 日志命中】'
    return correlation


# ---------------------------------------------------------------- 产出与应用

def build_envelope(check, scenarios, batch, mock_client):
    items = translate(check, scenarios, batch)
    if not items:
        return None
    correlation = correlate(mock_client, batch, items)
    recon = (check or {}).get('recon') or {}
    synthetic = bool((check or {}).get('synthetic') or (scenarios or {}).get('synthetic'))
    envelope = {
        'contract_version': FEEDBACK_CONTRACT, 'contract': CONTRACT,
        'generated_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
        'source': {'check_run_uid': recon.get('runUid'), 'check_run_id': recon.get('runId'),
                   'case_id': (check or {}).get('caseId'), 'batch_no': batch,
                   'scenario_key': ((recon.get('report') or {}).get('scenario_key')),
                   'report_api': '/api/runs/%s/report' % recon.get('runId') if recon.get('runId') else None,
                   'files': {'check': 'check-%s.json' % batch if check else None,
                             'scenarios': 'scenarios-%s.json' % batch if scenarios else None},
                   'synthetic': synthetic},
        'correlation': correlation, 'items': items,
        'summary': {'diff_count': len(items),
                    'by_type': {t: sum(1 for i in items if i['diff_type'] == t)
                                for t in sorted({i['diff_type'] for i in items})},
                    'rule_create_proposals': sum(1 for i in items
                                                 if i['proposed_action']['type'] == 'rule_create')}}
    if synthetic:
        envelope['source']['note'] = '合成失败报告（受控演示输入，非真实运行差异）'
    return envelope


def write_outputs(envelope, batch, out_dir, mock_client):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {}
    files['feedback'] = out_dir / ('feedback-%s.json' % batch)
    files['feedback'].write_text(json.dumps(envelope, ensure_ascii=False, indent=2))
    todos = [{'id': i['seq'], 'scenario': i['key'].get('scenario'), 'orderNo': i['key'].get('order_no'),
              'batch': batch, 'diffType': i['diff_type'], 'detail': i['detail'],
              'hypothesis': i['hypothesis'], 'suggestedAction': i['proposed_action'],
              'evidence': i['evidence'], 'status': i['status']} for i in envelope['items']]
    files['todo_json'] = out_dir / ('todo-%s.json' % batch)
    files['todo_json'].write_text(json.dumps({'contract': FEEDBACK_CONTRACT, 'batch': batch,
                                              'generatedAt': envelope['generated_at'], 'todos': todos},
                                             ensure_ascii=False, indent=2))
    lines = ['# 修复待办清单 · %s' % batch, '',
             '来源：%s（synthetic=%s）；生成时间 %s' % (json.dumps(envelope['source']['files'], ensure_ascii=False),
                                                       envelope['source']['synthetic'], envelope['generated_at']), '',
             '| # | 类型 | 场景/订单 | 差异摘要 | 建议动作 | 状态 |', '|---|---|---|---|---|---|']
    for i in envelope['items']:
        action = i['proposed_action']
        summary = json.dumps(i['detail'], ensure_ascii=False)
        if len(summary) > 120:
            summary = summary[:120] + '…'
        lines.append('| %d | %s | %s | `%s` | %s：%s | %s |'
                     % (i['seq'], i['diff_type'],
                        i['key'].get('scenario') or i['key'].get('order_no') or i['key'].get('batch_no'),
                        summary.replace('|', '\\|'), action['type'],
                        (action.get('change') or {}).get('steps') or action.get('scenario_key') or '', i['status']))
    lines += ['', '假设与证据明细见 feedback-%s.json / todo-%s.json。' % (batch, batch),
              '应用约束：只增不改（rule_create），显式 --apply 才落地；禁止 PUT/删除已有规则。']
    files['todo_md'] = out_dir / ('todo-%s.md' % batch)
    files['todo_md'].write_text('\n'.join(lines) + '\n')
    rule_specs = [i['proposed_action']['change'] for i in envelope['items']
                  if i['proposed_action']['type'] == 'rule_create']
    if rule_specs:
        files['mock_scenarios'] = out_dir / ('mock-scenarios-%s.json' % batch)
        files['mock_scenarios'].write_text(json.dumps(
            {'description': 'closedloop-r4 反馈复现场景提案（批次 %s）；只增不改，场景头激活' % batch,
             'projectCode': mock_client.project_code, 'environmentCode': mock_client.env_code,
             'rules': rule_specs}, ensure_ascii=False, indent=2))
    return files


def apply_proposals(envelope, batch, mock_client):
    """只应用 rule_create（判重→创建→探针双验证）。返回验证失败数。"""
    failures = 0
    rules = mock_client.rules()
    for item in envelope['items']:
        action = item['proposed_action']
        if action['type'] != 'rule_create' or item['status'] == 'applied':
            continue
        spec = action['change']
        existing = mock_client.find(rules, spec['method'], spec['path'], spec.get('matchHeaders'))
        if existing:
            item['apply'] = {'skippedExisting': existing['id']}
            continue
        try:
            rule_id = mock_client.create_rule(spec)
            rules = mock_client.rules()  # 刷新（含新规则）
            key = (spec.get('matchHeaders') or {}).get('X-Mock-Scenario')
            hit_status, hit_rule, hit_body = mock_client.probe(spec['path'], batch, key)
            base = mock_client.find(rules, spec['method'], spec['path'], {})
            base_status, base_rule, _ = mock_client.probe(spec['path'], batch)
            ok = (hit_status == spec.get('statusCode', 200) and hit_rule == str(rule_id)
                  and base is not None and base_rule == str(base['id']))
            item['apply'] = {'ruleId': rule_id, 'ok': ok,
                             'probeWithHeader': {'httpStatus': hit_status, 'ruleId': hit_rule,
                                                 'body': hit_body},
                             'probeNoHeader': {'httpStatus': base_status, 'ruleId': base_rule,
                                               'baseRuleId': base['id'] if base else None}}
            if ok:
                item['status'] = 'applied'
            else:
                failures += 1
                item['apply']['error'] = '探针验证未通过（带场景头须命中新规则且无头须命中基础规则）'
        except Exception as exc:
            failures += 1
            item['apply'] = {'ok': False, 'error': '%s: %s' % (type(exc).__name__, exc)}
    envelope['summary']['applied'] = sum(1 for i in envelope['items'] if i['status'] == 'applied')
    return failures


def generate_for_report(check, scenario_report, mock_url, project_code, env_code, out_dir):
    """场景入口集成（§7.6 第 5.5 步）：只提案永不应用。无失败返回 None。"""
    batch = (scenario_report or {}).get('batch') or (check or {}).get('batch')
    if not batch:
        return None
    try:
        mock_client = MockClient(mock_url, project_code, env_code)
        envelope = build_envelope(check, scenario_report, batch, mock_client)
        if envelope is None:
            return None
        files = write_outputs(envelope, batch, out_dir, mock_client)
        return {'file': str(files['feedback']), 'items': len(envelope['items']),
                'ruleCreateProposals': envelope['summary']['rule_create_proposals'],
                'byType': envelope['summary']['by_type'],
                'files': {k: str(v) for k, v in files.items()}}
    except Exception as exc:
        return {'error': '%s: %s' % (type(exc).__name__, exc)}


def main():
    parser = argparse.ArgumentParser(description='闭环 R4 反馈翻译层（契约 closedloop-v1.3 §5）')
    parser.add_argument('--batch', required=True)
    parser.add_argument('--report-dir', default=str(ROOT / 'artifacts'))
    parser.add_argument('--check-file', default=None)
    parser.add_argument('--scenarios-file', default=None)
    parser.add_argument('--mock-url', default='http://127.0.0.1:8081')
    parser.add_argument('--mock-project', default='trade')
    parser.add_argument('--mock-env', default='dev')
    parser.add_argument('--apply', action='store_true', help='落地 rule_create 提案（只增不改+探针双验证）')
    parser.add_argument('--out-dir', default=None)
    args = parser.parse_args()

    check_file = Path(args.check_file) if args.check_file else Path(args.report_dir) / ('check-%s.json' % args.batch)
    scen_file = (Path(args.scenarios_file) if args.scenarios_file
                 else Path(args.report_dir) / ('scenarios-%s.json' % args.batch))
    check = json.loads(check_file.read_text()) if check_file.exists() else None
    scenarios = json.loads(scen_file.read_text()) if scen_file.exists() else None
    if check is None and scenarios is None:
        print('[error] 找不到输入报告：%s / %s' % (check_file, scen_file), file=sys.stderr)
        return 2
    try:
        mock_client = MockClient(args.mock_url, args.mock_project, args.mock_env)
        envelope = build_envelope(check, scenarios, args.batch, mock_client)
    except Exception as exc:
        print('[error] %s: %s' % (type(exc).__name__, exc), file=sys.stderr)
        return 2
    if envelope is None:
        print('[feedback] 无差异/失败，不产出反馈（batch=%s）' % args.batch)
        return 0
    out_dir = args.out_dir or args.report_dir
    files = write_outputs(envelope, args.batch, out_dir, mock_client)
    print('[feedback] items=%d by_type=%s rule_create=%d synthetic=%s'
          % (len(envelope['items']), json.dumps(envelope['summary']['by_type'], ensure_ascii=False),
             envelope['summary']['rule_create_proposals'], envelope['source']['synthetic']))
    for item in envelope['items']:
        print('  #%d %s -> %s' % (item['seq'], item['diff_type'], item['proposed_action']['type']))
    failures = 0
    if args.apply:
        failures = apply_proposals(envelope, args.batch, mock_client)
        files['feedback'].write_text(json.dumps(envelope, ensure_ascii=False, indent=2))
        for item in envelope['items']:
            if item['proposed_action']['type'] == 'rule_create':
                print('  [apply] #%d %s' % (item['seq'], json.dumps(item.get('apply'), ensure_ascii=False)))
    for kind, path in files.items():
        print('[out] %s=%s' % (kind, path))
    print('[summary] %s' % json.dumps(envelope['summary'], ensure_ascii=False))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())