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


def test_selection_pure_helpers():
    from backend.suites import match_selection, resolve_selection, selection_active

    assert selection_active(None) is False
    assert selection_active({'enabled': True}) is False
    assert selection_active({'enabled': False, 'tags': ['冒烟']}) is False
    assert selection_active({'enabled': True, 'owner': '  '}) is False
    assert selection_active({'enabled': True, 'tags': ['冒烟']}) is True
    assert selection_active({'enabled': True, 'priorities': ['P0']}) is True

    case = {'id': 'c1', 'systemId': 's1', 'moduleId': 'm1', 'tags': ['冒烟', '订单'],
            'owner': 'zhang', 'priority': 'P0'}
    # 标签任一命中即可（OR）；各维度之间取交集。
    assert match_selection(case, {'tags': ['支付', '订单']}) is True
    assert match_selection(case, {'tags': ['支付']}) is False
    assert match_selection(case, {'tags': ['订单'], 'owner': 'zhang'}) is True
    assert match_selection(case, {'tags': ['订单'], 'owner': 'li'}) is False
    assert match_selection(case, {'owner': ' zhang '}) is True
    assert match_selection(case, {'priorities': ['P1', 'P2']}) is False
    assert match_selection(case, {'priorities': ['P0', 'P1']}) is True
    assert match_selection(case, {'moduleIds': ['m2']}) is False
    assert match_selection(case, {'moduleIds': ['m1', 'm2']}) is True
    # 系统范围以套件 systemId 为准；缺字段的旧用例按空值处理不抛错。
    assert match_selection(case, {'tags': ['订单']}, system_id='s2') is False
    assert match_selection(case, {'tags': ['订单']}, system_id='s1') is True
    assert match_selection({'id': 'c0'}, {'tags': ['订单']}) is False
    assert match_selection({'id': 'c0'}, {}) is True

    other = {'id': 'c2', 'systemId': 's2', 'tags': ['订单'], 'owner': 'zhang', 'priority': 'P0'}
    cases = [case, other]
    suite = {'systemId': 's1', 'selection': {'enabled': True, 'tags': ['订单']}}
    assert resolve_selection(cases, suite) == ['c1']
    assert resolve_selection(cases, {'selection': {'enabled': True, 'tags': ['订单']}}) == ['c1', 'c2']
    assert resolve_selection(cases, {'selection': {'enabled': False, 'tags': ['订单']}}) == []
    assert resolve_selection(cases, {}) == []


