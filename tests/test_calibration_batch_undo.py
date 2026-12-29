"""批量校准撤销持久化的后端契约：记录落库（before/after 快照 + 来源 run + 操作人）、
刷新后仍可取最近一次、一键撤销恢复断言与标签且不动其余字段与密钥、
冲突检测（校准后被改过 / 用例已删则跳过不覆盖）、只允许撤销最近一次、不能重复撤销、保留最近 20 条。
"""
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config


def _app(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    return app, TestClient(app, base_url='http://127.0.0.1')


def _setup(client, count=1):
    system = client.post('/api/systems', json={'name': '交易系统', 'code': 'undo-trade'}).json()
    module = client.post('/api/modules', json={'name': '下单能力', 'systemId': system['id'],
                                               'paths': ['services/orders/create.py']}).json()
    client.post('/api/environments', json={'name': '演示环境', 'baseUrl': 'http://127.0.0.1:8766',
                                           'secrets': {'token': 'super-secret-value'}})
    cases = []
    for index in range(count):
        cases.append(client.post('/api/cases', json={
            'title': '创建订单 %d' % index, 'systemId': system['id'], 'moduleId': module['id'], 'type': 'API',
            'automation': 'http', 'tags': ['断言待校验', 'smoke'], 'steps': '下单', 'expected': '200',
            'request': {'method': 'POST', 'url': '/orders', 'headers': {'X-Token': 'super-secret-value'}, 'body': '{}'},
            'assertions': [{'type': 'status', 'expected': 200}]}).json())
    return cases


AFTER = {'assertions': [{'type': 'status', 'expected': 200, 'op': 'eq', 'source': 'run:r1'},
                        {'type': 'json', 'path': 'code', 'expected': 0, 'op': 'eq', 'source': 'run:r1'}],
         'tags': ['smoke']}


def _apply_after(client, case):
    body = dict(case, assertions=AFTER['assertions'], tags=AFTER['tags'])
    body.pop('id')
    return client.put('/api/cases/%s' % case['id'], json=body).json()


def _record(client, cases, run_id='r1'):
    items = [{'caseId': c['id'], 'title': c['title'], 'runId': run_id,
              'before': {'assertions': [{'type': 'status', 'expected': 200}], 'tags': ['断言待校验', 'smoke']},
              'after': AFTER} for c in cases]
    response = client.post('/api/calibration-batches', json={'items': items, 'actor': '测试员'})
    assert response.status_code == 200, response.text
    return response.json()


def test_record_latest_and_list(tmp_path):
    _, client = _app(tmp_path)
    with client:
        cases = _setup(client)
        _apply_after(client, cases[0])
        record = _record(client, cases)
        assert record['status'] == 'active' and record['operator'] == '测试员'
        assert record['items'][0]['runId'] == 'r1'
        assert record['items'][0]['before']['tags'] == ['断言待校验', 'smoke']
        latest = client.get('/api/calibration-batches/latest').json()
        assert latest['id'] == record['id']
        listing = client.get('/api/calibration-batches').json()
        assert [r['id'] for r in listing] == [record['id']]


def test_undo_restores_and_preserves_other_fields(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        cases = _setup(client)
        case = cases[0]
        _apply_after(client, case)
        record = _record(client, cases)
        result = client.post('/api/calibration-batches/%s/undo' % record['id']).json()
        assert result['restored'] == 1 and result['skipped'] == []
        stored = store.get('cases', case['id'])
        assert stored['assertions'] == [{'type': 'status', 'expected': 200, 'op': 'eq'}]
        assert stored['tags'] == ['断言待校验', 'smoke']
        # 其余字段与密钥原样：撤销只动断言与标签。
        assert stored['request']['headers']['X-Token'] == 'super-secret-value'
        assert stored['title'] == case['title'] and stored['steps'] == '下单'
        undone = client.get('/api/calibration-batches/latest').json()
        assert undone['status'] == 'undone' and undone['undoSummary']['restored'] == 1


def test_undo_twice_conflicts(tmp_path):
    _, client = _app(tmp_path)
    with client:
        cases = _setup(client)
        _apply_after(client, cases[0])
        record = _record(client, cases)
        assert client.post('/api/calibration-batches/%s/undo' % record['id']).status_code == 200
        again = client.post('/api/calibration-batches/%s/undo' % record['id'])
        assert again.status_code == 409 and '已撤销过' in again.json()['detail']


def test_undo_older_batch_conflicts(tmp_path):
    _, client = _app(tmp_path)
    with client:
        cases = _setup(client)
        _apply_after(client, cases[0])
        older = _record(client, cases)
        _record(client, cases)
        response = client.post('/api/calibration-batches/%s/undo' % older['id'])
        assert response.status_code == 409 and '最近一次' in response.json()['detail']


def test_undo_skips_modified_and_deleted_cases(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        cases = _setup(client, count=3)
        for case in cases:
            _apply_after(client, case)
        record = _record(client, cases)
        # 用例 0：校准后被他人改过标签 → 跳过不覆盖；用例 1：被删除 → 跳过；用例 2：正常恢复。
        modified = dict(cases[0], tags=['smoke', '他人改动'])
        modified.pop('id')
        client.put('/api/cases/%s' % cases[0]['id'], json=modified)
        assert client.delete('/api/cases/%s' % cases[1]['id']).status_code == 200
        result = client.post('/api/calibration-batches/%s/undo' % record['id']).json()
        assert result['restored'] == 1
        reasons = {s['caseId']: s['reason'] for s in result['skipped']}
        assert '已被修改' in reasons[cases[0]['id']]
        assert '已删除' in reasons[cases[1]['id']]
        assert store.get('cases', cases[0]['id'])['tags'] == ['smoke', '他人改动']
        assert store.get('cases', cases[2]['id'])['tags'] == ['断言待校验', 'smoke']


def test_undo_matches_when_after_omits_defaults(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        cases = _setup(client)
        _apply_after(client, cases[0])
        # after 快照省略 op/source 缺省字段：规范化比较不应误判为冲突。
        items = [{'caseId': cases[0]['id'], 'title': cases[0]['title'],
                  'before': {'assertions': [{'type': 'status', 'expected': 200}], 'tags': ['断言待校验', 'smoke']},
                  'after': {'assertions': [{'type': 'status', 'expected': 200, 'source': 'run:r1'},
                                           {'type': 'json', 'path': 'code', 'expected': 0, 'source': 'run:r1'}],
                            'tags': ['smoke']}}]
        record = client.post('/api/calibration-batches', json={'items': items}).json()
        result = client.post('/api/calibration-batches/%s/undo' % record['id']).json()
        assert result['restored'] == 1 and result['skipped'] == []
        assert store.get('cases', cases[0]['id'])['tags'] == ['断言待校验', 'smoke']


def test_retention_keeps_latest_20(tmp_path):
    _, client = _app(tmp_path)
    with client:
        cases = _setup(client)
        _apply_after(client, cases[0])
        ids = [_record(client, cases)['id'] for _ in range(22)]
        listing = client.get('/api/calibration-batches').json()
        assert len(listing) == 20
        kept = {r['id'] for r in listing}
        assert ids[0] not in kept and ids[1] not in kept
        assert listing[0]['id'] == ids[-1]
        assert client.get('/api/calibration-batches/latest').json()['id'] == ids[-1]


def test_create_unknown_case_404_and_latest_empty_404(tmp_path):
    _, client = _app(tmp_path)
    with client:
        assert client.get('/api/calibration-batches/latest').status_code == 404
        response = client.post('/api/calibration-batches', json={'items': [
            {'caseId': 'missing', 'title': '不存在', 'before': {'assertions': [], 'tags': []},
             'after': {'assertions': [], 'tags': []}}]})
        assert response.status_code == 404
        assert client.post('/api/calibration-batches', json={'items': []}).status_code == 422