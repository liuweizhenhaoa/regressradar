"""Regression tests for the public API's credential and host boundaries."""
import asyncio
import json
import sys
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import _redact, _secret_values, create_app
from backend.config import Config
from test_api import client, post, setup_data
from test_postman import collection


MASK = '[REDACTED]'


@pytest.mark.parametrize('authorization', ['Bearer {{token}}', 'Bearer{{token}}'])
def test_safe_references_survive_public_reads_and_case_rename(client, authorization):
    system, _, _, _ = setup_data(client)
    request = {'url': '/login', 'headers': {'Authorization': authorization},
               'body': json.dumps({'password': '{{password}}'})}
    case = post(client, 'cases', {'title': 'Login', 'systemId': system['id'], 'request': request})
    assert case['request']['headers'] == request['headers']
    assert json.loads(case['request']['body']) == json.loads(request['body'])
    response = client.put('/api/cases/' + case['id'], json=dict(case, title='Renamed'))
    assert response.status_code == 200, response.text
    assert client.app.state.store.get('cases', case['id'])['request'] == case['request']


def test_masked_case_credentials_retain_replace_delete_and_edit_json(client):
    system, _, _, _ = setup_data(client)
    case = post(client, 'cases', {'title': 'Login', 'systemId': system['id'], 'request': {
        'url': '/login', 'headers': {'Authorization': 'Bearer literal-header-private'},
        'body': json.dumps({'username': 'old', 'password': 'literal-body-private'})}})
    assert case['request']['headers']['Authorization'] == MASK
    body = json.loads(case['request']['body'])
    assert body['password'] == MASK
    body['username'] = 'new'
    case['request']['body'] = json.dumps(body)
    response = client.put('/api/cases/' + case['id'], json=dict(case, title='Renamed'))
    assert response.status_code == 200, response.text
    saved = client.app.state.store.get('cases', case['id'])
    assert saved['request']['headers']['Authorization'] == 'Bearer literal-header-private'
    assert json.loads(saved['request']['body']) == {'username': 'new', 'password': 'literal-body-private'}
    # Omitted credential-bearing roots retain; supplied JSON objects are replacements.
    assert client.put('/api/cases/' + case['id'], json={'title': 'Again', 'systemId': system['id']}).status_code == 200
    assert client.app.state.store.get('cases', case['id'])['request'] == saved['request']
    case['request']['headers']['Authorization'] = 'Bearer {{token}}'
    case['request']['body'] = json.dumps({'username': 'new'})
    assert client.put('/api/cases/' + case['id'], json=case).status_code == 200
    saved = client.app.state.store.get('cases', case['id'])
    assert saved['request']['headers']['Authorization'] == 'Bearer {{token}}'
    assert 'password' not in json.loads(saved['request']['body'])
    case['request']['headers'] = {}
    assert client.put('/api/cases/' + case['id'], json=case).status_code == 200
    assert client.app.state.store.get('cases', case['id'])['request']['headers'] == {}


def test_scenario_variables_roundtrip_and_delete(client):
    _, _, _, case = setup_data(client)
    scenario = post(client, 'scenarios', {'name': 'Login', 'steps': [{'caseId': case['id'], 'variables': {
        'password': 'scenario-private', 'token': '{{token}}'}}]})
    assert scenario['steps'][0]['variables'] == {'password': MASK, 'token': '{{token}}'}
    assert client.put('/api/scenarios/' + scenario['id'], json=dict(scenario, name='Renamed')).status_code == 200
    saved = client.app.state.store.get('scenarios', scenario['id'])
    assert saved['steps'][0]['variables']['password'] == 'scenario-private'
    del scenario['steps'][0]['variables']['password']
    assert client.put('/api/scenarios/' + scenario['id'], json=scenario).status_code == 200
    assert client.app.state.store.get('scenarios', scenario['id'])['steps'][0]['variables'] == {'token': '{{token}}'}


def test_masks_without_matching_original_are_rejected(client):
    system, _, _, case = setup_data(client)
    response = client.post('/api/cases', json={'title': 'Invalid', 'systemId': system['id'],
                                             'request': {'headers': {'Authorization': MASK}}})
    assert response.status_code == 400
    case['request']['headers']['Authorization'] = MASK
    assert client.put('/api/cases/' + case['id'], json=case).status_code == 400
    assert not client.app.state.store.get('cases', case['id'])['request']['headers']


