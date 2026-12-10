"""Postman 导入 → 能力映射：文件夹映射/创建能力，无文件夹归入以 collection 命名的能力。"""
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config


def _collection(name='Checkout', items=None):
    return {'info': {'name': name, 'schema': 'https://schema.getpostman.com/json/collection/v2.1.0/collection.json'},
            'item': items if items is not None else [
                {'name': 'Get', 'request': {'method': 'GET', 'url': 'https://example.test/cart'}},
                {'name': 'Buy', 'request': {'method': 'POST', 'url': 'https://example.test/buy'}},
            ]}


def _foldered():
    return _collection(items=[
        {'name': 'Cart', 'item': [
            {'name': 'Get', 'request': {'method': 'GET', 'url': 'https://example.test/cart'}},
            {'name': 'Nested', 'item': [
                {'name': 'Buy', 'request': {'method': 'POST', 'url': 'https://example.test/buy'}},
            ]},
        ]},
        {'name': 'Pay', 'item': [
            {'name': 'Charge', 'request': {'method': 'POST', 'url': 'https://example.test/charge'}},
        ]},
    ])


def _import(client, system_id, collection, module_id=None):
    payload = {'collection': collection, 'systemId': system_id}
    if module_id:
        payload['moduleId'] = module_id
    response = client.post('/api/import/postman', json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def test_flat_collection_maps_to_collection_named_capability(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': '订单', 'code': 'orders'}).json()
        result = _import(client, system['id'], _collection(name='交易主链路'))
        modules = client.get('/api/modules').json()
        assert [m['name'] for m in modules] == ['交易主链路']
        capability = modules[0]
        assert capability['systemId'] == system['id']
        domains = client.get('/api/domains').json()
        assert capability['domainId'] == next(d['id'] for d in domains if d['systemId'] == system['id'])
        assert all(c.get('moduleId') == capability['id'] for c in result['cases'])


def test_folder_collection_maps_capabilities_per_leaf_folder(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': '订单', 'code': 'orders'}).json()
        result = _import(client, system['id'], _foldered())
        modules = {m['name']: m for m in client.get('/api/modules').json()}
        assert sorted(modules) == ['Cart', 'Nested', 'Pay']
        by_title = {c['title']: c for c in result['cases']}
        assert by_title['Get']['moduleId'] == modules['Cart']['id']
        assert by_title['Buy']['moduleId'] == modules['Nested']['id']
        assert by_title['Charge']['moduleId'] == modules['Pay']['id']
        domains = client.get('/api/domains').json()
        default = next(d['id'] for d in domains if d['systemId'] == system['id'])
        assert all(m['domainId'] == default for m in modules.values())


def test_reimport_same_system_is_skipped_and_capabilities_unchanged(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': '订单', 'code': 'orders'}).json()
        first = _import(client, system['id'], _foldered())
        second = client.post('/api/import/postman', json={'collection': _foldered(), 'systemId': system['id']})
        assert second.status_code == 409, second.text
        modules = client.get('/api/modules').json()
        assert len(modules) == 3
        assert {c['moduleId'] for c in first['cases']} == {m['id'] for m in modules}
        assert len(client.get('/api/cases').json()) == len(first['cases'])


def test_existing_capability_name_is_reused(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': '订单', 'code': 'orders'}).json()
        extra_domain = client.post('/api/domains', json={'name': '交易域', 'systemId': system['id']}).json()
        existing = client.post('/api/modules', json={'name': 'Cart', 'systemId': system['id'],
                                                     'domainId': extra_domain['id']}).json()
        result = _import(client, system['id'], _foldered())
        by_title = {c['title']: c for c in result['cases']}
        assert by_title['Get']['moduleId'] == existing['id']
        modules = client.get('/api/modules').json()
        assert len(modules) == 3
        assert client.get('/api/modules/' + existing['id']).json()['domainId'] == extra_domain['id']


def test_explicit_module_id_is_preserved(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': '订单', 'code': 'orders'}).json()
        chosen = client.post('/api/modules', json={'name': '指定能力', 'systemId': system['id']}).json()
        result = _import(client, system['id'], _foldered(), module_id=chosen['id'])
        assert all(c['moduleId'] == chosen['id'] for c in result['cases'])
        assert [m['name'] for m in client.get('/api/modules').json()] == ['指定能力']


def _duplicate_capabilities(client, system_id, name='Cart'):
    modules = []
    for domain_name in ('交易域', '支付域'):
        domain = client.post('/api/domains', json={'name': domain_name, 'systemId': system_id})
        assert domain.status_code == 200, domain.text
        module = client.post('/api/modules', json={'name': name, 'systemId': system_id,
                                                   'domainId': domain.json()['id']})
        assert module.status_code == 200, module.text
        modules.append(module.json())
    return modules


def _import_assets(store):
    return {kind: store.list(kind) for kind in (
        'systems', 'domains', 'modules', 'collections', 'cases', 'scenarios', 'environments')}


@pytest.mark.parametrize('reverse_modules', [False, True])
def test_ambiguous_capability_name_rejected_before_any_write(tmp_path, monkeypatch, reverse_modules):
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': '订单', 'code': 'orders'}).json()
        _duplicate_capabilities(client, system['id'])
        store = client.app.state.store
        original_list = store.list

        def ordered_list(kind):
            values = original_list(kind)
            return values[::-1] if kind == 'modules' and reverse_modules else values

        monkeypatch.setattr(store, 'list', ordered_list)
        before = _import_assets(store)
        put = Mock(wraps=store.put)
        monkeypatch.setattr(store, 'put', put)
        response = client.post('/api/import/postman', json={'systemId': system['id'],
                                                           'collection': _collection(name='Cart')})
        assert response.status_code == 400, response.text
        detail = response.json()['detail']
        assert 'Cart' in detail and '同名' in detail
        assert '明确选择' in detail and '能力' in detail and 'moduleId' in detail
        put.assert_not_called()
        assert _import_assets(store) == before


def test_later_ambiguous_leaf_preflights_before_creating_earlier_missing_capability(tmp_path, monkeypatch):
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': '订单', 'code': 'orders'}).json()
        _duplicate_capabilities(client, system['id'], name='Nested')
        # Existing imported assets and an environment must survive a rejected import unchanged.
        _import(client, system['id'], _collection(name='Existing'))
        client.post('/api/environments', json={'name': 'Existing environment'})
        store = client.app.state.store
        before = _import_assets(store)
        put = Mock(wraps=store.put)
        monkeypatch.setattr(store, 'put', put)
        response = client.post('/api/import/postman', json={
            'systemId': system['id'], 'collection': _foldered(),
            'environment': {'name': 'New environment', 'values': [{'key': 'region', 'value': 'test'}]},
        })
        put.assert_not_called()
        assert response.status_code == 400, response.text
        assert 'Nested' in response.json()['detail']
        assert _import_assets(store) == before


@pytest.mark.parametrize('chosen_index', [0, 1])
def test_explicit_module_id_bypasses_ambiguous_auto_mapping(tmp_path, chosen_index):
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': '订单', 'code': 'orders'}).json()
        modules = _duplicate_capabilities(client, system['id'])
        before = client.app.state.store.list('modules')
        chosen = modules[chosen_index]
        result = _import(client, system['id'], _foldered(), module_id=chosen['id'])
        assert all(case['moduleId'] == chosen['id'] for case in result['cases'])
        assert client.app.state.store.list('modules') == before


def test_explicit_module_id_from_other_system_is_rejected_without_writes(tmp_path, monkeypatch):
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': '订单', 'code': 'orders'}).json()
        other = client.post('/api/systems', json={'name': '其他', 'code': 'other'}).json()
        _duplicate_capabilities(client, system['id'])
        chosen = client.post('/api/modules', json={'name': 'Cart', 'systemId': other['id']}).json()
        store = client.app.state.store
        before = _import_assets(store)
        put = Mock(wraps=store.put)
        monkeypatch.setattr(store, 'put', put)
        response = client.post('/api/import/postman', json={'systemId': system['id'], 'moduleId': chosen['id'],
                                                           'collection': _foldered()})
        assert response.status_code == 400, response.text
        assert 'selected system' in response.json()['detail']
        put.assert_not_called()
        assert _import_assets(store) == before


@pytest.mark.parametrize('duplicates_in_other_system', [False, True])
def test_unrelated_duplicates_do_not_block_unique_or_missing_names(tmp_path, duplicates_in_other_system):
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': '订单', 'code': 'orders'}).json()
        if duplicates_in_other_system:
            other = client.post('/api/systems', json={'name': '其他', 'code': 'other'}).json()
            _duplicate_capabilities(client, other['id'])
        else:
            _duplicate_capabilities(client, system['id'], name='Unused')
        existing = client.post('/api/modules', json={'name': 'Cart', 'systemId': system['id']}).json()
        before = client.app.state.store.list('modules')
        result = _import(client, system['id'], _foldered())
        by_title = {case['title']: case for case in result['cases']}
        assert by_title['Get']['moduleId'] == existing['id']
        modules = client.app.state.store.list('modules')
        assert all(module in modules for module in before)
        created = [module for module in modules if module not in before]
        assert {module['name'] for module in created} == {'Nested', 'Pay'}
        assert all(module['systemId'] == system['id'] for module in created)
        assert {by_title['Buy']['moduleId'], by_title['Charge']['moduleId']} == {module['id'] for module in created}


def test_duplicate_collection_guard_precedes_ambiguous_mapping_without_writes(tmp_path, monkeypatch):
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': '订单', 'code': 'orders'}).json()
        _import(client, system['id'], _collection(name='Cart'))
        _duplicate_capabilities(client, system['id'])
        store = client.app.state.store
        before = _import_assets(store)
        put = Mock(wraps=store.put)
        monkeypatch.setattr(store, 'put', put)
        response = client.post('/api/import/postman', json={'systemId': system['id'],
                                                           'collection': _collection(name='Cart')})
        assert response.status_code == 409, response.text
        put.assert_not_called()
        assert _import_assets(store) == before
