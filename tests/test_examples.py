"""示例项目一键配置：内置演示接口、示例资产落库、套件真实执行（数据驱动 + 场景回查）。"""
import asyncio
import socket
import threading
import time

import uvicorn
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config
from backend.examples import create_demo_order, demo_order


def test_demo_order_endpoints_pure():
    status, body = demo_order('1001')
    assert status == 200 and body['code'] == 0 and body['data']['status'] == 'PAID'
    status, body = demo_order('9999')
    assert status == 404 and body['code'] == 40400 and body['data'] is None
    status, body = demo_order('DABC123')
    assert status == 200 and body['data']['status'] == 'CREATED'
    status, body = create_demo_order({'sku': 'SKU-1', 'quantity': 2})
    assert status == 201 and body['data']['id'].startswith('D') and body['data']['status'] == 'CREATED'
    assert create_demo_order({'sku': '', 'quantity': 2})[0] == 400
    assert create_demo_order({'sku': 'SKU-1', 'quantity': 0})[0] == 400
    assert create_demo_order({'sku': 'SKU-1', 'quantity': True})[0] == 400
    assert create_demo_order(None)[0] == 400


def test_demo_project_loads_and_is_idempotent(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    client = TestClient(app, base_url='http://127.0.0.1')
    with client:
        loaded = client.post('/api/examples/demo')
        assert loaded.status_code == 200, loaded.text
        result = loaded.json()
        assert result['counts'] == {'modules': 2, 'cases': 8, 'scenarios': 1, 'suites': 1, 'environments': 1}
        assert result['environmentBaseUrl'] == 'http://127.0.0.1:8765'
        again = client.post('/api/examples/demo')
        assert again.status_code == 409 and '已存在' in again.json()['detail']
        bootstrap = client.get('/api/bootstrap').json()
        system = next(item for item in bootstrap['systems'] if item['code'] == 'demo-mall')
        assert system['name'] == '示例 · 商城订单'
        cases = [item for item in bootstrap['cases'] if item['systemId'] == system['id']]
        assert len(cases) == 8 and all(item['tags'] == ['示例'] for item in cases)
        assert any(item['title'].endswith('数据库落库断言') for item in cases)
        assert {item['requirementKey'] for item in cases} == {'REQ-DEMO-001', 'REQ-DEMO-002'}
        env_public = client.get('/api/environments/%s' % result['environmentId']).json()
        assert 'sqlite:///' not in str(env_public) and 'db.demo' in str(env_public)
        dataset_case = next(item for item in cases if '按入参展开' in item['title'])
        assert [row['label'] for row in dataset_case['datasets']] == ['普通订单', '大额订单']
        assert dataset_case['datasets'][0]['values'] == {'orderId': '1001'}
        suite = bootstrap['suites'][0]
        assert suite['name'] == '示例 · 下单冒烟' and suite['purpose'] == 'smoke'
        assert len(suite['caseIds']) == 3 and len(suite['scenarioIds']) == 1
        assert suite['schedule'] == {'enabled': False, 'intervalMinutes': 60}
        scenario = bootstrap['scenarios'][0]
        assert scenario['name'] == '下单并回查' and len(scenario['steps']) == 2
        assert scenario['steps'][0]['extract'] == [{'name': 'orderId', 'path': '$.data.id'}]
        assert scenario['steps'][1]['variables'] == {}
        # 演示接口本身可被直接调用（示例用例的目标）。
        assert client.get('/api/demo/orders/1001').json()['data']['status'] == 'PAID'
        assert client.get('/api/demo/orders/9999').status_code == 404
        assert client.post('/api/demo/orders', json={'sku': 'SKU-DEMO', 'quantity': 2}).status_code == 201
        assert client.get('/api/demo/orders/bad%20id').status_code in (400, 404)


def _free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def test_demo_suite_runs_green_against_builtin_demo_api(tmp_path):
    """在真实监听端口上执行示例套件：数据驱动两组入参 + 异常用例 + 场景回查全部通过。"""
    from backend.worker import execute_run
    port = _free_port()
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False, port=port))
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started, '示例项目测试服务未能启动'
    try:
        client = TestClient(app, base_url='http://127.0.0.1:%d' % port)
        with client:
            loaded = client.post('/api/examples/demo').json()
            assert loaded['environmentBaseUrl'] == 'http://127.0.0.1:%d' % port
            run = client.post('/api/suites/%s/run' % loaded['suiteId']).json()
            assert run['name'] == '冒烟集 · 示例 · 下单冒烟'
            store = app.state.store
            claimed = store.claim_run('examples-test')
            assert claimed['id'] == run['id']
            asyncio.run(execute_run(store, claimed))
            finished = client.get('/api/runs/%s' % run['id']).json()
            assert finished['status'] == 'passed', finished.get('results')
            results = finished['results']
            names = [item['name'] for item in results]
            assert '查询订单（按入参展开） · 普通订单' in names
            assert '查询订单（按入参展开） · 大额订单' in names
            assert '查询不存在的订单' in names and '创建订单' in names and '下单并回查' in names
            dataset_results = [item for item in results if item.get('datasetRow')]
            assert len(dataset_results) == 2 and all(item['status'] == 'passed' for item in dataset_results)
            assert [item['datasetRow']['index'] for item in dataset_results] == [1, 2]
            scenario = next(item for item in results if item.get('scenarioId'))
            assert scenario['status'] == 'passed'
            assert [step['status'] for step in scenario['steps']] == ['passed', 'passed']
            extracted = [step.get('variables', {}) for step in scenario['steps']]
            assert any(str(item.get('orderId') or '').startswith('D') for item in extracted), extracted
            assert finished['stats'] == {'total': 5, 'passed': 5, 'failed': 0, 'blocked': 0, 'skipped': 0}
    finally:
        server.should_exit = True
        thread.join(timeout=5)
