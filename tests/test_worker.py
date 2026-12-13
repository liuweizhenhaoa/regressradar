import asyncio
from pathlib import Path

import pytest


def test_worker_module_exists():
    assert Path('backend/worker.py').exists(), 'durable worker is not implemented'


def store_for(tmp_path):
    from backend.config import Config
    from backend.store import Store
    return Store(Config(database_url='sqlite:///' + str(tmp_path / 'worker.db'), data_dir=tmp_path, run_worker=False))


def job(store, cases, scenarios=None, **options):
    scenarios = scenarios or []
    payload = {'name': 'run', 'caseIds': [] if scenarios else [c['id'] for c in cases], 'scenarioIds': [s['id'] for s in scenarios], 'parallel': 2, 'retries': 0, 'failFast': False, 'snapshot': {'cases': cases, 'scenarios': scenarios, 'environment': {}, 'collections': {}}}
    payload.update(options)
    store.create_run(payload)
    return store.claim_run('tests')


@pytest.mark.asyncio
async def test_scenario_variables_and_downstream_blocking(tmp_path):
    from backend.worker import execute_run
    store = store_for(tmp_path)
    cases = [{'id': 'a', 'title': 'first'}, {'id': 'b', 'title': 'second'}, {'id': 'c', 'title': 'third'}]
    scenario = {'id': 's', 'name': 'chain', 'steps': [{'caseId': c['id']} for c in cases]}
    scenario['steps'][1]['variables'] = {'orderId': '123'}
    observed = []

    async def executor(case, environment, collection=None, variables=None, cancel_event=None,
                       variable_overrides=None, run_batch_no=None):
        observed.append((case['id'], dict(variables or {}), variable_overrides))
        return {'status': 'failed' if case['id'] == 'b' else 'passed', 'variables': {'orderId': '123'}, 'durationMs': 2, 'assertions': []}

    run = job(store, cases, [scenario])
    await execute_run(store, run, executor=executor)
    saved = store.get_run(run['id'])
    assert saved['status'] == 'failed'
    assert observed == [('a', {}, {}), ('b', {'orderId': '123'}, {'orderId': '123'})]
    assert saved['results'][0]['steps'][2]['status'] == 'blocked'


@pytest.mark.asyncio
async def test_run_batch_is_passed_to_executor(tmp_path):
    from backend.worker import execute_run
    store = store_for(tmp_path)
    observed = []

    async def executor(case, environment, **kwargs):
        observed.append(kwargs.get('run_batch_no'))
        return {'status': 'passed', 'durationMs': 1, 'assertions': []}

    run = job(store, [{'id': 'a', 'title': 'batch'}], batchNo='WB-2026-001')
    await execute_run(store, run, executor=executor)
    assert observed == ['WB-2026-001']


@pytest.mark.asyncio
async def test_retry_records_attempts_and_real_final_result(tmp_path):
    from backend.worker import execute_run
    store = store_for(tmp_path)
    attempts = []

    async def executor(case, environment, **kwargs):
        attempts.append(case['id'])
        return {'status': 'failed' if len(attempts) == 1 else 'passed', 'durationMs': 1, 'assertions': []}

    run = job(store, [{'id': 'a', 'title': 'retry'}], retries=1)
    await execute_run(store, run, executor=executor)
    actual = store.get_run(run['id'])
    assert actual['status'] == 'passed'
    assert len(actual['results'][0]['attempts']) == 2
    assert actual['results'][0]['flaky']


@pytest.mark.asyncio
async def test_cancel_running_job_stops_executor_and_pending_cases(tmp_path):
    from backend.worker import execute_run
    store = store_for(tmp_path)
    started = asyncio.Event()

    async def executor(case, environment, cancel_event=None, **kwargs):
        started.set()
        await cancel_event.wait()
        return {'status': 'cancelled', 'durationMs': 1, 'assertions': []}

    run = job(store, [{'id': 'a', 'title': 'wait'}, {'id': 'b', 'title': 'later'}], parallel=1)
    running = asyncio.create_task(execute_run(store, run, executor=executor))
    await asyncio.wait_for(started.wait(), 2)
    store.cancel_run(run['id'])
    await asyncio.wait_for(running, 3)
    actual = store.get_run(run['id'])
    assert actual['status'] == 'cancelled'
    assert all(r['status'] == 'cancelled' for r in actual['results'])


@pytest.mark.asyncio
async def test_skipped_case_does_not_fail_run_and_is_counted(tmp_path):
    from backend.worker import execute_run
    store = store_for(tmp_path)

    async def executor(case, environment, **kwargs):
        if case['id'] == 'skip':
            return {'status': 'skipped', 'skipReason': '环境缺少变量 DASHSCOPE_API_KEY', 'durationMs': 0, 'assertions': []}
        return {'status': 'passed', 'durationMs': 1, 'assertions': []}

    run = job(store, [{'id': 'a', 'title': 'pass'}, {'id': 'skip', 'title': 'skip'}], parallel=1)
    await execute_run(store, run, executor=executor)
    actual = store.get_run(run['id'])
    assert actual['status'] == 'passed'
    assert actual['stats'] == {'total': 2, 'passed': 1, 'failed': 0, 'blocked': 0, 'skipped': 1}
    assert [r['status'] for r in actual['results']] == ['passed', 'skipped']
    assert actual['results'][1]['skipReason']


@pytest.mark.asyncio
async def test_fail_fast_and_unconfigured_cases_are_not_passed(tmp_path):
    from backend.worker import execute_run
    store = store_for(tmp_path)
    called = []

    async def executor(case, environment, **kwargs):
        called.append(case['id'])
        return {'status': 'blocked', 'error': '未绑定执行器', 'durationMs': 0, 'assertions': []}

    run = job(store, [{'id': 'a', 'title': 'manual'}, {'id': 'b', 'title': 'later'}], parallel=1, failFast=True)
    await execute_run(store, run, executor=executor)
    assert called == ['a']
    actual = store.get_run(run['id'])
    assert actual['status'] == 'failed'
    assert actual['stats']['passed'] == 0
    assert actual['stats']['blocked'] == 2
