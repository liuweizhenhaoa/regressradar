"""断言建议：GET /api/cases/{id}/assertion-suggestions 按最近一次带响应的执行生成建议并保留来源标记。"""
import json
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import insert

from backend.app import create_app
from backend.config import Config


def _ago(days=0, hours=0):
    return (datetime.now(timezone.utc) - timedelta(days=days, hours=hours)).isoformat()


def _seed_run(store, identifier, status, finished_at, results, created=1000.0):
    run = {'id': identifier, 'name': '任务 ' + identifier, 'status': status, 'environmentId': 'env',
           'createdAt': finished_at or _ago(), 'startedAt': finished_at, 'finishedAt': finished_at,
           'cancelRequested': False, 'stats': {'total': len(results), 'passed': 0, 'failed': 0, 'blocked': 0},
           'caseIds': [], 'scenarioIds': [], 'snapshot': {}, 'results': results, 'logs': []}
    with store.engine.begin() as conn:
        conn.execute(insert(store.jobs).values(id=identifier, status=status, payload=store._encode(run),
                                               created=created, cancel=0))
    return run


def _case_result(case_id, status, response=None):
    result = {'id': 'r-' + case_id, 'caseId': case_id, 'name': case_id, 'status': status, 'assertions': []}
    if response is not None:
        result['response'] = response
    return result


def _response(status=200, body=None):
    return {'status': status, 'headers': {}, 'body': body if body is not None else ''}


def _workspace(client):
    system = client.post('/api/systems', json={'name': '订单', 'code': 'orders'}).json()
    def case(title):
        return client.post('/api/cases', json={'title': title, 'systemId': system['id'], 'type': 'API',
                                               'automation': 'http',
                                               'request': {'method': 'GET', 'url': '/health'},
                                               'assertions': [{'type': 'status', 'expected': 200}]}).json()
    return case


