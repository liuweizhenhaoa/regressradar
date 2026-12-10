"""环境按系统绑定：可选归属 + 回归范围跨系统误选防护。"""
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config


def _case(client, system_id, title='查询健康'):
    return client.post('/api/cases', json={'title': title, 'systemId': system_id, 'type': 'API',
                                           'automation': 'http', 'request': {'method': 'GET', 'url': '/health'},
                                           'assertions': [{'type': 'status', 'expected': 200}]}).json()


def test_environment_system_is_optional_and_editable(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': '订单', 'code': 'orders'}).json()
        shared = client.post('/api/environments', json={'name': '共享 staging'}).json()
        assert shared.get('systemId') is None
        bound = client.post('/api/environments', json={'name': '订单专用', 'systemId': system['id']}).json()
        assert bound['systemId'] == system['id']
        moved = client.put('/api/environments/' + bound['id'], json={'name': '订单专用', 'systemId': None}).json()
        assert moved.get('systemId') is None
        assert client.post('/api/environments', json={'name': '坏归属', 'systemId': 'missing'}).status_code == 400


def test_run_rejects_environment_bound_to_foreign_system(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        orders = client.post('/api/systems', json={'name': '订单', 'code': 'orders'}).json()
        payments = client.post('/api/systems', json={'name': '支付', 'code': 'pay'}).json()
        case = _case(client, orders['id'])
        foreign = client.post('/api/environments', json={'name': '支付专用', 'systemId': payments['id']}).json()
        response = client.post('/api/runs', json={'name': '误选环境', 'environmentId': foreign['id'], 'caseIds': [case['id']]})
        assert response.status_code == 400
        assert '支付' in response.json()['detail'] and '共享' in response.json()['detail']
        shared = client.post('/api/environments', json={'name': '共享 staging'}).json()
        assert client.post('/api/runs', json={'name': '共享可用', 'environmentId': shared['id'],
                                             'caseIds': [case['id']]}).status_code in (200, 201)


def test_run_accepts_environment_bound_to_scope_system(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        orders = client.post('/api/systems', json={'name': '订单', 'code': 'orders'}).json()
        case = _case(client, orders['id'])
        bound = client.post('/api/environments', json={'name': '订单专用', 'systemId': orders['id']}).json()
        assert client.post('/api/runs', json={'name': '本系统环境', 'environmentId': bound['id'],
                                             'caseIds': [case['id']]}).status_code in (200, 201)


def test_scenario_without_system_derives_scope_from_step_cases(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        orders = client.post('/api/systems', json={'name': '订单', 'code': 'orders'}).json()
        payments = client.post('/api/systems', json={'name': '支付', 'code': 'pay'}).json()
        case = _case(client, orders['id'])
        scenario = client.post('/api/scenarios', json={'name': '下单链路', 'steps': [{'caseId': case['id']}]}).json()
        assert scenario.get('systemId') is None
        bound = client.post('/api/environments', json={'name': '订单专用', 'systemId': orders['id']}).json()
        foreign = client.post('/api/environments', json={'name': '支付专用', 'systemId': payments['id']}).json()
        assert client.post('/api/runs', json={'name': '场景本系统', 'environmentId': bound['id'],
                                             'scenarioIds': [scenario['id']]}).status_code in (200, 201)
        assert client.post('/api/runs', json={'name': '场景跨系统', 'environmentId': foreign['id'],
                                             'scenarioIds': [scenario['id']]}).status_code == 400