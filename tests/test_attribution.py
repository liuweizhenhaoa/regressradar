"""失败聚类归因：签名聚类、环境类标记、归因端点、事件级批量重跑与稳定性降权。"""
import asyncio

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.attribution import (attribute_results, is_environment_failure, normalize_message,
                                 rerun_result_ids)
from backend.config import Config
from backend.worker import execute_run


def test_normalize_message_merges_volatile_ids():
    assert normalize_message('订单 D3F9A1C2E5 创建失败，金额 99.5') == '订单 H 创建失败，金额 N'
    assert normalize_message('timeout after 30s\nretry 2') == 'timeout after Ns retry N'


def test_environment_failure_signals():
    def entry(error='', status=None, message=''):
        item = {'status': 'failed', 'assertions': ([{'passed': False, 'message': message}] if message else [])}
        if error:
            item['error'] = error
        if status is not None:
            item['response'] = {'status': status}
        return item

    assert is_environment_failure(entry(error='ConnectTimeout: 连接超时'))
    assert is_environment_failure(entry(error='getaddrinfo failed: DNS 解析失败'))
    assert is_environment_failure(entry(error='Connection refused by peer'))
    assert is_environment_failure(entry(error='ssl certificate verify failed'))
    assert is_environment_failure(entry(status=502))
    assert not is_environment_failure(entry(message='期望 "PAID"，实际 "PROCESSING"', status=200))
    assert not is_environment_failure(entry(message='期望 404，实际 200', status=404))


def test_attribute_results_clusters_and_marks_environment():
    def result(identifier, case, name, url, error=None, status='failed', response=None, message=None):
        item = {'id': identifier, 'caseId': case, 'name': name, 'status': status,
                'assertions': ([{'passed': False, 'message': message}] if message else [])}
        if url:
            item['request'] = {'url': url}
        if error:
            item['error'] = error
        if response:
            item['response'] = response
        return item

    results = [
        result('r1', 'c1', 'A', 'http://x/api/a', error='Connection reset by peer 连接被重置'),
        result('r2', 'c2', 'B', 'http://x/api/b', error='请求超时 timed out after 30s'),
        result('r3', 'c3', 'C', 'http://x/api/c', message='期望 200，实际 500', response={'status': 500}),
        result('r4', 'c4', 'D', 'http://x/api/d', message='期望 "PAID"，实际 "PROCESSING"', response={'status': 200}),
        result('r5', 'c5', 'E', 'http://x/api/e', status='passed'),
    ]
    events, summary = attribute_results(results)
    assert summary['failedCount'] == 4 and summary['eventCount'] == 4
    assert summary['environmentEventCount'] == 3
    # 环境类优先、条数多优先排序：三个环境事件在前。
    env_flags = [event['suspectedEnvironment'] for event in events]
    assert sorted(env_flags, reverse=True) == env_flags
    business = [event for event in events if not event['suspectedEnvironment']]
    assert len(business) == 1 and business[0]['count'] == 1
    assert business[0]['items'][0]['resultId'] == 'r4'
    assert business[0]['envReasons'] == []
    assert rerun_result_ids(events) == ['r1', 'r2', 'r3', 'r4']
    assert rerun_result_ids(events, [events[0]['id']]) == ['r1']


def test_attribute_results_scenarios_and_same_signature_merge():
    results = [
        {'id': 'r1', 'scenarioId': 's1', 'name': '下单场景', 'status': 'failed', 'steps': [
            {'id': 'r1-0', 'caseId': 'c1', 'name': '建单', 'status': 'failed',
             'error': '请求超时 timed out', 'request': {'url': 'http://x/api/orders'}},
            {'id': 'r1-1', 'caseId': 'c2', 'name': '回查', 'status': 'failed',
             'error': '请求超时 timed out', 'request': {'url': 'http://x/api/orders/1'}},
        ]},
    ]
    events, summary = attribute_results(results)
    # 同为「请求超时」但接口不同：按「接口 + 消息前缀」规则拆成两个事件。
    assert summary['failedCount'] == 2 and summary['eventCount'] == 2
    assert all(event['suspectedEnvironment'] for event in events)
    assert {event['signaturePath'] for event in events} == {'http://x/api/orders', 'http://x/api/orders/1'}