@pytest.mark.parametrize('selector,marker', [('input[type=password]', {}), ('input[type="PASSWORD"]', {}),
                                             ('#password', {}), ('#opaque-field', {'sensitive': True})])
def test_browser_password_fills_require_secret_references(client, selector, marker):
    system, _, _, _ = setup_data(client)
    payload = {'title': 'Browser login', 'systemId': system['id'], 'automation': 'browser',
               'browserSteps': [{'action': 'fill', 'selector': selector, 'value': 'browser-private', **marker}]}
    response = client.post('/api/cases', json=payload)
    assert response.status_code == 422
    assert 'browser-private' not in response.text
    assert '{{secret}} reference' in response.text
    payload['browserSteps'][0]['value'] = MASK
    assert client.post('/api/cases', json=payload).status_code == 400
    payload['browserSteps'][0]['value'] = '{{password}}'
    case = post(client, 'cases', payload)
    assert case['browserSteps'][0]['value'] == '{{password}}'
    assert case['browserSteps'][0].get('sensitive', False) == marker.get('sensitive', False)


@pytest.mark.parametrize('step', [
    {'action': 'fill', 'selector': 'input[type=password]', 'value': 'legacy-browser-private'},
    {'action': 'fill', 'selector': '#opaque', 'sensitive': True, 'value': 'legacy-browser-private'},
])
def test_legacy_browser_literals_are_redacted_from_reads_and_logs(client, step):
    _, _, env, case = setup_data(client)
    store = client.app.state.store
    private_case = store.get('cases', case['id'])
    private_case['browserSteps'] = [step]
    store.put('cases', private_case)
    run = post(client, 'runs', {'name': 'Legacy', 'environmentId': env['id'], 'caseIds': [case['id']]})
    internal = store.claim_run('test-worker')
    internal.update(status='failed', logs=['failed with legacy-browser-private'])
    assert store.update_run(internal)
    for path in ('/api/cases', '/api/bootstrap', '/api/runs', '/api/runs/' + run['id'],
                 '/api/runs/' + run['id'] + '/report?format=json'):
        assert 'legacy-browser-private' not in client.get(path).text
    public_case = client.get('/api/cases/' + case['id']).json()
    assert public_case['browserSteps'][0]['value'] == MASK
    assert client.put('/api/cases/' + case['id'], json=dict(public_case, title='Renamed')).status_code == 200
    assert store.get('cases', case['id'])['browserSteps'][0]['value'] == 'legacy-browser-private'


def test_browser_reference_uses_write_only_environment_secret_and_safe_logs(client):
    system, _, _, _ = setup_data(client)
    env = post(client, 'environments', {'name': 'Login', 'secrets': {'login': 'resolved-browser-private'}})
    case = post(client, 'cases', {'title': 'Browser', 'systemId': system['id'], 'automation': 'browser',
                                'browserSteps': [{'action': 'fill', 'selector': 'input[type=password]', 'value': '{{login}}'}]})
    run = post(client, 'runs', {'name': 'Browser', 'environmentId': env['id'], 'caseIds': [case['id']]})
    internal = client.app.state.store.claim_run('test-worker')
    assert internal['snapshot']['cases'][0]['browserSteps'][0]['value'] == '{{login}}'
    internal.update(status='failed', logs=['resolved-browser-private'])
    assert client.app.state.store.update_run(internal)
    assert 'resolved-browser-private' not in client.get('/api/runs/' + run['id']).text
    assert 'resolved-browser-private' not in client.get('/api/bootstrap').text


