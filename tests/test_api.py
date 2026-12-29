import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


def make_config(tmp_path):
    from backend.config import Config
    return Config(database_url='sqlite:///' + str(tmp_path / 'test.sqlite'), data_dir=tmp_path, mode='local', run_worker=False)


@pytest.fixture
def client(tmp_path):
    from backend.app import create_app
    with TestClient(create_app(make_config(tmp_path)), base_url='http://127.0.0.1') as instance:
        yield instance


def post(client, kind, value):
    response = client.post('/api/' + kind, json=value)
    assert response.status_code in (200, 201), response.text
    return response.json()


def setup_data(client):
    system = post(client, 'systems', {'name': 'Shop', 'code': 'SHOP'})
    module = post(client, 'modules', {'name': 'Billing', 'systemId': system['id'], 'paths': ['src/billing/']})
    env = post(client, 'environments', {'name': 'QA', 'baseUrl': 'https://example.test', 'secrets': {'TOKEN': 'environment-super-secret'}})
    case = post(client, 'cases', {'title': 'Get billing', 'systemId': system['id'], 'moduleId': module['id'], 'automation': 'http', 'request': {'method': 'GET', 'url': '/billing'}})
    return system, module, env, case


def test_empty_bootstrap_health_and_unknown_api(client):
    data = client.get('/api/bootstrap').json()
    assert data['systems'] == data['cases'] == data['runs'] == []
    assert data['settings']['ai'] == {'enabled': False, 'baseUrl': '', 'model': '', 'hasKey': False}
    assert data['enterprise'] == {'identity': 'reserved', 'authorization': 'reserved', 'audit': 'reserved'}
    assert client.get('/api/health').json()['status'] == 'ok'
    assert client.get('/api/not-a-route').status_code == 404
    assert client.get('/api/auth/me').status_code == 404
    assert client.get('/api/bootstrap').headers['x-content-type-options'] == 'nosniff'


def test_archived_systems_leave_default_lists_but_keep_data(client):
    system, _, _, case = setup_data(client)
    archived = post(client, 'systems', {'name': 'Acceptance', 'code': 'ACC', 'archived': True})
    assert archived['archived'] is True
    assert [item['id'] for item in client.get('/api/systems').json()] == [system['id']]
    assert {item['id'] for item in client.get('/api/systems?includeArchived=1').json()} == {system['id'], archived['id']}
    assert {item['id'] for item in client.get('/api/bootstrap').json()['systems']} == {system['id'], archived['id']}
    assert client.get('/api/systems/' + archived['id']).json()['archived'] is True
    assert client.get('/api/cases/' + case['id']).status_code == 200
    restored = client.put('/api/systems/' + archived['id'], json={'name': 'Acceptance', 'code': 'ACC'}).json()
    assert restored['archived'] is False
    assert len(client.get('/api/systems').json()) == 2


def test_entity_validation_and_referential_guards(client):
    system, module, env, case = setup_data(client)
    assert client.post('/api/systems', json={'name': 'Duplicate', 'code': 'SHOP'}).status_code == 409
    assert client.post('/api/systems', json={'name': 'Empty', 'code': '  '}).status_code == 422
    assert client.post('/api/modules', json={'name': 'Bad', 'systemId': 'missing'}).status_code == 400
    other = post(client, 'systems', {'name': 'Other', 'code': 'OTHER'})
    assert client.post('/api/cases', json={'title': 'Bad', 'systemId': other['id'], 'moduleId': module['id']}).status_code == 400
    scenario = post(client, 'scenarios', {'name': 'Flow', 'steps': [{'caseId': case['id']}]})
    assert client.delete('/api/cases/' + case['id']).status_code == 409
    assert client.delete('/api/modules/' + module['id']).status_code == 409
    assert client.delete('/api/systems/' + system['id']).status_code == 409
    assert client.delete('/api/scenarios/' + scenario['id']).json() == {'ok': True}
    assert client.delete('/api/cases/' + case['id']).json() == {'ok': True}
    assert client.delete('/api/cases/' + case['id']).status_code == 404


