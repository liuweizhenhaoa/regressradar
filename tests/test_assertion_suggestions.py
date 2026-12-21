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