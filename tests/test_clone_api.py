"""Clone endpoints for Radar's high-frequency definition objects."""
from test_api import client, post, setup_data


def clone(client, kind, identifier, actor='clone-test'):
    response = client.post('/api/%s/%s/clone' % (kind, identifier),
                           headers={'x-radar-actor': actor})
    assert response.status_code == 200, response.text
    return response.json()


def test_case_clone_copies_definition_with_unique_title(client):
    system, module, _, case = setup_data(client)
    first = clone(client, 'cases', case['id'])
    assert first['id'] != case['id']
    assert first['title'] == 'Get billing（副本）'
    assert first['systemId'] == system['id']
    assert first['moduleId'] == module['id']
    assert first['automation'] == 'http'
    assert first['request'] == case['request']
    assert first['createdAt'] and first['updatedAt']

    second = clone(client, 'cases', case['id'])
    assert second['title'] == 'Get billing（副本2）'
    assert client.get('/api/cases/' + case['id']).json()['title'] == 'Get billing'
    assert len(client.get('/api/cases').json()) == 3


def test_scenario_clone_keeps_step_order(client):
    system, _, _, case = setup_data(client)
    scenario = post(client, 'scenarios', {'name': 'Billing flow', 'systemId': system['id'],
                                         'priority': 'P0',
                                         'steps': [{'caseId': case['id'],
                                                    'variables': {'userId': '42'}}]})
    copied = clone(client, 'scenarios', scenario['id'])
    assert copied['id'] != scenario['id']
    assert copied['name'] == 'Billing flow（副本）'
    assert copied['priority'] == 'P0'
    assert copied['steps'] == scenario['steps']
    assert len(client.get('/api/scenarios').json()) == 2


def test_environment_clone_copies_address_and_variables_but_not_secrets(client):
    _, _, env, _ = setup_data(client)
    updated = client.put('/api/environments/' + env['id'], json={
        'name': 'QA', 'baseUrl': 'https://staging.example.test',
        'variables': {'REGION': 'cn'}, 'secrets': {'TOKEN': 'environment-super-secret'}}).json()
    assert updated['secretKeys'] == ['TOKEN']

    copied = clone(client, 'environments', env['id'])
    assert copied['id'] != env['id']
    assert copied['name'] == 'QA（副本）'
    assert copied['baseUrl'] == 'https://staging.example.test'
    assert copied['variables'] == {'REGION': 'cn'}
    assert copied['secretKeys'] == []
    assert copied['changeLog'][-1]['action'] == 'clone'
    assert copied['changeLog'][-1]['actor'] == 'clone-test'

    stored = client.app.state.store.get('environments', copied['id'])
    assert stored['secrets'] == {}
    original = client.app.state.store.get('environments', env['id'])
    assert original['secrets'] == {'TOKEN': 'environment-super-secret'}
    assert len(client.get('/api/environments').json()) == 2


def test_clone_route_is_limited_to_high_frequency_objects(client):
    system, module, _, _ = setup_data(client)
    for kind, identifier in (('systems', system['id']), ('modules', module['id'])):
        response = client.post('/api/%s/%s/clone' % (kind, identifier))
        assert response.status_code in (404, 405)
        assert len(client.get('/api/' + kind).json()) == 1
    assert client.post('/api/cases/missing/clone').status_code == 404