@pytest.mark.parametrize('case_type', ['UNIT', 'MANUAL'])
@pytest.mark.parametrize('automation', ['http', 'browser', 'postman'])
def test_unsupported_type_executor_rejected_on_create_and_update(client, case_type, automation):
    system, _, _, case = setup_data(client)
    payload = {'title': 'Unsupported', 'systemId': system['id'], 'type': case_type,
               'automation': automation, 'request': {'url': '/health'}}
    response = client.post('/api/cases', json=payload)
    assert response.status_code == 422
    assert '手动' in response.text
    assert client.put('/api/cases/' + case['id'], json=payload).status_code == 422
    payload['automation'] = 'manual'
    assert client.post('/api/cases', json=payload).status_code == 200


def test_http_timeout_is_unified_to_one_through_sixty_seconds(client):
    system, _, _, _ = setup_data(client)
    base = {'title': 'Timeout bounds', 'systemId': system['id'], 'automation': 'http'}

    def payload(kind, timeout):
        body = {**base, 'request': {'method': 'GET', 'url': '/health', 'timeout': timeout}}
        if kind == 'quick-requests':
            body = {'environmentId': 'missing', 'method': 'GET', 'url': '/health', 'timeout': timeout}
        return body

    for timeout in (1, 1.5, 30, 60):
        response = client.post('/api/cases', json=payload('cases', timeout))
        assert response.status_code == 200, response.text
        assert response.json()['request']['timeout'] == timeout
    for timeout in (0, 0.5, 61, 120, 121, 900):
        for kind in ('cases', 'quick-requests'):
            response = client.post('/api/' + kind, json=payload(kind, timeout))
            assert response.status_code == 422, (kind, timeout, response.text)
            assert any(item['loc'][-1] == 'timeout' for item in response.json()['detail'])


def test_environment_and_settings_secrets_preserved_redacted_and_encrypted(client, tmp_path):
    _, _, env, _ = setup_data(client)
    assert 'secrets' not in env and env['secretKeys'] == ['TOKEN']
    updated = client.put('/api/environments/' + env['id'], json={'name': 'Renamed', 'baseUrl': env['baseUrl'], 'secrets': {'SECOND': 'second-private'}}).json()
    assert set(updated['secretKeys']) == {'TOKEN', 'SECOND'}
    client.put('/api/environments/' + env['id'], json={'name': 'Again', 'baseUrl': env['baseUrl'], 'deleteSecretKeys': ['SECOND']})
    assert client.app.state.store.get('environments', env['id'])['secrets'] == {'TOKEN': 'environment-super-secret'}
    settings = {'ai': {'enabled': True, 'baseUrl': 'https://llm.test/v1', 'model': 'company', 'apiKey': 'llm-private-key'}}
    response = client.put('/api/settings', json=settings)
    assert response.status_code == 200
    assert response.json()['ai']['hasKey'] is True
    client.put('/api/settings', json={'ai': {'enabled': False, 'baseUrl': 'https://llm.test/v1', 'model': 'company'}})
    data = client.get('/api/bootstrap').text
    assert 'llm-private-key' not in data and 'environment-super-secret' not in data
    assert client.get('/api/bootstrap').json()['settings']['ai']['hasKey'] is True
    for file in tmp_path.rglob('*'):
        if file.is_file():
            assert b'environment-super-secret' not in file.read_bytes()
            assert b'llm-private-key' not in file.read_bytes()


def test_restart_persistence(tmp_path):
    from backend.app import create_app
    config = make_config(tmp_path)
    with TestClient(create_app(config), base_url='http://127.0.0.1') as first:
        system = post(first, 'systems', {'name': 'Persistent', 'code': 'PERSIST'})
    with TestClient(create_app(config), base_url='http://127.0.0.1') as second:
        assert second.get('/api/systems').json()[0]['id'] == system['id']


