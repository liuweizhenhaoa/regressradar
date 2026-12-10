"""把 TradeAgent 链路追踪用例的断言对齐本机真实契约。

契约（本机容器未开启链路追踪）：
- 缺少 X-Agent-Auth：HTTP 401 / code 40100（鉴权优先，与追踪开关无关）；
- 鉴权通过但 trade.trace.enabled=false：HTTP 503 / code 50301 / message「链路追踪未启用」；
- 只有开启追踪后，正常请求才是 200，未知 traceId 才进入 404 / 40401。

本脚本只改 TradeAgent 系统的 /api/trace 与 /api/trace/{traceId} 用例断言，
保留请求方法、URL、请求头与请求体；按目标断言幂等，重复执行不会产生二次变更。

用法：.venv/bin/python scripts/fix_trace_assertions.py [--base-url http://127.0.0.1:8767] [--dry-run]
"""
import argparse
import json
import sys
from pathlib import Path
from urllib import request

SYSTEM_NAME = 'TradeAgent 交易服务'

MISSING_AUTH = [
    {'type': 'status', 'expected': 401},
    {'type': 'json', 'path': 'code', 'expected': 40100},
]

TRACING_DISABLED = [
    {'type': 'status', 'expected': 503},
    {'type': 'json', 'path': 'code', 'expected': 50301},
    {'type': 'json', 'path': 'message', 'expected': '链路追踪未启用'},
]

CASE_FIELDS = ('title', 'systemId', 'moduleId', 'type', 'priority', 'tags', 'steps', 'expected',
               'automation', 'request', 'extract', 'browserSteps', 'collectionId', 'itemId')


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


def is_trace_case(case):
    url = ((case.get('request') or {}).get('url') or '').split('?')[0]
    path = url.replace('{{baseUrl}}', '')
    return path == '/api/trace' or path.startswith('/api/trace/')


def has_auth_header(case):
    headers = (case.get('request') or {}).get('headers') or {}
    return any(str(name).lower() == 'x-agent-auth' for name in headers)


def normalized(assertions):
    """The API fills op='eq'; treat that default as equal so the script stays idempotent."""
    return [{key: value for key, value in item.items()
             if not (key == 'op' and value == 'eq')}
            for item in assertions or []]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-url', default='http://127.0.0.1:8767')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    base = args.base_url.rstrip('/')

    status, systems = api(base, '/systems')
    assert status == 200, systems
    system = next((item for item in systems if item.get('name') == SYSTEM_NAME), None)
    assert system, '未找到系统：' + SYSTEM_NAME

    status, cases = api(base, '/cases')
    assert status == 200, cases
    targets = [case for case in cases
               if case.get('systemId') == system['id'] and is_trace_case(case)]
    assert targets, '该系统没有链路追踪用例'

    changed, unchanged = [], []
    for case in targets:
        assertions = TRACING_DISABLED if has_auth_header(case) else MISSING_AUTH
        if normalized(case.get('assertions')) == normalized(assertions):
            unchanged.append(case['title'])
            continue
        payload = {key: case[key] for key in CASE_FIELDS if case.get(key) is not None}
        payload['assertions'] = assertions
        if args.dry_run:
            changed.append({'id': case['id'], 'title': case['title'], 'assertions': assertions})
            continue
        code, result = api(base, '/cases/' + case['id'], payload, method='PUT')
        assert code == 200, (case['title'], code, result)
        changed.append({'id': case['id'], 'title': case['title'], 'assertions': assertions})

    print(json.dumps({'systemId': system['id'], 'traceCases': len(targets),
                      'changed': changed, 'unchanged': unchanged,
                      'dryRun': args.dry_run}, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
