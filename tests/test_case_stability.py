"""用例稳定性：GET /api/cases/stability 按最近 N 次已完成执行聚合通过率与翻转。"""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import insert

from backend.app import create_app
from backend.config import Config


def _ago(hours=0):
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()


def _seed_case(store, identifier):
    case = {'id': identifier, 'title': '用例 ' + identifier, 'systemId': 'sys', 'moduleId': 'mod',
            'priority': 'P1', 'type': 'API', 'automation': 'http', 'tags': [],
            'request': {'method': 'GET', 'url': 'http://example.test', 'headers': {}, 'body': ''},
            'assertions': [], 'extract': []}
    store.put('cases', case)
    return case


def _seed_run(store, identifier, status, created, results, hours=0):
    stamp = _ago(hours=hours)
    run = {'id': identifier, 'name': '任务 ' + identifier, 'status': status, 'environmentId': 'env',
           'createdAt': stamp, 'startedAt': stamp, 'finishedAt': stamp,
           'cancelRequested': False, 'stats': {'total': len(results), 'passed': 0, 'failed': 0, 'blocked': 0},
           'caseIds': [], 'scenarioIds': [], 'snapshot': {}, 'results': results, 'logs': []}
    with store.engine.begin() as conn:
        conn.execute(insert(store.jobs).values(id=identifier, status=status, payload=store._encode(run),
                                               created=created, cancel=0))
    return run


def _result(case_id, status):
    return {'id': 'r-' + case_id, 'caseId': case_id, 'name': '用例 ' + case_id, 'status': status, 'assertions': []}


def _scenario(case_statuses):
    steps = [_result(case_id, status) for case_id, status in case_statuses]
    return {'id': 'r-scenario', 'scenarioId': 's1', 'name': '场景', 'status': 'failed',
            'assertions': [], 'steps': steps}


def _app(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    return app, TestClient(app, base_url='http://127.0.0.1')


def test_pass_rate_flips_and_recent_order(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        # 时间从旧到新：passed → failed → passed → passed，flips=2，flaky。
        _seed_run(store, 'r1', 'passed', 1000.0, [_result('a', 'passed')], hours=4)
        _seed_run(store, 'r2', 'failed', 2000.0, [_result('a', 'failed')], hours=3)
        _seed_run(store, 'r3', 'passed', 3000.0, [_result('a', 'passed')], hours=2)
        _seed_run(store, 'r4', 'passed', 4000.0, [_result('a', 'passed')], hours=1)
        payload = client.get('/api/cases/stability').json()
        item = payload['items']['a']
        assert payload['runsConsidered'] == 4
        assert item['executions'] == 4 and item['passed'] == 3 and item['failed'] == 1
        assert item['passRate'] == 0.75
        assert item['flips'] == 2 and item['flaky'] is True
        assert item['recent'] == ['passed', 'passed', 'failed', 'passed']  # 最新在前
        assert item['lastStatus'] == 'passed' and item['lastRunId'] == 'r4'


def test_single_flip_is_not_flaky(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        _seed_run(store, 'r1', 'passed', 1000.0, [_result('a', 'passed')], hours=2)
        _seed_run(store, 'r2', 'failed', 2000.0, [_result('a', 'failed')], hours=1)
        item = client.get('/api/cases/stability').json()['items']['a']
        # 单次通过→失败是新增回归，不是反复横跳。
        assert item['flips'] == 1 and item['flaky'] is False


def test_error_and_blocked_count_as_not_passed(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        _seed_run(store, 'r1', 'failed', 1000.0, [_result('a', 'error')], hours=3)
        _seed_run(store, 'r2', 'passed', 2000.0, [_result('a', 'passed')], hours=2)
        _seed_run(store, 'r3', 'failed', 3000.0, [_result('a', 'blocked')], hours=1)
        item = client.get('/api/cases/stability').json()['items']['a']
        assert item['executions'] == 3 and item['passed'] == 1 and item['failed'] == 2
        assert item['flips'] == 2 and item['flaky'] is True


def test_scenario_steps_flattened_and_deduped_per_run(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        # 同一 run 内 a 既作为独立用例又在场景步骤里：按最后一条计，只算一次。
        _seed_run(store, 'r1', 'failed', 1000.0,
                  [_result('a', 'passed'), _scenario([('a', 'failed')])], hours=2)
        _seed_run(store, 'r2', 'passed', 2000.0, [_scenario([('a', 'passed')])], hours=1)
        item = client.get('/api/cases/stability').json()['items']['a']
        assert item['executions'] == 2
        assert item['recent'] == ['passed', 'failed']
        assert item['flips'] == 1 and item['flaky'] is False


def test_skipped_and_cancelled_entries_excluded(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        _seed_run(store, 'r1', 'passed', 1000.0, [_result('a', 'skipped')], hours=2)
        _seed_run(store, 'r2', 'failed', 2000.0, [_result('a', 'cancelled'), _result('a', 'passed')], hours=1)
        payload = client.get('/api/cases/stability').json()
        item = payload['items']['a']
        assert item['executions'] == 1 and item['passed'] == 1
        assert item['flips'] == 0 and item['flaky'] is False


def test_limit_window_and_clamping(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        for index in range(5):
            _seed_run(store, 'r%d' % index, 'passed', 1000.0 + index,
                      [_result('a', 'passed' if index % 2 == 0 else 'failed')], hours=5 - index)
        payload = client.get('/api/cases/stability?limit=2').json()
        assert payload['limit'] == 2 and payload['runsConsidered'] == 2
        # 只取最近两次：r3 failed、r4 passed。
        assert payload['items']['a']['executions'] == 2
        assert payload['items']['a']['recent'] == ['passed', 'failed']
        assert client.get('/api/cases/stability?limit=1').json()['limit'] == 2
        assert client.get('/api/cases/stability?limit=999').json()['limit'] == 50


def test_running_and_cancelled_runs_not_counted(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        _seed_run(store, 'active', 'running', 3000.0, [_result('a', 'failed')], hours=0)
        _seed_run(store, 'cancelled', 'cancelled', 2000.0, [_result('a', 'failed')], hours=1)
        _seed_run(store, 'done', 'passed', 1000.0, [_result('a', 'passed')], hours=2)
        payload = client.get('/api/cases/stability').json()
        assert payload['runsConsidered'] == 1
        assert payload['items']['a']['executions'] == 1
        assert payload['items']['a']['lastRunId'] == 'done'


def test_unknown_cases_excluded_and_empty_store(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        assert client.get('/api/cases/stability').json() == {'limit': 10, 'runsConsidered': 0, 'items': {}}
        _seed_run(store, 'r1', 'passed', 1000.0, [_result('ghost', 'passed')], hours=1)
        payload = client.get('/api/cases/stability').json()
        assert payload['runsConsidered'] == 1 and payload['items'] == {}


def test_recent_capped_at_ten(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        for index in range(12):
            _seed_run(store, 'r%02d' % index, 'passed', 1000.0 + index, [_result('a', 'passed')], hours=12 - index)
        item = client.get('/api/cases/stability?limit=12').json()['items']['a']
        assert item['executions'] == 12
        assert len(item['recent']) == 10
        assert item['lastRunId'] == 'r11'