def test_same_origin_check_and_no_spoofed_authority(client):
    assert client.post('/api/systems', json={'name': 'X', 'code': 'X'}, headers={'Origin': 'https://attacker.test'}).status_code == 403
    assert client.post('/api/systems', json={'name': 'X', 'code': 'X'}, headers={'Origin': 'null'}).status_code == 403
    assert client.post('/api/systems', json={'name': 'X', 'code': 'X'}, headers={'Origin': 'http://127.0.0.1'}).status_code == 200
    assert client.get('/api/bootstrap', headers={'X-User': 'admin', 'X-Role': 'admin'}).json()['enterprise']['identity'] == 'reserved'


def test_enterprise_injection_denies_and_audits_metadata_only(tmp_path):
    from backend.app import create_app
    class Adapter:
        actor = None
        allowed = False
        events = []
        async def authenticate(self, request):
            return self.actor
        async def authorize(self, actor, action, resource):
            return self.allowed
        async def audit(self, event):
            self.events.append(event)
    adapter = Adapter()
    with TestClient(create_app(make_config(tmp_path), enterprise=adapter), base_url='http://127.0.0.1') as client:
        assert client.get('/api/bootstrap', headers={'X-User': 'admin', 'X-Role': 'admin'}).status_code == 401
        adapter.actor = {'id': 'company-user', 'credential': 'actor-private'}
        assert client.get('/api/bootstrap').status_code == 403
        adapter.allowed = True
        assert client.get('/api/bootstrap').json()['enterprise']['audit'] == 'connected'
        post(client, 'environments', {'name': 'QA', 'baseUrl': '', 'secrets': {'TOKEN': 'never-audit-this'}})
        assert adapter.events
        assert 'never-audit-this' not in json.dumps(adapter.events)
        assert 'actor-private' not in json.dumps(adapter.events)


def test_postman_import_atomic_and_collection_not_exposed(client):
    from test_postman import collection
    system = post(client, 'systems', {'name': 'Shop', 'code': 'SHOP'})
    source = collection()
    source['auth']['bearer'][0]['value'] = 'private-collection-token'
    result = post(client, 'import/postman', {'collection': source, 'systemId': system['id']})
    assert result['count'] == 2 and result['scenarioId']
    assert 'private-collection-token' not in json.dumps(result)
    saved = client.app.state.store.get('collections', result['collectionId'])
    assert saved['collection']['auth'] == source['auth']
    assert client.get('/api/collections/' + result['collectionId']).status_code == 404
    before = len(client.get('/api/cases').json())
    source['item'].append({'name': 'Broken', 'request': 9})
    assert client.post('/api/import/postman', json={'collection': source, 'systemId': system['id']}).status_code == 400
    assert len(client.get('/api/cases').json()) == before


def test_analysis_run_snapshot_and_reports(client):
    system, module, env, case = setup_data(client)
    change = post(client, 'changes', {'title': 'Billing', 'modules': [module['id']]})
    analysis = post(client, 'analyze', {'changeId': change['id']})
    assert analysis['provider'] == 'rules'
    assert analysis['recommendations'][0]['caseId'] == case['id']
    scenario = post(client, 'scenarios', {'name': 'Flow', 'steps': [{'caseId': case['id']}]})
    payload = {'name': 'Regression', 'changeId': change['id'], 'environmentId': env['id'], 'caseIds': [], 'scenarioIds': [scenario['id']], 'parallel': 2, 'retries': 1, 'failFast': True}
    run = post(client, 'runs', payload)
    assert 'snapshot' not in run
    internal = client.app.state.store.get_run(run['id'])
    assert internal['snapshot']['cases'][0]['id'] == case['id']
    assert internal['snapshot']['environment']['secrets']['TOKEN'] == 'environment-super-secret'
    assert internal['analysis']['provider'] == 'rules'
    assert client.delete('/api/environments/' + env['id']).status_code == 409
    for fmt in ('json', 'html', 'md'):
        response = client.get('/api/runs/' + run['id'] + '/report?format=' + fmt)
        assert response.status_code == 200, response.text
        assert 'environment-super-secret' not in response.text and '"snapshot"' not in response.text
    assert client.get('/api/runs/' + run['id'] + '/report?format=exe').status_code == 422
    assert post(client, 'runs/' + run['id'] + '/cancel', {})['id'] == run['id']
    payload.update(caseIds=[], scenarioIds=[])
    assert client.post('/api/runs', json=payload).status_code == 400
    payload.update(caseIds=[case['id']], parallel=9)
    assert client.post('/api/runs', json=payload).status_code == 422


