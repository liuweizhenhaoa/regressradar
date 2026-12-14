"""Run history contracts, using only worker-free temporary databases."""
import json
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, insert

from backend.app import create_app
from backend.config import Config


SUMMARY_FIELDS = {
    'id', 'name', 'status', 'environmentId', 'changeId', 'batchNo', 'createdAt',
    'startedAt', 'finishedAt', 'stats', 'acceptanceStats', 'cancelRequested',
}
RUN_STATUSES = ('queued', 'running', 'passed', 'failed', 'error', 'cancelled')


@pytest.fixture
def client(tmp_path):
    config = Config(data_dir=tmp_path, run_worker=False)
    with TestClient(create_app(config), base_url='http://127.0.0.1') as instance:
        yield instance


def seed_history(store, count, *, large_body='', tied=False):
    """Use deterministic IDs/timestamps, including stale payload status/cancel flags."""
    runs = []
    with store.engine.begin() as conn:
        for index in range(count):
            identifier = 'history-%04d' % index
            status = RUN_STATUSES[index % len(RUN_STATUSES)]
            run = {
                'id': identifier, 'name': 'Checkout %04d' % index,
                'status': 'queued', 'environmentId': 'historical-env', 'changeId': None,
                'createdAt': '2026-01-01T00:00:%02d+00:00' % (0 if tied else index % 60),
                'startedAt': None, 'finishedAt': None, 'cancelRequested': False,
                'stats': {'total': 1, 'passed': int(status == 'passed'), 'failed': int(status == 'failed'), 'blocked': 0},
                'caseIds': ['historical-case'], 'scenarioIds': [],
                'snapshot': {'environment': {'id': 'historical-env'}, 'cases': [], 'scenarios': [], 'collections': {}},
                'analysis': {'provider': 'rules', 'summary': 'Original analysis'},
                'results': [{'caseId': 'historical-case', 'name': 'Original result', 'status': 'passed',
                             'response': {'body': large_body or 'Original response'}, 'assertions': [],
                             'steps': [{'name': 'Nested step', 'status': 'passed'}]}],
                'logs': ['Original execution log'], 'futurePrivateField': 'must not enter summaries',
            }
            conn.execute(insert(store.jobs).values(
                id=identifier, status=status, payload=store._encode(run),
                created=1000.0 if tied else 1000.0 + index, cancel=int(status == 'running')))
            runs.append(dict(run, status=status, cancelRequested=status == 'running'))
    return runs


def get_page(client, **params):
    response = client.get('/api/runs', params=params)
    assert response.status_code == 200
    page = response.json()
    assert isinstance(page, dict), 'Run history must return a page, not all full runs'
    assert set(page) == {'items', 'total', 'limit', 'offset', 'activeTotal'}
    for summary in page['items']:
        assert set(summary) == SUMMARY_FIELDS
    return page


def test_bootstrap_latest_five_and_global_active_count(client):
    store = client.app.state.store
    original = seed_history(store, 6)
    # The queued oldest job is outside the first five; the next oldest is running.
    with patch.object(store, '_decode', wraps=store._decode) as decrypt:
        response = client.get('/api/bootstrap')
    assert response.status_code == 200
    data = response.json()
    assert len(data['runs']) == 5
    assert data['runCounts'] == {'total': 6, 'active': 2}
    assert [run['id'] for run in data['runs']] == [run['id'] for run in reversed(original[1:])]
    assert all(set(run) == SUMMARY_FIELDS for run in data['runs'])
    assert decrypt.call_count == 5


def test_default_page_and_internal_full_list_are_distinct(client):
    store = client.app.state.store
    original = seed_history(store, 27)
    with patch.object(store, '_decode', wraps=store._decode) as decrypt:
        page = get_page(client)
    assert (page['total'], page['limit'], page['offset'], page['activeTotal']) == (27, 20, 0, 10)
    assert [run['id'] for run in page['items']] == [run['id'] for run in reversed(original[-20:])]
    assert decrypt.call_count == 20
    internal = store.list_runs()
    assert len(internal) == 27
    assert internal[0]['results'] == original[-1]['results']
    assert 'snapshot' in internal[0]


