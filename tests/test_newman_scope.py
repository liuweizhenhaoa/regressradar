"""Real local Newman runs: collections are trusted; its sandbox is not a security boundary."""

import copy
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend.runner import execute_case


@pytest.fixture
def local_server():
    paths = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            paths.append(self.path)
            body = json.dumps({'token': 'extracted-token'}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield 'http://127.0.0.1:%s' % server.server_port, paths
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def collection_for(base, steps, variables=None, name='scope-test'):
    return {
        'info': {'name': name, '_postman_id': name,
                 'schema': 'https://schema.getpostman.com/json/collection/v2.1.0/collection.json'},
        'variable': [{'key': key, 'value': value} for key, value in (variables or {}).items()],
        'item': [
            {'id': 'step-%s' % index, 'name': 'step-%s' % index,
             'request': {'method': 'GET', 'url': base + step.get('path', '/ok')},
             'event': [{'listen': phase, 'script': {'type': 'text/javascript', 'exec': [step[phase]]}}
                       for phase in ('prerequest', 'test') if step.get(phase)]}
            for index, step in enumerate(steps)
        ],
    }


async def run_step(collection, index, carried, environment=None, overrides=None, extract=None):
    # Match worker.execute_run: copy the accumulated exports, overlay the step's
    # explicit variables, then UPDATE (not replace) carry-over after success.
    context = copy.deepcopy(carried)
    context.update(overrides or {})
    original = copy.deepcopy((collection, environment, context, overrides))
    result = await execute_case(
        {'type': 'API', 'automation': 'postman', 'itemId': 'step-%s' % index,
         'request': {'timeout': 10}, 'extract': extract or []},
        environment or {}, collection=collection, variables=context, variable_overrides=overrides)
    assert result['status'] == 'passed', result
    assert (collection, environment, context, overrides) == original
    carried.update(result['variables'])
    return result


@pytest.mark.asyncio
async def test_collection_updates_are_not_promoted_to_environment(local_server):
    base, paths = local_server
    collection = collection_for(base, [
        {'test': "pm.collectionVariables.set('x', 1);"},
        {'prerequest': "pm.collectionVariables.set('x', 2);", 'path': '/two?x={{x}}'},
        {'prerequest': """
            pm.test('actual collection mutation survived', () => {
                pm.expect(pm.collectionVariables.get('x')).to.eql(2);
                pm.expect(pm.environment.has('x')).to.eql(false);
            });
            pm.collectionVariables.set('x', 3);
        """, 'path': '/three?x={{x}}'},
    ])
    carried = {}
    for index, expected in enumerate((1, 2, 3)):
        result = await run_step(collection, index, carried)
        assert result['variables']['x'] == expected
    assert paths == ['/ok', '/two?x=2', '/three?x=3']


@pytest.mark.asyncio
async def test_environment_shadows_collection_until_unset(local_server):
    base, paths = local_server
    collection = collection_for(base, [
        {'test': "pm.collectionVariables.set('x', 'c1'); pm.environment.set('x', 'e1');"},
        {'prerequest': """
            pm.test('separate scopes restored', () => {
                pm.expect(pm.collectionVariables.get('x')).to.eql('c1');
                pm.expect(pm.environment.get('x')).to.eql('e1');
            });
            pm.collectionVariables.set('x', 'c2');
        """, 'path': '/shadow?x={{x}}', 'test': "pm.environment.unset('x');"},
        {'prerequest': """
            pm.test('environment unset survives original defaults', () => {
                pm.expect(pm.environment.has('x')).to.eql(false);
                pm.expect(pm.collectionVariables.get('x')).to.eql('c2');
            });
        """, 'path': '/revealed?x={{x}}'},
    ], {'x': 'c0'})
    environment = {'variables': {'x': 'e0'}, 'secrets': {'x': 'secret'}}
    carried = {}
    for index, expected in enumerate(('e1', 'c2', 'c2')):
        result = await run_step(collection, index, carried, environment)
        assert result['variables']['x'] == expected
    assert paths == ['/ok', '/shadow?x=e1', '/revealed?x=c2']


@pytest.mark.asyncio
@pytest.mark.parametrize('operation', ['unset', 'clear'])
async def test_unsets_do_not_revive_defaults_or_accumulated_exports(local_server, operation):
    remove = ("pm.collectionVariables.clear(); pm.environment.clear();" if operation == 'clear' else
              "pm.collectionVariables.unset('c'); pm.environment.unset('e');"
              "pm.collectionVariables.unset('both'); pm.environment.unset('both');")
    collection = collection_for(local_server[0], [
        {}, {'test': remove},
        {'prerequest': """
            pm.test('deleted scopes stay deleted', () => {
                for (const key of ['c', 'e', 'both']) {
                    pm.expect(pm.collectionVariables.has(key), key).to.eql(false);
                    pm.expect(pm.environment.has(key), key).to.eql(false);
                    pm.expect(pm.variables.has(key), key).to.eql(false);
                }
            });
        """},
    ], {'c': 'collection', 'both': 'collection-shadow'})
    environment = {'values': [{'key': 'e', 'value': 'environment'}],
                   'variables': {'both': 'environment-shadow'}}
    carried = {}
    await run_step(collection, 0, carried, environment)
    for index in (1, 2):
        result = await run_step(collection, index, carried, environment)
        assert not {'c', 'e', 'both'}.intersection(result['variables'])
    # The real worker retains these flat keys; metadata must suppress them.
    assert carried['c'] == 'collection'
    assert carried['e'] == 'environment'
    assert len(local_server[1]) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize('override', ['scenario', 0, False, None, {'nested': [1, False]}])
async def test_explicit_step_overrides_win_without_rewriting_collection(local_server, override):
    value = json.dumps(override)
    collection = collection_for(local_server[0], [
        {'test': "pm.collectionVariables.set('x', 'c1');"},
        {'prerequest': """
            pm.test('explicit override wins', () => {
                pm.expect(pm.collectionVariables.get('x')).to.eql('c1');
                pm.expect(pm.environment.get('x')).to.eql(%s);
                pm.expect(pm.variables.get('x')).to.eql(%s);
                pm.expect(pm.environment.get('newKey')).to.eql('new');
            });
            pm.collectionVariables.set('x', 'c2');
        """ % (value, value)},
        {'prerequest': """
            pm.test('override and collection mutation both persist', () => {
                pm.expect(pm.collectionVariables.get('x')).to.eql('c2');
                pm.expect(pm.environment.get('x')).to.eql(%s);
            });
        """ % value},
    ], {'x': 'c0'})
    environment = {'variables': {'x': 'environment'}, 'secrets': {'x': 'secret'}}
    carried = {}
    first = await run_step(collection, 0, carried, environment, {'x': 'initial-override'})
    assert first['variables']['x'] == 'initial-override'
    for index in (1, 2):
        result = await run_step(collection, index, carried, environment,
                                {'x': override, 'newKey': 'new'} if index == 1 else None)
        assert result['variables']['x'] == override
    assert len(local_server[1]) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize('collection_value', ['collection-value', 'extracted-token'])
async def test_python_extraction_overrides_carried_collection_value(local_server, collection_value):
    collection = collection_for(local_server[0], [
        {'test': "pm.collectionVariables.set('x', %s);" % json.dumps(collection_value)},
        {'prerequest': """
            pm.test('extracted value is an override, not a collection mutation', () => {
                pm.expect(pm.collectionVariables.get('x')).to.eql(%s);
                pm.expect(pm.environment.get('x')).to.eql('extracted-token');
            });
            pm.collectionVariables.set('x', 'changed');
        """ % json.dumps(collection_value), 'path': '/extract?x={{x}}'},
    ])
    carried = {}
    await run_step(collection, 0, carried, extract=[{'name': 'x', 'path': '$.token'}])
    await run_step(collection, 1, carried)
    assert local_server[1] == ['/ok', '/extract?x=extracted-token']


@pytest.mark.asyncio
async def test_python_extraction_restores_equal_historical_environment_export(local_server):
    collection = collection_for(local_server[0], [
        {'test': "pm.environment.set('x', 'extracted-token');"},
        {'test': "pm.environment.unset('x');"},
        {'prerequest': """
            pm.test('extraction overrides an unset even when equal to its historical export', () => {
                pm.expect(pm.environment.toObject()).to.eql({x: 'extracted-token'});
            });
        """, 'path': '/extract?x={{x}}', 'test': "pm.environment.unset('x');"},
        {'prerequest': """
            pm.test('consumed extraction does not undo later unsets', () => {
                pm.expect(pm.environment.has('x')).to.eql(false);
            });
        """},
    ])
    carried = {}
    await run_step(collection, 0, carried)
    await run_step(collection, 1, carried, extract=[{'name': 'x', 'path': '$.token'}])
    await run_step(collection, 2, carried)
    await run_step(collection, 3, carried)
    assert local_server[1] == ['/ok', '/ok', '/extract?x=extracted-token', '/ok']


@pytest.mark.asyncio
async def test_scope_metadata_does_not_collide_with_user_variables_or_leak(local_server):
    prefix = '__regression_newman_scope__'
    user_values = {prefix: 'user-value', prefix + '1': {'ordinary': True}}
    collection = collection_for(local_server[0], [
        {'test': "pm.collectionVariables.set('x', 1);"},
        {'prerequest': """
            pm.test('only user values enter environment', () => {
                pm.expect(pm.environment.toObject()).to.eql(%s);
                pm.expect(pm.collectionVariables.toObject()).to.eql({x: 1});
            });
            pm.collectionVariables.set('x', 2);
        """ % json.dumps(user_values)},
    ])
    carried = {}
    first = await run_step(collection, 0, carried, overrides=user_values)
    assert all(first['variables'][key] == value for key, value in user_values.items())
    second = await run_step(collection, 1, carried)
    assert second['variables']['x'] == 2
    assert all(second['variables'][key] == value for key, value in user_values.items())


@pytest.mark.asyncio
async def test_python_extraction_does_not_rewrite_metadata_like_user_values(local_server):
    key = '__regression_newman_scope__'
    user_value = {'format': 'regression-newman-scopes/v1', 'exported': {'x': 'keep-me'}}
    collection = collection_for(local_server[0], [
        {'test': "pm.collectionVariables.set('x', 'extracted-token');"},
        {'prerequest': """
            pm.test('only actual scope metadata is used for extraction provenance', () => {
                pm.expect(pm.environment.get('%s')).to.eql(%s);
                pm.expect(pm.environment.get('x')).to.eql('extracted-token');
            });
        """ % (key, json.dumps(user_value))},
    ])
    carried = {}
    first = await run_step(collection, 0, carried, overrides={key: user_value},
                           extract=[{'name': 'x', 'path': '$.token'}])
    assert first['variables'][key] == user_value
    second = await run_step(collection, 1, carried)
    assert second['variables'][key] == user_value


@pytest.mark.asyncio
async def test_collection_scopes_remain_separate_when_scenario_switches_collections(local_server):
    base, paths = local_server
    first = collection_for(base, [
        {'test': "pm.collectionVariables.set('x', 'a1');"},
        {'path': '/a?x={{x}}'},
    ], {'x': 'a0'}, name='a')
    second = collection_for(base, [{'path': '/b?x={{x}}'}], {'x': 'b0'}, name='b')
    carried = {}
    await run_step(first, 0, carried)
    await run_step(second, 0, carried)
    result = await run_step(first, 1, carried)
    assert result['variables']['x'] == 'a1'
    assert paths == ['/ok', '/b?x=b0', '/a?x=a1']


@pytest.mark.asyncio
async def test_script_can_claim_metadata_name_without_losing_scope_state(local_server):
    key = '__regression_newman_scope__'
    collection = collection_for(local_server[0], [
        {'test': "pm.collectionVariables.set('x', 1);"},
        {'test': "pm.collectionVariables.set('%s', 'script-value'); pm.collectionVariables.set('x', 2);" % key},
        {'prerequest': """
            pm.test('metadata relocated, not injected', () => {
                pm.expect(pm.environment.toObject()).to.eql({});
                pm.expect(pm.collectionVariables.get('%s')).to.eql('script-value');
                pm.expect(pm.collectionVariables.get('x')).to.eql(2);
            });
        """ % key},
    ])
    carried = {}
    await run_step(collection, 0, carried)
    for index in (1, 2):
        result = await run_step(collection, index, carried)
        assert result['variables'][key] == 'script-value'
        assert result['variables']['x'] == 2
    assert len(local_server[1]) == 3


@pytest.mark.asyncio
async def test_real_worker_applies_step_override_equal_to_collection_export(local_server, tmp_path):
    from backend.config import Config
    from backend.store import Store
    from backend.worker import execute_run

    base, paths = local_server
    collection = collection_for(base, [
        {'test': "pm.collectionVariables.set('x', 'same');"},
        {'prerequest': """
            pm.collectionVariables.set('x', 'changed');
            pm.test('equal-valued step override has environment provenance', () => {
                pm.expect(pm.environment.toObject()).to.eql({x: 'same'});
                pm.expect(pm.variables.get('x')).to.eql('same');
                pm.expect(pm.collectionVariables.get('x')).to.eql('changed');
            });
        """, 'path': '/override?x={{x}}'},
        {'prerequest': """
            pm.test('both scopes persist without promoting metadata', () => {
                pm.expect(pm.environment.toObject()).to.eql({x: 'same'});
                pm.expect(pm.collectionVariables.toObject()).to.eql({x: 'changed'});
            });
        """, 'path': '/persist?x={{x}}'},
    ])
    cases = [{'id': 'case-%s' % index, 'title': 'Step %s' % index, 'type': 'API',
              'automation': 'postman', 'collectionId': 'collection', 'itemId': item['id'],
              'request': {'timeout': 10}} for index, item in enumerate(collection['item'])]
    scenario = {'id': 'chain', 'name': 'Equal override chain', 'steps': [
        {'caseId': cases[0]['id']},
        {'caseId': cases[1]['id'], 'variables': {'x': 'same'}},
        {'caseId': cases[2]['id']},
    ]}
    store = Store(Config(data_dir=tmp_path, database_url='sqlite:///' + str(tmp_path / 'equal-scope.db')))
    try:
        run = store.create_run({
            'name': 'Equal override regression', 'caseIds': [], 'scenarioIds': ['chain'], 'parallel': 1, 'retries': 0,
            'snapshot': {'environment': {}, 'cases': cases,
                         'scenarios': [scenario], 'collections': {'collection': collection}},
        })
        claimed = store.claim_run('equal-scope-test')
        original = copy.deepcopy(claimed['snapshot'])
        await execute_run(store, claimed)
        assert claimed['snapshot'] == original
        saved = store.get_run(run['id'])
        steps = saved['results'][0]['steps']
        assert saved['status'] == 'passed', steps
        assert [step['variables']['x'] for step in steps] == ['same', 'same', 'same']
        assert paths == ['/ok', '/override?x=same', '/persist?x=same']
    finally:
        store.close()


@pytest.mark.asyncio
async def test_real_worker_preserves_scopes_and_explicit_scenario_overrides(local_server, tmp_path):
    from backend.config import Config
    from backend.store import Store
    from backend.worker import execute_run

    base, paths = local_server
    collection = collection_for(base, [
        {'test': "pm.collectionVariables.set('x', 1);"},
        {'prerequest': """
            pm.test('worker passes scopes and step override', () => {
                pm.expect(pm.collectionVariables.get('x')).to.eql(1);
                pm.expect(pm.environment.get('x')).to.eql('step-override');
            });
            pm.collectionVariables.set('x', 2);
        """, 'path': '/override?x={{x}}', 'test': "pm.environment.unset('x'); pm.collectionVariables.unset('y');"},
        {'prerequest': """
            pm.test('worker update does not resurrect unsets', () => {
                pm.expect(pm.collectionVariables.get('x')).to.eql(2);
                pm.expect(pm.environment.has('x')).to.eql(false);
                pm.expect(pm.variables.has('y')).to.eql(false);
            });
        """, 'path': '/collection?x={{x}}'},
    ], {'x': 0, 'y': 'delete-me'})
    cases = [{'id': 'case-%s' % index, 'title': 'Step %s' % index, 'type': 'API',
              'automation': 'postman', 'collectionId': 'collection', 'itemId': item['id'],
              'request': {'timeout': 10}} for index, item in enumerate(collection['item'])]
    scenario = {'id': 'chain', 'name': 'Scoped chain', 'steps': [
        {'caseId': cases[0]['id']},
        {'caseId': cases[1]['id'], 'variables': {'x': 'step-override'}},
        {'caseId': cases[2]['id']},
    ]}
    store = Store(Config(data_dir=tmp_path, database_url='sqlite:///' + str(tmp_path / 'scope.db')))
    try:
        run = store.create_run({
            'name': 'Scope regression', 'caseIds': [], 'scenarioIds': ['chain'], 'parallel': 1, 'retries': 0,
            'snapshot': {'environment': {'variables': {'x': 'environment'}}, 'cases': cases,
                         'scenarios': [scenario], 'collections': {'collection': collection}},
        })
        await execute_run(store, store.claim_run('scope-test'))
        saved = store.get_run(run['id'])
        assert saved['status'] == 'passed', saved['results']
        steps = saved['results'][0]['steps']
        assert [step['variables']['x'] for step in steps] == ['environment', 2, 2]
        assert all(step['status'] == 'passed' for step in steps)
        assert paths == ['/ok', '/override?x=step-override', '/collection?x=2']
    finally:
        store.close()
