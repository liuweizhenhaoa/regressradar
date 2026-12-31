"""测试套件：冒烟集/回归集/定时巡检的维护、执行入口与巡检到期触发。"""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from backend.app import build_suite_run, create_app
from backend.config import Config
from backend.suites import (due_suites, mark_triggered, patrol_due, patrol_due_at, patrol_status,
                            trigger_due)


def _iso(offset_minutes=0):
    return (datetime.now(timezone.utc) + timedelta(minutes=offset_minutes)).isoformat()


def test_patrol_schedule_pure_helpers():
    disabled = {'id': 's1', 'name': '关闭定时', 'schedule': {'enabled': False, 'intervalMinutes': 30}}
    assert not patrol_due(disabled)
    assert patrol_due_at(disabled) is None
    assert patrol_status(disabled)['enabled'] is False

    fresh = {'id': 's2', 'name': '刚开启', 'schedule': {'enabled': True, 'intervalMinutes': 30}}
    assert patrol_due(fresh) is True and patrol_due_at(fresh) is not None
    status = patrol_status(fresh)
    assert status['due'] is True and status['intervalMinutes'] == 30 and status['nextRunAt']

    # 未到间隔不触发，超过间隔到期；间隔被钳制在 5–1440 分钟。
    latest = mark_triggered(fresh, {'id': 'run-1'}, now=datetime.now(timezone.utc))
    assert patrol_due(latest, datetime.now(timezone.utc)) is False
    assert patrol_status(latest)['lastRunId'] == 'run-1'
    later = datetime.now(timezone.utc) + timedelta(minutes=31)
    assert patrol_due(latest, later) is True
    tight = {'id': 's3', 'schedule': {'enabled': True, 'intervalMinutes': 1}}
    assert patrol_status(tight)['intervalMinutes'] == 5
    huge = {'id': 's4', 'schedule': {'enabled': True, 'intervalMinutes': 99999}}
    assert patrol_status(huge)['intervalMinutes'] == 1440
    assert [item['id'] for item in due_suites([disabled, latest], later)] == ['s2']

    failed = mark_triggered(fresh, None, now=datetime.now(timezone.utc), error='环境不存在')
    failed_status = patrol_status(failed)
    assert failed_status['lastError'] == '环境不存在' and failed_status['lastRunId'] is None
    assert patrol_due(failed, datetime.now(timezone.utc)) is False


