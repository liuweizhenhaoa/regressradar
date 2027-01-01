"""只读数据库断言（sql）：白名单、连接脱敏、真实执行与失败摘要。"""
import asyncio
import socket
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config
from backend.sql_assertion import connection_key, parse_connection, validate_sql


def _free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def test_sql_readonly_whitelist_and_connection_path_guard(tmp_path):
    assert validate_sql("SELECT status FROM demo_orders WHERE id = '1001'") == ''
    assert validate_sql('WITH x AS (SELECT 1) SELECT * FROM x') == ''
    assert '只读' in validate_sql('DELETE FROM demo_orders')
    assert '分号' in validate_sql('SELECT 1; SELECT 2')
    assert '注释' in validate_sql('SELECT 1 -- comment')
    assert '注释' in validate_sql('SELECT /* x */ 1')
    assert '关键字' in validate_sql('SELECT pg_sleep(10)')
    assert '关键字' in validate_sql('SELECT * INTO secret FROM demo_orders')
    assert validate_sql('') != ''
    assert connection_key('demo') == 'db.demo' and connection_key('bad name') == ''
    driver, params = parse_connection('sqlite:///demo.sqlite3', tmp_path)
    assert driver == 'sqlite' and params['path'] == (tmp_path / 'demo.sqlite3').resolve()
    with pytest.raises(ValueError, match='数据目录'):
        parse_connection('sqlite:///../../etc/passwd', tmp_path)
    driver, params = parse_connection('postgresql://u:p@localhost/db', tmp_path)
    assert driver == 'postgresql' and params['dsn'].startswith('postgresql://')
    with pytest.raises(ValueError, match='sqlite 或 postgresql'):
        parse_connection('mysql://u:p@localhost/db', tmp_path)


def test_sql_case_validation_and_secret_redaction(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': 'sqlsys', 'code': 'sqlsys'}).json()
        bad = client.post('/api/cases', json={'title': '坏 SQL', 'systemId': system['id'], 'automation': 'http',
                                              'request': {'url': '{{baseUrl}}/x'},
                                              'assertions': [{'type': 'sql', 'connection': 'demo', 'sql': 'DROP TABLE t', 'expected': 1}]})
        assert bad.status_code == 422 and '只读' in bad.json()['detail'][0]['msg']
        bad_conn = client.post('/api/cases', json={'title': '坏连接', 'systemId': system['id'], 'automation': 'http',
                                                   'request': {'url': '{{baseUrl}}/x'},
                                                   'assertions': [{'type': 'sql', 'connection': 'bad name', 'sql': 'SELECT 1', 'expected': 1}]})
        assert bad_conn.status_code == 422 and '连接名' in bad_conn.json()['detail'][0]['msg']
        bad_automation = client.post('/api/cases', json={'title': '浏览器 SQL', 'systemId': system['id'], 'automation': 'browser',
                                                         'request': {'url': '{{baseUrl}}/x'},
                                                         'assertions': [{'type': 'sql', 'connection': 'demo', 'sql': 'SELECT 1', 'expected': 1}]})
        assert bad_automation.status_code == 422 and 'HTTP 执行方式' in bad_automation.json()['detail'][0]['msg']
        env = client.post('/api/environments', json={'name': 'e', 'systemId': system['id'],
                                                     'secrets': {'db.demo': 'sqlite:///%s/secret.sqlite3' % tmp_path}}).json()
        assert 'secret.sqlite3' not in str(env)
        public_env = client.get('/api/environments/%s' % env['id']).json()
        assert 'secrets' not in public_env and 'db.demo' in public_env['secretKeys']
        assert 'secret.sqlite3' not in str(public_env)


def test_sql_assertion_runs_against_readonly_sqlite_and_reports_actual(tmp_path, monkeypatch):
    """真实 HTTP 请求 + 只读 SQLite 查询：通过、失败摘要列出实际值，连接串不回显。"""
    import sqlite3
    data_dir = tmp_path / 'data'
    data_dir.mkdir()
    monkeypatch.setenv('RADAR_DATA_DIR', str(data_dir))
    db_path = data_dir / 'demo.sqlite3'
    conn = sqlite3.connect(str(db_path))
    conn.execute('CREATE TABLE demo_orders (id TEXT PRIMARY KEY, status TEXT)')
    conn.execute("INSERT INTO demo_orders VALUES ('1001', 'PAID')")
    conn.commit()
    conn.close()

    port = _free_port()
    config = Config(data_dir=data_dir, run_worker=False, port=port)
    app = create_app(config)
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    try:
        client = TestClient(app, base_url='http://127.0.0.1:%d' % port)
        with client:
            from backend.worker import execute_run
            system = client.post('/api/systems', json={'name': 'sqlsys', 'code': 'sqlsys2'}).json()
            env = client.post('/api/environments', json={'name': 'e', 'systemId': system['id'],
                                                         'baseUrl': 'http://127.0.0.1:%d' % port,
                                                         'secrets': {'db.demo': 'sqlite:///' + str(db_path)}}).json()
            case = client.post('/api/cases', json={
                'title': '查单并核对落库', 'systemId': system['id'], 'automation': 'http',
                'request': {'method': 'GET', 'url': '{{baseUrl}}/api/demo/orders/1001'},
                'assertions': [
                    {'type': 'status', 'expected': 200},
                    {'type': 'sql', 'connection': 'demo',
                     'sql': "SELECT status FROM demo_orders WHERE id = '{{orderId}}'",
                     'path': 'status', 'expected': 'PAID'},
                ],
            }).json()
            # 变量替换生效：orderId 由环境变量注入 SQL。
            env = client.put('/api/environments/%s' % env['id'], json={
                'name': env['name'], 'systemId': system['id'], 'baseUrl': env['baseUrl'],
                'variables': {'orderId': '1001'},
                'secrets': {'db.demo': 'sqlite:///' + str(db_path)},
            }).json()

            run = client.post('/api/runs', json={'name': 'sql ok', 'environmentId': env['id'], 'caseIds': [case['id']]}).json()
            store = app.state.store
            claimed = store.claim_run('sql-test')
            assert claimed['id'] == run['id']
            asyncio.run(execute_run(store, claimed))
            finished = client.get('/api/runs/%s' % run['id']).json()
            assert finished['status'] == 'passed'
            sql_entry = next(a for a in finished['results'][0]['assertions'] if a['name'] == 'sql: status')
            assert sql_entry['passed'] is True and sql_entry['actual'] == 'PAID'
            assert sql_entry['query']['columns'] == ['status'] and sql_entry['query']['rowCount'] == 1

            bad = client.put('/api/cases/%s' % case['id'], json={
                **case,
                'assertions': [{'type': 'status', 'expected': 200},
                               {'type': 'sql', 'connection': 'demo', 'sql': "SELECT status FROM demo_orders WHERE id = '1001'",
                                'expected': 'CANCELLED'}],
            })
            assert bad.status_code == 200
            run2 = client.post('/api/runs', json={'name': 'sql fail', 'environmentId': env['id'], 'caseIds': [case['id']]}).json()
            claimed2 = store.claim_run('sql-test-2')
            assert claimed2['id'] == run2['id']
            asyncio.run(execute_run(store, claimed2))
            finished2 = client.get('/api/runs/%s' % run2['id']).json()
            assert finished2['status'] == 'failed'
            message = finished2['results'][0]['assertions'][1]['message']
            assert "'CANCELLED'" in message and "'PAID'" in message
            assert 'demo.sqlite3' not in str(finished2)
    finally:
        server.should_exit = True
        thread.join(timeout=5)
