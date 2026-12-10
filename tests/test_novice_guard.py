"""新手防线：能力路径 URL 拦截、缺失变量中文指路、AI 失败分类、执行报错中文化。"""
import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config


def _system(client):
    system = client.post('/api/systems', json={'name': '商城', 'code': 'shop'}).json()
    domain = client.post('/api/domains', json={'name': '核心域', 'systemId': system['id']}).json()
    return system, domain


def test_capability_paths_reject_urls_but_allow_code_paths(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        system, domain = _system(client)
        for bad in ('http://127.0.0.1:8766/orders', 'https://example.com/orders', 'ftp://host/path'):
            response = client.post('/api/modules', json={'name': '下单', 'systemId': system['id'],
                                                         'domainId': domain['id'], 'paths': [bad]})
            assert response.status_code == 422, response.text
            assert '代码路径' in json.dumps(response.json(), ensure_ascii=False)
        ok = client.post('/api/modules', json={'name': '下单', 'systemId': system['id'], 'domainId': domain['id'],
                                               'paths': ['services/orders/create.py', 'src/orders/', 'orders.py', 'src/**']})
        assert ok.status_code in (200, 201), ok.text
        update = client.put('/api/modules/' + ok.json()['id'],
                            json={'name': '下单', 'systemId': system['id'], 'domainId': domain['id'],
                                  'paths': ['http://x/y'], 'dependencies': []})
        assert update.status_code == 422


def _single_run(tmp_path, consumer_url, source=True):
    from backend.worker import execute_run
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        system, _ = _system(client)
        if source:
            client.post('/api/cases', json={'title': '创建订单', 'systemId': system['id'], 'automation': 'http',
                                            'request': {'method': 'POST', 'url': '/orders'},
                                            'assertions': [{'type': 'status', 'expected': 201}],
                                            'extract': [{'name': 'orderId', 'path': 'data.id'}]})
        consumer = client.post('/api/cases', json={'title': '查询订单状态', 'systemId': system['id'], 'automation': 'http',
                                                   'request': {'url': consumer_url},
                                                   'assertions': [{'type': 'status', 'expected': 200}]}).json()
        env = client.post('/api/environments', json={'name': '练习环境', 'baseUrl': 'http://127.0.0.1:9'}).json()
        run = client.post('/api/runs', json={'name': '单跑查询', 'environmentId': env['id'],
                                             'caseIds': [consumer['id']]}).json()
        return client.app.state.store, run, execute_run


def test_missing_variable_points_to_extracting_case_and_options(tmp_path):
    store, run, execute_run = _single_run(tmp_path, '/orders/{{orderId}}')

    async def executor(case, environment, **kwargs):
        return {'status': 'error', 'error': 'Missing variable: orderId', 'durationMs': 1,
                'assertions': [], 'variables': {}}

    asyncio.run(execute_run(store, store.claim_run('novice'), executor=executor))
    error = store.get_run(run['id'])['results'][0]['error']
    assert 'orderId' in error and '创建订单' in error
    assert '场景' in error and '环境' in error
    assert 'Missing variable' not in error


def test_missing_variable_without_source_gives_configuration_guidance(tmp_path):
    store, run, execute_run = _single_run(tmp_path, '/orders/{{mystery}}', source=False)

    async def executor(case, environment, **kwargs):
        return {'status': 'error', 'error': 'Missing variable: mystery', 'durationMs': 1,
                'assertions': [{'name': 'json: data.x', 'passed': False, 'error': 'Missing variable: mystery'}],
                'variables': {}}

    asyncio.run(execute_run(store, store.claim_run('novice'), executor=executor))
    result = store.get_run(run['id'])['results'][0]
    assert 'mystery' in result['error'] and '环境' in result['error']
    assert 'Missing variable' not in result['error']
    assert 'Missing variable' not in result['assertions'][0]['error']
    assert 'mystery' in result['assertions'][0]['error']


def test_worker_keeps_unrelated_error_text(tmp_path):
    store, run, execute_run = _single_run(tmp_path, '/orders')

    async def executor(case, environment, **kwargs):
        return {'status': 'error', 'error': 'script broke', 'durationMs': 1, 'assertions': [], 'variables': {}}

    asyncio.run(execute_run(store, store.claim_run('novice'), executor=executor))
    assert store.get_run(run['id'])['results'][0]['error'] == 'script broke'


def test_ai_failures_are_classified_in_chinese():
    from backend.analysis import AnalysisError, analyze
    change = {'id': 'c', 'title': 't', 'modules': [], 'diff': ''}
    settings = {'enabled': True, 'baseUrl': 'https://llm.test/v1', 'model': 'm', 'apiKey': 'k'}

    async def expect(part, transport=None, override=None):
        async with httpx.AsyncClient(transport=transport) as client:
            with pytest.raises(AnalysisError) as exc:
                await analyze(change, [], [], [], override or settings, client=client)
        assert part in str(exc.value), str(exc.value)

    def connect_error(request):
        raise httpx.ConnectError('refused', request=request)

    def read_timeout(request):
        raise httpx.ReadTimeout('slow', request=request)

    asyncio.run(expect('连接', httpx.MockTransport(connect_error)))
    asyncio.run(expect('超时', httpx.MockTransport(read_timeout)))
    asyncio.run(expect('鉴权', httpx.MockTransport(lambda r: httpx.Response(401))))
    asyncio.run(expect('HTTP 503', httpx.MockTransport(lambda r: httpx.Response(503))))
    asyncio.run(expect('JSON', httpx.MockTransport(lambda r: httpx.Response(200, text='not json'))))
    asyncio.run(expect('有效的分析结果', httpx.MockTransport(
        lambda r: httpx.Response(200, json={'choices': [{'message': {'content': '{}'}}]}))))
    asyncio.run(expect('配置不完整', httpx.MockTransport(lambda r: httpx.Response(200)),
                       override={'enabled': True, 'baseUrl': '', 'model': '', 'apiKey': ''}))


def test_assertion_failure_message_is_chinese():
    from backend.runner import _assert_response
    result = {'status': 'passed', 'assertions': [], 'logs': [],
              'response': {'status': 201, 'body': '{}'}}
    _assert_response(result, [{'type': 'status', 'expected': 200}], {})
    assert result['status'] == 'failed'
    assert result['assertions'][0]['error'] == '期望 200，实际 201'


def test_default_assertion_message_is_chinese_and_keeps_2xx_marker():
    from backend.runner import _assert_response
    result = {'status': 'passed', 'assertions': [], 'logs': [],
              'response': {'status': 500, 'body': '{}'}}
    _assert_response(result, [], {})
    assert '2xx' in result['assertions'][0]['name']
    assert '500' in result['assertions'][0]['error']
    assert 'HTTP status was' not in result['assertions'][0]['error']


@pytest.mark.asyncio
async def test_blocked_configuration_errors_are_chinese():
    from backend.runner import execute_case
    result = await execute_case({'type': 'API', 'automation': 'http', 'request': {'url': ''}}, {})
    assert result['status'] == 'blocked'
    assert 'URL 未配置' in result['error']
    manual = await execute_case({'type': 'MANUAL', 'automation': 'manual'}, {})
    assert manual['status'] == 'blocked'
    assert '不能自动执行' in manual['error']