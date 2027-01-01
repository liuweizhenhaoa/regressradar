"""场景 / 流程覆盖（G5-1）：窗口内场景执行结论 + 步骤级通过汇总（G5-5）。"""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import insert

from backend.app import create_app
from backend.config import Config
from backend.scenario_coverage import scenario_coverage, scenario_coverage_summary


def _ago(days=0, hours=0, minutes=0):
    return (datetime.now(timezone.utc) - timedelta(days=days, hours=hours, minutes=minutes)).isoformat()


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


def _step(case_id, status):
    return {'id': 'r-' + case_id + '-' + status, 'caseId': case_id, 'name': case_id,
            'status': status, 'assertions': []}


def _scenario_result(scenario_id, steps):
    return {'id': 'r-' + scenario_id, 'scenarioId': scenario_id, 'name': scenario_id,
            'status': 'failed', 'assertions': [], 'steps': steps}


def test_scenario_coverage_pure_aggregation_and_steps():
    scenarios = [
        {'id': 's1', 'name': '主链路', 'steps': [{'caseId': 'c1'}, {'caseId': 'c2'}, {'caseId': 'c3'}]},
        {'id': 's2', 'name': '从未执行', 'steps': [{'caseId': 'c1'}]},
    ]
    cases = [{'id': 'c1', 'title': '下单'}, {'id': 'c2', 'title': '支付'}]
    runs = [
        # 乱序输入：内部按 finishedAt 排序，最近一次为准。
        {'id': 'run-new', 'finishedAt': _ago(hours=1),
         'results': [_scenario_result('s1', [_step('c1', 'passed'), _step('c2', 'failed'), _step('c3', 'blocked')])]},
        {'id': 'run-old', 'finishedAt': _ago(days=2),
         'results': [_scenario_result('s1', [_step('c1', 'passed'), _step('c2', 'passed'), _step('c3', 'skipped')])]},
        # 已删除场景的历史执行不进入统计。
        {'id': 'run-gone', 'finishedAt': _ago(hours=2),
         'results': [_scenario_result('s-deleted', [_step('c1', 'failed')])]},
    ]
    stats = scenario_coverage(scenarios, runs, cases)
    s1 = stats['s1']
    # run-old：passed+passed+skipped → passed（与 worker 场景判定同口径）；run-new：failed。
    assert s1['runs'] == 2 and s1['passed'] == 1 and s1['failed'] == 1 and s1['blocked'] == 0
    assert s1['lastStatus'] == 'failed' and s1['lastRunId'] == 'run-new' and not s1['neverExecuted']
    by_case = {step['caseId']: step for step in s1['steps']}
    assert by_case['c1'] == {'caseId': 'c1', 'title': '下单', 'executed': 2, 'passed': 2,
                             'failed': 0, 'blocked': 0, 'skipped': 0, 'lastStatus': 'passed'}
    assert by_case['c2']['executed'] == 2 and by_case['c2']['passed'] == 1 and by_case['c2']['failed'] == 1
    assert by_case['c2']['lastStatus'] == 'failed'
    # c3：一次 skipped 一次 blocked——skipped 不计入 executed 之外的通过口径，但计执行次数。
    assert by_case['c3']['executed'] == 2 and by_case['c3']['skipped'] == 1 and by_case['c3']['blocked'] == 1
    assert by_case['c3']['lastStatus'] == 'blocked'
    # 未提供标题的用例回退 id。
    assert by_case['c3']['title'] == 'c3'
    s2 = stats['s2']
    assert s2['neverExecuted'] and s2['runs'] == 0 and s2['lastStatus'] is None
    assert s2['steps'][0]['executed'] == 0 and s2['steps'][0]['lastStatus'] is None
    assert 's-deleted' not in stats
    summary = scenario_coverage_summary(stats)
    assert summary == {'total': 2, 'executed': 1, 'verified': 0, 'neverExecuted': 1, 'unexecutedSteps': 1}


def test_scenario_coverage_outcome_precedence():
    scenarios = [{'id': 's', 'steps': [{'caseId': 'c'}]}]
    def outcome(steps):
        runs = [{'id': 'r', 'finishedAt': _ago(), 'results': [_scenario_result('s', steps)]}]
        return scenario_coverage(scenarios, runs)['s']['lastStatus']
    assert outcome([_step('c', 'passed')]) == 'passed'
    assert outcome([_step('c', 'passed'), _step('c', 'error')]) == 'failed'
    assert outcome([_step('c', 'blocked')]) == 'blocked'
    assert outcome([_step('c', 'skipped')]) == 'skipped'
    assert outcome([_step('c', 'passed'), _step('c', 'skipped')]) == 'passed'
    assert outcome([]) == 'failed'


