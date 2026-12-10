import importlib.util
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import weakref

import pytest
from sqlalchemy import event, insert


def test_storage_module_exists():
    assert Path('backend/store.py').exists(), 'persistent storage is not implemented'


def make_store(tmp_path):
    from backend.config import Config
    from backend.store import Store
    return Store(Config(database_url='sqlite:///' + str(tmp_path / 'test.db'), data_dir=tmp_path, run_worker=False))


def test_encrypted_persistence_and_stable_key(tmp_path):
    store = make_store(tmp_path)
    saved = store.put('environments', {'name': 'local', 'secrets': {'token': 'sensitive-value-7301'}})
    assert store.get('environments', saved['id'])['secrets']['token'] == 'sensitive-value-7301'
    assert b'sensitive-value-7301' not in (tmp_path / 'test.db').read_bytes()
    assert make_store(tmp_path).get('environments', saved['id']) == saved
    assert (tmp_path / 'secret.key').stat().st_mode & 0o777 == 0o600
    assert store.delete('environments', saved['id'])
    assert store.get('environments', saved['id']) is None


def test_simultaneous_first_start_uses_one_key_and_schema(tmp_path):
    with ThreadPoolExecutor(max_workers=4) as pool:
        stores = list(pool.map(lambda _: make_store(tmp_path), range(4)))
    saved = stores[0].put('systems', {'name': 'shared'})
    assert all(store.get('systems', saved['id'])['name'] == 'shared' for store in stores)


def test_job_claim_is_atomic_and_snapshot_is_immutable(tmp_path):
    store = make_store(tmp_path)
    payload = {'name': 'one', 'caseIds': ['c'], 'snapshot': {'cases': [{'id': 'c', 'title': 'original'}]}}
    run = store.create_run(payload)
    payload['snapshot']['cases'][0]['title'] = 'changed'
    with ThreadPoolExecutor(max_workers=4) as pool:
        claimed = list(pool.map(lambda n: store.claim_run(str(n)), range(4)))
    assert sum(item is not None for item in claimed) == 1
    actual = store.get_run(run['id'])
    assert actual['snapshot']['cases'][0]['title'] == 'original'
    assert actual['status'] == 'running'
    assert store.cancel_run(run['id'])['cancelRequested']
    assert store.is_cancelled(run['id'])


def test_queued_cancel_does_not_run(tmp_path):
    store = make_store(tmp_path)
    run = store.create_run({'name': 'cancel', 'caseIds': [], 'snapshot': {}})
    assert store.cancel_run(run['id'])['status'] == 'cancelled'
    assert store.claim_run('worker') is None


def test_finished_job_cannot_be_cancelled_or_overwritten(tmp_path):
    store = make_store(tmp_path)
    run = store.create_run({'name': 'pass', 'snapshot': {}})
    running = store.claim_run('one')
    running['status'] = 'passed'
    store.update_run(running)
    assert store.cancel_run(run['id'])['status'] == 'passed'
    assert not store.get_run(run['id']).get('cancelRequested', False)


def test_cancel_does_not_overwrite_concurrent_worker_progress(tmp_path):
    from sqlalchemy import event
    for initial in ('queued', 'running'):
        store = make_store(tmp_path)
        worker = make_store(tmp_path)
        created = store.create_run({'name': initial, 'snapshot': {}})
        running = worker.claim_run('worker') if initial == 'running' else None
        raced = False

        def advance_worker(conn, cursor, statement, parameters, context, executemany):
            nonlocal raced, running
            if not raced and statement.startswith('UPDATE jobs') and 'cancel=' in statement:
                raced = True
                running = running or worker.claim_run('worker')
                running['results'] = [{'status': 'passed', 'name': 'already executed'}]
                assert worker.update_run(running)

        event.listen(store.engine, 'before_cursor_execute', advance_worker)
        cancelled = store.cancel_run(created['id'])
        assert raced
        assert cancelled['status'] == 'running'
        assert cancelled['cancelRequested'] is True
        assert cancelled['results'] == [{'status': 'passed', 'name': 'already executed'}]
        running['status'] = 'cancelled'
        assert worker.update_run(running)
        store.close()
        worker.close()


def test_stale_jobs_fail_instead_of_replaying_requests(tmp_path):
    store = make_store(tmp_path)
    run = store.create_run({'name': 'interrupted', 'snapshot': {}})
    store.claim_run('dead')
    store.recover_stale(-1)
    actual = store.get_run(run['id'])
    assert actual['status'] == 'error'
    assert '中断' in actual['error']


