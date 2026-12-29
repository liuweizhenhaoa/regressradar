"""环境连通性一键测试：POST /api/environments/{id}/probe 只读探测 baseUrl 并持久化摘要。"""
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config


@pytest.fixture
def target():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            status = 404 if self.path == '/missing' else 200
            data = b'{"code":0}'
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield 'http://127.0.0.1:%s' % httpd.server_port
    httpd.shutdown()
    httpd.server_close()
    thread.join()


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as instance:
        yield instance


def _env(client, base_url, secrets=None):
    payload = {'name': '探测环境', 'baseUrl': base_url, 'variables': {'tenant': 'demo'}}
    if secrets is not None:
        payload['secrets'] = secrets
    return client.post('/api/environments', json=payload).json()


def _closed_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


def test_reachable_target_persists_probe_summary(client, target):
    env = _env(client, target)
    response = client.post('/api/environments/{}/probe'.format(env['id']))
    assert response.status_code == 200
    result = response.json()
    assert result['ok'] is True and result['status'] == 200
    assert isinstance(result['latencyMs'], int) and result['latencyMs'] >= 0
    assert '目标可达' in result['message'] and result['at']
    stored = client.get('/api/environments/{}'.format(env['id'])).json()
    assert stored['probe'] == {key: result[key] for key in ('ok', 'status', 'latencyMs', 'at')}


def test_business_status_codes_still_mean_reachable(client, target):
    env = _env(client, target + '/missing')
    result = client.post('/api/environments/{}/probe'.format(env['id'])).json()
    assert result['ok'] is True and result['status'] == 404
    assert '业务状态码' in result['message']


def test_unreachable_target_reports_chinese_guidance(client):
    env = _env(client, 'http://127.0.0.1:{}'.format(_closed_port()))
    result = client.post('/api/environments/{}/probe'.format(env['id'])).json()
    assert result['ok'] is False and result['status'] is None
    assert '无法连通目标地址' in result['message'] and '服务已启动' in result['message']
    stored = client.get('/api/environments/{}'.format(env['id'])).json()
    assert stored['probe']['ok'] is False


def test_missing_base_url_short_circuits(client):
    env = _env(client, '')
    result = client.post('/api/environments/{}/probe'.format(env['id'])).json()
    assert result['ok'] is False and result['latencyMs'] is None
    assert '未配置基础地址' in result['message']


def test_invalid_scheme_rejected_without_request(client):
    env = _env(client, 'http://127.0.0.1:1')
    # 模拟历史脏数据：创建接口已拦截非法协议，这里直接改写存储记录。
    store = client.app.state.store
    record = store.get('environments', env['id'])
    record['baseUrl'] = 'ftp://example.invalid'
    store.put('environments', record)
    result = client.post('/api/environments/{}/probe'.format(env['id'])).json()
    assert result['ok'] is False and 'HTTP(S) URL' in result['message']


def test_unknown_environment_returns_404(client):
    assert client.post('/api/environments/missing/probe').status_code == 404


def test_probe_never_leaks_or_mutates_secrets(client, target):
    env = _env(client, target, secrets={'agentToken': 'probe-secret-value'})
    before = client.get('/api/environments/{}'.format(env['id'])).json()
    response = client.post('/api/environments/{}/probe'.format(env['id']))
    assert 'probe-secret-value' not in response.text
    stored = client.get('/api/environments/{}'.format(env['id'])).json()
    assert stored['secretKeys'] == ['agentToken']
    assert stored['variables'] == {'tenant': 'demo'}
    # probe 不追加变更日志。
    assert len(stored.get('changeLog') or []) == len(before.get('changeLog') or [])
    # 同地址编辑保存后 probe 摘要仍在，密钥不受影响。
    updated = client.put('/api/environments/{}'.format(env['id']),
                         json={'name': '探测环境', 'baseUrl': target, 'variables': {'tenant': 'demo'}}).json()
    assert updated['probe']['ok'] is True
    assert updated['secretKeys'] == ['agentToken']


