"""用例最近执行：GET /api/cases/last-run 按用例返回最近一次已完成执行的结果与时间。"""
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


def _case_result(case_id, status):
    return {'id': 'r-' + case_id, 'caseId': case_id, 'name': case_id, 'status': status, 'assertions': []}


def _workspace(client):
    system = client.post('/api/systems', json={'name': '订单', 'code': 'orders'}).json()
    def case(title):
        return client.post('/api/cases', json={'title': title, 'systemId': system['id'], 'type': 'API',
                                               'automation': 'http',
                                               'request': {'method': 'GET', 'url': '/health'},
                                               'assertions': [{'type': 'status', 'expected': 200}]}).json()
    return case


def test_last_run_picks_latest_completed_result_per_case(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        case = _workspace(client)
        case_a, case_b, never = case('下单'), case('支付'), case('从未执行')
        store = app.state.store
        _seed_run(store, 'run-1', 'passed', _ago(days=2), [_case_result(case_a['id'], 'passed')])
        scenario = {'id': 'r-s', 'scenarioId': 's', 'name': '主链路', 'status': 'failed', 'assertions': [],
                    'steps': [_case_result(case_a['id'], 'passed'), _case_result(case_b['id'], 'failed')]}
        run2 = _seed_run(store, 'run-2', 'failed', _ago(days=1), [scenario])
        run3 = _seed_run(store, 'run-3', 'error', _ago(hours=5), [_case_result(case_a['id'], 'error')])
        items = client.get('/api/cases/last-run').json()['items']
        assert items[case_a['id']] == {'runId': 'run-3', 'runName': '任务 run-3', 'status': 'error',
                                       'at': run3['finishedAt']}
        assert items[case_b['id']] == {'runId': 'run-2', 'runName': '任务 run-2', 'status': 'failed',
                                       'at': run2['finishedAt']}
        assert never['id'] not in items


def test_last_run_ignores_unfinished_and_deleted(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        case = _workspace(client)
        case_a = case('下单')
        store = app.state.store
        _seed_run(store, 'cancelled', 'cancelled', _ago(hours=1), [_case_result(case_a['id'], 'passed')])
        _seed_run(store, 'queued', 'queued', None, [])
        _seed_run(store, 'running', 'running', None, [_case_result(case_a['id'], 'passed')])
        _seed_run(store, 'deleted', 'passed', _ago(hours=2), [_case_result('missing', 'passed')])
        assert client.get('/api/cases/last-run').json()['items'] == {}
        _seed_run(store, 'ok', 'passed', _ago(hours=3), [_case_result(case_a['id'], 'passed')])
        items = client.get('/api/cases/last-run').json()['items']
        assert set(items) == {case_a['id']} and items[case_a['id']]['status'] == 'passed'


def test_last_run_decrypts_only_completed_runs(tmp_path, monkeypatch):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        case = _workspace(client)
        case_a = case('下单')
        store = app.state.store
        for i in range(30):
            _seed_run(store, 'cancelled-%d' % i, 'cancelled', _ago(hours=1), [_case_result(case_a['id'], 'passed')])
        _seed_run(store, 'running-x', 'running', None, [])
        _seed_run(store, 'ok', 'passed', _ago(hours=2), [_case_result(case_a['id'], 'passed')])
        decoded = []
        original = store._job_value
        def counting(row):
            decoded.append(row.id)
            return original(row)
        monkeypatch.setattr(store, '_job_value', counting)
        items = client.get('/api/cases/last-run').json()['items']
        assert items[case_a['id']]['runId'] == 'ok'
        assert decoded == ['ok']


def test_last_run_prefers_finished_time_over_created_order(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        case = _workspace(client)
        case_a = case('下单')
        store = app.state.store
        # 先创建但后完成的任务，才是「最近执行」。
        _seed_run(store, 'slow', 'passed', _ago(hours=1), [_case_result(case_a['id'], 'passed')], created=1000.0)
        _seed_run(store, 'fast', 'failed', _ago(hours=2), [_case_result(case_a['id'], 'failed')], created=2000.0)
        items = client.get('/api/cases/last-run').json()['items']
        assert items[case_a['id']]['runId'] == 'slow'
        assert items[case_a['id']]['status'] == 'passed'


def test_last_run_empty_workspace(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        assert client.get('/api/cases/last-run').json() == {'items': {}}