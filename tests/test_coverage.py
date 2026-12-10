"""能力覆盖统计：窗口内已完成执行按能力聚合（用例直挂 + 场景步骤）。"""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import insert

from backend.app import create_app
from backend.config import Config


def _ago(days=0, hours=0):
    return (datetime.now(timezone.utc) - timedelta(days=days, hours=hours)).isoformat()


def _seed_run(store, identifier, status, finished_at, results, **fields):
    run = {'id': identifier, 'name': identifier, 'status': status, 'environmentId': 'env',
           'createdAt': finished_at or _ago(), 'startedAt': finished_at, 'finishedAt': finished_at,
           'cancelRequested': False, 'stats': {'total': len(results), 'passed': 0, 'failed': 0, 'blocked': 0},
           'caseIds': [], 'scenarioIds': [], 'snapshot': {}, 'results': results, 'logs': []}
    run.update(fields)
    with store.engine.begin() as conn:
        conn.execute(insert(store.jobs).values(id=identifier, status=status, payload=store._encode(run),
                                               created=1000.0, cancel=0))
    return run


def _case_result(case_id, status):
    return {'id': 'r-' + case_id, 'caseId': case_id, 'name': case_id, 'status': status, 'assertions': []}


def _workspace(client):
    system = client.post('/api/systems', json={'name': '订单', 'code': 'orders'}).json()
    cap_a = client.post('/api/modules', json={'name': '下单', 'systemId': system['id']}).json()
    cap_b = client.post('/api/modules', json={'name': '支付', 'systemId': system['id']}).json()
    def case(title, module_id=None):
        payload = {'title': title, 'systemId': system['id'], 'type': 'API', 'automation': 'http',
                   'request': {'method': 'GET', 'url': '/health'}, 'assertions': [{'type': 'status', 'expected': 200}]}
        if module_id:
            payload['moduleId'] = module_id
        return client.post('/api/cases', json=payload).json()
    return system, cap_a, cap_b, case


