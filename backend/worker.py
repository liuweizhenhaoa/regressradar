import asyncio
import copy
import re
import signal
import time
import uuid

from .config import Config
from .store import Store, timestamp

_MISSING_VARIABLE = re.compile(r'Missing variable:\s*(.+)')


def _variable_sources(store, name):
    sources = ['用例「%s」' % case['title'] for case in store.list('cases')
               if any(item.get('name') == name for item in case.get('extract') or [])]
    sources += ['场景「%s」的步骤' % scenario['name'] for scenario in store.list('scenarios')
                if any(item.get('name') == name for step in scenario.get('steps') or []
                       for item in step.get('extract') or [])]
    return sources


def _explain_missing_variable(message, store):
    match = _MISSING_VARIABLE.fullmatch(message or '')
    if not match:
        return message
    name = match.group(1).strip()
    sources = _variable_sources(store, name)
    if sources:
        return ('变量「%s」未定义：它由%s在响应中提取，只有执行到对应步骤后才可用。'
                '请改为执行包含上游步骤的场景；若确需单独执行本用例，请把该变量配置到环境的变量或密钥中。'
                % (name, '、'.join(sources)))
    return ('变量「%s」未定义：环境里没有这个变量，也没有用例或场景步骤提取它。'
            '请在环境的变量/密钥中配置它，或检查变量名拼写与上游提取配置。' % name)