def test_run_snapshot_marks_analysis_stale_after_input_edit(client):
    _, module, env, case = setup_data(client)
    change = post(client, 'changes', {'title': 'Before', 'modules': [module['id']]})
    post(client, 'analyze', {'changeId': change['id']})
    assert client.put('/api/changes/' + change['id'], json={'title': 'After', 'modules': []}).status_code == 200
    run = post(client, 'runs', {'name': 'Manual scope after edit', 'changeId': change['id'],
                              'environmentId': env['id'], 'caseIds': [case['id']]})
    assert run['analysis']['stale'] is True


def test_invalid_settings_and_validation_errors_never_echo_secrets(client):
    result = client.put('/api/settings', json={'ai': {'enabled': True, 'baseUrl': 'file:///private', 'model': 'm', 'apiKey': 'must-not-echo'}})
    assert result.status_code == 422
    assert 'must-not-echo' not in result.text
    result = client.post('/api/environments', json={'name': 'Test', 'secrets': {'TOKEN': {'nested': 'must-not-echo'}}})
    assert result.status_code == 422 and 'must-not-echo' not in result.text
    result = client.put('/api/settings', json={'ai': {'enabled': True, 'baseUrl': 'https://llm.test/v1', 'model': 'm'}})
    assert result.status_code == 400


def test_module_update_cannot_break_existing_case_system(client):
    system, module, _, case = setup_data(client)
    other = post(client, 'systems', {'name': 'Other', 'code': 'OTHER'})
    response = client.put('/api/modules/' + module['id'], json=dict(module, systemId=other['id']))
    assert response.status_code == 409
    assert client.get('/api/modules/' + module['id']).json()['systemId'] == system['id']


def test_manual_cases_can_be_queued_but_bad_references_cannot(client):
    system, _, env, _ = setup_data(client)
    case = post(client, 'cases', {'title': 'Manual check', 'systemId': system['id'], 'automation': 'manual'})
    run = post(client, 'runs', {'name': 'Manual', 'environmentId': env['id'], 'caseIds': [case['id']]})
    assert run['status'] == 'queued'
    assert client.post('/api/runs', json={'name': 'Bad', 'environmentId': env['id'], 'caseIds': ['missing']}).status_code == 400
    assert client.post('/api/scenarios', json={'name': 'Bad', 'steps': [{'caseId': 'missing'}]}).status_code == 400


def test_empty_optional_references_from_browser_forms_mean_unset(client):
    system, _, env, _ = setup_data(client)
    case = post(client, 'cases', {'title': 'Unassigned module', 'systemId': system['id'], 'moduleId': '', 'automation': 'manual'})
    assert not case.get('moduleId')
    scenario = post(client, 'scenarios', {'name': 'Cross system', 'systemId': '', 'steps': [{'caseId': case['id']}]})
    assert not scenario.get('systemId')
    run = post(client, 'runs', {'name': 'No change', 'changeId': '', 'environmentId': env['id'], 'caseIds': [case['id']]})
    assert not run.get('changeId')


def test_application_factory_defers_database_creation(tmp_path):
    from backend.app import create_app
    from backend.config import Config
    data_dir = tmp_path / 'not-created-yet'
    app = create_app(Config(data_dir=data_dir, run_worker=False))
    assert not data_dir.exists()
    assert not hasattr(app.state, 'store')
    with TestClient(app, base_url='http://127.0.0.1'):
        assert data_dir.is_dir()


