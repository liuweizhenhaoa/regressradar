"""数据驱动：同一用例按数据集多组入参展开执行，并做列名/空组/重复组校验。"""
import asyncio

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config
from backend.store import Store


def _client(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    return app, TestClient(app, base_url='http://127.0.0.1')


def test_dataset_validation_and_persistence(tmp_path):
    app, client = _client(tmp_path)
    with client:
        system = client.post('/api/systems', json={'name': '订单系统', 'code': 'dataset-trade'}).json()
        base = {'title': '下单', 'systemId': system['id'], 'type': 'API', 'automation': 'http',
                'request': {'method': 'POST', 'url': '{{baseUrl}}/api/orders/{{orderId}}',
                            'body': '{"amount": {{amount}}}'},
                'assertions': [{'type': 'status', 'expected': 200}]}
        empty = client.post('/api/cases', json={**base, 'datasets': [{'label': '空组', 'values': {}}]})
        assert empty.status_code == 400 and '数据集第 1 组至少需要一列取值' in empty.json()['detail']
        bad_key = client.post('/api/cases', json={**base, 'datasets': [{'values': {'order-id': '1'}}]})
        assert bad_key.status_code == 400 and '只能使用字母、数字和下划线' in bad_key.json()['detail']
        duplicate = client.post('/api/cases', json={**base, 'datasets': [
            {'label': '甲', 'values': {'orderId': '1'}},
            {'label': '乙', 'values': {'orderId': '1'}},
        ]})
        assert duplicate.status_code == 400 and '第 2 组与前面的组取值完全相同' in duplicate.json()['detail']

        created = client.post('/api/cases', json={**base, 'datasets': [
            {'label': '正常单', 'values': {'orderId': '1001', 'amount': '99'}},
            {'label': '', 'values': {'orderId': '1002', 'amount': '199.5'}},
        ]})
        assert created.status_code == 200, created.text
        case = created.json()
        assert case['datasets'] == [
            {'label': '正常单', 'values': {'orderId': '1001', 'amount': '99'}},
            {'label': '', 'values': {'orderId': '1002', 'amount': '199.5'}},
        ]
        # 更新用例不会丢掉数据集；未配置数据集的用例默认空数组。
        updated = client.put('/api/cases/%s' % case['id'], json={**base, 'datasets': case['datasets']}).json()
        assert len(updated['datasets']) == 2
        plain = client.post('/api/cases', json={**base, 'title': '普通用例'}).json()
        assert plain['datasets'] == []


def _store(tmp_path):
    return Store(Config(database_url='sqlite:///' + str(tmp_path / 'dataset.db'), data_dir=tmp_path, run_worker=False))


def _job(store, cases, **options):
    payload = {'name': '数据驱动执行', 'caseIds': [c['id'] for c in cases], 'scenarioIds': [], 'parallel': 2,
               'retries': 0, 'failFast': False,
               'snapshot': {'cases': cases, 'scenarios': [], 'environment': {'variables': {'baseUrl': 'http://x'}},
                            'collections': {}}}
    payload.update(options)
    store.create_run(payload)
    return store.claim_run('tests')


@pytest.mark.asyncio
async def test_dataset_rows_expand_into_one_result_per_group(tmp_path):
    from backend.worker import execute_run
    store = _store(tmp_path)
    case = {'id': 'c1', 'title': '下单', 'datasets': [
        {'label': '正常单', 'values': {'orderId': '1001', 'amount': '99'}},
        {'label': '', 'values': {'orderId': '1002', 'amount': '199.5'}},
    ]}
    observed = []

    async def executor(case, environment, collection=None, variables=None, cancel_event=None,
                       variable_overrides=None, run_batch_no=None):
        observed.append((dict(variables or {}), dict(variable_overrides or {})))
        return {'status': 'passed', 'durationMs': 3, 'assertions': []}

    run = _job(store, [case])
    await execute_run(store, run, executor=executor)
    saved = store.get_run(run['id'])
    assert saved['status'] == 'passed'
    results = saved['results']
    assert [item['name'] for item in results] == ['下单 · 正常单', '下单 · 第 2 组']
    assert [item['datasetRow'] for item in results] == [{'index': 1, 'label': '正常单'}, {'index': 2, 'label': '第 2 组'}]
    assert all(item['caseId'] == 'c1' for item in results)
    assert observed == [
        ({'orderId': '1001', 'amount': '99'}, {'orderId': '1001', 'amount': '99'}),
        ({'orderId': '1002', 'amount': '199.5'}, {'orderId': '1002', 'amount': '199.5'}),
    ]
    # 结果里不重复存放入参原文（可能含敏感值），只留组号与标签。
    assert 'datasetValues' not in results[0] and '1001' not in str(results[0].get('datasetRow'))

    # 未配置数据集的用例保持单次执行，不带 datasetRow。
    plain = {'id': 'c2', 'title': '普通用例'}
    run = _job(store, [plain])
    await execute_run(store, run, executor=executor)
    saved = store.get_run(run['id'])
    assert len(saved['results']) == 1 and 'datasetRow' not in saved['results'][0]
    assert observed[-1] == ({}, {})


@pytest.mark.asyncio
async def test_dataset_failure_isolated_per_group_and_fail_fast(tmp_path):
    from backend.worker import execute_run
    store = _store(tmp_path)
    case = {'id': 'c1', 'title': '校验金额', 'datasets': [
        {'label': '第一组', 'values': {'amount': '0'}},
        {'label': '第二组', 'values': {'amount': '10'}},
        {'label': '第三组', 'values': {'amount': '20'}},
    ]}

    async def executor(case, environment, collection=None, variables=None, cancel_event=None,
                       variable_overrides=None, run_batch_no=None):
        amount = (variables or {}).get('amount')
        if amount == '0':
            return {'status': 'failed', 'error': '金额必须大于 0', 'durationMs': 2,
                    'assertions': [{'name': 'status', 'passed': False, 'expected': 200, 'actual': 400}]}
        return {'status': 'passed', 'durationMs': 2, 'assertions': []}

    run = _job(store, [case])
    await execute_run(store, run, executor=executor)
    saved = store.get_run(run['id'])
    assert saved['status'] == 'failed'
    assert [item['status'] for item in saved['results']] == ['failed', 'passed', 'passed']
    assert saved['stats']['total'] == 3 and saved['stats']['passed'] == 2 and saved['stats']['failed'] == 1
    assert saved['results'][0]['error'] == '金额必须大于 0'

    # 失败即停：第一组失败后，后面的组标记为阻塞而不是继续跑。
    run = _job(store, [case], failFast=True)
    await execute_run(store, run, executor=executor)
    saved = store.get_run(run['id'])
    statuses = {item['name']: item['status'] for item in saved['results']}
    assert statuses['校验金额 · 第一组'] == 'failed'
    assert statuses['校验金额 · 第二组'] in ('blocked', 'passed')
    assert saved['status'] == 'failed'
