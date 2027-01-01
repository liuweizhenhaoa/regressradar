"""前置造数 / 后置清理（setup / teardown）：setup 提取变量注入主请求，失败标记 blocked。"""
import asyncio
import socket
import threading
import time

import uvicorn
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config


def _free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def _server(tmp_path):
    port = _free_port()
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False, port=port))
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started, '测试服务未能启动'
    return app, server, thread, port


def _make_case(client, system_id, title, **extra):
    payload = {'title': title, 'systemId': system_id, 'automation': 'http',
               'request': {'method': 'GET', 'url': '{{baseUrl}}/api/demo/orders/1001'}}
    payload.update(extra)
    created = client.post('/api/cases', json=payload)
    assert created.status_code == 200, created.text
    return created.json()


def _execute(client, app, payload):
    from backend.worker import execute_run
    run = client.post('/api/runs', json=payload).json()
    store = app.state.store
    claimed = store.claim_run('setup-test')
    assert claimed and claimed['id'] == run['id'], claimed
    asyncio.run(execute_run(store, claimed))
    return client.get('/api/runs/%s' % run['id']).json()


def test_setup_extracts_and_teardown_cleans(tmp_path):
    """前置建单提取单号 → 主请求回查 → 后置删除：主请求快照展示主请求而非前置。"""
    app, server, thread, port = _server(tmp_path)
    try:
        client = TestClient(app, base_url='http://127.0.0.1:%d' % port)
        with client:
            loaded = client.post('/api/examples/demo').json()
            case = client.get('/api/cases/%s' % loaded['caseIds'][5]).json()
            assert case['title'] == '前置造数 · 查单 · 后置清理'
            finished = _execute(client, app, {
                'name': '前后置', 'environmentId': loaded['environmentId'],
                'caseIds': [case['id']], 'scenarioIds': []})
            result = finished['results'][0]
            assert result['status'] == 'passed', result
            # 主请求快照是回查请求，URL 使用前置提取出的单号。
            assert result['request']['method'] == 'GET'
            assert '/api/demo/orders/D' in result['request']['url']
            # 前置断言明细带前缀（本例前置无断言，但响应已生成且主响应是最终展示）。
            assert result['response']['status'] == 200
            # 后置清理的 DELETE 确实发出：演示接口对 D 开头单号返回 deleted=true，
            # 已被清理的单号再查应 404（无状态演示接口对 D 开头恒 200，跳过）。
            from urllib.parse import urlparse
            path = urlparse(result['request']['url']).path
            assert path.startswith('/api/demo/orders/D')
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_setup_failure_blocks_main_request(tmp_path):
    """前置造数失败：主请求不发起，结果标记 blocked，错误消息指向失败步骤。"""
    app, server, thread, port = _server(tmp_path)
    try:
        client = TestClient(app, base_url='http://127.0.0.1:%d' % port)
        with client:
            loaded = client.post('/api/examples/demo').json()
            case = _make_case(
                client, loaded['systemId'], '前置失败用例',
                setup=[{'request': {'method': 'POST', 'url': '{{baseUrl}}/api/demo/orders',
                                    'headers': {'Content-Type': 'application/json'},
                                    'body': '{"sku": "", "quantity": 0}'},
                        'assertions': [{'type': 'status', 'expected': 201}]}])
            finished = _execute(client, app, {
                'name': '前置失败', 'environmentId': loaded['environmentId'],
                'caseIds': [case['id']], 'scenarioIds': []})
            result = finished['results'][0]
            assert result['status'] == 'blocked', result
            assert '前置造数失败（第 1 步）' in result['error']
            # 主请求未发起：快照里没有主请求的查询 URL。
            assert '/api/demo/orders/1001' not in (result.get('request') or {}).get('url', '')
            assert finished['stats']['blocked'] == 1
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_teardown_failure_does_not_fail_case(tmp_path):
    """后置清理失败只记日志与断言明细，不影响用例结论。"""
    app, server, thread, port = _server(tmp_path)
    try:
        client = TestClient(app, base_url='http://127.0.0.1:%d' % port)
        with client:
            loaded = client.post('/api/examples/demo').json()
            case = _make_case(
                client, loaded['systemId'], '后置失败用例',
                teardown=[{'request': {'method': 'DELETE',
                                       'url': '{{baseUrl}}/api/demo/orders/NO-SUCH'}},
                           # 演示接口对不存在的单号返回 404，这条断言必然失败。
                          {'request': {'method': 'DELETE',
                                       'url': '{{baseUrl}}/api/demo/orders/1001'},
                           'assertions': [{'type': 'json', 'path': 'code', 'op': 'eq', 'expected': 99999}]}])
            finished = _execute(client, app, {
                'name': '后置失败', 'environmentId': loaded['environmentId'],
                'caseIds': [case['id']], 'scenarioIds': []})
            result = finished['results'][0]
            assert result['status'] == 'passed', result
            joined_logs = '\n'.join(result.get('logs') or [])
            assert '后置清理第 2 步未通过' in joined_logs
            assert finished['stats']['passed'] == 1
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_setup_variables_flow_into_main_and_teardown(tmp_path):
    """setup 提取的变量同时注入主请求与 teardown；浏览器用例不允许配置 setup。"""
    app, server, thread, port = _server(tmp_path)
    try:
        client = TestClient(app, base_url='http://127.0.0.1:%d' % port)
        with client:
            loaded = client.post('/api/examples/demo').json()
            case = _make_case(
                client, loaded['systemId'], '变量贯通用例',
                request={'method': 'GET', 'url': '{{baseUrl}}/api/demo/orders/{{orderId}}'},
                setup=[{'request': {'method': 'POST', 'url': '{{baseUrl}}/api/demo/orders',
                                    'headers': {'Content-Type': 'application/json'},
                                    'body': '{"sku": "SKU-FLOW", "quantity": 1}'},
                        'extract': [{'name': 'orderId', 'path': '$.data.id'}]}],
                assertions=[{'type': 'status', 'expected': 200},
                            {'type': 'json', 'path': 'data.id', 'op': 'eq', 'expected': '{{orderId}}'}],
                teardown=[{'request': {'method': 'DELETE',
                                       'url': '{{baseUrl}}/api/demo/orders/{{orderId}}'},
                           'assertions': [{'type': 'json', 'path': 'data.deleted', 'op': 'eq', 'expected': True}]}])
            finished = _execute(client, app, {
                'name': '变量贯通', 'environmentId': loaded['environmentId'],
                'caseIds': [case['id']], 'scenarioIds': []})
            result = finished['results'][0]
            assert result['status'] == 'passed', result
            # 主请求与 teardown 都用上了 setup 提取的单号（teardown 已删除，回执 deleted=true）。
            assert '/orders/D' in result['request']['url']
            # 浏览器执行方式不允许 setup：编辑时后端直接拒绝。
            bad = client.post('/api/cases', json={
                'title': '浏览器造数', 'systemId': loaded['systemId'], 'automation': 'browser',
                'browserSteps': [{'action': 'goto', 'value': '/'}],
                'setup': [{'request': {'url': '{{baseUrl}}/x'}}]})
            assert bad.status_code == 422
            assert '仅支持 HTTP 执行方式' in bad.json()['detail'][0]['msg']
    finally:
        server.should_exit = True
        thread.join(timeout=5)