def test_pages_are_disjoint_with_stable_timestamp_ties(client):
    original = seed_history(client.app.state.store, 12, tied=True)
    first = get_page(client, limit=5)
    second = get_page(client, limit=5, offset=5)
    third = get_page(client, limit=5, offset=10)
    ids = [run['id'] for page in (first, second, third) for run in page['items']]
    assert ids == [run['id'] for run in reversed(original)]
    assert len(set(ids)) == 12
    assert get_page(client, limit=5) == first
    assert all(page['total'] == 12 and page['limit'] == 5 for page in (first, second, third))


@pytest.mark.parametrize('status', RUN_STATUSES)
def test_status_filter_applied_before_decode_and_counts_are_global(client, status):
    store = client.app.state.store
    original = seed_history(store, 24)
    expected = [run for run in reversed(original) if run['status'] == status]
    with patch.object(store, '_decode', wraps=store._decode) as decrypt:
        page = get_page(client, status=status, limit=2, offset=1)
    assert page['total'] == len(expected)
    assert page['activeTotal'] == 8
    core = ('id', 'name', 'status', 'environmentId', 'changeId', 'createdAt', 'startedAt', 'finishedAt',
            'stats', 'cancelRequested')
    assert [{key: run[key] for key in core} for run in page['items']] == [
        {key: run[key] for key in core} for run in expected[1:3]]
    assert all(run['batchNo'] is None and 'acceptanceStats' in run for run in page['items'])
    assert decrypt.call_count == 2


def test_batch_filter_and_search_use_decrypted_run_batch(client):
    store = client.app.state.store
    for batch, name in (('WB-2026-001', 'Alpha'), ('WB-2026-002', 'Beta'), ('WB-2026-001', 'Gamma')):
        store.create_run({'name': name, 'batchNo': batch, 'caseIds': [], 'scenarioIds': [],
                          'environmentId': 'env', 'parallel': 1, 'retries': 0, 'failFast': False,
                          'snapshot': {'environment': {}, 'cases': [], 'scenarios': [], 'collections': {}}})
    page = get_page(client, batch='WB-2026-001')
    assert page['total'] == 2
    assert {run['name'] for run in page['items']} == {'Alpha', 'Gamma'}
    assert all(run['batchNo'] == 'WB-2026-001' for run in page['items'])
    searched = get_page(client, q='wb-2026-002')
    assert searched['total'] == 1 and searched['items'][0]['name'] == 'Beta'
    assert get_page(client, batch='WB-2026-001', q='Gamma')['total'] == 1


@pytest.mark.parametrize('params', [{}, {'offset': 20}, {'status': 'passed'}, {'q': 'missing'}])
def test_empty_history(client, params):
    page = get_page(client, **params)
    assert page == {'items': [], 'total': 0, 'activeTotal': 0, 'limit': 20, 'offset': params.get('offset', 0)}
    assert client.get('/api/bootstrap').json()['runCounts'] == {'total': 0, 'active': 0}


@pytest.mark.parametrize('params', [
    {'offset': 99}, {'offset': 6}, {'status': 'passed', 'offset': 1},
])
def test_out_of_range_offsets_do_not_decrypt(client, params):
    store = client.app.state.store
    seed_history(store, 6)
    with patch.object(store, '_decode', wraps=store._decode) as decrypt:
        page = get_page(client, **params)
    assert page['items'] == []
    assert page['total'] == (1 if 'status' in params else 6)
    assert page['activeTotal'] == 2
    assert decrypt.call_count == 0


@pytest.mark.parametrize('params', [
    {'limit': 0}, {'limit': -1}, {'limit': 101}, {'limit': 'abc'}, {'limit': '1.5'}, {'limit': ''},
    {'offset': -1}, {'offset': 'abc'}, {'offset': '1.5'}, {'offset': ''},
    {'status': 'unknown'}, {'status': 'RUNNING'}, {'status': ''}, {'status': 'blocked'},
])
def test_invalid_page_parameters_rejected_without_decryption(client, params):
    store = client.app.state.store
    seed_history(store, 1)
    with patch.object(store, '_decode', wraps=store._decode) as decrypt:
        response = client.get('/api/runs', params=params)
    assert response.status_code == 422
    assert decrypt.call_count == 0


