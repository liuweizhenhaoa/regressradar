"""批量校准闭环的后端契约：只读建议 → PUT 应用（替换断言、摘骨架标签、保留其余字段与密钥掩码还原）→ PUT 撤销恢复。

前端批量校准复用既有端点，不新增后端接口；本测试锁住闭环依赖的三条契约：
1. 建议只读、带 run 来源标记，无带响应执行时 404（批量弹窗据此给「先跑一轮」行态）；
2. 以公开（脱敏）用例为底 PUT 应用建议，掩码还原不写死 [REDACTED]，非骨架标签与其余字段原样；
3. 以应用前快照 PUT 回写即撤销，断言与标签恢复原样。
"""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import insert

from backend.app import create_app
from backend.config import Config


def _app(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    return app, TestClient(app, base_url='http://127.0.0.1')


def _seed_run(store, identifier, created, results, hours=1):
    stamp = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    run = {'id': identifier, 'name': '任务 ' + identifier, 'status': 'passed', 'environmentId': 'env',
           'createdAt': stamp, 'startedAt': stamp, 'finishedAt': stamp, 'cancelRequested': False,
           'stats': {'total': len(results), 'passed': len(results), 'failed': 0, 'blocked': 0},
           'caseIds': [], 'scenarioIds': [], 'snapshot': {}, 'results': results, 'logs': []}
    with store.engine.begin() as conn:
        conn.execute(insert(store.jobs).values(id=identifier, status='passed', payload=store._encode(run),
                                               created=created, cancel=0))


def _setup(client):
    system = client.post('/api/systems', json={'name': '交易系统', 'code': 'batch-trade'}).json()
    module = client.post('/api/modules', json={'name': '下单能力', 'systemId': system['id'],
                                               'paths': ['services/orders/create.py']}).json()
    client.post('/api/environments', json={'name': '演示环境', 'baseUrl': 'http://127.0.0.1:8766',
                                           'secrets': {'token': 'super-secret-value'}})
    case = client.post('/api/cases', json={
        'title': '创建订单', 'systemId': system['id'], 'moduleId': module['id'], 'type': 'API',
        'automation': 'http', 'tags': ['断言待校验', 'smoke'], 'steps': '下单', 'expected': '200',
        'request': {'method': 'POST', 'url': '/orders', 'headers': {'X-Token': 'super-secret-value'}, 'body': '{}'},
        'assertions': [{'type': 'status', 'expected': 200}]}).json()
    return system, module, case


def test_batch_calibration_apply_and_undo_contract(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _, module, case = _setup(client)
        before = store.get('cases', case['id'])
        assert before['request']['headers']['X-Token'] == 'super-secret-value'
        _seed_run(store, 'run-1', 1000.0, [{
            'id': 'r1', 'caseId': case['id'], 'name': '创建订单', 'status': 'passed', 'durationMs': 5,
            'assertions': [], 'response': {'status': 200, 'body': '{"code":0,"data":{"id":"o1"}}'}}])
        payload = client.get('/api/cases/%s/assertion-suggestions' % case['id']).json()
        assert payload['runId'] == 'run-1' and payload['responseStatus'] == 200 and payload['businessCode'] == 0
        # 状态码 + 业务码 + schema 感知建议（单样本必填字段存在、字段类型）。
        assert len(payload['suggestions']) == 4
        assert [item['op'] for item in payload['suggestions'][2:]] == ['exists', 'type']
        assert all(item['source'] == 'run:run-1' for item in payload['suggestions'])
        # 公开视图密钥已脱敏：批量应用以公开用例为底，掩码必须还原而不是写死。
        public = next(c for c in client.get('/api/cases').json() if c['id'] == case['id'])
        assert public['request']['headers']['X-Token'] == '[REDACTED]'
        body = dict(public, assertions=payload['suggestions'], tags=['smoke'])
        body.pop('id')
        saved = client.put('/api/cases/%s' % case['id'], json=body).json()
        assert saved['tags'] == ['smoke']
        stored = store.get('cases', case['id'])
        assert stored['request']['headers']['X-Token'] == 'super-secret-value'
        assert stored['assertions'] == payload['suggestions']
        assert stored['title'] == '创建订单' and stored['moduleId'] == module['id']
        assert stored['steps'] == '下单' and stored['expected'] == '200'
        # 撤销：以应用前公开快照回写，断言与标签恢复原样，密钥仍还原。
        undo = dict(public)
        undo.pop('id')
        client.put('/api/cases/%s' % case['id'], json=undo)
        restored = store.get('cases', case['id'])
        assert restored['assertions'] == before['assertions']
        assert restored['tags'] == before['tags']
        assert restored['request']['headers']['X-Token'] == 'super-secret-value'


def test_suggestions_404_without_response_run(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _, _, case = _setup(client)
        # 只有请求没有响应的执行不构成建议来源：批量弹窗据此给「先跑一轮」行态。
        _seed_run(store, 'run-0', 1000.0, [{
            'id': 'r0', 'caseId': case['id'], 'name': '创建订单', 'status': 'error', 'durationMs': 5,
            'assertions': [], 'error': '连接失败'}])
        response = client.get('/api/cases/%s/assertion-suggestions' % case['id'])
        assert response.status_code == 404
        assert '尚无带响应' in response.json()['detail']