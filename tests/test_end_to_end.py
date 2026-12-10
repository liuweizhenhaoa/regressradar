import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from backend.config import Config
from scripts.demo_target import create_server


def until_complete(client, identifier, timeout=40):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        response = client.get('/api/runs/' + identifier)
        assert response.status_code == 200, response.text
        run = response.json()
        if run['status'] not in ('queued', 'running'):
            return run
        time.sleep(0.1)
    raise AssertionError('run did not finish before deadline: ' + json.dumps(run, ensure_ascii=False))


def setup_data(client, base_url):
    response = client.post('/api/systems', json={'name': '验收交易系统', 'code': 'acceptance-' + str(time.time_ns())})
    assert response.status_code in (200, 201), response.text
    system = response.json()
    response = client.post('/api/environments', json={'name': '本地真实靶服务', 'baseUrl': base_url})
    assert response.status_code in (200, 201), response.text
    return system, response.json()


def assert_collection_chain(client, base_url):
    system, env = setup_data(client, base_url)
    collection = json.loads(Path('examples/shop.postman_collection.json').read_text())
    response = client.post('/api/import/postman', json={'collection': collection, 'systemId': system['id']})
    assert response.status_code in (200, 201), response.text
    imported = response.json()
    assert imported['count'] == 4
    payload = {'name': '真实 Postman 交易验收', 'environmentId': env['id'], 'caseIds': [], 'scenarioIds': [imported['scenarioId']], 'parallel': 2, 'retries': 0}
    created = client.post('/api/runs', json=payload)
    assert created.status_code in (200, 201, 202), created.text
    identifier = created.json()['id']
    run = until_complete(client, identifier)
    assert run['status'] == 'passed', json.dumps(run, ensure_ascii=False)
    assert len(run['results'][0]['steps']) == 4
    assert all(step['status'] == 'passed' for step in run['results'][0]['steps'])
    assert 'snapshot' not in run
    assert 'demo-token' not in json.dumps(run)
    for fmt in ('html', 'md', 'json'):
        exported = client.get('/api/runs/%s/report?format=%s' % (identifier, fmt))
        assert exported.status_code == 200
        assert '订单状态与金额一致' in exported.text
        assert 'demo-token' not in exported.text
    return identifier


def test_local_full_postman_scenario_and_persistence(tmp_path):
    from backend.app import create_app
    target = create_server(port=0)
    thread = threading.Thread(target=target.serve_forever, daemon=True)
    thread.start()
    config = Config(database_url='sqlite:///' + str(tmp_path / 'e2e.db'), data_dir=tmp_path, run_worker=True)
    try:
        with TestClient(create_app(config), base_url='http://127.0.0.1') as client:
            identifier = assert_collection_chain(client, 'http://127.0.0.1:%d' % target.server_port)
        config.run_worker = False
        with TestClient(create_app(config), base_url='http://127.0.0.1') as client:
            assert client.get('/api/runs/' + identifier).json()['status'] == 'passed'
            bootstrap = client.get('/api/bootstrap').json()
            assert len(bootstrap['cases']) == 4
            assert bootstrap['enterprise']['identity'] == 'reserved'
    finally:
        target.shutdown()
        target.server_close()


def test_standalone_separate_worker_process(tmp_path):
    from backend.app import create_app
    target = create_server(port=0)
    threading.Thread(target=target.serve_forever, daemon=True).start()
    url = os.getenv('RADAR_TEST_DATABASE_URL', 'sqlite:///' + str(tmp_path / 'separate.db'))
    config = Config(database_url=url, data_dir=tmp_path, mode='standalone', run_worker=False)
    env = dict(os.environ, DATABASE_URL=url, RADAR_DATA_DIR=str(tmp_path), RADAR_MODE='standalone')
    env.pop('RADAR_SECRET_KEY', None)
    process = None
    try:
        with TestClient(create_app(config), base_url='http://127.0.0.1') as client:
            process = subprocess.Popen([sys.executable, '-m', 'backend.worker'], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            assert_collection_chain(client, 'http://127.0.0.1:%d' % target.server_port)
    finally:
        if process:
            process.terminate()
            stdout, stderr = process.communicate(timeout=10)
            assert process.returncode in (0, -15), stderr.decode()
        target.shutdown()
        target.server_close()


def test_real_failed_assertion_retry_and_manual_block(tmp_path):
    from backend.app import create_app
    target = create_server(port=0)
    threading.Thread(target=target.serve_forever, daemon=True).start()
    try:
        with TestClient(create_app(Config(database_url='sqlite:///' + str(tmp_path / 'fail.db'), data_dir=tmp_path)), base_url='http://127.0.0.1') as client:
            system, env = setup_data(client, 'http://127.0.0.1:%d' % target.server_port)
            case = client.post('/api/cases', json={'title': '状态码错误断言', 'systemId': system['id'], 'automation': 'http', 'request': {'method': 'GET', 'url': '{{baseUrl}}/health'}, 'assertions': [{'type': 'status', 'expected': 500}]}).json()
            created = client.post('/api/runs', json={'name': '失败验收', 'environmentId': env['id'], 'caseIds': [case['id']], 'scenarioIds': [], 'retries': 1}).json()
            run = until_complete(client, created['id'])
            assert run['status'] == 'failed'
            assert len(run['results'][0]['attempts']) == 2
            assert not run['results'][0]['assertions'][0]['passed']
            manual = client.post('/api/cases', json={'title': '未绑定执行器', 'systemId': system['id'], 'automation': 'manual', 'type': 'MANUAL'}).json()
            created = client.post('/api/runs', json={'name': '手工用例不能假通过', 'environmentId': env['id'], 'caseIds': [manual['id']], 'scenarioIds': []}).json()
            run = until_complete(client, created['id'])
            assert run['status'] == 'failed'
            assert run['results'][0]['status'] == 'blocked'
    finally:
        target.shutdown()
        target.server_close()