def test_maximum_limit_is_accepted(client):
    seed_history(client.app.state.store, 3)
    page = get_page(client, limit=100)
    assert len(page['items']) == 3 and page['limit'] == 100


@pytest.mark.parametrize('q', ['', '   '])
def test_empty_search_uses_sql_limit_before_decryption(client, q):
    store = client.app.state.store
    seed_history(store, 30)
    statements = []

    def observe(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith('SELECT') and 'jobs.payload' in statement:
            statements.append(statement)

    event.listen(store.engine, 'before_cursor_execute', observe)
    try:
        with patch.object(store, '_decode', wraps=store._decode) as decrypt:
            page = get_page(client, q=q, limit=3, offset=2, status='passed')
    finally:
        event.remove(store.engine, 'before_cursor_execute', observe)
    assert len(page['items']) == 3 and page['total'] == 5
    assert decrypt.call_count == 3
    assert len(statements) == 1
    sql = statements[0]
    assert 'jobs.status = ' in sql and 'LIMIT' in sql and 'OFFSET' in sql
    assert 'jobs.created DESC, jobs.id DESC' in sql


@pytest.mark.parametrize('q,status,offset,expected_ids,total', [
    ('cHeCkOuT', None, 1, ['history-0010', 'history-0009'], 12),
    ('HISTORY-000', None, 2, ['history-0007', 'history-0006'], 10),
    ('checkout', 'passed', 0, ['history-0008', 'history-0002'], 2),
    ('Checkout 0004', None, 0, ['history-0004'], 1),
    ('no matching name', None, 0, [], 0),
    ('checkout', None, 99, [], 12),
    ('Original response', None, 0, [], 0),
])
def test_search_matches_only_name_or_id_and_counts_all_matches(client, q, status, offset, expected_ids, total):
    seed_history(client.app.state.store, 12)
    params = {'q': q, 'limit': 2, 'offset': offset}
    if status:
        params['status'] = status
    page = get_page(client, **params)
    assert [run['id'] for run in page['items']] == expected_ids
    assert page['total'] == total
    assert page['activeTotal'] == 4


def test_encrypted_name_search_streams_rows_in_bounded_batches(client):
    store = client.app.state.store
    seed_history(store, 47)
    batch_sizes = []

    def observe(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith('SELECT') and 'jobs.payload' in statement:
            batch_sizes.append(context.execution_options.get('yield_per'))

    event.listen(store.engine, 'before_cursor_execute', observe)
    try:
        with patch.object(store, '_decode', wraps=store._decode) as decrypt:
            page = get_page(client, q='checkout', limit=2, offset=25)
    finally:
        event.remove(store.engine, 'before_cursor_execute', observe)
    assert len(page['items']) == 2 and page['total'] == 47
    assert decrypt.call_count == 47  # Encrypted names require an exhaustive streamed scan.
    assert len(batch_sizes) == 1 and 0 < (batch_sizes[0] or 0) <= 100


def test_historical_snapshot_redacted_before_summary_projection(client):
    import uuid
    store = client.app.state.store
    historical_token = uuid.uuid4().hex
    # This value exists only in the run's old snapshot, not in any current entity.
    run = store.create_run({
        'name': 'Historical ' + historical_token, 'environmentId': 'removed-env', 'changeId': None,
        'caseIds': ['case'], 'snapshot': {'environment': {'secrets': {'TOKEN': historical_token}}},
    })
    for path in ('/api/runs', '/api/bootstrap'):
        response = client.get(path)
        assert historical_token not in response.text
        data = response.json()
        summaries = data['runs'] if path.endswith('bootstrap') else data['items']
        assert summaries[0]['name'] == 'Historical [REDACTED]'
        assert summaries[0]['id'] == run['id']
        assert set(summaries[0]) == SUMMARY_FIELDS
    assert store.get_run(run['id'])['name'] == run['name']
    assert get_page(client, q=historical_token)['total'] == 0
    assert get_page(client, q='Historical [REDACTED]')['total'] == 1


def test_run_search_and_summaries_avoid_redacting_full_result_payloads(client):
    store = client.app.state.store
    seed_history(store, 5, large_body='large response ' * 1000)
    with patch('backend.app._public', side_effect=AssertionError('run list must project before redacting')):
        page = get_page(client, q='checkout', limit=2, offset=1)
    assert [run['id'] for run in page['items']] == ['history-0003', 'history-0002']
    assert page['total'] == 5
    assert all(set(run) == SUMMARY_FIELDS for run in page['items'])


def test_detail_and_json_report_keep_original_full_results(client):
    store = client.app.state.store
    original = seed_history(store, 7, large_body='large response ' * 1000)[0]
    # Select an older run omitted entirely from bootstrap's latest five.
    summary = get_page(client, offset=6)['items'][0]
    assert 'results' not in summary and summary['id'] == original['id']
    for suffix in ('', '/report?format=json'):
        response = client.get('/api/runs/' + original['id'] + suffix)
        assert response.status_code == 200
        detail = response.json()
        for key in ('results', 'logs', 'analysis', 'caseIds', 'scenarioIds'):
            assert detail[key] == original[key]
        assert 'snapshot' not in detail


def configuration_run(client):
    store = client.app.state.store
    system = store.put('systems', {'name': '配置系统', 'code': 'config'})
    collection = store.put('collections', {'collection': {'item': [
        {'id': 'leaf', 'request': {'method': 'GET', 'url': '/health'}}]}})
    case = store.put('cases', {'title': '配置用例', 'systemId': system['id'],
                               'collectionId': collection['id'], 'itemId': 'leaf',
                               'request': {'headers': {'Authorization': 'old-private-credential'}}})
    scenario = store.put('scenarios', {'name': '配置场景', 'steps': [{'caseId': case['id']}]})
    env = store.put('environments', {'name': '配置环境', 'secrets': {'TOKEN': 'old-env-credential'}})
    response = client.post('/api/runs', json={'name': '配置快照', 'environmentId': env['id'],
                                              'caseIds': [case['id']], 'scenarioIds': [scenario['id']]})
    assert response.status_code == 200
    return store.get_run(response.json()['id']), {'cases': case, 'scenarios': scenario,
                                                 'environments': env, 'collections': collection}


def test_run_configuration_changes_ignore_timestamps_and_unselected_assets(client):
    original, assets = configuration_run(client)
    store = client.app.state.store
    for kind, asset in assets.items():
        store.put(kind, asset)  # A no-op save changes updatedAt, not execution configuration.
    store.put('cases', {'title': '未选中的新用例'})
    response = client.get('/api/runs/' + original['id'])
    assert response.json()['configurationChanges'] == []
    assert store.get_run(original['id']) == original


@pytest.mark.parametrize('kind,label', [
    ('cases', '用例配置'), ('scenarios', '场景配置'),
    ('environments', '环境配置'), ('collections', 'Postman 集合'),
])
@pytest.mark.parametrize('deleted', [False, True])
def test_run_configuration_changes_only_expose_categories(client, kind, label, deleted):
    original, assets = configuration_run(client)
    store = client.app.state.store
    asset = assets[kind]
    if deleted:
        store.delete(kind, asset['id'])
    else:
        patches = {'cases': {'request': {'headers': {'Authorization': 'new-private-credential'}}},
                   'scenarios': {'steps': []}, 'environments': {'secrets': {'TOKEN': 'new-env-credential'}},
                   'collections': {'collection': {'auth': {'type': 'bearer', 'bearer': [
                       {'key': 'token', 'value': 'collection-private-credential'}]}, 'item': []}}}
        store.put(kind, dict(asset, **patches[kind]))
    statements = []
    def observe(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)
    event.listen(store.engine, 'before_cursor_execute', observe)
    try:
        response = client.get('/api/runs/' + original['id'])
    finally:
        event.remove(store.engine, 'before_cursor_execute', observe)
    assert response.json()['configurationChanges'] == [label]
    for secret in ('old-private-credential', 'old-env-credential', 'new-private-credential',
                   'new-env-credential', 'collection-private-credential'):
        assert secret not in response.text
    assert 'snapshot' not in response.json()
    assert not any(sql.lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE')) for sql in statements)
    assert store.get_run(original['id']) == original


@pytest.mark.parametrize('field,label', [
    ('cases', '用例配置'), ('scenarios', '场景配置'),
    ('environment', '环境配置'), ('collections', 'Postman 集合'),
])
def test_legacy_missing_snapshot_sections_never_claim_configuration_unchanged(client, field, label):
    original, _ = configuration_run(client)
    original['snapshot'].pop(field)
    legacy = client.app.state.store.create_run(original)
    assert client.get('/api/runs/' + legacy['id']).json()['configurationChanges'] == [label]


@pytest.mark.parametrize('section,label', [('cases', '用例配置'), ('collections', 'Postman 集合')])
def test_incomplete_snapshot_references_never_claim_configuration_unchanged(client, section, label):
    original, _ = configuration_run(client)
    original['caseIds'] = []  # A scenario-only run still needs its leaf case snapshots.
    original['snapshot'][section] = {} if section == 'collections' else []
    legacy = client.app.state.store.create_run(original)
    assert client.get('/api/runs/' + legacy['id']).json()['configurationChanges'] == [label]


def test_run_without_snapshot_reports_all_unverifiable_configuration_categories(client):
    original, _ = configuration_run(client)
    original.pop('snapshot')
    legacy = client.app.state.store.create_run(original)
    assert client.get('/api/runs/' + legacy['id']).json()['configurationChanges'] == [
        '用例配置', '场景配置', '环境配置', 'Postman 集合']


def benchmark_history():
    """Opt-in benchmark; all data lives in disposable temporary databases."""
    import tempfile
    import time
    from pathlib import Path
    from statistics import median
    from backend.app import _public_list

    measurements = []
    for count in (10, 100, 500):
        with tempfile.TemporaryDirectory(prefix='radar-history-bench-') as directory:
            config = Config(data_dir=Path(directory), run_worker=False)
            with TestClient(create_app(config), base_url='http://127.0.0.1') as instance:
                store = instance.app.state.store
                seed_history(store, count, large_body='x' * (64 * 1024))
                # Legacy reference is isolated, sequential, and never hits workspace data.
                start = time.perf_counter()
                with patch.object(store, '_decode', wraps=store._decode) as decrypt:
                    legacy = json.dumps(_public_list(store, store.list_runs()), ensure_ascii=False).encode()
                baseline = {'elapsedMs': round((time.perf_counter() - start) * 1000, 2),
                            'bytes': len(legacy), 'decryptCalls': decrypt.call_count}
                del legacy
                endpoints = {}
                for endpoint in ('/api/bootstrap', '/api/runs'):
                    timings = []
                    for _ in range(3):
                        start = time.perf_counter()
                        with patch.object(store, '_decode', wraps=store._decode) as decrypt:
                            response = instance.get(endpoint)
                        timings.append((time.perf_counter() - start) * 1000)
                        assert response.status_code == 200
                        expected = min(count, 5 if endpoint.endswith('bootstrap') else 20)
                        assert decrypt.call_count == expected
                    endpoints[endpoint] = {'medianMs': round(median(timings), 2),
                                           'bytes': len(response.content), 'decryptCalls': decrypt.call_count}
                measurements.append({'runs': count, 'resultBodyBytesPerRun': 65536,
                                     'legacyFullList': baseline, 'endpoints': endpoints})
    print(json.dumps(measurements, indent=2))


if __name__ == '__main__':
    benchmark_history()
