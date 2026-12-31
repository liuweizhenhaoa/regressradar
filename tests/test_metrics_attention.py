"""用例责任人 / 过期待校准提醒 / 通过率与校准进度趋势 的契约测试。"""
import json
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import insert

from backend.app import create_app
from backend.config import Config


def _stamp(**delta):
    return (datetime.now(timezone.utc) - timedelta(**delta)).isoformat()


def _seed_run(store, identifier, status, finished_at, results, created=1000.0):
    run = {'id': identifier, 'name': '任务 ' + identifier, 'status': status, 'environmentId': 'env',
           'createdAt': finished_at or _stamp(), 'startedAt': finished_at, 'finishedAt': finished_at,
           'cancelRequested': False,
           'stats': {'total': len(results), 'passed': 0, 'failed': 0, 'blocked': 0},
           'caseIds': [], 'scenarioIds': [], 'snapshot': {}, 'results': results, 'logs': []}
    with store.engine.begin() as conn:
        conn.execute(insert(store.jobs).values(id=identifier, status=status, payload=store._encode(run),
                                               created=created, cancel=0))
    return run


def _result(case_id, status):
    return {'id': 'r-' + case_id, 'caseId': case_id, 'name': case_id, 'status': status, 'assertions': []}


def _workspace(client):
    system = client.post('/api/systems', json={'name': '订单', 'code': 'orders'}).json()

    def case(title, **overrides):
        payload = {'title': title, 'systemId': system['id'], 'type': 'API', 'automation': 'http',
                   'request': {'method': 'GET', 'url': '/health'},
                   'assertions': [{'type': 'status', 'expected': 200}]}
        payload.update(overrides)
        response = client.post('/api/cases', json=payload)
        assert response.status_code == 200, response.text
        return response.json()

    return system, case


def test_case_owner_round_trip_and_defaults(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        _, case = _workspace(client)
        owned = case('带责任人', owner='  张三  ')
        assert owned['owner'] == '张三'
        plain = case('未指定责任人')
        assert plain.get('owner', '') == ''
        updated = client.put('/api/cases/' + owned['id'], json={**owned, 'owner': '李四'})
        assert updated.status_code == 200 and updated.json()['owner'] == '李四'
        too_long = client.post('/api/cases', json={
            'title': '超长责任人', 'systemId': owned['systemId'], 'owner': 'x' * 101})
        assert too_long.status_code == 422


def test_attention_lists_overdue_skeleton_cases_with_owner_and_progress(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        _, case = _workspace(client)
        store = app.state.store
        old_owned = case('老旧骨架 · 有主', tags=['断言待校验'], owner='张三')
        old_orphan = case('老旧骨架 · 无主', tags=['skeleton'])
        fresh = case('新骨架', tags=['断言待校验'])
        ready = case('已校准', tags=['smoke'])
        # 回写 createdAt 模拟历史遗留（store.put 保留显式传入的 createdAt）。
        store.put('cases', {**old_owned, 'createdAt': _stamp(days=30)})
        store.put('cases', {**old_orphan, 'createdAt': _stamp(days=20)})
        store.put('cases', {**fresh, 'createdAt': _stamp(days=2)})
        store.put('cases', {**ready, 'createdAt': _stamp(days=60)})

        payload = client.get('/api/cases/attention?staleDays=14').json()
        assert payload['staleDays'] == 14
        assert payload['total'] == 4 and payload['skeletonTotal'] == 3 and payload['calibratedTotal'] == 1
        assert payload['calibrationProgress'] == 0.25
        assert payload['overdueCount'] == 2 and payload['maxOverdueDays'] == 30
        assert [item['title'] for item in payload['overdue']] == ['老旧骨架 · 有主', '老旧骨架 · 无主']
        assert payload['overdue'][0]['owner'] == '张三' and payload['overdue'][0]['ageDays'] >= 30
        assert payload['overdue'][1]['owner'] == '' and payload['overdue'][1]['ageDays'] >= 20
        assert payload['ownerless'] == 3

        wider = client.get('/api/cases/attention?staleDays=1').json()
        assert wider['overdueCount'] == 3
        assert client.get('/api/cases/attention?staleDays=0').status_code == 422
        assert client.get('/api/cases/attention?staleDays=400').status_code == 422


def test_trends_aggregates_daily_pass_rate_and_calibration_progress(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        _, case = _workspace(client)
        skeleton = case('骨架用例', tags=['断言待校验'])
        calibrated = case('已校准用例')
        store = app.state.store
        _seed_run(store, 'today', 'failed', _stamp(hours=1),
                  [_result(calibrated['id'], 'passed'), _result(calibrated['id'], 'passed'),
                   _result(skeleton['id'], 'failed')])
        _seed_run(store, 'three-days', 'failed', _stamp(days=3),
                  [_result(calibrated['id'], 'passed'), _result(calibrated['id'], 'error'),
                   _result(calibrated['id'], 'blocked'), _result(calibrated['id'], 'skipped')],
                  created=2000.0)
        _seed_run(store, 'too-old', 'passed', _stamp(days=40), [_result(calibrated['id'], 'passed')], created=3000.0)
        _seed_run(store, 'running', 'running', None, [_result(calibrated['id'], 'passed')], created=4000.0)
        client.post('/api/calibration-batches', json={'items': [
            {'caseId': skeleton['id'], 'title': '骨架用例',
             'before': {'assertions': [], 'tags': ['断言待校验']},
             'after': {'assertions': [{'type': 'status', 'expected': 200}], 'tags': []}}]})

        payload = client.get('/api/metrics/trends?days=7').json()
        assert payload['days'] == 7 and payload['runsConsidered'] == 2
        points = {point['date']: point for point in payload['points']}
        assert len(payload['points']) == 7
        today = datetime.now(timezone.utc).date().isoformat()
        three = (datetime.now(timezone.utc).date() - timedelta(days=3)).isoformat()
        assert points[today]['total'] == 3 and points[today]['passed'] == 2 and points[today]['failed'] == 1
        assert points[today]['passRate'] == 0.6667
        assert points[today]['calibratedInWindow'] == 1
        # 跳过项不计入分母；错误与阻塞分别计数。
        assert points[three]['total'] == 3 and points[three]['passed'] == 1
        assert points[three]['error'] == 1 and points[three]['blocked'] == 1
        assert points[three]['passRate'] == 0.3333
        assert points[three]['calibratedInWindow'] == 0
        empty_day = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
        assert points[empty_day]['total'] == 0 and points[empty_day]['passRate'] is None
        calibration = payload['calibration']
        assert calibration['total'] == 2 and calibration['skeleton'] == 1 and calibration['calibrated'] == 1
        assert calibration['progress'] == 0.5 and calibration['batches'] == 1
        assert calibration['batchesInWindow'] == 1 and calibration['calibratedInWindow'] == 1
        assert client.get('/api/metrics/trends?days=0').status_code == 422
        wider = client.get('/api/metrics/trends?days=60').json()
        assert wider['runsConsidered'] == 3
