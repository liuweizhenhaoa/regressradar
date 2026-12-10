"""TradeAgent OpenAPI 生产试点（8767）：导入 → 真实执行 → 报告 → 证据落盘。

用法：.venv/bin/python scripts/run_tradeagent_prod.py [--base-url http://127.0.0.1:8767]
前置：生产 api/worker 容器运行新镜像；TradeAgent 试点实例在宿主机 18080。
与本地试点脚本的差异：
- 证据/报告使用 tradeagent-prod-* 文件名，不覆盖本地产物；
- 导入环境 baseUrl 改写为 worker 可达的宿主机地址（默认 http://host.docker.internal:18080，
  可用环境变量 TRADEAGENT_PROD_BASE_URL 覆盖；worker 在容器内，127.0.0.1 指向容器自身）；
- 失败原因按类别归组（契约差异 / 鉴权 / 连接错误等）。
"""
import argparse
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path
from urllib import request
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
SPEC_PATH = ROOT / 'artifacts' / 'tradeagent-openapi.json'
DEFAULT_PROD_BASE_URL = 'http://host.docker.internal:18080'
PROD_BASE_URL = os.getenv('TRADEAGENT_PROD_BASE_URL', DEFAULT_PROD_BASE_URL).rstrip('/')
TARGET_HOST = urlsplit(PROD_BASE_URL).hostname or 'host.docker.internal'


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


def counts(base):
    _, data = api(base, '/bootstrap')
    return {kind: len(data[kind]) for kind in ('systems', 'domains', 'modules', 'cases', 'scenarios', 'environments', 'changes')}