def test_suggestions_from_envelope_response_with_source_marker(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        case = _workspace(client)('对账')
        store = app.state.store
        body = json.dumps({'code': 40000, 'message': '缺少必填参数: env', 'data': None})
        run = _seed_run(store, 'run-1', 'failed', _ago(hours=2),
                        [_case_result(case['id'], 'failed', _response(200, body))])
        payload = client.get('/api/cases/{}/assertion-suggestions'.format(case['id'])).json()
        assert payload['runId'] == 'run-1' and payload['runName'] == '任务 run-1'
        assert payload['executedAt'] == run['finishedAt']
        assert payload['responseStatus'] == 200 and payload['businessCode'] == 40000
        assert payload['suggestions'] == [
            {'type': 'status', 'expected': 200, 'op': 'eq', 'source': 'run:run-1'},
            {'type': 'json', 'path': 'code', 'expected': 40000, 'op': 'eq', 'source': 'run:run-1'},
        ]
        assert '断言待校验' in payload['note'] and '当前行为' in payload['note']


def test_suggestions_business_code_zero_is_kept(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        case = _workspace(client)('询价')
        store = app.state.store
        body = json.dumps({'code': 0, 'message': 'success', 'data': {'id': 'q-1'}})
        _seed_run(store, 'ok', 'passed', _ago(hours=1), [_case_result(case['id'], 'passed', _response(200, body))])
        payload = client.get('/api/cases/{}/assertion-suggestions'.format(case['id'])).json()
        assert payload['businessCode'] == 0
        assert payload['suggestions'][1] == {'type': 'json', 'path': 'code', 'expected': 0, 'op': 'eq', 'source': 'run:ok'}


def test_suggestions_non_json_body_only_status(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        case = _workspace(client)('健康检查')
        store = app.state.store
        _seed_run(store, 'run-plain', 'passed', _ago(hours=1),
                  [_case_result(case['id'], 'passed', _response(200, 'OK'))])
        payload = client.get('/api/cases/{}/assertion-suggestions'.format(case['id'])).json()
        assert payload['businessCode'] is None
        assert payload['suggestions'] == [{'type': 'status', 'expected': 200, 'op': 'eq', 'source': 'run:run-plain'}]
        # JSON 数组 / 无 code 字段的对象也不产生业务码断言。
        _seed_run(store, 'run-array', 'passed', _ago(), [_case_result(case['id'], 'passed', _response(200, '[1,2]'))])
        payload = client.get('/api/cases/{}/assertion-suggestions'.format(case['id'])).json()
        assert payload['runId'] == 'run-array' and len(payload['suggestions']) == 1


def test_suggestions_pick_latest_run_with_response_including_scenario_steps(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        make_case = _workspace(client)
        case = make_case('下单')
        other = make_case('支付')
        store = app.state.store
        _seed_run(store, 'old', 'passed', _ago(days=2),
                  [_case_result(case['id'], 'passed', _response(200, '{"code":0}'))])
        # 更新的 run 里该用例只有无响应的 error 记录：不应覆盖旧的可建议响应。
        _seed_run(store, 'no-response', 'error', _ago(hours=3), [_case_result(case['id'], 'error')])
        scenario = {'id': 'r-s', 'scenarioId': 's', 'name': '主链路', 'status': 'failed', 'assertions': [],
                    'steps': [_case_result(other['id'], 'passed', _response(200, '{"code":0}')),
                              _case_result(case['id'], 'failed', _response(503, '{"code":50301}'))]}
        _seed_run(store, 'scenario', 'failed', _ago(hours=1), [scenario])
        payload = client.get('/api/cases/{}/assertion-suggestions'.format(case['id'])).json()
        assert payload['runId'] == 'scenario'
        assert payload['responseStatus'] == 503 and payload['businessCode'] == 50301
        assert all(s['source'] == 'run:scenario' for s in payload['suggestions'])


def test_suggestions_404_without_execution_or_unknown_case(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        case = _workspace(client)('从未执行')
        response = client.get('/api/cases/{}/assertion-suggestions'.format(case['id']))
        assert response.status_code == 404
        assert '尚无带响应的执行记录' in response.json()['detail']
        assert client.get('/api/cases/missing/assertion-suggestions').status_code == 404
        # 未完成 / 已取消任务里的响应不算数。
        store = app.state.store
        _seed_run(store, 'running', 'running', None, [_case_result(case['id'], 'passed', _response(200, '{"code":0}'))])
        _seed_run(store, 'cancelled', 'cancelled', _ago(hours=1),
                  [_case_result(case['id'], 'passed', _response(200, '{"code":0}'))])
        assert client.get('/api/cases/{}/assertion-suggestions'.format(case['id'])).status_code == 404


def test_suggested_assertions_save_and_round_trip_with_source(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        case = _workspace(client)('对账')
        store = app.state.store
        _seed_run(store, 'run-9', 'failed', _ago(hours=1),
                  [_case_result(case['id'], 'failed', _response(200, '{"code":40000}'))])
        payload = client.get('/api/cases/{}/assertion-suggestions'.format(case['id'])).json()
        saved = client.put('/api/cases/{}'.format(case['id']),
                           json=dict(case, assertions=payload['suggestions']))
        assert saved.status_code == 200
        assert saved.json()['assertions'] == payload['suggestions']
        assert client.get('/api/cases/{}'.format(case['id'])).json()['assertions'] == payload['suggestions']

def _seed_history(store, case_id, bodies, start_hours=1):
    """种子多次执行：按列表顺序越靠前越新。"""
    for index, body in enumerate(bodies):
        _seed_run(store, 'hist-%d-%s' % (index, case_id[:6]), 'passed', _ago(hours=start_hours + index),
                  [_case_result(case_id, 'passed', _response(200, json.dumps(body, ensure_ascii=False)))])


def test_suggestions_schema_aware_required_type_enum_from_observed_samples(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        case = _workspace(client)('订单支付')
        store = app.state.store
        _seed_history(store, case['id'], [
            {'code': 0, 'message': 'ok', 'data': {'id': 'o-1', 'status': 'PAID', 'amount': 100, 'refundable': False}},
            {'code': 0, 'message': 'ok', 'data': {'id': 'o-2', 'status': 'PENDING', 'amount': 120, 'refundable': False}},
            {'code': 0, 'message': 'ok', 'data': {'id': 'o-3', 'status': 'PAID', 'amount': 80, 'refundable': False}},
        ])
        payload = client.get('/api/cases/{}/assertion-suggestions'.format(case['id'])).json()
        assert payload['runId'] == 'hist-0-' + case['id'][:6]
        assert payload['schemaSource'] == 'observed' and payload['samples'] == 3
        by_op = {}
        for item in payload['suggestions']:
            by_op.setdefault((item.get('op'), item.get('path')), item)
            assert item['source'] == 'run:' + payload['runId']
        assert by_op[('eq', 'code')]['expected'] == 0
        for path in ('data.id', 'data.status', 'data.amount', 'data.refundable'):
            assert by_op[('exists', path)] == {'type': 'json', 'path': path, 'op': 'exists', 'expected': True,
                                               'source': 'run:' + payload['runId']}
        assert by_op[('type', 'data.id')]['expected'] == 'string'
        assert by_op[('type', 'data.amount')]['expected'] == 'integer'
        assert by_op[('type', 'data.refundable')]['expected'] == 'boolean'
        # 唯一值字段（id）不应被当成枚举；重复出现的 status 应给出 in 枚举建议。
        assert ('enum', 'data.id') not in by_op
        assert set(by_op[('in', 'data.status')]['expected']) == {'PAID', 'PENDING'}
        # 分组索引与建议一一对应，说明可读。
        grouped = {g['key']: g for g in payload['groups']}
        assert set(grouped) >= {'status', 'businessCode', 'required', 'type', 'enum'}
        for group in payload['groups']:
            for entry in group['items']:
                assert 0 <= entry['index'] < len(payload['suggestions'])
                assert entry['reason']
        assert any('均返回该字段' in entry['reason'] for entry in grouped['required']['items'])
        # 建议原样写回用例：所有新算子通过服务端校验并往返保真。
        saved = client.put('/api/cases/{}'.format(case['id']), json=dict(case, assertions=payload['suggestions']))
        assert saved.status_code == 200, saved.text
        assert saved.json()['assertions'] == payload['suggestions']


def test_suggestions_declared_openapi_schema_wins_with_boundary_and_enum():
    from backend.assertion_suggest import build_suggestions
    declared = {
        'type': 'object', 'required': ['code', 'data', 'traceId'],
        'properties': {
            'code': {'type': 'integer'},
            'message': {'type': 'string'},
            'traceId': {'type': 'string'},
            'data': {'type': 'object', 'required': ['orderId', 'amount', 'status', 'note'], 'properties': {
                'orderId': {'type': 'string', 'pattern': '^ord-[0-9]+$'},
                'amount': {'type': 'number', 'minimum': 0, 'maximum': 100000},
                'status': {'type': 'string', 'enum': ['PAID', 'PENDING']},
                'note': {'type': 'string', 'nullable': True},
            }},
        },
    }
    samples = [{'code': 0, 'message': 'ok', 'traceId': 't-1', 'data': {
        'orderId': 'ord-1', 'amount': 10, 'status': 'PAID', 'note': None}}]
    suggestions, groups, meta = build_suggestions(samples, declared, 'run:r1')
    assert meta['schemaSource'] == 'openapi+observed' and meta['samples'] == 1
    pairs = {(item.get('op'), item.get('path'), json.dumps(item.get('expected'), sort_keys=True)): item
             for item in suggestions}
    # 声明必填：traceId / data.orderId / data.amount / data.status；nullable 的 note 不建议 exists。
    assert ('exists', 'traceId', 'true') in pairs
    assert ('exists', 'data.orderId', 'true') in pairs
    assert ('exists', 'data.note', 'true') not in pairs
    assert ('type', 'traceId', '"string"') in pairs
    assert ('type', 'data.amount', '"number"') in pairs  # 声明 number 优先于观测 integer
    assert ('in', 'data.status', '["PAID", "PENDING"]') in pairs
    assert ('matches', 'data.orderId', '"^ord-[0-9]+$"') in pairs
    assert ('gte', 'data.amount', '0') in pairs
    assert ('lte', 'data.amount', '100000') in pairs
    assert all(item['source'] == 'run:r1' for item in suggestions)
    reasons = {entry['index']: entry['reason'] for group in groups for entry in group['items']}
    assert any('OpenAPI 声明为必填字段' in text for text in reasons.values())
    assert any('OpenAPI 声明最小值 0' in text for text in reasons.values())


def test_declared_schema_lookup_matches_method_and_path_template():
    from backend.assertion_suggest import load_declared_schema

    class FakeStore:
        def list(self, kind):
            assert kind == 'openapiDocs'
            return [{'systemIds': ['sys-1'], 'schemas': [
                {'method': 'POST', 'path': '/api/trade/orders/{orderId}/pay', 'schema': {'type': 'object'}}]}]

    store = FakeStore()
    hit = {'systemId': 'sys-1', 'request': {'method': 'POST', 'url': '{{baseUrl}}/api/trade/orders/{{orderId}}/pay'}}
    assert load_declared_schema(store, hit) == {'type': 'object'}
    via_host = {'systemId': 'sys-1', 'request': {'method': 'post', 'url': 'http://host:8080/api/trade/orders/abc/pay?x=1'}}
    assert load_declared_schema(store, via_host) == {'type': 'object'}
    wrong_method = {'systemId': 'sys-1', 'request': {'method': 'GET', 'url': '{{baseUrl}}/api/trade/orders/{{orderId}}/pay'}}
    assert load_declared_schema(store, wrong_method) is None
    other_system = {'systemId': 'sys-2', 'request': {'method': 'POST', 'url': '{{baseUrl}}/api/trade/orders/1/pay'}}
    assert load_declared_schema(store, other_system) is None


def test_draft_case_from_failure_sample_reuses_request_and_enters_calibration_loop(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': '订单', 'code': 'orders'}).json()
        source = client.post('/api/cases', json={
            'title': '创建订单', 'systemId': system['id'], 'type': 'API', 'automation': 'http',
            'tags': ['断言待校验', 'smoke'], 'priority': 'P0',
            'request': {'method': 'POST', 'url': '{{baseUrl}}/orders',
                        'headers': {'X-Token': '{{token}}'}, 'body': '{"sku":"a"}'},
            'assertions': [{'type': 'status', 'expected': 200}]}).json()
        store = app.state.store
        body = {'code': 0, 'message': 'ok', 'data': {'id': 'o-1', 'amount': 12, 'status': 'PAID'}}
        failed = _case_result(source['id'], 'failed', _response(200, json.dumps(body)))
        failed['name'] = '创建订单'
        _seed_run(store, 'run-fail', 'failed', _ago(hours=1), [failed])

        response = client.post('/api/cases/drafts/from-failure', json={'runId': 'run-fail', 'resultId': failed['id']})
        assert response.status_code == 200, response.text
        draft = response.json()
        assert draft['id'] != source['id']
        assert draft['title'] == '创建订单 · 失败样本草稿'
        assert draft['tags'][:2] == ['smoke', '历史失败样本'] and '断言待校验' in draft['tags']
        assert draft['tags'].count('断言待校验') == 1
        assert draft['priority'] == 'P0' and draft['automation'] == 'http'
        # 请求复用源用例定义：模板变量保持未解析，不固化已执行地址或密钥。
        assert draft['request']['url'] == '{{baseUrl}}/orders'
        assert draft['request']['headers'] == {'X-Token': '{{token}}'}
        # 断言取自失败样本响应 + 响应 schema：状态码、业务码、必填、类型。
        by_op = {(item.get('op'), item.get('path')): item for item in draft['assertions']}
        assert by_op[('eq', None)]['expected'] == 200
        assert by_op[('eq', 'code')]['expected'] == 0
        assert by_op[('exists', 'data.id')]['expected'] is True
        assert by_op[('type', 'data.id')]['expected'] == 'string'
        assert by_op[('type', 'data.amount')]['expected'] == 'integer'
        assert all(item['source'] == 'run:run-fail' for item in draft['assertions'])
        assert draft['draft'] == {'sourceRunId': 'run-fail', 'sourceResultId': failed['id'],
                                  'sourceCaseId': source['id'], 'schemaSource': 'observed',
                                  'suggestions': len(draft['assertions'])}
        assert '来自执行' in draft['steps']
        # 新草稿已落库且出现在列表里（前端「待校准」筛选据此可见）。
        listed = client.get('/api/cases').json()
        assert any(item['id'] == draft['id'] for item in listed)
        # 尚未执行的新草稿取建议仍 404（先跑一轮再校准）。
        assert client.get('/api/cases/{}/assertion-suggestions'.format(draft['id'])).status_code == 404
        # 原用例未被改动。
        assert client.get('/api/cases/' + source['id']).json()['assertions'] == [{'type': 'status', 'expected': 200, 'op': 'eq'}]


def test_draft_case_from_failure_rejects_missing_or_unusable_samples(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        make_case = _workspace(client)
        case = make_case('创建订单')
        store = app.state.store
        no_response = _case_result(case['id'], 'error')
        orphan = _case_result('deleted-case', 'failed', _response(200, '{"code":0}'))
        _seed_run(store, 'run-x', 'failed', _ago(hours=1), [no_response, orphan])
        post = lambda **body: client.post('/api/cases/drafts/from-failure', json=body)
        assert post(runId='missing', resultId='r').status_code == 404
        assert post(runId='run-x', resultId='nope').status_code == 404
        bad = post(runId='run-x', resultId=no_response['id'])
        assert bad.status_code == 400 and '没有响应样本' in bad.json()['detail']
        orphaned = post(runId='run-x', resultId=orphan['id'])
        assert orphaned.status_code == 400 and '未关联仍存在的源用例' in orphaned.json()['detail']
        # 非 JSON 响应也能建草稿：只有状态码断言。
        plain = _case_result(case['id'], 'failed', _response(500, 'Internal Server Error'))
        _seed_run(store, 'run-plain', 'failed', _ago(hours=0), [plain])
        ok = post(runId='run-plain', resultId=plain['id'], title='  自定义草稿标题  ')
        assert ok.status_code == 200, ok.text
        assert ok.json()['title'] == '自定义草稿标题'
        assert ok.json()['assertions'] == [{'type': 'status', 'expected': 500, 'op': 'eq', 'source': 'run:run-plain'}]
