"""链路追踪双契约漂移诊断：失败是环境契约切换时给出中文提示，不改变断言语义。

方向一：实际响应为降级签名（HTTP 503 + code 50301），断言仍按业务契约期望；
方向二：断言仍按降级契约期望 503/50301，实际已切回业务契约（200/404）。
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from backend import runner


@pytest.fixture
def target():
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            routes = {
                '/trace-off': (503, {'code': 50301, 'message': '链路追踪未启用'}),
                '/trace-on': (200, {'code': 0, 'message': 'success', 'data': {'traceId': 't-1'}}),
                '/trace-missing': (404, {'code': 40401, 'message': '链路不存在'}),
                '/plain-503': (503, {'code': 50000, 'message': '系统异常'}),
                '/biz-fail': (200, {'code': 40000, 'message': '缺少必填参数: env'}),
            }
            status, payload = routes.get(self.path, (200, {'code': 0}))
            data = json.dumps(payload, ensure_ascii=False).encode()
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


def case(base, path, assertions=None, **extra):
    payload = {'title': '追踪契约用例', 'type': 'API', 'automation': 'http',
               'request': {'method': 'GET', 'url': base + path, 'timeout': 5},
               'assertions': assertions if assertions is not None else []}
    payload.update(extra)
    return payload


@pytest.mark.asyncio
async def test_degraded_response_vs_business_expectation_hints_tracing_off(target):
    result = await runner.execute_case(
        case(target, '/trace-off', [{'type': 'status', 'expected': 200},
                                    {'type': 'json', 'path': 'code', 'expected': 0}]), {})
    assert result['status'] == 'failed'
    hint = result['contractHint']
    assert '链路追踪未启用' in hint
    assert '503 / code 50301' in hint
    assert 'TRADE_AGENT_TRACING_ENABLED=true' in hint
    assert '重建容器' in hint and 'docker restart' in hint
    assert '而非业务回归' in hint
    # 提示只解释原因，不改变断言结果本身。
    assert all(not entry['passed'] for entry in result['assertions'])


@pytest.mark.asyncio
async def test_default_2xx_assertion_also_gets_hint(target):
    result = await runner.execute_case(case(target, '/trace-off'), {})
    assert result['status'] == 'failed'
    assert 'TRADE_AGENT_TRACING_ENABLED' in result['contractHint']


@pytest.mark.asyncio
async def test_degraded_expectation_vs_enabled_tracing_hints_recovery(target):
    result = await runner.execute_case(
        case(target, '/trace-on', [{'type': 'status', 'expected': 503},
                                   {'type': 'json', 'path': 'code', 'expected': 50301}]), {})
    assert result['status'] == 'failed'
    hint = result['contractHint']
    assert 'HTTP 200' in hint
    assert '追踪似乎已开启' in hint
    assert '按最近执行建议断言' in hint
    assert '而非业务回归' in hint


@pytest.mark.asyncio
async def test_degraded_expectation_vs_404_hints_recovery(target):
    result = await runner.execute_case(
        case(target, '/trace-missing', [{'type': 'status', 'expected': 503}]), {})
    assert result['status'] == 'failed'
    assert 'HTTP 404' in result['contractHint']
    assert '按最近执行建议断言' in result['contractHint']


@pytest.mark.asyncio
async def test_correct_degraded_contract_passes_without_hint(target):
    result = await runner.execute_case(
        case(target, '/trace-off', [{'type': 'status', 'expected': 503},
                                    {'type': 'json', 'path': 'code', 'expected': 50301}]), {})
    assert result['status'] == 'passed'
    assert 'contractHint' not in result


@pytest.mark.asyncio
async def test_degraded_contract_with_unrelated_failure_has_no_hint(target):
    # 降级断言本身通过、其它断言失败：不是契约漂移，不应误报环境提示。
    result = await runner.execute_case(
        case(target, '/trace-off', [{'type': 'status', 'expected': 503},
                                    {'type': 'contains', 'expected': '不存在的文案'}]), {})
    assert result['status'] == 'failed'
    assert 'contractHint' not in result


@pytest.mark.asyncio
async def test_business_failure_has_no_hint(target):
    result = await runner.execute_case(
        case(target, '/biz-fail', [{'type': 'json', 'path': 'code', 'expected': 0}]), {})
    assert result['status'] == 'failed'
    assert 'contractHint' not in result


@pytest.mark.asyncio
async def test_plain_503_without_signature_has_no_hint(target):
    result = await runner.execute_case(
        case(target, '/plain-503', [{'type': 'status', 'expected': 200}]), {})
    assert result['status'] == 'failed'
    assert 'contractHint' not in result


@pytest.mark.asyncio
async def test_template_expected_status_is_normalized(target):
    result = await runner.execute_case(
        case(target, '/trace-on', [{'type': 'status', 'expected': '{{wantStatus}}'}]),
        {}, variables={'wantStatus': '503'})
    assert result['status'] == 'failed'
    assert '追踪似乎已开启' in result['contractHint']


def test_contract_hint_persists_in_run_results(tmp_path, target):
    from fastapi.testclient import TestClient

    from backend.app import create_app
    from backend.config import Config

    config = Config(database_url='sqlite:///' + str(tmp_path / 'drift.db'), data_dir=tmp_path, run_worker=True)
    with TestClient(create_app(config), base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': '契约漂移系统', 'code': 'drift-' + str(time.time_ns())}).json()
        env = client.post('/api/environments', json={'name': '本地靶', 'baseUrl': target}).json()
        created = client.post('/api/cases', json={
            'title': '追踪正常请求', 'systemId': system['id'], 'automation': 'http', 'type': 'API',
            'request': {'method': 'GET', 'url': target + '/trace-off', 'timeout': 5},
            'assertions': [{'type': 'status', 'expected': 200}]})
        assert created.status_code in (200, 201), created.text
        case_id = created.json()['id']
        run = client.post('/api/runs', json={'name': '契约漂移验收', 'environmentId': env['id'],
                                             'caseIds': [case_id], 'scenarioIds': []}).json()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            run = client.get('/api/runs/' + run['id']).json()
            if run['status'] not in ('queued', 'running'):
                break
            time.sleep(0.1)
        assert run['status'] == 'failed', json.dumps(run, ensure_ascii=False)
        result = run['results'][0]
        assert result['status'] == 'failed'
        assert 'TRADE_AGENT_TRACING_ENABLED' in result['contractHint']
        # 重新读取（持久化回读）仍保留提示。
        again = client.get('/api/runs/' + run['id']).json()
        assert again['results'][0]['contractHint'] == result['contractHint']