async def execute_run(store, run, executor=None, shutdown=None):
    if executor is None:
        from .runner import execute_case
        executor = execute_case
    snapshot = run['snapshot']
    cases = {case['id']: case for case in snapshot.get('cases', [])}
    scenarios = {scenario['id']: scenario for scenario in snapshot.get('scenarios', [])}
    environment = snapshot.get('environment', {})
    collections = snapshot.get('collections', {})
    cancel = asyncio.Event()
    failed_fast = asyncio.Event()
    finished = asyncio.Event()
    semaphore = asyncio.Semaphore(run.get('parallel', 4))
    run['results'] = []

    def save():
        results = run['results']
        run['stats'] = {'total': len(results), 'passed': sum(r['status'] == 'passed' for r in results),
                        'failed': sum(r['status'] in ('failed', 'error') for r in results),
                        'blocked': sum(r['status'] == 'blocked' for r in results),
                        'skipped': sum(r['status'] == 'skipped' for r in results)}
        store.update_run(run)

    async def watch():
        while not finished.is_set():
            if store.is_cancelled(run['id']) or (shutdown and shutdown.is_set()):
                cancel.set()
            store.heartbeat(run['id'])
            try:
                await asyncio.wait_for(finished.wait(), timeout=0.2)
            except asyncio.TimeoutError:
                pass

    async def attempt(case, variables, extra_extract=None, variable_overrides=None):
        actual = copy.deepcopy(case)
        actual['extract'] = actual.get('extract', []) + (extra_extract or [])
        attempts = []
        result = {'status': 'cancelled', 'durationMs': 0, 'assertions': []}
        for number in range(run.get('retries', 0) + 1):
            if cancel.is_set():
                break
            try:
                stored_collection = collections.get(case.get('collectionId'))
                collection = stored_collection.get('collection', stored_collection) if stored_collection else None
                result = await executor(actual, environment, collection=collection, variables=dict(variables),
                                        cancel_event=cancel, variable_overrides=copy.deepcopy(variable_overrides or {}),
                                        run_batch_no=run.get('batchNo'))
            except asyncio.CancelledError:
                cancel.set()
                result = {'status': 'cancelled', 'error': '执行已取消', 'durationMs': 0, 'assertions': []}
            except Exception as exc:
                result = {'status': 'error', 'error': str(exc)[:2000], 'durationMs': 0, 'assertions': []}
            if result.get('error'):
                result['error'] = _explain_missing_variable(result['error'], store)
            for entry in result.get('assertions') or []:
                if entry.get('error'):
                    entry['error'] = _explain_missing_variable(entry['error'], store)
            attempts.append(copy.deepcopy(result))
            if result['status'] not in ('failed', 'error'):
                break
            if number < run.get('retries', 0):
                run['logs'].append('%s 失败，执行第 %s 次重试' % (case['title'], number + 1))
                save()
        result['attempts'] = attempts
        result['flaky'] = len(attempts) > 1 and result['status'] == 'passed'
        result['durationMs'] = sum(a.get('durationMs', 0) for a in attempts)
        return result

    async def execute_item(result, case=None, scenario=None, dataset=None):
        async with semaphore:
            if cancel.is_set():
                result.update(status='cancelled', error='用户取消，未执行')
                save()
                return
            if failed_fast.is_set():
                result.update(status='blocked', error='失败即停，未执行')
                save()
                return
            result.update(status='running', startedAt=timestamp())
            save()
            if case:
                # 数据驱动：该执行只带一组入参，作为显式变量覆盖环境同名变量。
                row = dict(dataset or {})
                result.update(await attempt(case, row, None, row))
            else:
                variables = {}
                result['steps'] = []
                halted = False
                for index, step in enumerate(scenario['steps']):
                    definition = cases[step['caseId']]
                    entry = {'id': '%s-%s' % (result['id'], index), 'caseId': definition['id'], 'name': definition['title'], 'status': 'queued', 'assertions': []}
                    result['steps'].append(entry)
                    if cancel.is_set():
                        entry.update(status='cancelled', error='场景已取消')
                        continue
                    if halted:
                        entry.update(status='blocked', error='上游步骤未通过，未执行')
                        continue
                    entry['status'] = 'running'
                    save()
                    context = dict(variables)
                    context.update(step.get('variables', {}))
                    entry.update(await attempt(definition, context, step.get('extract', []), step.get('variables', {})))
                    if entry['status'] == 'passed':
                        variables.update(entry.get('variables', {}))
                    elif entry['status'] != 'skipped':
                        halted = True
                    save()
                statuses = [step['status'] for step in result['steps']]
                status = ('cancelled' if cancel.is_set() else 'error' if 'error' in statuses
                          else 'failed' if 'failed' in statuses else 'blocked' if 'blocked' in statuses
                          else 'skipped' if statuses and all(item == 'skipped' for item in statuses) else 'passed')
                result.update(status=status, durationMs=sum(s.get('durationMs', 0) for s in result['steps']))
                result['assertions'] = [a for step in result['steps'] for a in step.get('assertions', [])]
            result['finishedAt'] = timestamp()
            run['logs'].append('%s：%s' % (result['name'], result['status']))
            if result['status'] in ('failed', 'error', 'blocked') and run.get('failFast'):
                failed_fast.set()
            save()
    work = []
    for identifier in run.get('caseIds', []):
        definition = cases[identifier]
        rows = definition.get('datasets') or []
        if rows:
            # 数据驱动用例按数据集展开为多次执行，每次一组入参。
            for index, row in enumerate(rows):
                values = dict(row.get('values') or {})
                label = (row.get('label') or '').strip() or ('第 %d 组' % (index + 1))
                result = {'id': uuid.uuid4().hex, 'caseId': identifier,
                          'name': '%s · %s' % (definition['title'], label), 'status': 'queued', 'assertions': [],
                          'datasetRow': {'index': index + 1, 'label': label}}
                run['results'].append(result)
                work.append((result, definition, None, values))
            continue
        result = {'id': uuid.uuid4().hex, 'caseId': identifier, 'name': definition['title'], 'status': 'queued', 'assertions': []}
        run['results'].append(result)
        work.append((result, definition, None, None))
    for identifier in run.get('scenarioIds', []):
        definition = scenarios[identifier]
        result = {'id': uuid.uuid4().hex, 'scenarioId': identifier, 'name': definition['name'], 'status': 'queued', 'assertions': [], 'steps': []}
        run['results'].append(result)
        work.append((result, None, definition, None))
    save()
    monitor = asyncio.create_task(watch())
    try:
        await asyncio.wait_for(asyncio.gather(*(execute_item(result, case, scenario, dataset)
                                                for result, case, scenario, dataset in work)), timeout=3600)
        if cancel.is_set() or store.is_cancelled(run['id']):
            run['status'] = 'cancelled'
        elif not work or any(result['status'] in ('failed', 'error', 'blocked') for result in run['results']):
            run['status'] = 'failed'
        else:
            run['status'] = 'passed'
    except (Exception, asyncio.CancelledError) as exc:
        cancel.set()
        run['status'] = 'error'
        run['error'] = '任务中断或超时：' + str(exc)[:1000]
        for result in run['results']:
            if result['status'] in ('queued', 'running'):
                result.update(status='error', error=run['error'])
    finally:
        finished.set()
        await monitor
        run['finishedAt'] = timestamp()
        run['logs'].append('回归结束：' + run['status'])
        save()
    if run.get('suiteId'):
        try:
            from backend.notifications import dispatch_suite_notifications
            await dispatch_suite_notifications(store, run)
        except Exception as exc:  # noqa: BLE001
            run['logs'].append('报告推送失败：' + str(exc)[:200])
            save()
    return run


def sweep_patrol(store):
    """定时巡检扫描：触发到期的套件执行；异常只影响当次扫描，不中断执行循环。"""
    try:
        from backend.app import build_suite_run
        from backend.suites import trigger_due
        return trigger_due(store, create=lambda suite: build_suite_run(store, suite))
    except Exception:  # noqa: BLE001
        return []


async def run_loop(store, stop_event):
    owner = uuid.uuid4().hex
    last_patrol = 0.0
    while not stop_event.is_set():
        store.recover_stale(120)
        if time.monotonic() - last_patrol >= 5:
            last_patrol = time.monotonic()
            sweep_patrol(store)
        run = store.claim_run(owner)
        if run:
            await execute_run(store, run, shutdown=stop_event)
        else:
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=0.3)
            except asyncio.TimeoutError:
                pass


async def main():
    store = Store(Config.from_env())
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    try:
        await run_loop(store, stop)
    finally:
        store.close()


if __name__ == '__main__':
    asyncio.run(main())
