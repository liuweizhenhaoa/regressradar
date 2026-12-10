from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess

import pytest


def collection(items=None):
    return {
        'info': {'name': 'Checkout', 'schema': 'https://schema.getpostman.com/json/collection/v2.1.0/collection.json'},
        'auth': {'type': 'bearer', 'bearer': [{'key': 'token', 'value': '{{token}}', 'type': 'string'}]},
        'variable': [{'key': 'baseUrl', 'value': 'https://example.test'}],
        'event': [{'listen': 'prerequest', 'script': {'exec': ['pm.variables.set("a", "b");']}}],
        'item': items if items is not None else [{'name': 'Cart', 'item': [
            {'id': 'duplicate', 'name': 'Get', 'request': {'method': 'GET', 'url': '{{baseUrl}}/cart'}},
            {'id': 'duplicate', 'name': 'Buy', 'request': {'method': 'POST', 'url': {'raw': '{{baseUrl}}/buy'}, 'body': {'mode': 'raw', 'raw': '{"ok":true}'}}},
        ]}],
    }


def test_prepare_preserves_collection_and_assigns_unique_leaf_ids():
    from backend.postman import prepare_import
    source = collection()
    before = deepcopy(source)
    result = prepare_import(source, 'system', None)
    assert source == before
    saved = result['collection']
    for key in ('auth', 'variable', 'event', 'info'):
        assert saved[key] == source[key]
    cases = result['cases']
    assert [c['title'] for c in cases] == ['Get', 'Buy']
    assert len({c['itemId'] for c in cases}) == 2
    assert all(c['automation'] == 'postman' and c['tags'] == ['Cart'] for c in cases)
    assert [c['itemId'] for c in cases] == [i['id'] for i in saved['item'][0]['item']]
    assert [s['caseId'] for s in result['scenario']['steps']] == [c['id'] for c in cases]


@pytest.mark.parametrize('mutate', [
    lambda c: c['info'].update(schema='https://evil.test/v2.1.0/collection.json'),
    lambda c: c.update(item=[{'name': 'Invalid', 'request': 123}]),
    lambda c: c.update(item=[{'name': 'Invalid', 'request': {'method': 'GET'}}]),
    lambda c: c.update(item=[{'name': 'Invalid', 'request': {'method': 'GET', 'url': 'https://example.test', 'header': 'oops'}}]),
    lambda c: c.update(item=[{'name': 'Empty'}]),
    lambda c: c.update(item=[{'name': str(i), 'request': 'https://example.test'} for i in range(201)]),
])
def test_invalid_collections_rejected(mutate):
    from backend.postman import prepare_import
    source = collection()
    mutate(source)
    with pytest.raises(ValueError):
        prepare_import(source, 'system', None)


@pytest.mark.parametrize('mutate', [
    lambda c: c['info'].update(schema=[]),
    lambda c: c['item'][0]['item'][0]['request'].update(body=[]),
    lambda c: c['item'][0]['item'][0]['request'].update(body=''),
    lambda c: c['info'].update(version=42),
    lambda c: c['info'].update(description=42),
    lambda c: c.update(event=[{'listen': 'test', 'script': {'exec': [123]}}]),
    lambda c: c.update(variable=[{'key': 'x', 'disabled': 'not-a-boolean'}]),
    lambda c: c['item'][0]['item'][0].update(response=[{'code': 'not-a-number'}]),
    lambda c: c['item'][0]['item'][0]['request'].update(body={'mode': 'raw', 'raw': 'ok', 'disabled': 'not-a-boolean'}),
])
def test_schema_rejects_invalid_nested_metadata(mutate):
    from backend.postman import prepare_import
    source = collection()
    mutate(source)
    with pytest.raises(ValueError):
        prepare_import(source, 'system')


@pytest.mark.parametrize('mutate', [
    lambda c: c['info'].update(version={'major': 1}),
    lambda c: c.update(auth={'type': 'bearer', 'bearer': {'token': 'not-v21'}}),
    lambda c: c['item'][0]['item'][0]['request'].update(proxy={'port': -1}),
    lambda c: c['item'][0]['item'][0]['request'].update(certificate={'matches': 42}),
    lambda c: c['item'][0]['item'][0]['request'].update(body={'mode': 'file', 'file': {'src': 42}}),
    lambda c: c['item'][0]['item'][0]['request'].update(body={'mode': 'raw', 'raw': '', 'options': []}),
    lambda c: c['item'][0]['item'][0].update(response=[{'cookie': [{'name': 'x'}]}]),
    lambda c: c['item'][0]['item'][0].update(response=[{'responseTime': {}}]),
    lambda c: c.update(variable=[{'key': 'x', 'system': 'yes'}]),
    lambda c: c.update(event=[{'listen': 'test', 'script': {'name': 123}}]),
])
def test_full_v2_schema_definitions_are_enforced(mutate):
    from backend.postman import prepare_import
    source = collection()
    mutate(source)
    with pytest.raises(ValueError):
        prepare_import(source, 'system')