def test_retry_failed_scenario_keeps_all_steps_and_immutable_environment(client):
    system, module, env, case = setup_data(client)
    second = post(client, 'cases', {'title': 'Second', 'systemId': system['id'], 'moduleId': module['id'], 'automation': 'manual'})
    scenario = post(client, 'scenarios', {'name': 'Flow', 'steps': [{'caseId': case['id']}, {'caseId': second['id']}]})
    run = post(client, 'runs', {'name': 'Scenario', 'environmentId': env['id'], 'scenarioIds': [scenario['id']]})
    store = client.app.state.store
    internal = store.claim_run('test-worker')
    internal.update(status='failed', results=[{'scenarioId': scenario['id'], 'status': 'failed', 'steps': [
        {'caseId': case['id'], 'status': 'failed'}, {'caseId': second['id'], 'status': 'blocked'}]}])
    assert store.update_run(internal)
    client.put('/api/environments/' + env['id'], json={'name': 'Changed', 'baseUrl': 'https://changed.test', 'secrets': {'TOKEN': 'new-secret'}})
    retry = post(client, 'runs/' + run['id'] + '/retry', {})
    snapshot = store.get_run(retry['id'])['snapshot']
    assert len(snapshot['scenarios'][0]['steps']) == len(snapshot['cases']) == 2
    assert snapshot['environment']['secrets']['TOKEN'] == 'environment-super-secret'
    assert retry['scenarioIds'] == [scenario['id']] and retry['caseIds'] == []


def test_retry_does_not_rerun_a_passed_scenario_sharing_a_failed_case(client):
    _, _, env, case = setup_data(client)
    scenario = post(client, 'scenarios', {'name': 'Passed flow', 'steps': [{'caseId': case['id']}]})
    run = post(client, 'runs', {'name': 'Mixed', 'environmentId': env['id'], 'caseIds': [case['id']], 'scenarioIds': [scenario['id']]})
    store = client.app.state.store
    internal = store.claim_run('test-worker')
    internal.update(status='failed', results=[{'caseId': case['id'], 'status': 'failed'}, {'scenarioId': scenario['id'], 'status': 'passed'}])
    assert store.update_run(internal)
    retry = post(client, 'runs/' + run['id'] + '/retry', {})
    assert retry['caseIds'] == [case['id']]
    assert retry['scenarioIds'] == []


def test_embedded_credential_headers_never_appear_in_run_output(client):
    _, _, env, case = setup_data(client)
    store = client.app.state.store
    case = store.get('cases', case['id'])
    case['request']['headers']['X-API-Key'] = 'embedded-api-credential'
    case['request']['headers']['X-Auth-Token'] = 'embedded-auth-credential'
    store.put('cases', case)
    run = post(client, 'runs', {'name': 'Private headers', 'environmentId': env['id'], 'caseIds': [case['id']]})
    internal = store.claim_run('test-worker')
    internal.update(status='failed', logs=['request failed: embedded-api-credential embedded-auth-credential'])
    assert store.update_run(internal)
    for path in ('/api/bootstrap', '/api/cases', '/api/runs', '/api/runs/' + run['id'], '/api/runs/' + run['id'] + '/report?format=json'):
        response = client.get(path)
        assert response.status_code == 200
        assert 'embedded-api-credential' not in response.text
        assert 'embedded-auth-credential' not in response.text


def test_credentials_embedded_in_json_bodies_are_redacted_from_logs(client):
    _, _, env, case = setup_data(client)
    store = client.app.state.store
    case = store.get('cases', case['id'])
    case['request']['body'] = json.dumps({'username': 'someone', 'password': 'body-private-password'})
    store.put('cases', case)
    run = post(client, 'runs', {'name': 'Login', 'environmentId': env['id'], 'caseIds': [case['id']]})
    internal = store.claim_run('test-worker')
    internal.update(status='failed', logs=['provider returned body-private-password'])
    assert store.update_run(internal)
    assert 'body-private-password' not in client.get('/api/runs/' + run['id']).text


