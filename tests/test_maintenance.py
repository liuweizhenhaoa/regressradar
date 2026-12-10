import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config


def _client(tmp_path):
    return TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1')


def _post(client, kind, value):
    response = client.post('/api/' + kind, json=value)
    assert response.status_code in (200, 201), response.text
    return response.json()


def test_residue_cleanup_previews_and_preserves_real_assets(tmp_path):
    with _client(tmp_path) as client:
        real = _post(client, 'systems', {'name': '交易服务', 'code': 'trade'})
        real_case = _post(client, 'cases', {'title': '真实用例', 'systemId': real['id'], 'automation': 'http',
                                            'request': {'url': '/health'}})
        real_env = _post(client, 'environments', {'name': '真实环境', 'baseUrl': 'http://host.docker.internal:8766'})
        residue = _post(client, 'systems', {'name': '容器验收 radar-verify-abc', 'code': 'radar-verify-abc'})
        residue_case = _post(client, 'cases', {'title': '验收用例', 'systemId': residue['id'], 'automation': 'http',
                                               'request': {'url': '/health'}})
        _post(client, 'scenarios', {'name': '验收场景', 'systemId': residue['id'],
                                    'steps': [{'caseId': residue_case['id']}]})
        residue_env = _post(client, 'environments', {'name': '独立容器测试目标', 'baseUrl': 'http://radar-verify-abc:8766'})

        plan = client.post('/api/maintenance/cleanup', json={'prefix': 'radar-verify-', 'apply': False}).json()
        assert plan['counts']['systems'] == 1
        assert plan['counts']['environments'] == 1
        assert plan['counts']['cases'] == 1
        assert plan['counts']['scenarios'] == 1
        assert plan['remaining'] == {'systems': 1, 'environments': 1}
        assert {item['name'] for item in plan['objects']['systems']} == {'容器验收 radar-verify-abc'}

        result = client.post('/api/maintenance/cleanup', json={'prefix': 'radar-verify-', 'apply': True}).json()
        assert result['total'] >= 5
        data = client.get('/api/bootstrap').json()
        assert [system['code'] for system in data['systems']] == ['trade']
        assert {case['id'] for case in data['cases']} == {real_case['id']}
        assert {env['id'] for env in data['environments']} == {real_env['id']}
        assert residue['id'] not in {system['id'] for system in data['systems']}
        assert residue_env['id'] not in {env['id'] for env in data['environments']}


def test_residue_referenced_by_real_scenario_is_blocked(tmp_path):
    with _client(tmp_path) as client:
        real = _post(client, 'systems', {'name': '交易服务', 'code': 'trade'})
        residue = _post(client, 'systems', {'name': '容器验收 radar-verify-def', 'code': 'radar-verify-def'})
        residue_case = _post(client, 'cases', {'title': '验收用例', 'systemId': residue['id'], 'automation': 'http',
                                               'request': {'url': '/health'}})
        _post(client, 'scenarios', {'name': '真实链路', 'systemId': real['id'],
                                    'steps': [{'caseId': residue_case['id']}]})
        plan = client.post('/api/maintenance/cleanup', json={'prefix': 'radar-verify-', 'apply': False}).json()
        assert plan['counts']['systems'] == 0
        assert plan['counts']['cases'] == 0
        assert any(item['id'] == residue_case['id'] and '真实场景' in item['reason'] for item in plan['blocked'])
        result = client.post('/api/maintenance/cleanup', json={'prefix': 'radar-verify-', 'apply': True}).json()
        assert result['total'] == 0
        codes = {system['code'] for system in client.get('/api/bootstrap').json()['systems']}
        assert codes == {'trade', 'radar-verify-def'}