@pytest.mark.parametrize('literal', [False, True])
def test_postman_auth_collects_credentials_not_metadata(client, literal):
    system, module, _, _ = setup_data(client)
    source = collection()
    if literal:
        source['auth']['bearer'][0]['value'] = 'collection-private'
    expected = {'collection-private'} if literal else set()
    assert _secret_values(source) == expected
    public = _redact(source, expected)
    assert public['auth']['type'] == 'bearer'
    assert public['auth']['bearer'][0] == {'key': 'token', 'type': 'string', 'value': MASK if literal else '{{token}}'}
    post(client, 'import/postman', {'collection': source, 'systemId': system['id']})
    case = post(client, 'cases', {'id': 'token-case', 'title': 'token string bearer',
                                'systemId': system['id'], 'moduleId': module['id']})
    assert case['id'] == 'token-case' and case['title'] == 'token string bearer'
    change = post(client, 'changes', {'title': 'Auth', 'modules': [module['id']]})
    result = post(client, 'analyze', {'changeId': change['id']})
    assert 'token-case' in [item['caseId'] for item in result['recommendations']]
    assert 'collection-private' not in client.get('/api/bootstrap').text
    if literal:
        env = post(client, 'environments', {'name': 'Auth logs'})
        run = post(client, 'runs', {'name': 'Auth', 'environmentId': env['id'], 'caseIds': [case['id']]})
        internal = client.app.state.store.claim_run('test-worker')
        internal.update(status='failed', logs=['collection-private'])
        assert client.app.state.store.update_run(internal)
        assert 'collection-private' not in client.get('/api/runs/' + run['id']).text


@pytest.mark.parametrize('auth,expected', [
    ({'type': 'basic', 'basic': [{'key': 'username', 'value': 'private-user', 'type': 'string'},
                                {'key': 'password', 'value': 'private-pass', 'type': 'string'}]},
     {'private-user', 'private-pass'}),
    ({'type': 'apikey', 'apikey': [{'key': 'key', 'value': 'X-API-Key', 'type': 'string'},
                                  {'key': 'value', 'value': 'private-api-key', 'type': 'string'},
                                  {'key': 'in', 'value': 'header', 'type': 'string'}]}, {'private-api-key'}),
    ({'type': 'bearer', 'bearer': {'token': 'private-v20'}}, {'private-v20'}),
])
def test_other_postman_auth_shapes_do_not_collect_metadata(auth, expected):
    assert _secret_values({'auth': auth}) == expected
    public = _redact({'auth': auth}, expected)['auth']
    assert public['type'] == auth['type']
    assert not any(secret in json.dumps(public) for secret in expected)


def test_auth_descriptor_detection_does_not_bypass_body_redaction():
    body = {'type': 'bearer', 'password': 'body-with-type-private'}
    assert _secret_values({'body': json.dumps(body)}) == {'body-with-type-private'}
    public = _redact({'body': json.dumps(body)}, set())
    assert json.loads(public['body']) == {'type': 'bearer', 'password': MASK}


def test_request_json_snapshot_is_data_not_a_private_run_snapshot():
    value = {'request': {'body': json.dumps({'snapshot': {'password': 'body-private'}})}}
    public = _redact(value, {'body-private'})
    assert json.loads(public['request']['body']) == {'snapshot': {'password': MASK}}


def test_extra_sensitive_auth_attributes_are_still_private():
    auth = {'auth': {'type': 'oauth2', 'oauth2': [{'key': 'refresh_token', 'value': 'refresh-private', 'type': 'string'}]}}
    assert _secret_values(auth) == {'refresh-private'}
    assert _redact(auth, set())['auth']['oauth2'][0]['value'] == MASK


def test_reordered_masked_scenario_steps_do_not_copy_another_steps_secret(client):
    system, _, _, case = setup_data(client)
    other = post(client, 'cases', {'title': 'Other', 'systemId': system['id']})
    scenario = post(client, 'scenarios', {'name': 'Two steps', 'steps': [
        {'caseId': case['id'], 'variables': {'password': 'first-private'}},
        {'caseId': other['id'], 'variables': {'password': 'second-private'}}]})
    scenario['steps'].reverse()
    assert client.put('/api/scenarios/' + scenario['id'], json=scenario).status_code == 400
    assert client.app.state.store.get('scenarios', scenario['id'])['steps'][0]['variables']['password'] == 'first-private'


