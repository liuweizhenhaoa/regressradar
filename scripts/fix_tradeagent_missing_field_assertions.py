"""为 TradeAgent「缺少必填」用例补齐 message 字段名断言（R2，分批）。

只处理请求头类必填字段（X-Agent-Auth / X-Seller-Id / X-User-Id）中尚未带
`contains` 断言的用例：在 HTTP 状态与业务码之外，再要求响应原文包含具体字段名。
TradeAgent 实测返回 `{"code":40100,"message":"缺少必要认证头: <字段名>"}`，
因此该断言是真实契约，不是放宽或跳过。

用法：
  .venv/bin/python scripts/fix_tradeagent_missing_field_assertions.py --dry-run
  .venv/bin/python scripts/fix_tradeagent_missing_field_assertions.py
  .venv/bin/python scripts/fix_tradeagent_missing_field_assertions.py --run

`--run` 仅执行本次被补齐断言的用例，并打印统计；结果报告写入
artifacts/tradeagent-missing-field-r2-<timestamp>.json。
"""
import argparse
import json
import sys
import time
from pathlib import Path
from urllib import request

ROOT = Path(__file__).resolve().parent.parent
SYSTEM_NAME = 'TradeAgent 交易服务'
HEADER_PREFIX = 'x-'


def api(base, path, payload=None, method=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = request.Request(base + '/api' + path, data=data, method=method or ('POST' if data else 'GET'),
                          headers={'Content-Type': 'application/json', 'Accept': 'application/json'})
    try:
        with request.urlopen(req, timeout=60) as response:
            return response.status, json.loads(response.read().decode())
    except request.HTTPError as error:
        body = error.read().decode()
        try:
            return error.code, json.loads(body)
        except ValueError:
            return error.code, {'detail': body}


def target_field(case):
    title = case.get('title') or ''
    if '· 缺少必填 ' not in title:
        return None
    field = title.split('· 缺少必填 ')[-1].strip()
    return field if field.lower().startswith(HEADER_PREFIX) else None


def has_message_contains(case, field):
    for assertion in case.get('assertions') or []:
        if assertion.get('type') == 'contains' and str(assertion.get('expected')) == field:
            return True
    return False


def patch_case(base, case, field):
    assertions = [dict(a) for a in case.get('assertions') or []]
    assertions.append({'type': 'contains', 'expected': field, 'op': 'eq'})
    patch = {key: case[key] for key in ('title', 'systemId', 'moduleId', 'type', 'priority', 'tags',
                                        'steps', 'expected', 'automation', 'extract') if case.get(key) is not None}
    patch['request'] = case.get('request')
    patch['assertions'] = assertions
    status, result = api(base, '/cases/' + case['id'], patch, method='PUT')
    assert status == 200, (case['title'], status, result)
    return assertions


def run_cases(base, case_ids):
    status, cases = api(base, '/cases')
    assert status == 200, cases
    selected = [case for case in cases if case['id'] in set(case_ids)]
    assert selected, '未找到待执行用例'
    system_id = selected[0]['systemId']
    status, environments = api(base, '/environments')
    assert status == 200, environments
    envs = [e for e in environments if e.get('systemId') == system_id]
    environment = next((e for e in envs if '18080' in (e.get('baseUrl') or '')), envs[0] if envs else None)
    assert environment, '未找到 18080 环境'
    status, created = api(base, '/runs', {'name': 'TradeAgent 必填字段 message 断言验证',
                                          'environmentId': environment['id'],
                                          'caseIds': [case['id'] for case in selected],
                                          'parallel': 2, 'retries': 0})
    assert status == 200, created
    run_id = created['id']
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        _, run = api(base, '/runs/' + run_id)
        if run['status'] not in ('queued', 'running'):
            break
        time.sleep(2)
    assert run['status'] in ('passed', 'failed', 'error'), run.get('status')
    return run


def summarize(run):
    results = []
    for result in run.get('results') or []:
        failures = [a for a in result.get('assertions') or [] if not a.get('passed')]
        results.append({'name': result.get('name'), 'status': result.get('status'),
                        'failedAssertions': [{'name': a.get('name'), 'error': a.get('error')}
                                             for a in failures]})
    return {'runId': run.get('id'), 'runStatus': run.get('status'),
            'stats': run.get('stats'), 'results': sorted(results, key=lambda r: r['name'])}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-url', default='http://127.0.0.1:8767')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--run', action='store_true', help='更新后执行受影响用例')
    args = parser.parse_args()
    base = args.base_url.rstrip('/')

    status, systems = api(base, '/systems')
    assert status == 200, systems
    system = next((s for s in systems if s.get('name') == SYSTEM_NAME), None)
    assert system, '未找到系统：' + SYSTEM_NAME
    status, cases = api(base, '/cases')
    assert status == 200, cases
    candidates = [case for case in cases if case.get('systemId') == system['id'] and target_field(case)]
    missing = [case for case in candidates if not has_message_contains(case, target_field(case))]

    changed = []
    for case in missing:
        field = target_field(case)
        if args.dry_run:
            changed.append({'id': case['id'], 'title': case['title'], 'field': field, 'applied': False})
            continue
        assertions = patch_case(base, case, field)
        changed.append({'id': case['id'], 'title': case['title'], 'field': field,
                        'assertions': assertions, 'applied': True})

    summary = {'systemId': system['id'], 'headerMissingCases': len(candidates),
               'alreadyHaveFieldAssertion': len(candidates) - len(missing),
               'updated': len(changed), 'dryRun': args.dry_run, 'cases': changed}
    if args.run and changed and not args.dry_run:
        run = run_cases(base, [item['id'] for item in changed])
        summary['verification'] = summarize(run)
        stamp = time.strftime('%Y%m%d-%H%M%S')
        out = ROOT / 'artifacts' / ('tradeagent-missing-field-r2-%s.json' % stamp)
        out.write_text(json.dumps(summary, ensure_ascii=False, indent=2))
        summary['evidence'] = str(out.relative_to(ROOT))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