def failure_category(failure):
    if failure.get('error'):
        return '执行/连接错误'
    http = failure.get('httpStatus')
    if http == 200:
        return '契约差异：期望 4xx，实际 HTTP 200 + 业务码'
    if http in (401, 403):
        return '鉴权拦截（Trace/Agent 需要凭证）'
    return f'其他 HTTP {http}'


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-url', default='http://127.0.0.1:8767')
    args = parser.parse_args()
    base = args.base_url
    spec_text = SPEC_PATH.read_text()
    evidence = {'startedAt': time.strftime('%Y-%m-%dT%H:%M:%S%z'), 'backend': base,
                'docSource': {'path': str(SPEC_PATH),
                              'provenance': '从 /Users/evans/code/person/TradeAgent 源码提取（非官方 Swagger；仓库无 springdoc 依赖，服务未暴露 /v3/api-docs）',
                              'target': 'TradeAgent 试点实例（隔离库 trade_radar_pilot）；worker 容器经 %s 访问（%s）' % (TARGET_HOST, PROD_BASE_URL)}}
    evidence['assetsBefore'] = counts(base)
    before_case_ids = {c['id'] for c in api(base, '/cases')[1]}

    status, preview = api(base, '/import/openapi/preview', {'text': spec_text})
    assert status == 200, preview
    evidence['preview'] = {'operationCount': preview['operationCount'], 'caseCount': preview['caseCount'],
                           'specType': preview['specType'], 'sourceTag': preview['sourceTag'],
                           'capabilities': preview['capabilities'], 'system': preview['system'],
                           'variants': dict(Counter(c['variant'] for c in preview['cases']))}

    status, imported = api(base, '/import/openapi', {'text': spec_text})
    if status == 409:
        evidence['import'] = {'status': 409, 'note': '相同文档已导入过（幂等拦截生效），复用已导入资产执行。', 'detail': imported.get('detail')}
        tag = preview['sourceTag']
        cases = [c for c in api(base, '/cases')[1] if tag in c.get('tags', [])]
        system_id = cases[0]['systemId']
        environments = [e for e in api(base, '/environments')[1] if e.get('systemId') == system_id]
        environment = next((e for e in environments if '18080' in e.get('baseUrl', '')), environments[0])
        scenario_ids = [s['id'] for s in api(base, '/scenarios')[1] if tag in s.get('description', '')]
        evidence['import'].update(count=len(cases), systemId=system_id, environmentId=environment['id'])
    else:
        assert status == 200, imported
        cases = imported['cases']
        environment = {'id': imported['environmentId']}
        scenario_ids = imported['scenarioIds']
        evidence['import'] = {'status': 200, 'count': imported['count'], 'systemId': imported['systemId'],
                              'capabilityCount': imported['capabilityCount'], 'scenarioIds': scenario_ids,
                              'environmentId': imported['environmentId'], 'sourceTag': imported['sourceTag'],
                              'warnings': imported.get('warnings', [])}
    assert cases, '没有可执行的导入用例'
    assert all('断言待校验' in c.get('tags', []) for c in cases), '存在未标记待校验的生成用例'

    # 容器内 worker 无法访问宿主机 127.0.0.1：指向可注入的宿主机地址（默认 host.docker.internal）。
    status, env = api(base, '/environments/' + environment['id'])
    assert status == 200, env
    original_base_url = env.get('baseUrl', '')
    if original_base_url != PROD_BASE_URL:
        status, updated = api(base, '/environments/' + environment['id'],
                              {'name': env['name'], 'systemId': env.get('systemId'),
                               'baseUrl': PROD_BASE_URL, 'variables': env.get('variables', {})}, method='PUT')
        assert status == 200, updated
        environment = updated
    evidence['environment'] = {'id': environment['id'], 'originalBaseUrl': original_base_url,
                               'executionBaseUrl': PROD_BASE_URL,
                               'reason': 'worker 运行在容器内，127.0.0.1 指向容器自身；执行地址=%s' % PROD_BASE_URL}

    status, run = api(base, '/runs', {'name': 'TradeAgent OpenAPI 生产试点回归', 'environmentId': environment['id'],
                                      'caseIds': [c['id'] for c in cases], 'parallel': 4, 'retries': 0})
    assert status == 200, run
    run_id = run['id']
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        _, run = api(base, '/runs/' + run_id)
        if run['status'] not in ('queued', 'running'):
            break
        time.sleep(2)
    assert run['status'] in ('passed', 'failed', 'error'), run.get('status')
    by_id = {c['id']: c for c in cases}
    variant_stats, failures, normal_biz = {}, [], {'code0': 0, 'nonZero': []}
    for result in run.get('results', []):
        case = by_id.get(result.get('caseId'), {})
        variant = next((t for t in case.get('tags', []) if t in ('正常请求', '必填缺失', '边界值', '常见错误码')), '未知')
        bucket = variant_stats.setdefault(variant, Counter())
        bucket[result['status']] += 1
        if variant == '正常请求' and result['status'] == 'passed':
            # HTTP 层通过 ≠ 业务成功：TradeAgent 统一 HTTP 200 + 业务 code，需单独拆分。
            body = (result.get('response') or {}).get('body', '')
            try:
                code = json.loads(body).get('code')
            except (ValueError, AttributeError):
                code = None
            if code == 0:
                normal_biz['code0'] += 1
            else:
                normal_biz['nonZero'].append({'title': case.get('title'), 'businessCode': code})
        if result['status'] != 'passed':
            response = result.get('response') or {}
            body = response.get('body', '')
            failures.append({'title': case.get('title'), 'variant': variant, 'status': result['status'],
                             'httpStatus': response.get('status'),
                             'businessCode': (json.loads(body).get('code') if body.startswith('{') else None) if body else None,
                             'assertions': [{'name': a.get('name'), 'passed': a.get('passed'), 'error': a.get('error')} for a in result.get('assertions', [])][:4],
                             'error': result.get('error')})
    categories = Counter(failure_category(f) for f in failures)
    evidence['run'] = {'id': run_id, 'status': run['status'], 'stats': run['stats'],
                       'variantStats': {k: dict(v) for k, v in variant_stats.items()},
                       'normalBusinessCodes': normal_biz,
                       'failureCategories': dict(categories),
                       'failureCount': len(failures), 'failures': failures}

    reports = {}
    for fmt in ('html', 'md', 'json'):
        req = request.Request(base + '/api/runs/%s/report?format=%s' % (run_id, fmt))
        with request.urlopen(req, timeout=60) as response:
            path = ROOT / 'artifacts' / ('tradeagent-prod-report.' + fmt)
            path.write_bytes(response.read())
            reports[fmt] = str(path)
    evidence['reports'] = reports

    status, again = api(base, '/import/openapi', {'text': spec_text})
    evidence['idempotency'] = {'secondImportStatus': status, 'skipped': status == 409, 'detail': again.get('detail')}
    after = counts(base)
    after_case_ids = {c['id'] for c in api(base, '/cases')[1]}
    evidence['assetsAfter'] = after
    evidence['existingAssetsIntact'] = before_case_ids <= after_case_ids
    evidence['cleanupGuide'] = {
        'sourceTag': preview['sourceTag'],
        'note': '按来源标记清理（未执行）：用例过滤 tags 含 sourceTag；场景过滤 description 含 sourceTag；'
                '能力/系统/环境按本次导入返回的 id 定位；openapiDocs 指纹记录删除后同文档可重新导入。',
        'systemId': evidence['import'].get('systemId'), 'environmentId': environment['id'],
        'scenarioIds': scenario_ids,
    }
    evidence['finishedAt'] = time.strftime('%Y-%m-%dT%H:%M:%S%z')
    out = ROOT / 'artifacts' / 'tradeagent-prod-evidence.json'
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2))
    print(json.dumps({'runStatus': run['status'], 'stats': run['stats'],
                      'variantStats': evidence['run']['variantStats'],
                      'failureCategories': dict(categories),
                      'assetsBefore': evidence['assetsBefore'], 'assetsAfter': after,
                      'idempotency': evidence['idempotency']['secondImportStatus'],
                      'existingAssetsIntact': evidence['existingAssetsIntact'],
                      'evidence': str(out)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())