def test_probe_invalidated_when_base_url_changes(client, target):
    env = _env(client, target)
    client.post('/api/environments/{}/probe'.format(env['id']))
    updated = client.put('/api/environments/{}'.format(env['id']),
                         json={'name': '探测环境', 'baseUrl': target + '/other', 'variables': {'tenant': 'demo'}}).json()
    assert 'probe' not in updated


def test_override_probes_given_url_without_persisting(client, target):
    # 快照预检：环境当前地址不可达，覆盖地址可达；只探测覆盖目标且不写摘要。
    env = _env(client, 'http://127.0.0.1:{}'.format(_closed_port()))
    response = client.post('/api/environments/{}/probe'.format(env['id']), json={'baseUrl': target})
    assert response.status_code == 200
    result = response.json()
    assert result['ok'] is True and result['status'] == 200 and result['baseUrl'] == target
    stored = client.get('/api/environments/{}'.format(env['id'])).json()
    assert 'probe' not in stored


def test_override_unreachable_keeps_existing_summary(client, target):
    env = _env(client, target)
    assert client.post('/api/environments/{}/probe'.format(env['id'])).json()['ok'] is True
    result = client.post('/api/environments/{}/probe'.format(env['id']),
                         json={'baseUrl': 'http://127.0.0.1:{}'.format(_closed_port())}).json()
    assert result['ok'] is False and '无法连通目标地址' in result['message']
    stored = client.get('/api/environments/{}'.format(env['id'])).json()
    assert stored['probe']['ok'] is True


def test_override_equal_to_record_still_skips_persistence(client, target):
    env = _env(client, target)
    result = client.post('/api/environments/{}/probe'.format(env['id']), json={'baseUrl': target}).json()
    assert result['ok'] is True and result['baseUrl'] == target
    stored = client.get('/api/environments/{}'.format(env['id'])).json()
    assert 'probe' not in stored


def test_override_works_when_record_has_no_base_url(client, target):
    env = _env(client, '')
    result = client.post('/api/environments/{}/probe'.format(env['id']), json={'baseUrl': target}).json()
    assert result['ok'] is True and result['baseUrl'] == target
    stored = client.get('/api/environments/{}'.format(env['id'])).json()
    assert 'probe' not in stored


def test_invalid_override_rejected_with_422(client, target):
    env = _env(client, target)
    for bad in ('ftp://example.invalid', 'not-a-url', ''):
        response = client.post('/api/environments/{}/probe'.format(env['id']), json={'baseUrl': bad})
        assert response.status_code == 422
        assert 'HTTP(S) URL' in response.json()['detail']
    stored = client.get('/api/environments/{}'.format(env['id'])).json()
    assert 'probe' not in stored


def test_empty_body_keeps_legacy_persisting_behavior(client, target):
    env = _env(client, target)
    response = client.post('/api/environments/{}/probe'.format(env['id']), content=b'')
    assert response.status_code == 200
    result = response.json()
    assert result['ok'] is True and result['baseUrl'] == target
    stored = client.get('/api/environments/{}'.format(env['id'])).json()
    assert stored['probe'] == {key: result[key] for key in ('ok', 'status', 'latencyMs', 'at')}


def test_probe_does_not_send_auth_headers(client):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            seen.append(dict(self.headers))
            self.send_response(200)
            self.send_header('Content-Length', '2')
            self.end_headers()
            self.wfile.write(b'ok')

    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        env = _env(client, 'http://127.0.0.1:%s' % httpd.server_port, secrets={'agentToken': 'probe-secret-value'})
        client.post('/api/environments/{}/probe'.format(env['id']))
        assert seen, 'probe 应真实发起一次 GET'
        for headers in seen:
            lowered = {key.lower(): value for key, value in headers.items()}
            assert 'x-agent-auth' not in lowered and 'authorization' not in lowered
            assert 'probe-secret-value' not in str(headers)
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join()