def test_dynamic_selection_suite_lifecycle(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    client = TestClient(app, base_url='http://127.0.0.1')
    with client:
        store = app.state.store
        system = client.post('/api/systems', json={'name': '订单系统', 'code': 'dyn'}).json()
        environment = client.post('/api/environments', json={
            'name': '动态环境', 'baseUrl': 'http://127.0.0.1:9', 'systemId': system['id']}).json()
        module = client.post('/api/modules', json={'name': '下单', 'systemId': system['id']}).json()

        def make_case(title, **extra):
            payload = dict(title=title, systemId=system['id'], automation='manual', type='MANUAL')
            payload.update(extra)
            created = client.post('/api/cases', json=payload)
            assert created.status_code == 200, created.text
            return created.json()

        smoke_a = make_case('冒烟A', tags=['冒烟'], owner='zhang', priority='P0', moduleId=module['id'])
        smoke_b = make_case('冒烟B', tags=['冒烟', '订单'], owner='li', priority='P1')
        other = make_case('普通C', tags=['回归'], owner='zhang', priority='P0')

        # 开启筛选但没有任何条件：422 且给出中文原因。
        empty_rule = client.post('/api/suites', json={
            'name': '空规则', 'environmentId': environment['id'], 'selection': {'enabled': True}})
        assert empty_rule.status_code == 422 and '未设置任何条件' in empty_rule.text
        # 有条件但当前零命中（且无固定内容）：400 拒绝保存，避免存下永远跑不起来的套件。
        no_match = client.post('/api/suites', json={
            'name': '零命中', 'environmentId': environment['id'],
            'selection': {'enabled': True, 'tags': ['不存在']}})
        assert no_match.status_code == 400 and '没有命中任何用例' in no_match.json()['detail']
        # 筛选模块必须属于所选系统。
        other_system = client.post('/api/systems', json={'name': '别的系统', 'code': 'dyn2'}).json()
        other_module = client.post('/api/modules', json={'name': '别的能力', 'systemId': other_system['id']}).json()
        cross = client.post('/api/suites', json={
            'name': '跨系统模块', 'systemId': system['id'], 'environmentId': environment['id'],
            'selection': {'enabled': True, 'moduleIds': [other_module['id']]}})
        assert cross.status_code == 400 and '必须属于所选系统' in cross.json()['detail']

        # 纯动态套件：不勾选任何用例也能创建；执行时实时解析命中的用例。
        created = client.post('/api/suites', json={
            'name': '冒烟动态集', 'purpose': 'smoke', 'systemId': system['id'],
            'environmentId': environment['id'],
            'selection': {'enabled': True, 'tags': ['冒烟']}})
        assert created.status_code == 200, created.text
        suite = created.json()
        assert suite['caseIds'] == [] and suite['selection']['tags'] == ['冒烟']
        run = client.post('/api/suites/%s/run' % suite['id']).json()
        assert set(run['caseIds']) == {smoke_a['id'], smoke_b['id']}

        # 新增符合条件的用例自动纳入下一次执行；不符合的不进。
        late = make_case('迟到的冒烟D', tags=['冒烟'], owner='wang', priority='P2')
        make_case('无关E', tags=['回归'])
        run2 = client.post('/api/suites/%s/run' % suite['id']).json()
        assert set(run2['caseIds']) == {smoke_a['id'], smoke_b['id'], late['id']}
        # 历史执行是不可变快照：第一次执行不受后来新增用例影响。
        first = store.get_run(run['id'])
        assert set(first['caseIds']) == {smoke_a['id'], smoke_b['id']}

        # 多维度交集 + 固定勾选取并集去重：固定 other + 筛选（冒烟∩zhang∩P0∩下单模块）。
        combo = client.post('/api/suites', json={
            'name': '组合集', 'systemId': system['id'], 'environmentId': environment['id'],
            'caseIds': [other['id']],
            'selection': {'enabled': True, 'tags': ['冒烟'], 'owner': 'zhang',
                          'priorities': ['P0'], 'moduleIds': [module['id']]}}).json()
        combo_run = client.post('/api/suites/%s/run' % combo['id']).json()
        assert set(combo_run['caseIds']) == {other['id'], smoke_a['id']}
        # 固定与筛选重叠时只执行一次。
        overlap = client.put('/api/suites/%s' % combo['id'], json={
            'name': '组合集', 'systemId': system['id'], 'environmentId': environment['id'],
            'caseIds': [smoke_a['id']],
            'selection': {'enabled': True, 'tags': ['冒烟'], 'owner': 'zhang',
                          'priorities': ['P0'], 'moduleIds': [module['id']]}}).json()
        assert overlap['selection']['enabled'] is True
        overlap_run = client.post('/api/suites/%s/run' % overlap['id']).json()
        assert overlap_run['caseIds'] == [smoke_a['id']]

        # 定时巡检共用同一解析路径：到期触发时把当前命中用例写进快照。
        patrol = client.post('/api/suites', json={
            'name': '动态巡检', 'purpose': 'patrol', 'systemId': system['id'],
            'environmentId': environment['id'],
            'selection': {'enabled': True, 'owner': 'zhang'},
            'schedule': {'enabled': True, 'intervalMinutes': 60}}).json()
        triggered = trigger_due(store, create=lambda item: build_suite_run(store, item))
        assert [item['suiteId'] for item in triggered] == [patrol['id']]
        patrol_run = store.get_run(triggered[0]['runId'])
        assert set(patrol_run['caseIds']) == {smoke_a['id'], other['id']}

        # 仅被启用筛选引用的能力模块不可删除（用例本身不挂模块）；关闭筛选后可删。
        free_module = client.post('/api/modules', json={'name': '仅供筛选', 'systemId': system['id']}).json()
        ref = client.post('/api/suites', json={
            'name': '模块筛选集', 'systemId': system['id'], 'environmentId': environment['id'],
            'caseIds': [other['id']],
            'selection': {'enabled': True, 'moduleIds': [free_module['id']]}}).json()
        assert client.delete('/api/modules/%s' % free_module['id']).status_code == 409
        client.put('/api/suites/%s' % ref['id'], json={
            'name': '模块筛选集', 'systemId': system['id'], 'environmentId': environment['id'],
            'caseIds': [other['id']], 'selection': {'enabled': False}}).json()
        assert client.delete('/api/modules/%s' % free_module['id']).status_code == 200

        # 命中用例全部消失后执行报中文错误（引用被删或筛选不再命中）。
        ghost = client.post('/api/suites', json={
            'name': '幽灵集', 'environmentId': environment['id'],
            'selection': {'enabled': True, 'tags': ['幽灵标签'], 'owner': 'nobody'}})
        # 保存时零命中会被拒绝——用先命中再改标签的方式构造运行期零命中。
        assert ghost.status_code == 400
        temp = make_case('临时命中', tags=['临时'])
        alive = client.post('/api/suites', json={
            'name': '临时集', 'environmentId': environment['id'],
            'selection': {'enabled': True, 'tags': ['临时']}}).json()
        store.delete('cases', temp['id'])
        gone = client.post('/api/suites/%s/run' % alive['id'])
        assert gone.status_code == 400 and '动态筛选未命中任何用例' in gone.json()['detail']

        # 关闭筛选且无固定内容的套件不允许保存（回到原有非空约束）。
        disabled = client.put('/api/suites/%s' % alive['id'], json={
            'name': '临时集', 'environmentId': environment['id'], 'selection': {'enabled': False}})
        assert disabled.status_code == 422 and '动态筛选' in disabled.text
