"""回归差异：GET /api/runs/{id}/diff 与最近一次更早的已完成执行按用例对比状态迁移。"""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import insert

from backend.app import create_app
from backend.config import Config


def _ago(hours=0):
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()


def _seed_run(store, identifier, status, created, results, hours=0, name=None):
    stamp = _ago(hours=hours)
    run = {'id': identifier, 'name': name or ('任务 ' + identifier), 'status': status, 'environmentId': 'env',
           'createdAt': stamp, 'startedAt': stamp, 'finishedAt': stamp,
           'cancelRequested': False, 'stats': {'total': len(results), 'passed': 0, 'failed': 0, 'blocked': 0},
           'caseIds': [], 'scenarioIds': [], 'snapshot': {}, 'results': results, 'logs': []}
    with store.engine.begin() as conn:
        conn.execute(insert(store.jobs).values(id=identifier, status=status, payload=store._encode(run),
                                               created=created, cancel=0))
    return run


def _result(case_id, status, error=None, contract_hint=None, assertions=None):
    if assertions is None:
        assertions = [] if error is None else [{'name': 'status', 'passed': False, 'error': error}]
    entry = {'id': 'r-' + case_id, 'caseId': case_id, 'name': '用例 ' + case_id, 'status': status,
             'assertions': assertions}
    if error is not None:
        entry['error'] = error
    if contract_hint is not None:
        entry['contractHint'] = contract_hint
    return entry


def _scenario(case_statuses):
    steps = [_result(case_id, status) for case_id, status in case_statuses]
    return {'id': 'r-scenario', 'scenarioId': 's1', 'name': '场景', 'status': 'failed',
            'assertions': [], 'steps': steps}