def test_v20_auth_objects_and_v21_nullable_optional_values():
    from backend.postman import prepare_import
    source = collection()
    source['info']['schema'] = source['info']['schema'].replace('v2.1.0', 'v2.0.0')
    source['auth'] = {'type': 'bearer', 'bearer': {'token': 'private'}}
    assert prepare_import(source, 'system')['collection']['auth'] == source['auth']
    source['auth']['bearer'] = [{'key': 'token', 'value': 'wrong-v20'}]
    with pytest.raises(ValueError):
        prepare_import(source, 'system')
    source = collection()
    source['auth'] = {'type': 'noauth', 'noauth': None}
    source['info']['description'] = {'content': 'Info', 'version': {'arbitrary': True}}
    request = source['item'][0]['item'][0]['request']
    request['url'] = {'raw': 'https://example.test', 'query': [{'key': None, 'value': None}]}
    assert prepare_import(source, 'system')['cases']


def test_environment_import_warns_and_separates_sensitive_variables():
    from backend.postman import prepare_import
    result = prepare_import(collection(), 'system', None, {
        'name': 'QA', 'values': [
            {'key': 'baseUrl', 'value': 'https://example.test', 'enabled': True},
            {'key': 'token', 'value': 'secret-token', 'type': 'secret'},
            {'key': 'ignored', 'value': 'x', 'enabled': False},
        ],
    })
    assert result['environment']['baseUrl'] == 'https://example.test'
    assert result['environment']['secrets'] == {'token': 'secret-token'}
    assert 'ignored' not in result['environment']['variables']
    assert result['warnings']


@pytest.mark.parametrize('key,metadata,bucket', [
    ('flag', {}, 'variables'),
    ('flag', {'type': 'secret'}, 'secrets'),
    ('api_token', {}, 'secrets'),
])
@pytest.mark.parametrize('raw,expected', [
    (True, 'true'),
    (False, 'false'),
    ('True', 'True'),
    ('False', 'False'),
    (0, '0'),
    (42, '42'),
    (-2.5, '-2.5'),
    (None, ''),
])
def test_environment_scalar_values_keep_json_boolean_spelling(key, metadata, bucket, raw, expected):
    from backend.postman import prepare_import
    environment = {'values': [dict(metadata, key=key, value=raw)]}
    result = prepare_import(collection(), 'system', environment=environment)['environment']
    assert result[bucket] == {key: expected}
    other_bucket = 'secrets' if bucket == 'variables' else 'variables'
    assert result[other_bucket] == {}


@pytest.mark.parametrize('key,metadata', [
    ('flag', {}),
    ('flag', {'type': 'secret'}),
    ('api_token', {}),
])
@pytest.mark.parametrize('raw', [True, False])
def test_disabled_environment_booleans_are_omitted(key, metadata, raw):
    from backend.postman import prepare_import
    environment = {'values': [dict(metadata, key=key, value=raw, enabled=False)]}
    result = prepare_import(collection(), 'system', environment=environment)['environment']
    assert result['variables'] == {}
    assert result['secrets'] == {}


@pytest.mark.parametrize('key,metadata', [
    ('flag', {}),
    ('flag', {'type': 'secret'}),
    ('api_token', {}),
])
@pytest.mark.parametrize('raw', [True, False])
def test_imported_booleans_match_native_sdk_raw_json_substitution(key, metadata, raw):
    from backend.postman import prepare_import
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node.js is not installed')
    backend = Path(__file__).resolve().parents[1] / 'backend'
    sdk = subprocess.run(
        [node, '-e', 'console.log(require.resolve("postman-collection"))'],
        cwd=backend, capture_output=True, text=True, timeout=10,
    )
    if sdk.returncode:
        pytest.skip('postman-collection SDK is not installed locally')
    template = '{"flag":{{' + key + '}}}'
    source = collection([{'name': 'Boolean body', 'request': {
        'method': 'POST', 'url': 'https://example.test',
        'body': {'mode': 'raw', 'raw': template},
    }}])
    result = prepare_import(source, 'system', environment={
        'values': [dict(metadata, key=key, value=raw)],
    })
    imported = dict(result['environment']['variables'], **result['environment']['secrets'])
    payload = {
        'body': result['cases'][0]['request']['body'],
        'native': [{'key': key, 'value': raw}],
        'imported': [{'key': name, 'value': value} for name, value in imported.items()],
    }
    check = subprocess.run([node, '-e', '''
const {VariableScope} = require(process.argv[1]);
const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));
function render(values) {
    return JSON.parse(new VariableScope({values}).replaceIn(input.body));
}
console.log(JSON.stringify({native: render(input.native), imported: render(input.imported)}));
''', sdk.stdout.strip()], input=json.dumps(payload), capture_output=True, text=True, timeout=10)
    assert check.returncode == 0, check.stderr
    parsed = json.loads(check.stdout)
    assert parsed['native']['flag'] is raw
    assert parsed['imported']['flag'] is raw


def test_missing_variables_warning_excludes_collection_and_scripted_values():
    from backend.postman import prepare_import
    source = collection()
    result = prepare_import(source, 'system', None)
    assert any('token' in w and '未提供' in w for w in result['warnings'])
    env = {'name': 'dev', 'values': [{'key': 'token', 'value': 't', 'type': 'secret'}]}
    covered = prepare_import(source, 'system', None, env)
    assert not any('未提供' in w for w in covered['warnings'])


def test_collection_fingerprint_is_stable_for_same_content():
    from backend.postman import prepare_import
    first = prepare_import(collection(), 'system', None)
    second = prepare_import(collection(), 'system', None)
    changed = collection()
    changed['info']['name'] = 'Checkout 2'
    assert first['fingerprint'] == second['fingerprint']
    assert first['fingerprint'] != prepare_import(changed, 'system', None)['fingerprint']