def test_masks_are_rejected_by_imports_and_settings_without_an_original(client):
    system, _, _, _ = setup_data(client)
    source = collection()
    source['auth']['bearer'][0]['value'] = MASK
    assert client.post('/api/import/postman', json={'systemId': system['id'], 'collection': source}).status_code == 400
    row = {'title': 'Masked', 'request': {'url': '/login', 'headers': {'Authorization': MASK}}}
    assert client.post('/api/import/cases', json={'systemId': system['id'], 'text': json.dumps([row])}).status_code == 400
    assert client.put('/api/settings', json={'ai': {'apiKey': MASK}}).status_code == 400
    assert client.post('/api/environments', json={'name': 'Masked', 'secrets': {'password': MASK}}).status_code == 400


def test_environment_variables_and_write_only_secrets_have_safe_mask_semantics(client):
    env = post(client, 'environments', {'name': 'Legacy', 'variables': {'password': 'variable-private'},
                                       'secrets': {'pin': 'pin-private'}})
    assert env['variables']['password'] == MASK and 'secrets' not in env
    env['secrets'] = {'pin': MASK}
    assert client.put('/api/environments/' + env['id'], json=dict(env, name='Renamed')).status_code == 200
    saved = client.app.state.store.get('environments', env['id'])
    assert saved['variables']['password'] == 'variable-private' and saved['secrets']['pin'] == 'pin-private'
    env['variables'] = {}
    env['deleteSecretKeys'] = ['pin']
    assert client.put('/api/environments/' + env['id'], json=env).status_code == 200
    saved = client.app.state.store.get('environments', env['id'])
    assert saved['variables'] == saved['secrets'] == {}


def test_environment_secret_key_names_are_not_rewritten_as_values(client):
    env = post(client, 'environments', {'name': 'Same spelling', 'secrets': {'TOKEN': 'TOKEN'}})
    assert env['secretKeys'] == ['TOKEN']


VISIBLE_BASE_URL = 'http://127.0.0.1:1/visible'
PRIVATE_BASE_URL = 'http://127.0.0.1:2/private-target'


@pytest.fixture
def reserved_base_url_assets(client):
    system = post(client, 'systems', {'name': 'Local', 'code': 'LOCAL'})
    environment = post(client, 'environments', {'name': 'Local', 'baseUrl': VISIBLE_BASE_URL,
                                                'secrets': {'token': 'ordinary-private'}})
    case = post(client, 'cases', {'title': 'Local request', 'systemId': system['id'],
                                 'automation': 'http', 'request': {'url': '/health'}})
    return environment, case


@pytest.fixture
def reserved_base_url_transports(monkeypatch):
    """Tripwires prevent HTTP, browser or Newman from performing any real I/O."""
    from backend import runner
    calls = []

    def forbidden_transport(*args, **kwargs):
        calls.append('transport started')
        raise AssertionError('Network/process boundary reached')

    monkeypatch.setattr('httpx.AsyncClient', forbidden_transport)
    monkeypatch.setitem(sys.modules, 'playwright.async_api',
                        SimpleNamespace(async_playwright=forbidden_transport, expect=forbidden_transport))
    monkeypatch.setattr(runner.shutil, 'which', lambda name: '/stub/node')
    monkeypatch.setattr(runner.asyncio, 'create_subprocess_exec', forbidden_transport)
    return calls


@pytest.mark.parametrize('value', [PRIVATE_BASE_URL, '', '{{other}}'])
@pytest.mark.parametrize('method', ['create', 'update'])
def test_reserved_base_url_secret_rejected_without_leaking_values(client, method, value):
    path = '/api/environments'
    store = client.app.state.store
    before = store.list('environments')
    if method == 'update':
        environment = post(client, 'environments', {'name': 'Local', 'baseUrl': VISIBLE_BASE_URL})
        path += '/' + environment['id']
        before = store.list('environments')
    payload = {'name': 'Conflict', 'baseUrl': VISIBLE_BASE_URL,
               'secrets': {'baseUrl': value, 'other': 'other-private-value'}}
    response = (client.post if method == 'create' else client.put)(path, json=payload)
    assert response.status_code == 422
    assert 'baseUrl' in response.text
    assert PRIVATE_BASE_URL not in response.text and 'other-private-value' not in response.text
    assert '{{other}}' not in response.text
    assert store.list('environments') == before


