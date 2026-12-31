"""失败一键建缺陷单：本地缺陷单 + 推送通道（Jira/禅道/Webhook）回执与重推。"""
import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert

from backend.app import create_app
from backend.config import Config
from backend.defects import build_payload, extract_external_key, validate_webhook_url


class _Receiver:
    """本地 Webhook 接收端：记录收到的请求并按预设状态码/响应体回执。"""

    def __init__(self, status=201, body=None, headers=None):
        self.requests = []
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get('Content-Length') or 0)
                raw = self.rfile.read(length)
                receiver.requests.append({
                    'path': self.path,
                    'headers': {key.lower(): value for key, value in self.headers.items()},
                    'body': json.loads(raw.decode('utf-8')) if raw else None,
                })
                payload = json.dumps(body or {}).encode('utf-8')
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                return

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = 'http://127.0.0.1:%d/hook' % self.server.server_address[1]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def test_webhook_url_validation_and_payload_shapes():
    assert validate_webhook_url(' https://hooks.example.com/jira/ ') == 'https://hooks.example.com/jira'
    assert validate_webhook_url('') == ''
    for bad in ('ftp://example.com/x', 'https://user:pass@example.com/x', 'https://example.com/x?token=1',
                'not-a-url'):
        with pytest.raises(ValueError):
            validate_webhook_url(bad)

    defect = {'id': 'd1', 'title': '【执行失败】下单', 'description': '复现命令', 'severity': 'high',
              'runId': 'run-abcdef12', 'resultId': 'r1', 'caseId': 'c1', 'environmentId': 'env1',
              'batchNo': 'B-1', 'operator': '张三'}
    jira = build_payload(defect, {'provider': 'jira', 'projectKey': 'TRADE', 'issueType': 'Bug'})
    assert jira['fields']['project'] == {'key': 'TRADE'}
    assert jira['fields']['issuetype'] == {'name': 'Bug'}
    assert jira['fields']['priority'] == {'name': 'High'}
    assert jira['radar']['repro'] == 'bin/radarctl run --case c1 --env env1 --batch REPRO-run-abcd'
    zentao = build_payload(defect, {'provider': 'zentao', 'projectKey': '3'})
    assert zentao['product'] == '3' and zentao['severity'] == 1 and zentao['type'] == 'bug'
    hook = build_payload(defect, {'provider': 'webhook', 'projectKey': 'P'})
    assert hook['event'] == 'radar.defect.created' and hook['radar']['caseId'] == 'c1'


def test_extract_external_key_from_body_and_headers():
    assert extract_external_key(201, {}, '{"key": "TRADE-123"}') == 'TRADE-123'
    assert extract_external_key(200, {}, '{"bug": {"id": 88}}') == '88'
    assert extract_external_key(200, {'x-issue-key': 'XT-7'}, 'not json') == 'XT-7'
    assert extract_external_key(201, {}, '<html>ok</html>') is None
    assert extract_external_key(201, {}, '{"status":"ok"}') is None


def _seed_run(store, identifier, results):
    stamp = datetime.now(timezone.utc).isoformat()
    run = {'id': identifier, 'name': '任务 ' + identifier, 'status': 'failed', 'environmentId': 'env',
           'batchNo': 'B-001', 'createdAt': stamp, 'startedAt': stamp, 'finishedAt': stamp,
           'cancelRequested': False,
           'stats': {'total': len(results), 'passed': 0, 'failed': len(results), 'blocked': 0},
           'caseIds': [], 'scenarioIds': [], 'snapshot': {}, 'results': results, 'logs': []}
    with store.engine.begin() as conn:
        conn.execute(insert(store.jobs).values(id=identifier, status='failed', payload=store._encode(run),
                                               created=1000.0, cancel=0))


def _failed_results():
    return [
        {'id': 'r1', 'caseId': 'c1', 'name': '订单查询', 'status': 'failed', 'durationMs': 9,
         'assertions': [{'name': 'status', 'passed': False, 'expected': 200, 'actual': 500,
                         'error': '期望 200，实际 500'}],
         'error': '期望 200，实际 500'},
        {'id': 'r2', 'caseId': 'c2', 'name': '订单详情', 'status': 'passed', 'durationMs': 4,
         'assertions': [{'name': 'status', 'passed': True, 'expected': 200, 'actual': 200}]},
    ]