def test_api_llm_failure_is_502_and_does_not_persist_fake_analysis(client, monkeypatch):
    import httpx
    _, module, _, _ = setup_data(client)
    change = post(client, 'changes', {'title': 'Change', 'modules': [module['id']]})
    client.put('/api/settings', json={'ai': {'enabled': True, 'baseUrl': 'https://llm.test/v1', 'model': 'm', 'apiKey': 'private-ai-credential'}})
    original = httpx.AsyncClient
    monkeypatch.setattr('backend.analysis.httpx.AsyncClient', lambda **kw: original(transport=httpx.MockTransport(lambda req: httpx.Response(503, text='private-ai-credential')), **kw))
    response = client.post('/api/analyze', json={'changeId': change['id']})
    assert response.status_code == 502
    assert 'private-ai-credential' not in response.text
    assert client.app.state.store.get('analyses', change['id']) is None


def test_public_run_redacts_nested_secrets_and_retry_uses_snapshot(client):
    _, _, env, case = setup_data(client)
    store = client.app.state.store
    snapshot = {'cases': [store.get('cases', case['id'])], 'scenarios': [], 'environment': store.get('environments', env['id']), 'collections': {}}
    payload = {'name': 'Failed', 'changeId': None, 'environmentId': env['id'], 'caseIds': [case['id']], 'scenarioIds': [], 'parallel': 1, 'retries': 0, 'failFast': False, 'snapshot': snapshot}
    run = store.create_run(payload)
    store.claim_run('test-worker')
    run.update(status='failed', results=[{'caseId': case['id'], 'status': 'failed', 'response': {'body': 'environment-super-secret', 'headers': {'Authorization': 'private-header'}}}], logs=['token=environment-super-secret'])
    assert store.update_run(run)
    public = client.get('/api/runs/' + run['id']).text
    assert 'environment-super-secret' not in public and 'private-header' not in public and 'snapshot' not in public
    detail = client.get('/api/runs/' + run['id']).json()
    # 重试预检消费的最小投影：只有原快照 baseUrl，不含快照其余内容。
    assert detail['retryEnvironment'] == {'baseUrl': store.get('environments', env['id'])['baseUrl']}
    legacy = store.create_run({key: value for key, value in payload.items() if key != 'snapshot'})
    assert client.get('/api/runs/' + legacy['id']).json()['retryEnvironment'] == {'baseUrl': ''}
    client.put('/api/cases/' + case['id'], json=dict(case, title='Edited later'))
    retry = post(client, 'runs/' + run['id'] + '/retry', {})
    assert retry['id'] != run['id']
    assert store.get_run(retry['id'])['snapshot']['cases'][0]['title'] == 'Get billing'


def test_reimport_same_collection_into_same_system_is_skipped(client):
    from test_postman import collection
    system = post(client, 'systems', {'name': 'Shop', 'code': 'SHOP'})
    first = post(client, 'import/postman', {'collection': collection(), 'systemId': system['id']})
    assert not any('重复' in w for w in first['warnings'])
    cases_before = len(client.get('/api/cases').json())
    scenarios_before = len(client.get('/api/scenarios').json())
    second = client.post('/api/import/postman', json={'collection': collection(), 'systemId': system['id']})
    assert second.status_code == 409, second.text
    assert '重复' in second.json()['detail'] and '跳过' in second.json()['detail']
    assert len(client.get('/api/cases').json()) == cases_before
    assert len(client.get('/api/scenarios').json()) == scenarios_before


def test_reimport_same_collection_into_other_system_still_allowed(client):
    from test_postman import collection
    first_system = post(client, 'systems', {'name': 'Shop A', 'code': 'SHOPA'})
    second_system = post(client, 'systems', {'name': 'Shop B', 'code': 'SHOPB'})
    post(client, 'import/postman', {'collection': collection(), 'systemId': first_system['id']})
    second = post(client, 'import/postman', {'collection': collection(), 'systemId': second_system['id']})
    assert second['count'] > 0
    assert not any('重复' in w for w in second['warnings'])