def _app(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    return app, TestClient(app, base_url='http://127.0.0.1')


def _fabricate_run(store, cases, outcomes):
    """用假执行器把指定结果写进一次真实执行（走完整 worker 快照与状态机）。"""
    snapshot = {'cases': [dict(case) for case in cases], 'scenarios': [],
                'environment': {'variables': {'baseUrl': 'http://127.0.0.1'}}, 'collections': {}}
    run = store.create_run({'name': '归因测试执行', 'caseIds': [c['id'] for c in cases], 'scenarioIds': [],
                            'environmentId': 'env-x', 'parallel': 2, 'retries': 0, 'failFast': False,
                            'snapshot': snapshot})

    async def executor(case, environment, collection=None, variables=None, cancel_event=None,
                       variable_overrides=None, run_batch_no=None):
        outcome = outcomes[case['id']]
        result = {'status': outcome.get('status', 'failed'), 'durationMs': 3, 'assertions': []}
        result.update({key: value for key, value in outcome.items() if key != 'status'})
        return result

    claimed = store.claim_run('attribution-test')
    assert claimed and claimed['id'] == run['id']
    asyncio.run(execute_run(store, claimed, executor=executor))
    return run['id']


ENV_ERROR = '请求超时 timed out after 30s'


def test_attribution_endpoint_and_event_level_retry(tmp_path):
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        system = client.post('/api/systems', json={'name': '归因系统', 'code': 'attr'}).json()
        cases = {}
        for index, title in enumerate(('接口A', '接口B', '接口C', '业务D')):
            cases[title] = client.post('/api/cases', json={
                'title': title, 'systemId': system['id'], 'automation': 'http',
                'request': {'method': 'GET', 'url': 'http://x/api/%d' % index}}).json()
        outcomes = {
            cases['接口A']['id']: {'error': 'Connection reset 连接被重置', 'request': {'url': 'http://x/api/a'}},
            cases['接口B']['id']: {'error': ENV_ERROR, 'request': {'url': 'http://x/api/b'}},
            cases['接口C']['id']: {'assertions': [{'name': 'status', 'passed': False, 'message': '期望 200，实际 503'}],
                                   'response': {'status': 503}, 'request': {'url': 'http://x/api/c'}},
            cases['业务D']['id']: {'assertions': [{'name': 'json: data.status', 'passed': False,
                                                   'message': '期望 "PAID"，实际 "PROCESSING"'}],
                                   'response': {'status': 200}, 'request': {'url': 'http://x/api/d'}},
        }
        run_id = _fabricate_run(store, list(cases.values()), outcomes)
        attribution = client.get('/api/runs/%s/attribution' % run_id)
        assert attribution.status_code == 200, attribution.text
        payload = attribution.json()
        assert payload['summary']['failedCount'] == 4 and payload['summary']['eventCount'] == 4
        assert payload['summary']['environmentEventCount'] == 3
        business = next(event for event in payload['events'] if not event['suspectedEnvironment'])
        assert business['items'][0]['caseId'] == cases['业务D']['id']
        # 事件级批量重跑：只重跑该事件内的结果。
        # 先造一个「全部通过」的旧任务再发起 retry：retry 会生成排队中的新任务，
        # 若后造 run，claim_run 会按 FIFO 拿到 retry 产生的排队任务。
        passed_run_id = _fabricate_run(store, [cases['接口A']], {cases['接口A']['id']: {'status': 'passed'}})
        retry = client.post('/api/runs/%s/retry' % run_id, json={'resultIds': business['items'][0]['resultId'] and [business['items'][0]['resultId']]})
        assert retry.status_code == 200, retry.text
        rerun = retry.json()
        assert rerun['caseIds'] == [cases['业务D']['id']]
        assert rerun['name'].endswith('(retry)')
        # 选择项不是失败结果时明确拒绝，不静默扩大范围。
        bad = client.post('/api/runs/%s/retry' % passed_run_id, json={'resultIds': ['no-such']})
        assert bad.status_code == 400 and '不是失败项' in bad.json()['detail']
        # 未结束任务返回 409。
        queued = store.create_run({'name': '排队中', 'caseIds': [], 'scenarioIds': [], 'environmentId': 'env-x',
                                   'parallel': 1, 'retries': 0, 'failFast': False,
                                   'snapshot': {'cases': [], 'scenarios': [], 'environment': {}, 'collections': {}}})
        busy = client.get('/api/runs/%s/attribution' % queued['id'])
        assert busy.status_code == 409


def test_environment_failures_do_not_mark_cases_flaky(tmp_path):
    """环境类失败与契约漂移一致：翻转计入 contractFlips 而不计入 flips。"""
    app, client = _app(tmp_path)
    with client:
        store = app.state.store
        system = client.post('/api/systems', json={'name': '稳定性系统', 'code': 'stab'}).json()
        env_case = client.post('/api/cases', json={
            'title': '环境抖动用例', 'systemId': system['id'], 'automation': 'http',
            'request': {'method': 'GET', 'url': 'http://x/api/env'}}).json()
        flaky_case = client.post('/api/cases', json={
            'title': '业务反复用例', 'systemId': system['id'], 'automation': 'http',
            'request': {'method': 'GET', 'url': 'http://x/api/biz'}}).json()
        env_error = {'error': ENV_ERROR, 'request': {'url': 'http://x/api/env'}}
        business_fail = {'assertions': [{'name': 'status', 'passed': False, 'message': '期望 200，实际 400'}],
                         'response': {'status': 200}, 'request': {'url': 'http://x/api/biz'}}
        for round_no in range(4):
            outcomes = {env_case['id']: {} if round_no % 2 == 0 else env_error,
                        flaky_case['id']: {} if round_no % 2 == 1 else business_fail}
            for case in (env_case, flaky_case):
                outcomes.setdefault(case['id'], {})['status'] = 'passed'
            outcomes[env_case['id']]['status'] = 'passed' if round_no % 2 == 0 else 'error'
            outcomes[flaky_case['id']]['status'] = 'passed' if round_no % 2 == 1 else 'failed'
            _fabricate_run(store, [env_case, flaky_case], outcomes)
        stability = client.get('/api/cases/stability').json()
        env_item = stability['items'][env_case['id']]
        assert env_item['flaky'] is False and env_item['flips'] == 0
        assert env_item.get('contractFlips') == 3
        biz_item = stability['items'][flaky_case['id']]
        assert biz_item['flaky'] is True and biz_item['flips'] == 3
        assert 'contractFlips' not in biz_item