@pytest.fixture
def change_history(tmp_path):
    store = make_store(tmp_path)
    scans = []

    def observe(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith('SELECT') and 'jobs.payload' in statement:
            scans.append((statement, context.execution_options.get('yield_per')))

    event.listen(store.engine, 'before_cursor_execute', observe)
    try:
        yield store, scans
    finally:
        event.remove(store.engine, 'before_cursor_execute', observe)
        store.close()


def seed_change_history(store, change_ids, *, tied=False, body_size=0):
    # Keep only one payload while seeding, not a collection of large responses.
    with store.engine.begin() as conn:
        for index, change_id in enumerate(change_ids):
            run = {'id': 'change-run-%04d' % index, 'status': 'queued', 'cancelRequested': False,
                   'results': [{'response': {'body': 'x' * body_size}}],
                   'snapshot': {'cases': []}, 'analysis': {'sourceFingerprint': 'original'}}
            if change_id is not None:
                run['changeId'] = change_id
            conn.execute(insert(store.jobs).values(
                id=run['id'], status='failed', cancel=1, payload=store._encode(run),
                created=1000 if tied else 1000 + index))


def test_latest_runs_for_no_changes_does_not_scan(change_history):
    store, scans = change_history
    seed_change_history(store, ['other'])
    assert store.latest_runs_for_changes([]) == {}
    assert scans == []


def test_latest_runs_for_changes_stops_decrypting_when_all_found(change_history, monkeypatch):
    store, scans = change_history
    seed_change_history(store, ['change-b'] * 40 + ['change-b', 'change-a', 'change-a', None])
    decoded_ids = []
    decode = store._decode

    def observe_decode(value):
        run = decode(value)
        decoded_ids.append(run['id'])
        return run

    monkeypatch.setattr(store, '_decode', observe_decode)
    latest = store.latest_runs_for_changes(['change-a', 'change-b', 'change-a'])
    assert {key: run['id'] for key, run in latest.items()} == {
        'change-a': 'change-run-0042', 'change-b': 'change-run-0040'}
    assert decoded_ids == ['change-run-%04d' % index for index in (43, 42, 41, 40)]
    assert all(run['status'] == 'failed' and run['cancelRequested'] for run in latest.values())
    assert all(run['analysis']['sourceFingerprint'] == 'original' for run in latest.values())
    assert len(scans) == 1
    sql, batch_size = scans[0]
    assert 'jobs.created DESC, jobs.id DESC' in sql
    assert 0 < (batch_size or 0) <= 20


def test_latest_runs_for_changes_breaks_created_ties_by_descending_id(change_history):
    store, scans = change_history
    seed_change_history(store, ['change-a'] * 4, tied=True)
    latest = store.latest_runs_for_changes({'change-a'})
    assert latest['change-a']['id'] == 'change-run-0003'
    assert len(scans) == 1


def test_missing_change_scans_once_without_retaining_all_large_payloads(change_history, monkeypatch):
    store, scans = change_history
    seed_change_history(store, ('change-a' if index == 63 else None for index in range(67)),
                        body_size=128 * 1024)
    live_runs = weakref.WeakValueDictionary()
    decoded_count = peak_live = 0
    decode = store._decode

    class TrackedRun(dict):
        pass

    def observe_decode(value):
        nonlocal decoded_count, peak_live
        run = TrackedRun(decode(value))
        live_runs[run['id']] = run
        decoded_count += 1
        peak_live = max(peak_live, len(live_runs))
        return run

    # Unlike a Mock, this observer never retains ciphertext arguments or results.
    monkeypatch.setattr(store, '_decode', observe_decode)
    latest = store.latest_runs_for_changes({'change-a', 'missing'})
    assert set(latest) == {'change-a'}
    assert latest['change-a']['id'] == 'change-run-0063'
    assert len(latest['change-a']['results'][0]['response']['body']) == 128 * 1024
    assert decoded_count == 67
    # One retained match, plus the previous/current row during assignment.
    assert peak_live <= 3
    assert set(live_runs) == {'change-run-0063'}
    assert len(scans) == 1
    assert 0 < (scans[0][1] or 0) <= 20


def test_latest_runs_for_changes_returns_missing_when_no_runs_are_bound(change_history):
    store, scans = change_history
    seed_change_history(store, [None, 'other', None])
    assert store.latest_runs_for_changes({'missing-a', 'missing-b'}) == {}
    assert len(scans) == 1