def test_create_defect_locally_requires_failed_result(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    client = TestClient(app, base_url='http://127.0.0.1')
    with client:
        store = app.state.store
        _seed_run(store, 'run-abcdef12', _failed_results())
        channel = client.get('/api/defects/channel').json()
        assert channel['configured'] is False and channel['hasToken'] is False
        created = client.post('/api/defects', json={'runId': 'run-abcdef12', 'resultId': 'r1',
                                                     'severity': 'high'})
        assert created.status_code == 200, created.text
        defect = created.json()
        assert defect['status'] == 'open' and defect['receipt'] is None and defect['provider'] is None
        assert defect['title'] == '【执行失败】订单查询'
        assert defect['externalKey'] is None and defect['severity'] == 'high'
        assert defect['caseId'] == 'c1' and defect['batchNo'] == 'B-001'
        assert '复现命令：bin/radarctl run --case c1 --env env --batch REPRO-run-abcd' in defect['description']
        assert '失败原因：期望 200，实际 500' in defect['description']
        listed = client.get('/api/defects?runId=run-abcdef12').json()
        assert listed['total'] == 1 and listed['items'][0]['id'] == defect['id']
        # 已通过的结果不允许建缺陷单；不存在的运行/结果返回 404。
        passed = client.post('/api/defects', json={'runId': 'run-abcdef12', 'resultId': 'r2'})
        assert passed.status_code == 400 and '只有失败/错误/阻塞' in passed.json()['detail']
        missing = client.post('/api/defects', json={'runId': 'run-abcdef12', 'resultId': 'nope'})
        assert missing.status_code == 404
        assert client.post('/api/defects', json={'runId': 'missing', 'resultId': 'r1'}).status_code == 404
        # 自定义标题/描述/复现命令原样保存。
        custom = client.post('/api/defects', json={
            'runId': 'run-abcdef12', 'resultId': 'r1', 'title': '下单接口 500', 'description': '人工补充描述',
            'repro': 'bin/radarctl run --case c1 --env env'}).json()
        assert custom['title'] == '下单接口 500' and custom['description'] == '人工补充描述'
        assert custom['repro'] == 'bin/radarctl run --case c1 --env env'
        # 未启用通道时重推给出明确原因。
        retried = client.post('/api/defects/%s/retry-push' % defect['id'])
        assert retried.status_code == 400 and '尚未配置并启用' in retried.json()['detail']


def test_defect_push_receipt_retry_and_token_handling(tmp_path):
    good = _Receiver(status=201, body={'key': 'TRADE-123'})
    bad = _Receiver(status=500, body={'error': 'boom'})
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    client = TestClient(app, base_url='http://127.0.0.1')
    try:
        with client:
            store = app.state.store
            _seed_run(store, 'run-abcdef12', _failed_results())
            # 非法推送地址返回中文 400，不落库。
            invalid = client.put('/api/defects/channel', json={'provider': 'jira', 'webhookUrl': 'ftp://x/y'})
            assert invalid.status_code == 400 and '推送地址' in invalid.json()['detail']
            enabled_empty = client.put('/api/defects/channel', json={'provider': 'jira', 'webhookUrl': '',
                                                                     'enabled': True})
            assert enabled_empty.status_code == 400 and '启用推送通道前' in enabled_empty.json()['detail']
            saved = client.put('/api/defects/channel', json={
                'provider': 'jira', 'name': 'Jira 测试', 'webhookUrl': good.url, 'projectKey': 'TRADE',
                'issueType': 'Bug', 'token': 'super-secret-token', 'enabled': True})
            assert saved.status_code == 200, saved.text
            channel = saved.json()
            assert channel['provider'] == 'jira' and channel['projectKey'] == 'TRADE'
            assert channel['configured'] is True and channel['hasToken'] is True
            assert 'token' not in channel and 'super-secret-token' not in json.dumps(channel)
            # 未传 token 表示沿用已存令牌；传空串才清除。
            kept = client.put('/api/defects/channel', json={
                'provider': 'jira', 'name': 'Jira 测试', 'webhookUrl': good.url, 'projectKey': 'TRADE',
                'issueType': 'Bug', 'enabled': True}).json()
            assert kept['hasToken'] is True
            created = client.post('/api/defects', json={'runId': 'run-abcdef12', 'resultId': 'r1',
                                                         'severity': 'low', 'assignee': 'lisi'})
            assert created.status_code == 200, created.text
            defect = created.json()
            assert defect['status'] == 'pushed' and defect['externalKey'] == 'TRADE-123'
            assert defect['provider'] == 'jira' and defect['projectKey'] == 'TRADE'
            receipt = defect['receipt']
            assert receipt['ok'] is True and receipt['statusCode'] == 201
            assert receipt['externalKey'] == 'TRADE-123' and 'TRADE-123' in receipt['message']
            assert isinstance(receipt['durationMs'], int) and receipt['at']
            assert 'super-secret-token' not in json.dumps(defect)
            received = good.requests[-1]
            assert received['path'] == '/hook'
            assert received['headers']['authorization'] == 'Bearer super-secret-token'
            assert received['body']['fields']['project'] == {'key': 'TRADE'}
            assert received['body']['fields']['summary'] == '【执行失败】订单查询'
            assert received['body']['fields']['assignee'] == {'name': 'lisi'}
            assert received['body']['fields']['priority'] == {'name': 'Low'}
            assert received['body']['radar']['runId'] == 'run-abcdef12'
            assert received['body']['radar']['repro'].startswith('bin/radarctl run --case c1')

            # 推送失败：缺陷单仍在本地保存，带失败回执，可重推成功。
            client.put('/api/defects/channel', json={
                'provider': 'zentao', 'webhookUrl': bad.url, 'projectKey': '3', 'enabled': True})
            failed = client.post('/api/defects', json={'runId': 'run-abcdef12', 'resultId': 'r1',
                                                        'title': '推送失败样本'}).json()
            assert failed['status'] == 'push-failed' and failed['externalKey'] is None
            assert failed['receipt']['ok'] is False and failed['receipt']['statusCode'] == 500
            assert 'HTTP 500' in failed['receipt']['message']
            assert bad.requests[-1]['body']['product'] == '3'
            assert client.get('/api/defects?runId=run-abcdef12').json()['total'] == 2
            client.put('/api/defects/channel', json={
                'provider': 'jira', 'webhookUrl': good.url, 'projectKey': 'TRADE', 'issueType': 'Bug',
                'token': '', 'enabled': True})
            retried = client.post('/api/defects/%s/retry-push' % failed['id'])
            assert retried.status_code == 200, retried.text
            fixed = retried.json()
            assert fixed['status'] == 'pushed' and fixed['externalKey'] == 'TRADE-123'
            assert fixed['receipt']['ok'] is True
            assert good.requests[-1]['headers'].get('authorization') is None
            assert client.post('/api/defects/missing/retry-push').status_code == 404
    finally:
        good.close()
        bad.close()