def test_coverage_aggregates_case_and_scenario_runs(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        _, cap_a, cap_b, case = _workspace(client)
        case_a = case('下单成功', cap_a['id'])
        case_b = case('支付成功', cap_b['id'])
        store = app.state.store
        _seed_run(store, 'run-1', 'passed', _ago(days=2), [_case_result(case_a['id'], 'passed')])
        scenario_result = {'id': 'r-s', 'scenarioId': 's', 'name': '主链路', 'status': 'failed', 'assertions': [],
                           'steps': [_case_result(case_a['id'], 'passed'), _case_result(case_b['id'], 'failed')]}
        run2 = _seed_run(store, 'run-2', 'failed', _ago(days=1), [scenario_result])
        last = _seed_run(store, 'run-3', 'failed', _ago(hours=12), [_case_result(case_a['id'], 'error')])
        body = client.get('/api/coverage').json()
        assert body['days'] == 7 and body['runCount'] == 3 and body['since']
        stats = body['capabilities']
        assert stats[cap_a['id']] == {'runs': 3, 'passed': 2, 'failed': 1, 'blocked': 0,
                                      'lastRunAt': last['finishedAt'], 'lastStatus': 'failed'}
        assert stats[cap_b['id']] == {'runs': 1, 'passed': 0, 'failed': 1, 'blocked': 0,
                                      'lastRunAt': run2['finishedAt'], 'lastStatus': 'failed'}


def test_coverage_window_and_status_filters(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        _, cap_a, _, case = _workspace(client)
        case_a = case('下单成功', cap_a['id'])
        store = app.state.store
        _seed_run(store, 'old', 'passed', _ago(days=10), [_case_result(case_a['id'], 'passed')])
        _seed_run(store, 'cancelled', 'cancelled', _ago(hours=1), [_case_result(case_a['id'], 'passed')])
        _seed_run(store, 'queued', 'queued', None, [])
        _seed_run(store, 'running', 'running', None, [])
        _seed_run(store, 'recent', 'passed', _ago(hours=2), [_case_result(case_a['id'], 'passed')])
        body = client.get('/api/coverage').json()
        assert body['runCount'] == 1
        assert body['capabilities'][cap_a['id']]['runs'] == 1
        assert body['capabilities'][cap_a['id']]['lastStatus'] == 'passed'
        assert client.get('/api/coverage', params={'days': 30}).json()['runCount'] == 2
        assert client.get('/api/coverage', params={'days': 0}).status_code == 422
        assert client.get('/api/coverage', params={'days': 91}).status_code == 422


def test_coverage_ignores_deleted_and_unassigned_cases(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        _, cap_a, _, case = _workspace(client)
        unassigned = case('未挂能力')
        store = app.state.store
        _seed_run(store, 'run-x', 'failed', _ago(hours=3),
                  [_case_result('missing-case', 'failed'), _case_result(unassigned['id'], 'failed')])
        body = client.get('/api/coverage').json()
        assert body['runCount'] == 1
        assert body['capabilities'] == {}


def test_coverage_filters_environment_and_distinguishes_blocked(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        _, cap_a, _, case = _workspace(client)
        case_a = case('下单成功', cap_a['id'])
        store = app.state.store
        _seed_run(store, 'other-env', 'passed', _ago(hours=1), [_case_result(case_a['id'], 'passed')],
                  environmentId='production')
        blocked = _seed_run(store, 'blocked', 'failed', _ago(hours=2),
                            [{'id': 'scenario', 'steps': [_case_result(case_a['id'], 'blocked')]}])
        data = client.get('/api/coverage', params={'environmentId': 'env'}).json()
        assert data['environmentId'] == 'env' and data['runCount'] == 1
        assert data['capabilities'][cap_a['id']] == {
            'runs': 1, 'passed': 0, 'failed': 0, 'blocked': 1,
            'lastRunAt': blocked['finishedAt'], 'lastStatus': 'blocked',
        }
        assert client.get('/api/coverage').json()['environmentId'] is None
        missing = client.get('/api/coverage', params={'environmentId': 'missing'}).json()
        assert missing['environmentId'] == 'missing' and missing['runCount'] == 0
        assert missing['capabilities'] == {}


def test_coverage_snapshot_ownership_survives_edits_deletions_and_missing_cases(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        _, cap_a, cap_b, case = _workspace(client)
        case_a = case('原归属', cap_a['id'])
        case_b = case('历史用例', cap_b['id'])
        store = app.state.store
        store.put('cases', dict(case_a, moduleId=cap_b['id']))
        store.delete('cases', case_b['id'])
        _seed_run(store, 'snapshot', 'passed', _ago(hours=1),
                  [_case_result(case_a['id'], 'passed'), _case_result(case_b['id'], 'passed')],
                  snapshot={'cases': [case_a, case_b]})
        # Explicitly empty/incomplete snapshots must not borrow live ownership.
        _seed_run(store, 'empty', 'failed', _ago(hours=2), [_case_result(case_a['id'], 'failed')],
                  snapshot={'cases': []})
        _seed_run(store, 'partial', 'failed', _ago(hours=3), [_case_result(case_a['id'], 'failed')],
                  snapshot={'cases': [case_b]})
        _seed_run(store, 'legacy', 'passed', _ago(hours=4), [_case_result(case_a['id'], 'passed')])
        data = client.get('/api/coverage').json()
        assert data['capabilities'][cap_a['id']]['runs'] == 1
        assert data['capabilities'][cap_b['id']]['runs'] == 2
        assert all(item['failed'] == 0 for item in data['capabilities'].values())


def test_coverage_failure_takes_priority_over_blocked_and_passed(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        _, cap_a, _, case = _workspace(client)
        case_a = case('混合结果', cap_a['id'])
        for hour, statuses in [(3, ['passed', 'blocked']), (2, ['blocked', 'error'])]:
            _seed_run(app.state.store, str(hour), 'failed', _ago(hours=hour),
                      [_case_result(case_a['id'], status) for status in statuses])
        stats = client.get('/api/coverage').json()['capabilities'][cap_a['id']]
        assert (stats['runs'], stats['passed'], stats['failed'], stats['blocked']) == (2, 0, 1, 1)
        assert stats['lastStatus'] == 'failed'


def test_coverage_decrypts_only_completed_runs(tmp_path, monkeypatch):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        _, cap_a, _, case = _workspace(client)
        case_a = case('下单成功', cap_a['id'])
        store = app.state.store
        for i in range(30):
            _seed_run(store, 'cancelled-%d' % i, 'cancelled', _ago(hours=1), [_case_result(case_a['id'], 'passed')])
        _seed_run(store, 'queued-x', 'queued', None, [])
        _seed_run(store, 'ok', 'passed', _ago(hours=2), [_case_result(case_a['id'], 'passed')])
        decoded = []
        original = store._job_value
        def counting(row):
            decoded.append(row.id)
            return original(row)
        monkeypatch.setattr(store, '_job_value', counting)
        body = client.get('/api/coverage').json()
        assert body['runCount'] == 1
        assert body['capabilities'][cap_a['id']]['runs'] == 1
        assert decoded == ['ok']


def test_coverage_empty_workspace(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        body = client.get('/api/coverage').json()
        assert body['days'] == 7 and body['runCount'] == 0 and body['capabilities'] == {} and body['since']