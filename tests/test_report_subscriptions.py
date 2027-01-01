"""套件报告推送订阅：Webhook / 邮件、执行终态自动触发、回执与脱敏。"""
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config
from backend.notifications import build_report, validate_target
from backend.worker import execute_run


class _Collector(BaseHTTPRequestHandler):
    received = []

    def do_POST(self):
        size = int(self.headers.get('Content-Length') or 0)
        self.received.append({
            'body': json.loads(self.rfile.read(size).decode('utf-8') or '{}'),
            'auth': self.headers.get('Authorization') or '',
        })
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(b'{"ok": true}')

    def log_message(self, *_args):
        pass


def _start_collector():
    _Collector.received = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), _Collector)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, 'http://127.0.0.1:%d/hook' % server.server_address[1]


def test_target_validation_and_public_token_mask(tmp_path):
    assert validate_target('email', 'qa@example.com') == 'qa@example.com'
    assert validate_target('webhook', 'http://127.0.0.1:9999/hook') == 'http://127.0.0.1:9999/hook'
    for kind, value in [('email', 'not-an-email'), ('webhook', 'ftp://x'), ('webhook', 'http://u:p@x/hook'), ('webhook', 'http://x/hook?a=1')]:
        try:
            validate_target(kind, value)
        except ValueError:
            continue
        raise AssertionError('应拒绝：%s %s' % (kind, value))
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        sub = client.post('/api/report-subscriptions', json={
            'name': '群通知', 'kind': 'webhook', 'target': 'http://127.0.0.1:9999/hook',
            'token': 'super-secret-token', 'onResult': 'failed',
        }).json()
        assert sub['hasToken'] is True and 'token' not in sub and 'super-secret-token' not in str(sub)
        updated = client.put('/api/report-subscriptions/%s' % sub['id'], json={
            'name': '群通知', 'kind': 'webhook', 'target': 'http://127.0.0.1:9999/hook',
            'onResult': 'always',
        }).json()
        assert updated['hasToken'] is True  # token 省略表示沿用
        smtp = client.put('/api/report-subscriptions/smtp', json={
            'host': 'smtp.example.com', 'port': 465, 'user': 'qa@example.com',
            'password': 'mail-secret', 'enabled': True,
        }).json()
        assert smtp['enabled'] is True and smtp['hasPassword'] is True and 'mail-secret' not in str(smtp)


def test_suite_completion_pushes_webhook_and_local_email_with_redaction(tmp_path):
    server, thread, url = _start_collector()
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    try:
        with TestClient(app, base_url='http://127.0.0.1') as client:
            system = client.post('/api/systems', json={'name': 'notify', 'code': 'notify'}).json()
            env = client.post('/api/environments', json={
                'name': 'env', 'systemId': system['id'], 'baseUrl': 'http://127.0.0.1:9',
                'secrets': {'apiToken': 'SHOULD-NOT-LEAK-12345'},
            }).json()
            case = client.post('/api/cases', json={
                'title': '失败用例', 'systemId': system['id'], 'automation': 'http',
                'request': {'method': 'GET', 'url': '{{baseUrl}}/api/orders'},
                'assertions': [{'type': 'status', 'expected': 200}],
            }).json()
            suite = client.post('/api/suites', json={
                'name': '通知套件', 'caseIds': [case['id']], 'environmentId': env['id'],
            }).json()
            webhook = client.post('/api/report-subscriptions', json={
                'name': '外部群', 'kind': 'webhook', 'target': url, 'suiteId': suite['id'],
                'token': 'hook-token', 'onResult': 'failed',
            }).json()
            email = client.post('/api/report-subscriptions', json={
                'name': '邮件组', 'kind': 'email', 'target': 'qa@example.com', 'suiteId': suite['id'],
                'onResult': 'failed',
            }).json()
            other = client.post('/api/report-subscriptions', json={
                'name': '其它套件', 'kind': 'email', 'target': 'other@example.com', 'suiteId': 'no-such-suite',
                'onResult': 'always',
            })
            assert other.status_code == 404

            store = app.state.store
            run = store.create_run({
                'name': '通知套件执行', 'suiteId': suite['id'], 'caseIds': [case['id']], 'scenarioIds': [],
                'environmentId': env['id'], 'parallel': 1, 'retries': 0, 'failFast': False,
                'snapshot': {'cases': [dict(case)], 'scenarios': [],
                             'environment': {'baseUrl': 'http://127.0.0.1:9',
                                             'secrets': {'apiToken': 'SHOULD-NOT-LEAK-12345'}},
                             'collections': {}},
            })
            claimed = store.claim_run('notify-test')

            async def executor(case, environment, **kwargs):
                return {'status': 'failed', 'durationMs': 5, 'assertions': [
                    {'name': 'status', 'passed': False, 'message': '期望 200，实际 500'}],
                    'error': '期望 200，实际 500', 'request': {'url': 'http://127.0.0.1:9/api/orders'},
                    'response': {'status': 500}}

            asyncio.run(execute_run(store, claimed, executor=executor))
            finished = client.get('/api/runs/%s' % run['id']).json()
            assert finished['status'] == 'failed'
            assert len(_Collector.received) == 1
            payload = _Collector.received[0]['body']
            assert _Collector.received[0]['auth'] == 'Bearer hook-token'
            assert payload['event'] == 'radar.suite.report' and payload['status'] == 'failed'
            assert payload['failedCount'] == 1 and payload['eventCount'] == 1
            assert '复现命令：bin/radarctl run' in payload['body']
            assert '/ci/gate' in payload['links']['gate'] and '/runs/' in payload['links']['run']
            assert 'SHOULD-NOT-LEAK-12345' not in json.dumps(_Collector.received, ensure_ascii=False)
            deliveries = client.get('/api/report-subscriptions').json()['deliveries']
            assert len(deliveries) == 2
            local = next(item for item in deliveries if item['kind'] == 'email')
            assert local['receipt']['delivered'] == 'local' and '失败用例' in local['body']
            assert client.get('/api/report-subscriptions').json()['items'][0]['lastReceipt']['ok'] is True

            # 测试推送端点：基于最近一次执行真实投递。
            test = client.post('/api/report-subscriptions/%s/test' % email['id'])
            assert test.status_code == 200 and test.json()['delivery']['receipt']['ok'] is True
            assert len(client.get('/api/report-subscriptions').json()['deliveries']) == 3

            # onResult=failed 的订阅在通过执行时不推送。
            before = len(_Collector.received)
            run2 = store.create_run({
                'name': '通知套件通过', 'suiteId': suite['id'], 'caseIds': [case['id']], 'scenarioIds': [],
                'environmentId': env['id'], 'parallel': 1, 'retries': 0, 'failFast': False,
                'snapshot': {'cases': [dict(case)], 'scenarios': [], 'environment': {}, 'collections': {}},
            })
            claimed2 = store.claim_run('notify-test-2')

            async def ok_executor(case, environment, **kwargs):
                return {'status': 'passed', 'durationMs': 2, 'assertions': [], 'request': {}, 'response': {'status': 200}}

            asyncio.run(execute_run(store, claimed2, executor=ok_executor))
            assert len(_Collector.received) == before
            report = build_report(store, client.get('/api/runs/%s' % run2['id']).json(), suite)
            assert report['verdict'] == '通过' and report['failedCount'] == 0
    finally:
        server.shutdown()
        thread.join(timeout=5)
