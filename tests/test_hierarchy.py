"""系统 → 域 → 能力 → 分支用例 hierarchy contracts."""
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config
from backend.store import Store


def test_legacy_workspace_gains_default_domain_and_backfills_capabilities(tmp_path):
    config = Config(data_dir=tmp_path, run_worker=False)
    store = Store(config)
    system = store.put('systems', {'name': '交易系统', 'code': 'shop', 'owner': '', 'description': '', 'dependencies': []})
    module = store.put('modules', {'name': '下单', 'systemId': system['id'], 'paths': ['src/orders/'], 'dependencies': []})
    store.close()
    with TestClient(create_app(config), base_url='http://127.0.0.1') as client:
        domains = client.get('/api/domains').json()
        assert len(domains) == 1 and domains[0]['systemId'] == system['id']
        migrated = client.get('/api/modules/' + module['id']).json()
        assert migrated['domainId'] == domains[0]['id']
        assert client.get('/api/bootstrap').json()['domains'] == domains


def test_system_creation_seeds_domain_and_capability_defaults_to_it(tmp_path):
    config = Config(data_dir=tmp_path, run_worker=False)
    with TestClient(create_app(config), base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': '支付系统', 'code': 'pay'}).json()
        domains = client.get('/api/domains').json()
        assert [d['systemId'] for d in domains] == [system['id']]
        module = client.post('/api/modules', json={'name': '退款', 'systemId': system['id']}).json()
        assert module['domainId'] == domains[0]['id']
        second = client.post('/api/domains', json={'name': '营销域', 'systemId': system['id']}).json()
        moved = client.put('/api/modules/' + module['id'], json={'name': '退款', 'systemId': system['id'], 'domainId': second['id']}).json()
        assert moved['domainId'] == second['id']
        assert client.delete('/api/domains/' + domains[0]['id']).status_code == 200
        assert client.delete('/api/domains/' + second['id']).status_code == 409
        assert client.delete('/api/systems/' + system['id']).status_code == 409


def test_capability_domain_must_match_system(tmp_path):
    config = Config(data_dir=tmp_path, run_worker=False)
    with TestClient(create_app(config), base_url='http://127.0.0.1') as client:
        first = client.post('/api/systems', json={'name': '甲', 'code': 'a'}).json()
        second = client.post('/api/systems', json={'name': '乙', 'code': 'b'}).json()
        foreign_domain = next(d for d in client.get('/api/domains').json() if d['systemId'] == second['id'])
        response = client.post('/api/modules', json={'name': '跨域能力', 'systemId': first['id'], 'domainId': foreign_domain['id']})
        assert response.status_code == 400
        domain = client.post('/api/domains', json={'name': '交易域', 'systemId': first['id']}).json()
        assert client.post('/api/modules', json={'name': '下单', 'systemId': first['id'], 'domainId': domain['id']}).status_code == 200


def test_csv_accepts_capability_and_legacy_module_headers(tmp_path):
    config = Config(data_dir=tmp_path, run_worker=False)
    with TestClient(create_app(config), base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': '商城', 'code': 'shop'}).json()
        module = client.post('/api/modules', json={'name': '订单', 'systemId': system['id']}).json()
        for header in ('能力', '模块', 'capability'):
            text = '标题,%s,类型,优先级\n查询订单,%s,API,P1\n' % (header, module['name'])
            response = client.post('/api/import/cases', json={'systemId': system['id'], 'text': text})
            assert response.status_code == 200, response.text
            assert response.json()['count'] == 1
        cases = client.get('/api/cases').json()
        assert len(cases) == 3 and all(c['moduleId'] == module['id'] for c in cases)