@pytest.mark.parametrize('secrets', [None, {}, {'token': 'replacement-private'}])
def test_reserved_base_url_legacy_merge_rejected(client, reserved_base_url_assets, secrets):
    environment, _ = reserved_base_url_assets
    store = client.app.state.store
    legacy = store.get('environments', environment['id'])
    legacy['secrets']['baseUrl'] = PRIVATE_BASE_URL
    legacy = store.put('environments', legacy)
    response = client.put('/api/environments/' + environment['id'], json={
        'name': 'Rename must not hide conflict', 'baseUrl': VISIBLE_BASE_URL, 'secrets': secrets})
    assert response.status_code == 400
    assert 'baseUrl' in response.text and PRIVATE_BASE_URL not in response.text
    assert 'ordinary-private' not in response.text and 'replacement-private' not in response.text
    assert store.get('environments', environment['id']) == legacy


def test_reserved_base_url_legacy_can_be_repaired_by_deleting_key(client, reserved_base_url_assets):
    environment, case = reserved_base_url_assets
    store = client.app.state.store
    legacy = store.get('environments', environment['id'])
    legacy['secrets']['baseUrl'] = PRIVATE_BASE_URL
    store.put('environments', legacy)
    response = client.put('/api/environments/' + environment['id'], json={
        'name': 'Repaired', 'baseUrl': VISIBLE_BASE_URL, 'deleteSecretKeys': ['baseUrl'],
        'secrets': {'second': 'second-private'}})
    assert response.status_code == 200, response.text
    assert PRIVATE_BASE_URL not in response.text
    assert set(response.json()['secretKeys']) == {'token', 'second'}
    saved = store.get('environments', environment['id'])
    assert saved['baseUrl'] == VISIBLE_BASE_URL
    assert saved['secrets'] == {'token': 'ordinary-private', 'second': 'second-private'}
    assert post(client, 'runs', {'name': 'Repaired run', 'environmentId': environment['id'],
                                 'caseIds': [case['id']]})['status'] == 'queued'


@pytest.mark.parametrize('scenario', [False, True])
def test_reserved_base_url_legacy_environment_cannot_create_run(client, reserved_base_url_assets, scenario):
    environment, case = reserved_base_url_assets
    store = client.app.state.store
    legacy = store.get('environments', environment['id'])
    legacy['secrets']['baseUrl'] = PRIVATE_BASE_URL
    store.put('environments', legacy)
    selection = {'caseIds': [case['id']]}
    if scenario:
        flow = post(client, 'scenarios', {'name': 'Local flow', 'steps': [{'caseId': case['id']}]})
        selection = {'scenarioIds': [flow['id']]}
    response = client.post('/api/runs', json={'name': 'Conflict', 'environmentId': environment['id'], **selection})
    assert response.status_code == 400
    assert 'baseUrl' in response.text and PRIVATE_BASE_URL not in response.text
    assert 'ordinary-private' not in response.text
    assert store.list_runs() == []


@pytest.mark.parametrize('automation', ['http', 'browser', 'postman'])
@pytest.mark.parametrize('scenario', [False, True])
def test_reserved_base_url_legacy_snapshot_blocks_before_transport(
        client, reserved_base_url_assets, reserved_base_url_transports, automation, scenario):
    from backend.worker import execute_run
    environment, case = reserved_base_url_assets
    store = client.app.state.store
    selection = {'caseIds': [case['id']]}
    if scenario:
        flow = post(client, 'scenarios', {'name': 'Local flow', 'steps': [
            {'caseId': case['id'], 'variables': {'baseUrl': VISIBLE_BASE_URL}}]})
        selection = {'scenarioIds': [flow['id']]}
    created = post(client, 'runs', {'name': 'Old snapshot', 'environmentId': environment['id'],
                                     'retries': 1, **selection})
    run = store.claim_run('reserved-base-url-test')
    # Only the immutable historical snapshot is corrupt; the live environment is valid.
    run['snapshot']['environment']['secrets']['baseUrl'] = PRIVATE_BASE_URL
    definition = run['snapshot']['cases'][0]
    definition.update(automation=automation, browserSteps=[{'action': 'goto', 'value': '/health'}],
                      collectionId='old-collection', itemId='old-item')
    run['snapshot']['collections']['old-collection'] = {'info': {'name': 'Old'}, 'item': [
        {'id': 'old-item', 'name': 'Local', 'request': {'method': 'GET', 'url': '{{baseUrl}}/health'}}]}
    assert store.update_run(run)
    completed = asyncio.run(execute_run(store, run))
    entry = completed['results'][0]
    if scenario:
        entry = entry['steps'][0]
    assert entry['status'] == 'blocked', entry
    assert 'baseUrl' in entry['error']
    assert len(entry['attempts']) == 1
    assert 'request' not in entry and 'response' not in entry and 'browserSteps' not in entry
    assert reserved_base_url_transports == []
    evidence = json.dumps({'results': completed['results'], 'logs': completed['logs']})
    assert PRIVATE_BASE_URL not in evidence and 'ordinary-private' not in evidence
    for path in ('/api/bootstrap', '/api/runs', '/api/runs/' + created['id'],
                 '/api/runs/' + created['id'] + '/report?format=json'):
        response = client.get(path)
        assert response.status_code == 200
        assert PRIVATE_BASE_URL not in response.text and 'ordinary-private' not in response.text


