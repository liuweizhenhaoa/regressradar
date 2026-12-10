import os
import secrets
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import psycopg


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    name = 'radar-acceptance-' + uuid.uuid4().hex[:10]
    password = secrets.token_hex(24)
    subprocess.run(['docker', 'run', '--rm', '-d', '--name', name, '-e', 'POSTGRES_PASSWORD=' + password,
                    '-e', 'POSTGRES_DB=radar_test', '-p', '127.0.0.1::5432', 'postgres:17-alpine'], check=True, capture_output=True)
    try:
        mapping = subprocess.check_output(['docker', 'port', name, '5432/tcp'], text=True).strip()
        port = int(mapping.rsplit(':', 1)[1])
        dsn = 'postgresql://postgres:%s@127.0.0.1:%d/radar_test' % (password, port)
        deadline = time.monotonic() + 30
        while True:
            try:
                connection = psycopg.connect(dsn, connect_timeout=1)
                connection.close()
                break
            except psycopg.OperationalError:
                if time.monotonic() >= deadline:
                    raise RuntimeError('Test PostgreSQL did not become ready')
                time.sleep(0.2)
        from backend.config import Config
        from backend.store import Store
        with tempfile.TemporaryDirectory(prefix='radar-pg-') as folder:
            store = Store(Config(database_url=dsn, data_dir=Path(folder), mode='standalone', run_worker=False))
            record = store.put('systems', {'name': 'postgres-storage-check', 'code': 'pg'})
            assert store.get('systems', record['id'])['name'] == 'postgres-storage-check'
            run = store.create_run({'name': 'pg-claim', 'snapshot': {}})
            assert store.claim_run('first')['id'] == run['id']
            assert store.claim_run('second') is None
            store.cancel_run(run['id'])
            assert store.is_cancelled(run['id'])
            history = [store.create_run({'name': 'pg-history-%02d' % index, 'snapshot': {}}) for index in range(27)]
            first = store.list_runs_page(limit=20)
            second = store.list_runs_page(limit=20, offset=20)
            assert first['total'] == second['total'] == 28
            assert len(first['items']) == 20 and len(second['items']) == 8
            assert not {r['id'] for r in first['items']} & {r['id'] for r in second['items']}
            searched = store.list_runs_page(q='PG-HISTORY-00', status='queued')
            assert searched['total'] == 1 and searched['items'][0]['id'] == history[0]['id']
            assert store.list_runs_page(status='running')['total'] == 1
            assert store.list_runs_page(offset=100)['items'] == []
            print('PostgreSQL pagination, counts, encrypted name search and status filters: PASS', flush=True)
            store.close()
            with psycopg.connect(dsn, autocommit=True) as conn:
                conn.execute('TRUNCATE records, jobs')
        print('PostgreSQL encrypted storage and atomic job claim: PASS', flush=True)
        env = dict(os.environ, RADAR_TEST_DATABASE_URL=dsn)
        result = subprocess.run([sys.executable, '-m', 'pytest', 'tests/test_end_to_end.py::test_standalone_separate_worker_process', '-q'], cwd=str(ROOT), env=env)
        return result.returncode
    finally:
        subprocess.run(['docker', 'rm', '-f', name], check=False, stdout=subprocess.DEVNULL)


if __name__ == '__main__':
    raise SystemExit(main())