def _app(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    return app, TestClient(app, base_url='http://127.0.0.1')


def test_auto_baseline_and_transition_categories(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_run(store, 'old', 'failed', 1000.0,
                  [_result('a', 'passed'), _result('b', 'failed'), _result('c', 'failed')], hours=5)
        _seed_run(store, 'base', 'failed', 2000.0,
                  [_result('a', 'passed'), _result('b', 'failed'), _result('c', 'failed'), _result('d', 'passed')], hours=2)
        _seed_run(store, 'target', 'failed', 3000.0,
                  [_result('a', 'failed', error='期望 200，实际 500'), _result('b', 'failed'),
                   _result('c', 'passed'), _result('e', 'passed')], hours=1)
        payload = client.get('/api/runs/target/diff').json()
        # 自动选取最近的更早完成任务 base，而不是更旧的 old。
        assert payload['base']['id'] == 'base'
        assert payload['target']['id'] == 'target'
        assert [item['caseId'] for item in payload['newlyFailed']] == ['a']
        assert payload['newlyFailed'][0]['baseStatus'] == 'passed'
        assert payload['newlyFailed'][0]['targetStatus'] == 'failed'
        assert payload['newlyFailed'][0]['error'] == '期望 200，实际 500'
        assert [item['caseId'] for item in payload['newlyPassed']] == ['c']
        assert [item['caseId'] for item in payload['stillFailed']] == ['b']
        assert [item['caseId'] for item in payload['added']] == ['e']
        assert [item['caseId'] for item in payload['removed']] == ['d']
        assert payload['comparedCases'] == 3


def test_explicit_against_overrides_auto_baseline(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_run(store, 'old', 'passed', 1000.0, [_result('a', 'failed')], hours=5)
        _seed_run(store, 'base', 'passed', 2000.0, [_result('a', 'passed')], hours=2)
        _seed_run(store, 'target', 'failed', 3000.0, [_result('a', 'failed')], hours=1)
        payload = client.get('/api/runs/target/diff?against=old').json()
        assert payload['base']['id'] == 'old'
        assert payload['newlyFailed'] == []
        assert [item['caseId'] for item in payload['stillFailed']] == ['a']


def test_scenario_steps_are_flattened_by_case(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_run(store, 'base', 'passed', 1000.0, [_scenario([('s1', 'passed'), ('s2', 'passed')])], hours=2)
        _seed_run(store, 'target', 'failed', 2000.0, [_scenario([('s1', 'failed'), ('s2', 'passed')])], hours=1)
        payload = client.get('/api/runs/target/diff').json()
        assert [item['caseId'] for item in payload['newlyFailed']] == ['s1']
        assert payload['comparedCases'] == 2


def test_skipped_and_cancelled_entries_do_not_classify(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_run(store, 'base', 'passed', 1000.0,
                  [_result('a', 'skipped'), _result('b', 'passed')], hours=2)
        _seed_run(store, 'target', 'failed', 2000.0,
                  [_result('a', 'failed'), _result('b', 'skipped')], hours=1)
        payload = client.get('/api/runs/target/diff').json()
        assert payload['newlyFailed'] == []
        assert payload['newlyPassed'] == []
        assert payload['comparedCases'] == 0


def test_contract_hint_is_carried_into_newly_failed(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        hint = '目标服务返回「链路追踪未启用」的降级契约（HTTP 503 / code 50301）'
        _seed_run(store, 'base', 'passed', 1000.0, [_result('a', 'passed')], hours=2)
        _seed_run(store, 'target', 'failed', 2000.0,
                  [_result('a', 'failed', error='期望 200，实际 503', contract_hint=hint)], hours=1)
        payload = client.get('/api/runs/target/diff').json()
        assert payload['newlyFailed'][0]['contractHint'] == hint


def test_no_earlier_completed_run_returns_null_base(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_run(store, 'target', 'passed', 1000.0, [_result('a', 'passed')], hours=1)
        payload = client.get('/api/runs/target/diff').json()
        assert payload['base'] is None
        assert payload['note'] == '没有更早的已完成任务可对比。'
        assert payload['newlyFailed'] == [] and payload['added'] == []


def test_running_and_cancelled_runs_are_rejected(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_run(store, 'active', 'running', 3000.0, [], hours=0)
        _seed_run(store, 'done', 'passed', 1000.0, [_result('a', 'passed')], hours=2)
        _seed_run(store, 'cancelled', 'cancelled', 2000.0, [], hours=1)
        assert client.get('/api/runs/active/diff').status_code == 409
        assert client.get('/api/runs/done/diff?against=active').status_code == 409
        assert client.get('/api/runs/cancelled/diff').status_code == 409
        assert client.get('/api/runs/done/diff?against=cancelled').status_code == 409


def test_self_comparison_and_unknown_runs(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_run(store, 'done', 'passed', 1000.0, [_result('a', 'passed')], hours=1)
        assert client.get('/api/runs/done/diff?against=done').status_code == 400
        assert client.get('/api/runs/missing/diff').status_code == 404
        assert client.get('/api/runs/done/diff?against=missing').status_code == 404


def test_later_run_is_not_used_as_baseline(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_run(store, 'target', 'failed', 1000.0, [_result('a', 'failed')], hours=3)
        _seed_run(store, 'newer', 'passed', 2000.0, [_result('a', 'passed')], hours=1)
        payload = client.get('/api/runs/target/diff').json()
        assert payload['base'] is None


def _assertion(name, passed, expected=None, message=None):
    entry = {'name': name, 'passed': passed, 'expected': expected}
    if message is not None:
        entry['message'] = message
    return entry


def test_assertion_flips_added_and_removed_are_reported(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_run(store, 'base', 'passed', 1000.0,
                  [_result('a', 'passed', assertions=[_assertion('status', True, 200),
                                                      _assertion('json: code', True, 0),
                                                      _assertion('contains', True, 'ok')])], hours=2)
        _seed_run(store, 'target', 'failed', 2000.0,
                  [_result('a', 'failed', assertions=[_assertion('status', False, 200, '期望 200，实际 500'),
                                                      _assertion('json: code', True, 0),
                                                      _assertion('json: traceId', False, None, '期望非空')])], hours=1)
        changes = client.get('/api/runs/target/diff').json()['newlyFailed'][0]['assertionChanges']
        assert [(c['kind'], c['name']) for c in changes] == [
            ('flipped', 'status'), ('added', 'json: traceId'), ('removed', 'contains')]
        flipped, added, removed = changes
        assert flipped['basePassed'] is True and flipped['targetPassed'] is False
        assert flipped['message'] == '期望 200，实际 500' and flipped['expected'] == 200
        assert added['basePassed'] is None and added['targetPassed'] is False
        assert removed['basePassed'] is True and removed['targetPassed'] is None


def test_same_pass_state_yields_no_assertion_changes(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        assertions = [_assertion('status', False, 200, '期望 200，实际 500')]
        _seed_run(store, 'base', 'failed', 1000.0, [_result('a', 'failed', assertions=assertions)], hours=2)
        _seed_run(store, 'target', 'failed', 2000.0, [_result('a', 'failed', assertions=assertions)], hours=1)
        payload = client.get('/api/runs/target/diff').json()
        assert payload['stillFailed'][0]['assertionChanges'] == []


def test_added_and_removed_cases_carry_empty_assertion_changes(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_run(store, 'base', 'passed', 1000.0,
                  [_result('a', 'passed', assertions=[_assertion('status', True, 200)])], hours=2)
        _seed_run(store, 'target', 'passed', 2000.0,
                  [_result('b', 'passed', assertions=[_assertion('status', True, 200)])], hours=1)
        payload = client.get('/api/runs/target/diff').json()
        assert payload['added'][0]['assertionChanges'] == []
        assert payload['removed'][0]['assertionChanges'] == []


def test_scenario_step_assertion_changes_follow_flattened_case(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        base_step = _result('s1', 'passed', assertions=[_assertion('status', True, 200)])
        target_step = _result('s1', 'failed', assertions=[_assertion('status', False, 200, '期望 200，实际 503')])
        _seed_run(store, 'base', 'passed', 1000.0,
                  [{'id': 'r-scenario', 'scenarioId': 'sc', 'name': '场景', 'status': 'passed',
                    'assertions': [], 'steps': [base_step]}], hours=2)
        _seed_run(store, 'target', 'failed', 2000.0,
                  [{'id': 'r-scenario', 'scenarioId': 'sc', 'name': '场景', 'status': 'failed',
                    'assertions': [], 'steps': [target_step]}], hours=1)
        changes = client.get('/api/runs/target/diff').json()['newlyFailed'][0]['assertionChanges']
        assert [(c['kind'], c['name'], c['basePassed'], c['targetPassed']) for c in changes] == [
            ('flipped', 'status', True, False)]