def test_suite_crud_run_and_guards(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    client = TestClient(app, base_url='http://127.0.0.1')
    with client:
        system = client.post('/api/systems', json={'name': '订单系统', 'code': 'trade'}).json()
        environment = client.post('/api/environments', json={
            'name': '测试环境', 'baseUrl': 'http://127.0.0.1:9', 'systemId': system['id']}).json()
        case_a = client.post('/api/cases', json={
            'title': '下单成功', 'systemId': system['id'], 'automation': 'manual', 'type': 'MANUAL'}).json()
        case_b = client.post('/api/cases', json={
            'title': '撤单成功', 'systemId': system['id'], 'automation': 'manual', 'type': 'MANUAL'}).json()

        empty = client.post('/api/suites', json={'name': '空套件'})
        assert empty.status_code == 422 and '套件至少需要选择一条用例' in empty.text

        created = client.post('/api/suites', json={
            'name': '下单冒烟', 'purpose': 'smoke', 'systemId': system['id'],
            'environmentId': environment['id'], 'caseIds': [case_a['id']], 'parallel': 3, 'retries': 1,
            'schedule': {'enabled': True, 'intervalMinutes': 15}})
        assert created.status_code == 200, created.text
        suite = created.json()
        assert suite['name'] == '下单冒烟' and suite['purpose'] == 'smoke' and suite['parallel'] == 3
        assert suite['caseIds'] == [case_a['id']] and suite['schedule']['intervalMinutes'] == 15
        listed = client.get('/api/suites').json()
        assert [item['id'] for item in listed] == [suite['id']]

        # 手动执行：沿用套件参数与环境，执行记录带 suiteId 与用途前缀名称。
        run = client.post('/api/suites/%s/run' % suite['id'])
        assert run.status_code == 200, run.text
        record = run.json()
        assert record['name'] == '冒烟集 · 下单冒烟' and record['suiteId'] == suite['id']
        assert record['parallel'] == 3 and record['retries'] == 1 and record['environmentId'] == environment['id']
        assert record['status'] == 'queued'
        detail = client.get('/api/runs/%s' % record['id']).json()
        assert detail['caseIds'] == [case_a['id']]
        snapshot_cases = [item['id'] for item in (app.state.store.get('runs', record['id']) or {}).get('snapshot', {}).get('cases', [])] \
            if app.state.store.get('runs', record['id']) else None
        if snapshot_cases is not None:
            assert snapshot_cases == [case_a['id']]

        # 单次执行可覆盖参数与名称，且不影响套件本身。
        override = client.post('/api/suites/%s/run' % suite['id'], json={
            'name': '发版前冒烟', 'parallel': 1, 'batchNo': 'REL-1'}).json()
        assert override['name'] == '发版前冒烟' and override['parallel'] == 1 and override['batchNo'] == 'REL-1'

        # 套件内用例被引用时不可直接删除；移出套件后可删（未跑过的用例不受执行历史保护）。
        case_c = client.post('/api/cases', json={
            'title': '待移除用例', 'systemId': system['id'], 'automation': 'manual', 'type': 'MANUAL'}).json()
        updated = client.put('/api/suites/%s' % suite['id'], json={
            'name': '下单冒烟', 'purpose': 'smoke', 'systemId': system['id'],
            'environmentId': environment['id'], 'caseIds': [case_b['id'], case_c['id']],
            'schedule': {'enabled': False, 'intervalMinutes': 15}}).json()
        assert updated['caseIds'] == [case_b['id'], case_c['id']] and 'patrol' not in updated
        assert client.delete('/api/cases/%s' % case_c['id']).status_code == 409
        updated = client.put('/api/suites/%s' % suite['id'], json={
            'name': '下单冒烟', 'purpose': 'smoke', 'systemId': system['id'],
            'environmentId': environment['id'], 'caseIds': [case_b['id']],
            'schedule': {'enabled': False, 'intervalMinutes': 15}}).json()
        assert updated['caseIds'] == [case_b['id']]
        assert client.delete('/api/cases/%s' % case_c['id']).status_code == 200
        # 跑过的用例仍受执行历史保护。
        assert client.delete('/api/cases/%s' % case_a['id']).status_code == 409

        # 未绑定环境：执行给出中文原因。
        client.put('/api/suites/%s' % suite['id'], json={
            'name': '下单冒烟', 'purpose': 'smoke', 'systemId': system['id'], 'caseIds': [case_b['id']]}).json()
        no_env = client.post('/api/suites/%s/run' % suite['id'])
        assert no_env.status_code == 400 and '尚未绑定执行环境' in no_env.json()['detail']
        # 指定单次环境后可执行。
        with_env = client.post('/api/suites/%s/run' % suite['id'], json={'environmentId': environment['id']})
        assert with_env.status_code == 200 and with_env.json()['environmentId'] == environment['id']

        # 套件里的用例被删除后无法执行。
        refreshed = client.post('/api/suites', json={
            'name': '孤立套件', 'environmentId': environment['id'], 'caseIds': [case_b['id']]}).json()
        app.state.store.delete('cases', case_b['id'])
        orphan = client.post('/api/suites/%s/run' % refreshed['id'])
        assert orphan.status_code == 400 and '已被删除' in orphan.json()['detail']
        assert client.post('/api/suites/missing/run').status_code == 404


def test_trigger_due_runs_patrol_and_records_failure(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    client = TestClient(app, base_url='http://127.0.0.1')
    with client:
        store = app.state.store
        system = client.post('/api/systems', json={'name': '订单系统', 'code': 'trade2'}).json()
        environment = client.post('/api/environments', json={
            'name': '巡检环境', 'baseUrl': 'http://127.0.0.1:9', 'systemId': system['id']}).json()
        case = client.post('/api/cases', json={
            'title': '巡检用例', 'systemId': system['id'], 'automation': 'manual', 'type': 'MANUAL'}).json()
        patrol = client.post('/api/suites', json={
            'name': '每小时巡检', 'purpose': 'patrol', 'environmentId': environment['id'],
            'caseIds': [case['id']], 'schedule': {'enabled': True, 'intervalMinutes': 60}}).json()
        manual = client.post('/api/suites', json={
            'name': '手动套件', 'environmentId': environment['id'], 'caseIds': [case['id']]}).json()

        created_runs = trigger_due(store, create=lambda suite: build_suite_run(store, suite))
        assert [item['suiteId'] for item in created_runs] == [patrol['id']]
        run = client.get('/api/runs/%s' % created_runs[0]['runId']).json()
        assert run['suiteId'] == patrol['id'] and run['name'] == '定时巡检 · 每小时巡检'
        assert run['caseIds'] == [case['id']]
        marked = store.get('suites', patrol['id'])
        assert marked['patrol']['lastRunId'] == run['id'] and marked['patrol']['lastTriggeredAt']
        # 刚触发过，下一轮扫描不会再触发。
        assert trigger_due(store, create=lambda suite: build_suite_run(store, suite)) == []
        # 编辑套件不会清掉巡检痕迹。
        saved = client.put('/api/suites/%s' % patrol['id'], json={
            'name': '每小时巡检', 'purpose': 'patrol', 'environmentId': environment['id'],
            'caseIds': [case['id']], 'schedule': {'enabled': True, 'intervalMinutes': 60}}).json()
        assert saved['patrol']['lastRunId'] == run['id']
        # 手动套件从未被自动触发。
        assert store.get('suites', manual['id']).get('patrol') is None

    # 触发失败（例如环境被删）记录 lastError，并按间隔等待下一次，不会每轮重试。
    app2 = create_app(Config(data_dir=tmp_path / 'data2', run_worker=False))
    client2 = TestClient(app2, base_url='http://127.0.0.1')
    with client2:
        store2 = app2.state.store
        system = client2.post('/api/systems', json={'name': '账单系统', 'code': 'bill'}).json()
        case = client2.post('/api/cases', json={
            'title': '账单用例', 'systemId': system['id'], 'automation': 'manual', 'type': 'MANUAL'}).json()
        broken = client2.post('/api/suites', json={
            'name': '坏巡检', 'purpose': 'patrol', 'caseIds': [case['id']],
            'schedule': {'enabled': True, 'intervalMinutes': 30}}).json()
        counts = {'calls': 0}

        def boom(suite):
            counts['calls'] += 1
            raise RuntimeError('套件「坏巡检」尚未绑定执行环境')

        result = trigger_due(store2, create=boom)
        assert counts['calls'] == 1 and result[0]['runId'] is None and '尚未绑定执行环境' in result[0]['error']
        stored = store2.get('suites', broken['id'])
        assert '尚未绑定执行环境' in stored['patrol']['lastError']
        assert stored['patrol']['lastTriggeredAt']
        assert trigger_due(store2, create=boom) == [] and counts['calls'] == 1
        later = datetime.now(timezone.utc) + timedelta(minutes=31)
        again = trigger_due(store2, create=boom, now=later)
        assert counts['calls'] == 2 and again[0]['suiteId'] == broken['id']