def test_environment_change_log_records_actor_time_and_fields_without_values(tmp_path):
    with _client(tmp_path) as client:
        created = client.post('/api/environments', json={
            'name': '验收环境', 'baseUrl': 'http://host.docker.internal:8766',
            'secrets': {'token': 'mock-token-value'}, 'actor': '张三',
        }).json()
        assert created['changeLog'][-1]['actor'] == '张三'
        assert 'secrets.token' in created['changeLog'][-1]['fields']
        assert 'mock-token-value' not in json.dumps(created, ensure_ascii=False)

        updated = client.put('/api/environments/' + created['id'], headers={'X-Radar-Actor': 'li-si'}, json={
            'name': '验收环境', 'baseUrl': 'http://host.docker.internal:8766',
            'secrets': {'token': 'rotated-token-value'},
        }).json()
        assert len(updated['changeLog']) == 2
        assert updated['changeLog'][-1]['actor'] == 'li-si'
        assert 'secrets.token' in updated['changeLog'][-1]['fields']
        assert 'rotated-token-value' not in json.dumps(updated, ensure_ascii=False)

        renamed = client.put('/api/environments/' + created['id'], json={
            'name': '验收环境改名', 'baseUrl': 'http://host.docker.internal:8766',
        }).json()
        assert len(renamed['changeLog']) == 3
        assert renamed['changeLog'][-1]['fields'] == ['name']

        deleted = client.put('/api/environments/' + created['id'], json={
            'name': '验收环境改名', 'baseUrl': 'http://host.docker.internal:8766',
            'deleteSecretKeys': ['token'],
        }).json()
        assert len(deleted['changeLog']) == 4
        assert 'secrets.token' in deleted['changeLog'][-1]['fields']


def test_bulk_base_url_preview_apply_and_invalid_guard(tmp_path):
    with _client(tmp_path) as client:
        first = _post(client, 'environments', {'name': '交易联调', 'baseUrl': 'http://host.docker.internal:8766'})
        second = _post(client, 'environments', {'name': 'TradeAgent', 'baseUrl': 'http://host.docker.internal:18080'})
        untouched = _post(client, 'environments', {'name': '外部', 'baseUrl': 'https://api.example.com'})
        preview = client.post('/api/environments/bulk-update', json={
            'match': 'host.docker.internal', 'replace': '127.0.0.1', 'apply': False,
        }).json()
        assert preview['count'] == 2
        assert {item['id'] for item in preview['items']} == {first['id'], second['id']}

        invalid = client.post('/api/environments/bulk-update', json={
            'match': 'host.docker.internal', 'replace': 'bad host', 'apply': False,
        }).json()
        assert invalid['count'] == 0 and len(invalid['invalid']) == 2

        applied = client.post('/api/environments/bulk-update', json={
            'match': 'host.docker.internal', 'replace': '127.0.0.1', 'actor': '迁移脚本', 'apply': True,
        }).json()
        assert applied['applied'] == 2
        data = {env['id']: env for env in client.get('/api/bootstrap').json()['environments']}
        assert data[first['id']]['baseUrl'] == 'http://127.0.0.1:8766'
        assert data[second['id']]['baseUrl'] == 'http://127.0.0.1:18080'
        assert data[untouched['id']]['baseUrl'] == 'https://api.example.com'
        assert data[first['id']]['changeLog'][-1]['action'] == 'bulk-base-url'
        assert data[first['id']]['changeLog'][-1]['actor'] == '迁移脚本'


class _EchoHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        data = json.dumps({'path': self.path, 'token': self.headers.get('X-Token')}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def test_quick_request_returns_status_duration_and_redacts_secret(tmp_path):
    server = ThreadingHTTPServer(('127.0.0.1', 0), _EchoHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with _client(tmp_path) as client:
            environment = _post(client, 'environments', {
                'name': '本地', 'baseUrl': 'http://127.0.0.1:%s' % server.server_port,
                'secrets': {'token': 'mock-token-value'},
            })
            result = client.post('/api/quick-requests', json={
                'environmentId': environment['id'], 'method': 'GET', 'url': '/health',
                'headers': {'X-Token': '{{token}}'}, 'body': '', 'timeout': 5,
            })
            assert result.status_code == 200, result.text
            payload = result.json()
            assert payload['httpStatus'] == 200
            assert payload['executionStatus'] == 'passed'
            assert isinstance(payload['durationMs'], (int, float))
            assert payload['request']['url'] == 'http://127.0.0.1:%s/health' % server.server_port
            assert 'mock-token-value' not in result.text
            assert '[REDACTED]' in payload['response']['body']

            failed = client.post('/api/quick-requests', json={
                'environmentId': environment['id'], 'method': 'GET', 'url': 'http://127.0.0.1:1/unreachable',
                'timeout': 2,
            }).json()
            assert failed['httpStatus'] is None and failed['error']
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