@pytest.mark.parametrize('value', [PRIVATE_BASE_URL, ''])
def test_reserved_base_url_scope_raises_blocked_even_with_runtime_override(value):
    from backend.runner import Blocked, _scope
    with pytest.raises(Blocked, match='baseUrl') as error:
        _scope({'baseUrl': VISIBLE_BASE_URL, 'secrets': {'baseUrl': value}}, {'baseUrl': VISIBLE_BASE_URL})
    assert PRIVATE_BASE_URL not in str(error.value)


@pytest.mark.parametrize('key', ['BaseUrl', 'baseurl', 'BASEURL'])
def test_reserved_base_url_is_case_sensitive_and_other_precedence_unchanged(client, key):
    from backend.runner import _scope
    environment = post(client, 'environments', {'name': 'Valid', 'baseUrl': VISIBLE_BASE_URL,
        'variables': {'choice': 'variable', 'baseUrl': 'http://127.0.0.1:3/variable'},
        'secrets': {'choice': 'secret', key: 'case-sensitive-private'}})
    saved = client.app.state.store.get('environments', environment['id'])
    assert _scope(saved, {}) == {'baseUrl': VISIBLE_BASE_URL, 'choice': 'secret', key: 'case-sensitive-private'}
    assert _scope(saved, {'baseUrl': 'http://127.0.0.1:4/scenario', 'choice': 'scenario'}) == {
        'baseUrl': 'http://127.0.0.1:4/scenario', 'choice': 'scenario', key: 'case-sensitive-private'}
    assert _scope({'variables': saved['variables']}, {})['baseUrl'] == 'http://127.0.0.1:3/variable'


@pytest.mark.parametrize('kind', ['default', 'secret'])
def test_reserved_base_url_postman_import_cannot_bypass_environment_validation(client, kind):
    system = post(client, 'systems', {'name': 'Local', 'code': 'LOCAL'})
    store = client.app.state.store
    kinds = ('collections', 'cases', 'scenarios', 'environments', 'modules')
    before = {name: store.list(name) for name in kinds}
    response = client.post('/api/import/postman', json={'systemId': system['id'], 'collection': collection(),
        'environment': {'name': 'Imported local', 'values': [
            {'key': 'baseUrl', 'value': VISIBLE_BASE_URL, 'type': kind},
            {'key': 'token', 'value': 'import-private', 'type': 'secret'}]}})
    if kind == 'secret':
        assert response.status_code == 400
        assert VISIBLE_BASE_URL not in response.text and 'import-private' not in response.text
        assert {name: store.list(name) for name in kinds} == before
    else:
        assert response.status_code == 200, response.text
        environment, = store.list('environments')
        assert environment['baseUrl'] == VISIBLE_BASE_URL
        assert environment['variables']['baseUrl'] == VISIBLE_BASE_URL
        assert environment['secrets'] == {'token': 'import-private'}


def test_identifier_fields_are_not_mutated_even_when_a_secret_overlaps():
    value = {'id': 'token-case', 'systemId': 'token-system', 'caseIds': ['token-case'],
             'recommendations': [{'caseId': 'token-case', 'reason': 'exposed token'}],
             'request': {'body': '{"id":"token"}'}}
    safe = _redact(value, {'token'})
    assert safe['id'] == 'token-case' and safe['systemId'] == 'token-system'
    assert safe['caseIds'] == ['token-case']
    assert safe['recommendations'][0] == {'caseId': 'token-case', 'reason': 'exposed ' + MASK}
    assert json.loads(safe['request']['body'])['id'] == MASK


