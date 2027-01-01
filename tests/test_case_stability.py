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


def _seed_run(store, identifier, status, created, results, hours=0, finished=True):
    stamp = _ago(hours=hours)
    run = {'id': identifier, 'name': '任务 ' + identifier, 'status': status, 'environmentId': 'env',
           'createdAt': stamp, 'startedAt': stamp, 'finishedAt': stamp if finished else None,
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


def test_days_window_filters_old_runs_and_ignores_limit(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        _seed_run(store, 'r1', 'failed', 1000.0, [_result('a', 'failed')], hours=24 * 20)
        _seed_run(store, 'r2', 'passed', 2000.0, [_result('a', 'passed')], hours=24 * 10)
        _seed_run(store, 'r3', 'failed', 3000.0, [_result('a', 'failed')], hours=24 * 3)
        _seed_run(store, 'r4', 'passed', 4000.0, [_result('a', 'passed')], hours=2)
        payload = client.get('/api/cases/stability?days=7').json()
        # 时间窗只看近 7 天：r3/r4；limit 在窗口模式下被忽略。
        assert payload == {'windowDays': 7, 'runsConsidered': 2,
                           'items': {'a': dict(executions=2, passed=1, failed=1, passRate=0.5, flips=1,
                                               flaky=False, recent=['passed', 'failed'],
                                               lastStatus='passed', lastRunId='r4', quarantined=False)}}
        assert client.get('/api/cases/stability?days=7&limit=2').json()['runsConsidered'] == 2
        wide = client.get('/api/cases/stability?days=30').json()
        assert wide['windowDays'] == 30 and wide['runsConsidered'] == 4
        # 30 天窗口把历史翻转算回来：failed→passed→failed→passed，flips=3，flaky。
        assert wide['items']['a']['flips'] == 3 and wide['items']['a']['flaky'] is True
        # 不带 days 保持原「最近 N 次」契约。
        assert 'limit' in client.get('/api/cases/stability').json()


def test_days_clamping_and_validation(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        _seed_run(store, 'r1', 'passed', 1000.0, [_result('a', 'passed')], hours=2)
        assert client.get('/api/cases/stability?days=0').json()['windowDays'] == 1
        assert client.get('/api/cases/stability?days=9999').json()['windowDays'] == 365
        assert client.get('/api/cases/stability?days=1').json()['runsConsidered'] == 1
        assert client.get('/api/cases/stability?days=abc').status_code == 422


def test_days_empty_window_returns_no_items(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        _seed_run(store, 'r1', 'passed', 1000.0, [_result('a', 'passed')], hours=24 * 10)
        assert client.get('/api/cases/stability?days=7').json() == {
            'windowDays': 7, 'runsConsidered': 0, 'items': {}}


def test_days_window_falls_back_to_created_at(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        # 遗留记录缺 finishedAt：窗口模式退回 createdAt；默认模式维持原语义跳过。
        _seed_run(store, 'legacy', 'passed', 1000.0, [_result('a', 'passed')], hours=2, finished=False)
        payload = client.get('/api/cases/stability?days=7').json()
        assert payload['runsConsidered'] == 1 and payload['items']['a']['lastRunId'] == 'legacy'
        assert client.get('/api/cases/stability').json()['runsConsidered'] == 0


def _drift_result(case_id):
    result = _result(case_id, 'failed')
    result['contractHint'] = '目标服务返回「链路追踪未启用」的降级契约（HTTP 503 / code 50301）：此失败是环境契约问题而非业务回归。'
    return result


def test_contract_drift_flips_downweighted_and_not_flaky(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        # passed → failed(漂移) → passed → failed(漂移) → passed：原始翻转 4 次全由契约切换解释。
        _seed_run(store, 'r1', 'passed', 1000.0, [_result('a', 'passed')], hours=5)
        _seed_run(store, 'r2', 'failed', 2000.0, [_drift_result('a')], hours=4)
        _seed_run(store, 'r3', 'passed', 3000.0, [_result('a', 'passed')], hours=3)
        _seed_run(store, 'r4', 'failed', 4000.0, [_drift_result('a')], hours=2)
        _seed_run(store, 'r5', 'passed', 5000.0, [_result('a', 'passed')], hours=1)
        item = client.get('/api/cases/stability').json()['items']['a']
        assert item['flips'] == 0 and item['flaky'] is False
        assert item['contractFlips'] == 4
        # 原始统计不受降权影响。
        assert item['executions'] == 5 and item['passed'] == 3 and item['passRate'] == 0.6
        assert item['recent'] == ['passed', 'failed', 'passed', 'failed', 'passed']


def test_mixed_business_and_contract_flips_keep_flaky_threshold(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        # 业务翻转 2 次（达 flaky 阈值）+ 契约翻转 2 次（中间那次漂移失败参与进入与恢复两个翻转）。
        _seed_run(store, 'r1', 'passed', 1000.0, [_result('a', 'passed')], hours=5)
        _seed_run(store, 'r2', 'failed', 2000.0, [_drift_result('a')], hours=4)
        _seed_run(store, 'r3', 'passed', 3000.0, [_result('a', 'passed')], hours=3)
        _seed_run(store, 'r4', 'failed', 4000.0, [_result('a', 'failed')], hours=2)
        _seed_run(store, 'r5', 'passed', 5000.0, [_result('a', 'passed')], hours=1)
        item = client.get('/api/cases/stability').json()['items']['a']
        assert item['flips'] == 2 and item['flaky'] is True
        assert item['contractFlips'] == 2


def test_contract_flip_on_recovery_direction_downweighted(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        # failed(漂移) → passed → failed(漂移)：恢复方向同样由契约切换解释。
        _seed_run(store, 'r1', 'failed', 1000.0, [_drift_result('a')], hours=3)
        _seed_run(store, 'r2', 'passed', 2000.0, [_result('a', 'passed')], hours=2)
        _seed_run(store, 'r3', 'failed', 3000.0, [_drift_result('a')], hours=1)
        item = client.get('/api/cases/stability').json()['items']['a']
        assert item['flips'] == 0 and item['flaky'] is False and item['contractFlips'] == 2


def test_hint_on_passed_side_does_not_downweight(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        # 边界：诊断只应出现在失败侧；通过侧若带 hint 也不影响业务翻转计数。
        odd = _result('a', 'passed')
        odd['contractHint'] = '不应出现在通过结果上的诊断'
        _seed_run(store, 'r1', 'passed', 1000.0, [odd], hours=3)
        _seed_run(store, 'r2', 'failed', 2000.0, [_result('a', 'failed')], hours=2)
        _seed_run(store, 'r3', 'passed', 3000.0, [_result('a', 'passed')], hours=1)
        item = client.get('/api/cases/stability').json()['items']['a']
        assert item['flips'] == 2 and item['flaky'] is True
        assert 'contractFlips' not in item


def test_zero_downweight_payload_has_no_contract_flips_key(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        _seed_run(store, 'r1', 'passed', 1000.0, [_result('a', 'passed')], hours=2)
        _seed_run(store, 'r2', 'failed', 2000.0, [_result('a', 'failed')], hours=1)
        item = client.get('/api/cases/stability').json()['items']['a']
        assert 'contractFlips' not in item
        assert item['flips'] == 1 and item['flaky'] is False


def test_scenario_step_contract_hint_downweights(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        step = _drift_result('a')
        scenario = {'id': 'r-scenario', 'scenarioId': 's1', 'name': '场景', 'status': 'failed',
                    'assertions': [], 'steps': [step]}
        _seed_run(store, 'r1', 'passed', 1000.0, [_result('a', 'passed')], hours=3)
        _seed_run(store, 'r2', 'failed', 2000.0, [scenario], hours=2)
        _seed_run(store, 'r3', 'passed', 3000.0, [_result('a', 'passed')], hours=1)
        item = client.get('/api/cases/stability').json()['items']['a']
        assert item['flips'] == 0 and item['flaky'] is False and item['contractFlips'] == 2


def test_days_window_also_downweights_contract_flips(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        _seed_run(store, 'r1', 'passed', 1000.0, [_result('a', 'passed')], hours=24 * 6)
        _seed_run(store, 'r2', 'failed', 2000.0, [_drift_result('a')], hours=24 * 4)
        _seed_run(store, 'r3', 'passed', 3000.0, [_result('a', 'passed')], hours=24 * 2)
        _seed_run(store, 'r4', 'failed', 4000.0, [_drift_result('a')], hours=2)
        payload = client.get('/api/cases/stability?days=7').json()
        item = payload['items']['a']
        assert payload['windowDays'] == 7 and payload['runsConsidered'] == 4
        assert item['flips'] == 0 and item['flaky'] is False and item['contractFlips'] == 3

def _retry_pass_result(case_id):
    """worker 口径：执行内失败后重试通过，最终 passed 且带 flaky=True。"""
    result = _result(case_id, 'passed')
    result['flaky'] = True
    result['attempts'] = [_result(case_id, 'failed'), _result(case_id, 'passed')]
    return result


def test_retry_pass_marks_flaky_without_cross_run_flips(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        # 两次都 passed（其中一次靠重试）：跨执行 flips=0，旧口径漏标；新口径 retryPasses 计入。
        _seed_run(store, 'r1', 'passed', 1000.0, [_result('a', 'passed')], hours=2)
        _seed_run(store, 'r2', 'passed', 2000.0, [_retry_pass_result('a')], hours=1)
        item = client.get('/api/cases/stability').json()['items']['a']
        assert item['flips'] == 0 and item['retryPasses'] == 1
        assert item['flaky'] is True
        # 原始统计不受影响：重试通过仍算 passed。
        assert item['executions'] == 2 and item['passed'] == 2 and item['passRate'] == 1.0


def test_single_execution_retry_pass_also_flags(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        _seed_run(store, 'r1', 'passed', 1000.0, [_retry_pass_result('a')], hours=1)
        item = client.get('/api/cases/stability').json()['items']['a']
        assert item['executions'] == 1 and item['flips'] == 0
        assert item['retryPasses'] == 1 and item['flaky'] is True


def test_no_retry_pass_keeps_payload_shape(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        # flaky=False 的普通通过结果不下发 retryPasses，契约保持原样。
        plain = _result('a', 'passed')
        plain['flaky'] = False
        _seed_run(store, 'r1', 'passed', 1000.0, [plain], hours=2)
        _seed_run(store, 'r2', 'failed', 2000.0, [_result('a', 'failed')], hours=1)
        item = client.get('/api/cases/stability').json()['items']['a']
        assert 'retryPasses' not in item
        assert item['flips'] == 1 and item['flaky'] is False


def test_failed_final_with_flaky_flag_not_counted_as_retry_pass(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        # 防御：只有「最终 passed」才算重试通过；失败结果即便误带 flaky 也不计。
        odd = _result('a', 'failed')
        odd['flaky'] = True
        _seed_run(store, 'r1', 'failed', 1000.0, [odd], hours=2)
        _seed_run(store, 'r2', 'passed', 2000.0, [_result('a', 'passed')], hours=1)
        item = client.get('/api/cases/stability').json()['items']['a']
        assert 'retryPasses' not in item
        assert item['flips'] == 1 and item['flaky'] is False


def test_scenario_step_retry_pass_counted_and_deduped_per_run(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        # 同一 run 内独立结果 + 场景步骤重复出现：按最后一条计，retryPasses 只记 1。
        scenario = {'id': 'r-scenario', 'scenarioId': 's1', 'name': '场景', 'status': 'passed',
                    'assertions': [], 'steps': [_retry_pass_result('a')]}
        _seed_run(store, 'r1', 'passed', 1000.0, [_result('a', 'passed'), scenario], hours=1)
        item = client.get('/api/cases/stability').json()['items']['a']
        assert item['executions'] == 1 and item['retryPasses'] == 1 and item['flaky'] is True


def test_days_window_counts_retry_passes(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        _seed_run(store, 'old', 'passed', 1000.0, [_retry_pass_result('a')], hours=24 * 20)
        _seed_run(store, 'r1', 'passed', 2000.0, [_result('a', 'passed')], hours=24 * 3)
        _seed_run(store, 'r2', 'passed', 3000.0, [_retry_pass_result('a')], hours=2)
        payload = client.get('/api/cases/stability?days=7').json()
        item = payload['items']['a']
        assert payload['windowDays'] == 7 and payload['runsConsidered'] == 2
        assert item['retryPasses'] == 1 and item['flaky'] is True and item['flips'] == 0
        # 窗口外的重试通过不计入。
        wide = client.get('/api/cases/stability?days=30').json()['items']['a']
        assert wide['retryPasses'] == 2


def test_retry_pass_and_contract_flips_coexist(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        _seed_case(store, 'a')
        # 契约漂移翻转照旧降权；重试通过独立计数并触发 flaky。
        _seed_run(store, 'r1', 'passed', 1000.0, [_result('a', 'passed')], hours=3)
        _seed_run(store, 'r2', 'failed', 2000.0, [_drift_result('a')], hours=2)
        _seed_run(store, 'r3', 'passed', 3000.0, [_retry_pass_result('a')], hours=1)
        item = client.get('/api/cases/stability').json()['items']['a']
        assert item['flips'] == 0 and item['contractFlips'] == 2
        assert item['retryPasses'] == 1 and item['flaky'] is True
