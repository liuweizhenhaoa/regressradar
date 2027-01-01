"""异步轮询断言（eventually）：时间窗内按间隔重发请求，直到子断言全部通过或超时。"""
import asyncio
import socket
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config
from backend.examples import demo_async_order


def test_demo_async_order_pure():
    """内置异步演示接口：单号编码创建时间，3 秒后由 PROCESSING 变 SUCCESS。"""
    now = int(time.time())
    assert demo_async_order('DA%d' % now)[1]['data']['status'] == 'PROCESSING'
    assert demo_async_order('DA%d' % (now - 100))[1]['data']['status'] == 'SUCCESS'
    assert demo_async_order('DABC123')[0] == 404
    assert demo_async_order('bad')[0] == 404


def test_eventually_input_validation(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    client = TestClient(app, base_url='http://127.0.0.1')
    with client:
        system = client.post('/api/systems', json={'name': 's', 'code': 'poll'}).json()
        base = {'title': 't', 'systemId': system['id'], 'automation': 'http',
                'request': {'method': 'GET', 'url': '{{baseUrl}}/x'}}
        # 轮询断言缺子断言。
        bad = client.post('/api/cases', json={**base, 'assertions': [
            {'type': 'eventually', 'poll': {'maxSeconds': 5, 'intervalSeconds': 1}}]})
        assert bad.status_code == 422
        assert '轮询断言必须包含 1-20 条子断言' in bad.json()['detail'][0]['msg']
        # 轮询窗口超上限（300 秒）。
        bad = client.post('/api/cases', json={**base, 'assertions': [
            {'type': 'eventually', 'poll': {'maxSeconds': 301, 'intervalSeconds': 1},
             'assertions': [{'type': 'status', 'expected': 200}]}]})
        assert bad.status_code == 422
        # 嵌套 eventually 明确拒绝。
        bad = client.post('/api/cases', json={**base, 'assertions': [
            {'type': 'eventually', 'poll': {'maxSeconds': 5, 'intervalSeconds': 1},
             'assertions': [{'type': 'eventually', 'poll': {'maxSeconds': 5, 'intervalSeconds': 1},
                             'assertions': [{'type': 'status', 'expected': 200}]}]}]})
        assert bad.status_code == 422
        assert '不支持嵌套轮询断言' in bad.json()['detail'][0]['msg']
        # eventually 本身不能带 expected。
        bad = client.post('/api/cases', json={**base, 'assertions': [
            {'type': 'eventually', 'expected': 'x', 'poll': {'maxSeconds': 5, 'intervalSeconds': 1},
             'assertions': [{'type': 'status', 'expected': 200}]}]})
        assert bad.status_code == 422
        # 非浏览器执行才允许 eventually；eventually 请求了 browser 执行时被拒绝。
        bad = client.post('/api/cases', json={'title': 't', 'systemId': system['id'], 'automation': 'browser',
                                              'browserSteps': [{'action': 'goto', 'value': '/'}],
                                              'assertions': [
            {'type': 'eventually', 'poll': {'maxSeconds': 5, 'intervalSeconds': 1},
             'assertions': [{'type': 'status', 'expected': 200}]}]})
        assert bad.status_code == 422
        assert '仅支持 HTTP' in bad.json()['detail'][0]['msg']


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


def _execute(client, app, payload):
    from backend.worker import execute_run
    run = client.post('/api/runs', json=payload).json()
    store = app.state.store
    claimed = store.claim_run('eventually-test')
    assert claimed and claimed['id'] == run['id'], claimed
    asyncio.run(execute_run(store, claimed))
    return client.get('/api/runs/%s' % run['id']).json()


def test_eventually_settles_and_passes(tmp_path):
    """轮询窗口内 PROCESSING → SUCCESS：轮询条目聚合通过，attempts 反映真实次数。"""
    app, server, thread, port = _server(tmp_path)
    try:
        client = TestClient(app, base_url='http://127.0.0.1:%d' % port)
        with client:
            loaded = client.post('/api/examples/demo').json()
            finished = _execute(client, app, {
                'name': '轮询通过', 'environmentId': loaded['environmentId'],
                'caseIds': [loaded['caseIds'][4]], 'scenarioIds': []})
            case_id = loaded['caseIds'][4]
            result = next(item for item in finished['results'] if item['caseId'] == case_id)
            assert result['status'] == 'passed', result
            entry = next(item for item in result['assertions'] if item['name'].startswith('eventually:'))
            assert entry['passed'] is True
            assert entry['attempts'] >= 3, entry
            assert '第 %s 次尝试通过' % entry['attempts'] == entry['actual']
            assert result['poll'] == {'attempts': entry['attempts'], 'maxSeconds': 10, 'intervalSeconds': 1}
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_eventually_times_out_with_last_response_summary(tmp_path):
    """超时：按最后一次实际响应产出失败摘要，消息可读。"""
    app, server, thread, port = _server(tmp_path)
    try:
        client = TestClient(app, base_url='http://127.0.0.1:%d' % port)
        with client:
            loaded = client.post('/api/examples/demo').json()
            case = client.get('/api/cases/%s' % loaded['caseIds'][4]).json()
            case = dict(case, assertions=[
                {'type': 'status', 'expected': 200},
                {'type': 'eventually', 'poll': {'maxSeconds': 3, 'intervalSeconds': 1},
                 'assertions': [{'type': 'json', 'path': 'data.status', 'op': 'eq', 'expected': 'NEVER'}]},
            ])
            updated = client.put('/api/cases/%s' % case['id'], json=case)
            assert updated.status_code == 200, updated.text
            finished = _execute(client, app, {
                'name': '轮询超时', 'environmentId': loaded['environmentId'],
                'caseIds': [case['id']], 'scenarioIds': []})
            result = finished['results'][0]
            assert result['status'] == 'failed', result
            entry = next(item for item in result['assertions'] if item['name'].startswith('eventually:'))
            assert entry['passed'] is False
            assert entry['attempts'] >= 3
            assert '轮询 3 秒（%s 次）仍未满足' % entry['attempts'] in entry['message']
            assert "期望 'NEVER'" in entry['message']
            assert entry['actual'] == '最后一次响应 HTTP 200'
            assert result['poll']['attempts'] == entry['attempts']
    finally:
        server.should_exit = True
        thread.join(timeout=5)