@pytest.mark.parametrize('host', ['attacker.test', 'localhost.attacker.test', 'testserver', '127.0.0.1.attacker.test'])
def test_matching_attacker_host_origin_rejected_for_reads_and_writes(client, host):
    headers = {'Host': host, 'Origin': 'http://' + host}
    assert client.get('/api/bootstrap', headers=headers).status_code == 400
    assert client.post('/api/systems', headers=headers, json={'name': 'Attack', 'code': 'ATTACK'}).status_code == 400
    assert client.get('/api/health', headers={'Host': host}).status_code == 400
    assert client.get('/api/systems').json() == []


@pytest.mark.parametrize('host', ['localhost', '127.0.0.1', '[::1]', '127.0.0.1:8765'])
def test_loopback_hosts_remain_usable(client, host):
    assert client.get('/api/health', headers={'Host': host}).status_code == 200
    assert client.post('/api/systems', headers={'Host': host, 'Origin': 'http://' + host},
                       json={'name': 'Local', 'code': 'LOCAL'}).status_code == 200


def test_standalone_host_allowlist_is_explicit_and_local_cannot_expand_it(tmp_path, monkeypatch):
    monkeypatch.setenv('RADAR_ALLOWED_HOSTS', 'radar.example.test, 127.0.0.1, ::1')
    monkeypatch.setenv('RADAR_MODE', 'standalone')
    config = Config.from_env()
    assert config.allowed_hosts == ('radar.example.test', '127.0.0.1', '::1')
    config.data_dir = tmp_path
    config.database_url = 'sqlite:///' + str(tmp_path / 'host.sqlite')
    config.run_worker = False
    with TestClient(create_app(config), base_url='http://radar.example.test') as instance:
        assert instance.get('/api/health').status_code == 200
        assert instance.get('/api/health', headers={'Host': 'attacker.test'}).status_code == 400
        assert instance.post('/api/systems', headers={'Origin': 'http://radar.example.test'},
                             json={'name': 'Allowed', 'code': 'ALLOWED'}).status_code == 200
        assert instance.post('/api/systems', headers={'Origin': 'http://attacker.test'},
                             json={'name': 'Denied', 'code': 'DENIED'}).status_code == 403
    monkeypatch.setenv('RADAR_MODE', 'local')
    assert Config.from_env().allowed_hosts == ('localhost', '127.0.0.1', '::1')


@pytest.mark.parametrize('host', ['@localhost', '[::1]attacker.test', 'localhost?', 'localhost#', 'localhost:bad', 'localhost:99999'])
def test_malformed_host_authorities_are_rejected(client, host):
    assert client.get('/api/health', headers={'Host': host}).status_code == 400


@pytest.mark.parametrize('hosts', [('*',), ('*.example.test',), ('https://radar.test',), ('radar.test:8765',), ('',)])
def test_standalone_host_configuration_rejects_wildcards_urls_and_empty_entries(tmp_path, hosts):
    with pytest.raises(ValueError, match='RADAR_ALLOWED_HOSTS'):
        Config(data_dir=tmp_path, mode='standalone', allowed_hosts=hosts)


def test_analysis_receives_sanitized_systems_and_preserved_identifiers(client, monkeypatch):
    system, module, _, _ = setup_data(client)
    client.app.state.store.put('systems', dict(system, description='environment-super-secret'))
    system = client.get('/api/systems/' + system['id']).json()
    assert system['description'] == MASK
    change = post(client, 'changes', {'title': 'Change', 'modules': [module['id']]})
    observed = {}
    async def analyze(change, modules, cases, scenarios, settings, *, systems=None):
        observed['systems'] = systems
        return {'provider': 'rules', 'recommendations': [], 'scenarioIds': [], 'impactedModuleIds': [],
                'risks': [], 'summary': 'Checked'}
    monkeypatch.setattr('backend.app.analyze', analyze)
    post(client, 'analyze', {'changeId': change['id']})
    assert observed['systems'] == [system]
