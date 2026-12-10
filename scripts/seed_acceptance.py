#!/usr/bin/env python3
"""Populate an owned demo workspace without replacing existing assets, then verify real runs."""
import argparse
import copy
import json
from pathlib import Path
import time
import uuid

import httpx

ROOT = Path(__file__).resolve().parents[1]
PREFIX = '验收 · '
KINDS = ('systems', 'modules', 'environments', 'cases', 'scenarios', 'changes')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8765')
    parser.add_argument('--target', default='http://127.0.0.1:8766')
    parser.add_argument('--output', default=str(ROOT / 'artifacts/seed-local.json'))
    parser.add_argument('--fresh', action='store_true', help='Create new verification runs instead of reusing history')
    args = parser.parse_args()
    batch = (' · ' + uuid.uuid4().hex[:8]) if args.fresh else ''
    checks = []
    with httpx.Client(base_url=args.url, trust_env=False, timeout=20) as client:
        def request(method, path, data=None):
            response = client.request(method, '/api/' + path, json=data)
            response.raise_for_status()
            return response.json()

        before = request('GET', 'bootstrap')
        assert not before['settings']['ai']['enabled'], 'Use a rules-only workspace; this script never changes AI settings'
        original = {kind: copy.deepcopy(before[kind]) for kind in KINDS}
        assets = {kind: list(before[kind]) for kind in KINDS}

        def ensure(kind, name, **data):
            field = 'title' if kind in ('cases', 'changes') else 'name'
            full_name = PREFIX + name
            existing = next((item for item in assets[kind] if item[field] == full_name), None)
            if existing:
                return existing
            saved = request('POST', kind, dict(data, **{field: full_name}))
            assets[kind].append(saved)
            return saved

        auth = ensure('systems', '身份服务', code='acceptance-identity', owner='演示认证组',
                      description='仅用于本地验收；三个逻辑系统共用独立示例服务，不代表真实微服务部署。')
        order = ensure('systems', '订单服务', code='acceptance-orders', owner='演示交易组', dependencies=[auth['id']])
        pay = ensure('systems', '支付服务', code='acceptance-payments', owner='演示支付组', dependencies=[auth['id'], order['id']])
        login_mod = ensure('modules', '登录令牌', systemId=auth['id'], paths=['services/identity/login.py'])
        session_mod = ensure('modules', '会话校验', systemId=auth['id'], paths=['services/identity/session.py'], dependencies=[login_mod['id']])
        create_mod = ensure('modules', '订单创建', systemId=order['id'], paths=['services/orders/create.py'], dependencies=[session_mod['id']])
        pay_mod = ensure('modules', '订单支付', systemId=pay['id'], paths=['services/payments/pay.py'], dependencies=[create_mod['id']])
        query_mod = ensure('modules', '订单查询', systemId=order['id'], paths=['services/orders/query.py'], dependencies=[create_mod['id'], pay_mod['id']])
        environment = ensure('environments', '交易联调环境', baseUrl=args.target,
                             variables={'username': 'acceptance-user', 'total': '99'}, secrets={'token': 'demo-token'})
        ensure('environments', '无凭证边界环境', baseUrl=args.target, variables={'username': 'anonymous'})

        def case(name, system=order, module=create_mod, **values):
            return ensure('cases', name, systemId=system['id'], moduleId=module['id'], priority='P1',
                          tags=['验收样例', '本地目标'], **values)

        def http_case(name, path, expected=200, method='GET', headers=None, body='', system=order,
                      module=create_mod, assertions=None, extract=None):
            return case(name, system, module, automation='http',
                        request={'url': '{{baseUrl}}' + path, 'method': method, 'headers': headers or {}, 'body': body, 'timeout': 10},
                        assertions=[{'type': 'status', 'expected': expected}] + (assertions or []), extract=extract or [])

        headers = {'Authorization': 'Bearer {{token}}', 'Content-Type': 'application/json'}
        health = http_case('HTTP 服务健康检查', '/health', assertions=[{'type': 'json', 'path': '$.status', 'expected': 'ok'}])
        login = http_case('HTTP 登录并提取令牌', '/login', method='POST', body='{"username":"{{username}}"}',
                          system=auth, module=login_mod, extract=[{'name': 'token', 'path': '$.token'}])
        create = http_case('HTTP 创建订单并提取编号', '/orders', 201, 'POST', headers, '{"total":{{total}}}',
                           extract=[{'name': 'orderId', 'path': '$.id'}])
        payment = http_case('HTTP 支付订单', '/orders/{{orderId}}/pay', method='POST', headers=headers,
                            system=pay, module=pay_mod, assertions=[{'type': 'json', 'path': '$.status', 'expected': 'paid'}])
        query = http_case('HTTP 核对已支付订单', '/orders/{{orderId}}', headers=headers, module=query_mod,
                          assertions=[{'type': 'json', 'path': '$.status', 'expected': 'paid'}, {'type': 'json', 'path': '$.total', 'expected': 99}])
        invalid = http_case('边界：零金额应被拒绝', '/orders', 422, 'POST', headers, '{"total":0}')
        unauthorized = http_case('边界：无凭证应返回401', '/orders/missing', 401, system=auth, module=session_mod)
        missing = http_case('边界：不存在的订单返回404', '/orders/acceptance-missing', 404, headers=headers, module=query_mod)
        browser = case('Chromium 浏览器健康页', type='UI', automation='browser', request={'timeout': 30}, browserSteps=[
            {'action': 'goto', 'value': '{{baseUrl}}/health'},
            {'action': 'expect_text', 'selector': 'body', 'value': 'independent-demo-target'},
            {'action': 'expect_url', 'value': '{{baseUrl}}/health'}])
        manual = case('手工确认订单展示（预期阻塞）', type='MANUAL', automation='manual',
                      steps='人工检查订单金额、状态、付款提示；本例没有自动化绑定。', expected='平台必须显示阻塞，不得伪造通过。')
        unit = case('未绑定单元测试（预期阻塞）', type='UNIT', automation='manual', expected='未接入单元测试命令，显示阻塞。')
        failure = http_case('故意失败：将200断言为503', '/health', 503)

        scene_name = PREFIX + 'Postman 登录→下单→支付→查询'
        imported_scene = next((s for s in assets['scenarios'] if s['name'] == scene_name), None)
        if imported_scene is None:
            collection = json.loads((ROOT / 'examples/shop.postman_collection.json').read_text())
            collection['info']['name'] = scene_name
            for item in collection['item']:
                item['name'] = PREFIX + 'Postman ' + item['name']
            imported = request('POST', 'import/postman', {'systemId': order['id'], 'moduleId': create_mod['id'], 'collection': collection})
            for entry, system, module in zip(imported['cases'], [auth, order, pay, order], [login_mod, create_mod, pay_mod, query_mod]):
                entry.update(systemId=system['id'], moduleId=module['id'], tags=['验收样例', 'Postman'], priority='P0')
                assets['cases'].append(request('PUT', 'cases/' + entry['id'], entry))
            imported_scene = request('GET', 'scenarios/' + imported['scenarioId'])
            assets['scenarios'].append(imported_scene)

        delay_name = PREFIX + '取消与超时验证（含25秒等待）'
        slow_scene = next((s for s in assets['scenarios'] if s['name'] == delay_name), None)
        if slow_scene is None:
            collection = {'info': {'name': delay_name, 'schema': 'https://schema.getpostman.com/json/collection/v2.1.0/collection.json'},
                          'item': [{'name': PREFIX + '等待25秒（用于取消）', 'request': {'method': 'GET', 'url': '{{baseUrl}}/health'},
                                    'event': [{'listen': 'prerequest', 'script': {'exec': ['setTimeout(() => {}, 25000);']}},
                                              {'listen': 'test', 'script': {'exec': ["pm.test('health', () => pm.response.to.have.status(200));"]}}]}]}
            imported = request('POST', 'import/postman', {'systemId': order['id'], 'collection': collection})
            assets['cases'].extend(imported['cases'])
            slow_scene = request('GET', 'scenarios/' + imported['scenarioId'])
            assets['scenarios'].append(slow_scene)
        slow = next(c for c in assets['cases'] if c['id'] == slow_scene['steps'][0]['caseId'])
        timeout_case = case('故意超时：等待脚本限制1秒', automation='postman', collectionId=slow['collectionId'],
                            itemId=slow['itemId'], request={'timeout': 1})

        csv_name = PREFIX + 'CSV 人工验收清单'
        if not any(c['title'] == csv_name for c in assets['cases']):
            imported = request('POST', 'import/cases', {'systemId': order['id'], 'text': '标题,模块,类型,优先级,耗时,步骤,预期\n' + csv_name + ',,MANUAL,P2,,人工检查订单列表,金额与状态一致\n'})
            assets['cases'].extend(imported['cases'])
        csv_case = next(c for c in assets['cases'] if c['title'] == csv_name)
        json_name = PREFIX + 'JSON 导入接口检查'
        if not any(c['title'] == json_name for c in assets['cases']):
            imported = request('POST', 'import/cases', {'systemId': order['id'], 'text': json.dumps([
                {'title': json_name, 'request': {'url': '{{baseUrl}}/health'}, 'assertions': [{'type': 'status', 'expected': 200}]}])})
            assets['cases'].extend(imported['cases'])
        json_case = next(c for c in assets['cases'] if c['title'] == json_name)

        http_scene = ensure('scenarios', 'HTTP 跨系统交易主链路', systemId=order['id'], priority='P0',
                            description='身份→订单→支付→订单查询。真实请求同一本地演示目标；令牌和订单编号由前序响应提取。',
                            steps=[{'caseId': c['id']} for c in [login, create, payment, query]])
        boundary_scene = ensure('scenarios', '异常响应也是正确结果', systemId=order['id'],
                                description='401 / 404 / 422 为预期响应，断言满足时应通过。',
                                steps=[{'caseId': c['id']} for c in [unauthorized, missing, invalid]])
        blocked_scene = ensure('scenarios', '失败阻断下游（预期失败）', systemId=order['id'],
                               steps=[{'caseId': failure['id']}, {'caseId': health['id']}])
        override_scene = ensure('scenarios', '步骤变量覆盖与提取', systemId=order['id'],
                                steps=[{'caseId': login['id'], 'variables': {'username': 'scenario-user'}},
                                       {'caseId': create['id'], 'variables': {'total': '99'}},
                                       {'caseId': payment['id']}, {'caseId': query['id']}])
        changes = []
        for title, path, description in [
            ('登录令牌字段调整', 'services/identity/login.py', '验证身份服务变更经依赖传播到订单和支付。'),
            ('订单金额校验调整', 'services/orders/create.py', '覆盖正金额、零金额、创建支付查询完整链路。'),
            ('未映射路径（覆盖缺口演示）', 'docs/unmapped.txt', '期望显示没有匹配用例，需要人工补充而非承诺零风险。')]:
            change = ensure('changes', title, description=description,
                            diff='diff --git a/{0} b/{0}\n--- a/{0}\n+++ b/{0}\n@@ -1 +1 @@\n-old\n+new\n'.format(path))
            analysis = request('POST', 'analyze', {'changeId': change['id']})
            assert analysis['provider'] == 'rules'
            changes.append({'id': change['id'], 'title': change['title'], 'recommendations': len(analysis['recommendations']),
                            'impactedModules': len(analysis['impactedModuleIds']), 'risks': analysis['risks']})
        assert changes[0]['recommendations'] > 0 and changes[2]['recommendations'] == 0
        checks.append('规则分析与未映射覆盖缺口')

        def wait(identifier):
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                run = request('GET', 'runs/' + identifier)
                if run['status'] not in ('queued', 'running'):
                    return run
                time.sleep(.2)
            raise AssertionError('Run did not terminate: ' + identifier)

        existing_runs = []
        if not args.fresh:
            offset = 0
            while True:
                page = request('GET', 'runs?limit=100&offset=' + str(offset))
                existing_runs.extend(page['items'])
                offset += len(page['items'])
                if offset >= page['total'] or not page['items']:
                    break
        verified = []

        def execute(name, expected, cases=(), scenes=(), cancel=False, **options):
            full_name = PREFIX + name + batch
            run = next((r for r in existing_runs if r['name'] == full_name), None)
            if run is None:
                run = request('POST', 'runs', dict(name=full_name, environmentId=environment['id'],
                    caseIds=[c['id'] for c in cases], scenarioIds=[s['id'] for s in scenes], **options))
                if cancel:
                    deadline = time.monotonic() + 10
                    while time.monotonic() < deadline:
                        current = request('GET', 'runs/' + run['id'])
                        if current['status'] == 'running':
                            break
                        assert current['status'] == 'queued', current['status']
                        time.sleep(.1)
                    assert current['status'] == 'running'
                    request('POST', 'runs/' + run['id'] + '/cancel')
            run = wait(run['id'])
            assert run['status'] == expected, (name, run['status'], run.get('results'))
            verified.append(run)
            checks.append(name)
            print('PASS:', name, '=>', run['status'], flush=True)
            return run

        golden = execute('01 正向综合回归', 'passed', cases=[health, browser, json_case], scenes=[http_scene, imported_scene, boundary_scene, override_scene], parallel=1)
        assert golden['stats']['passed'] == 7
        blocked = execute('02 故意失败与下游阻断', 'failed', scenes=[blocked_scene])
        assert [s['status'] for s in blocked['results'][0]['steps']] == ['failed', 'blocked']
        manual_run = execute('03 手工与未绑定不得通过', 'failed', cases=[manual, unit])
        assert manual_run['stats']['blocked'] == 2
        retry = execute('04 断言失败自动重试', 'failed', cases=[failure], retries=1)
        assert len(retry['results'][0]['attempts']) == 2
        execute('05 执行中取消', 'cancelled', scenes=[slow_scene], cancel=True)
        fast = execute('06 首次失败立即停止', 'failed', cases=[failure, health], failFast=True, parallel=1)
        assert [r['status'] for r in fast['results']] == ['failed', 'blocked']
        timeout_run = execute('07 超时不伪造通过', 'failed', cases=[timeout_case])
        assert timeout_run['results'][0]['status'] == 'error'
        csv_run = execute('08 CSV导入手工用例不得自动通过', 'failed', cases=[csv_case])
        assert csv_run['stats']['blocked'] == 1
        rerun = next((r for r in existing_runs if r['name'] == retry['name'] + ' (retry)'), None)
        if rerun is None:
            rerun = request('POST', 'runs/' + retry['id'] + '/retry')
        rerun = wait(rerun['id'])
        assert rerun['status'] == 'failed'
        verified.append(rerun)
        checks.append('失败项重新执行')
        for run in verified:
            assert 'snapshot' not in run
            for output_format in ('html', 'md', 'json'):
                response = client.get('/api/runs/' + run['id'] + '/report', params={'format': output_format})
                response.raise_for_status()
                assert 'demo-token' not in response.text and 'regression-newman-scopes/v1' not in response.text
        checks.append('%s份报告导出与敏感信息脱敏' % (len(verified) * 3))
        after = request('GET', 'bootstrap')
        for kind in KINDS:
            for item in original[kind]:
                assert next(value for value in after[kind] if value['id'] == item['id']) == item, 'Existing asset changed'
        assert 'demo-token' not in json.dumps(after)
        checks.append('保留既有资产与公开数据脱敏')
        report = {'url': args.url, 'target': args.target, 'mode': after['mode'], 'checks': checks,
                  'counts': {kind: len(after[kind]) for kind in KINDS},
                  'seedCounts': {kind: sum(item.get('title', item.get('name', '')).startswith(PREFIX) for item in after[kind]) for kind in KINDS},
                  'changes': changes, 'runs': [{'id': r['id'], 'name': r['name'], 'status': r['status'], 'stats': r['stats']} for r in verified],
                  'note': '红色运行与阻塞样例为刻意构造的预期结果；演示目标为同一本地服务，不是真实微服务或公司环境。'}
        Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
        print(json.dumps({'counts': report['seedCounts'], 'verifiedRuns': len(verified), 'checks': len(checks)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