def test_coverage_scenarios_endpoint_window_system_and_env_filters(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': '订单', 'code': 'sc-orders'}).json()
        other = client.post('/api/systems', json={'name': '其他', 'code': 'sc-other'}).json()
        case_a = client.post('/api/cases', json={'title': '下单', 'systemId': system['id'], 'type': 'API',
                                               'automation': 'http', 'request': {'method': 'GET', 'url': '/health'},
                                               'assertions': [{'type': 'status', 'expected': 200}]}).json()
        case_b = client.post('/api/cases', json={'title': '支付', 'systemId': system['id'], 'type': 'API',
                                               'automation': 'http', 'request': {'method': 'GET', 'url': '/pay'},
                                               'assertions': [{'type': 'status', 'expected': 200}]}).json()
        scenario = client.post('/api/scenarios', json={'name': '主链路', 'systemId': system['id'],
                                                       'steps': [{'caseId': case_a['id']}, {'caseId': case_b['id']}]}).json()
        client.post('/api/scenarios', json={'name': '他系统场景', 'systemId': other['id'],
                                            'steps': [{'caseId': case_a['id']}]})
        never = client.post('/api/scenarios', json={'name': '从未执行', 'systemId': system['id'],
                                                    'steps': [{'caseId': case_a['id']}]}).json()
        store = app.state.store
        _seed_run(store, 'old', 'passed', _ago(days=10),
                  [_scenario_result(scenario['id'], [_step(case_a['id'], 'passed'), _step(case_b['id'], 'passed')])])
        _seed_run(store, 'other-env', 'passed', _ago(hours=1),
                  [_scenario_result(scenario['id'], [_step(case_a['id'], 'passed'), _step(case_b['id'], 'passed')])],
                  environmentId='production')
        recent = _seed_run(store, 'recent', 'failed', _ago(minutes=30),
                           [_scenario_result(scenario['id'], [_step(case_a['id'], 'passed'), _step(case_b['id'], 'failed')])])
        body = client.get('/api/coverage/scenarios').json()
        assert body['days'] == 7 and body['runCount'] == 2 and body['since']
        # 默认查询跨环境：主场景最近一次是 recent（30 分钟前，failed）；未执行步骤 =
        # 他系统场景 1 步 + 从未执行场景 1 步（主场景两步都执行过）。
        assert body['summary'] == {'total': 3, 'executed': 1, 'verified': 0, 'neverExecuted': 2, 'unexecutedSteps': 2}
        item = body['scenarios'][scenario['id']]
        # 跨环境两次执行：other-env（1h 前，passed）+ recent（30min 前，failed）。
        assert item['runs'] == 2 and item['failed'] == 1 and item['passed'] == 1
        assert item['lastRunId'] == recent['id']
        assert item['lastStatus'] == 'failed' and item['lastRunAt'] == recent['finishedAt']
        titles = {step['caseId']: step['title'] for step in item['steps']}
        assert titles == {case_a['id']: '下单', case_b['id']: '支付'}
        assert body['scenarios'][never['id']]['neverExecuted']
        # 系统过滤：只看订单系统（他系统场景不在内）。
        scoped = client.get('/api/coverage/scenarios', params={'systemId': system['id']}).json()
        assert scoped['summary']['total'] == 2 and other['id'] not in str(scoped['scenarios'].keys())
        # 环境过滤：production 里那次全过。
        env_body = client.get('/api/coverage/scenarios', params={'environmentId': 'production'}).json()
        assert env_body['runCount'] == 1
        assert env_body['scenarios'][scenario['id']]['lastStatus'] == 'passed'
        assert env_body['summary']['verified'] == 1
        # 窗口钳制与非法参数。
        assert client.get('/api/coverage/scenarios', params={'days': 30}).json()['runCount'] == 3
        assert client.get('/api/coverage/scenarios', params={'days': 0}).status_code == 422
        assert client.get('/api/coverage/scenarios', params={'days': 91}).status_code == 422