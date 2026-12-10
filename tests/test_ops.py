import sqlite3
import time
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient


def make_client(tmp_path):
    from backend.app import create_app
    from backend.config import Config
    return TestClient(create_app(Config(database_url='sqlite:///' + str(tmp_path / 't.sqlite'),
                                       data_dir=tmp_path, mode='local', run_worker=False)),
                      base_url='http://127.0.0.1')


def seed_run(store, status, days_old):
    created = store.create_run({'name': 'run-' + status, 'caseIds': [], 'scenarioIds': [], 'environmentId': ''})
    when = datetime.now(timezone.utc) - timedelta(days=days_old)
    run = store.get_run(created['id'])
    run.update(status=status, finishedAt=when.isoformat(), createdAt=when.isoformat())
    with store.engine.begin() as conn:
        conn.execute(store.jobs.update().where(store.jobs.c.id == run['id']).values(
            status=status, payload=store._encode(run), created=time.time() - days_old * 86400))
    return run['id']


def test_prune_removes_only_old_finished_runs(tmp_path):
    with make_client(tmp_path) as client:
        store = client.app.state.store
        old_passed = seed_run(store, 'passed', 120)
        seed_run(store, 'failed', 120)
        old_running = seed_run(store, 'running', 120)
        recent = seed_run(store, 'passed', 2)
        response = client.post('/api/runs/prune', json={'olderThanDays': 90})
        assert response.status_code == 200, response.text
        assert response.json() == {'deleted': 2}
        remaining = {r['id'] for r in store.list_runs()}
        assert remaining == {old_running, recent}
        assert store.get_run(old_passed) is None


def test_prune_rejects_non_positive_window(tmp_path):
    with make_client(tmp_path) as client:
        assert client.post('/api/runs/prune', json={'olderThanDays': 0}).status_code == 422


def test_backup_and_restore_round_trip_while_store_open(tmp_path):
    from backend.backup import backup_sqlite, restore_sqlite
    from backend.config import Config
    from backend.store import Store
    source = tmp_path / 'live'
    source.mkdir()
    store = Store(Config(data_dir=source, run_worker=False))
    store.put('cases', {'title': '备份往返用例', 'systemId': 's', 'automation': 'manual'})
    target = tmp_path / 'backup.db'
    summary = backup_sqlite(source / 'radar.db', target)
    assert summary['integrity'] == 'ok'
    assert summary['counts']['cases'] == 1
    store.delete('cases', store.list('cases')[0]['id'])
    assert store.list('cases') == []
    restore_sqlite(target, source / 'radar.db')
    store.close()
    reopened = Store(Config(data_dir=source, run_worker=False))
    try:
        assert [c['title'] for c in reopened.list('cases')] == ['备份往返用例']
    finally:
        reopened.close()


def test_backup_cli_reports_counts(tmp_path):
    import json
    import subprocess
    import sys
    from backend.config import Config
    from backend.store import Store
    source = tmp_path / 'live'
    source.mkdir()
    store = Store(Config(data_dir=source, run_worker=False))
    store.put('systems', {'name': 'Shop', 'code': 'SHOP'})
    store.close()
    output = tmp_path / 'cli.db'
    result = subprocess.run([sys.executable, 'scripts/backup.py', '--data-dir', str(source), '--output', str(output)],
                            capture_output=True, text=True, cwd=str(__import__('pathlib').Path(__file__).resolve().parents[1]))
    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary['counts']['systems'] == 1
    with sqlite3.connect(str(output)) as conn:
        assert conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'