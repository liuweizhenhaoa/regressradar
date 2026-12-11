"""Built-in dynamic variables for the native execution path: {{$timestamp}}, {{$isoTimestamp}},
{{$uuid}}, {{$randomString(n)}}, {{$sha256(var)}}. Generated once per request (same placeholder =
same value within url/headers/body/assertions), fresh on every execution."""
import asyncio
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
from urllib.parse import parse_qs, urlparse

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend import runner


@pytest.fixture
def echo_server():
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            self.respond()

        def do_POST(self):
            self.respond()

        def respond(self):
            parsed = urlparse(self.path)
            body = self.rfile.read(int(self.headers.get('Content-Length', 0))).decode()
            requests.append({'path': self.path, 'headers': dict(self.headers), 'body': body})
            data = json.dumps({'query': parse_qs(parsed.query), 'body': body,
                               'headers': dict(self.headers)}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield 'http://127.0.0.1:%s' % httpd.server_port, requests
    httpd.shutdown()
    httpd.server_close()
    thread.join()


def http_case(base, **kwargs):
    case = {'id': 'dyn-1', 'title': '动态变量', 'type': 'API', 'automation': 'http',
            'request': {'method': 'GET', 'url': base + '/data', 'timeout': 5}}
    case.update(kwargs)
    return case


def test_resolve_generates_dynamic_values():
    scope = {}
    timestamp = runner._resolve('{{$timestamp}}', scope)
    assert re.fullmatch(r'\d{10}', timestamp), timestamp
    assert abs(int(timestamp) - time.time()) < 5
    assert re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z', runner._resolve('{{$isoTimestamp}}', {}))
    assert re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', runner._resolve('{{$uuid}}', {}))
    default = runner._resolve('{{$randomString}}', {})
    assert re.fullmatch(r'[A-Za-z0-9]{8}', default), default
    assert re.fullmatch(r'[A-Za-z0-9]{16}', runner._resolve('{{$randomString(16)}}', {}))


@pytest.mark.asyncio
async def test_dynamic_values_consistent_within_one_request(echo_server):
    base, requests = echo_server
    case = http_case(base, assertions=[{'type': 'contains', 'expected': '{{$uuid}}'}])
    case['request'].update(method='POST', url=base + '/data?tag={{$uuid}}',
                           headers={'X-Tag': '{{$uuid}}'}, body='id={{$uuid}}&ts={{$timestamp}}')
    result = await runner.execute_case(case, {'baseUrl': base})
    assert result['status'] == 'passed', result
    sent = requests[0]
    tag = parse_qs(urlparse(sent['path']).query)['tag'][0]
    assert sent['headers']['X-Tag'] == tag
    assert sent['body'].split('&')[0] == 'id=' + tag
    assert result['assertions'][0]['passed'] is True


@pytest.mark.asyncio
async def test_dynamic_values_fresh_per_execution(echo_server):
    base, requests = echo_server
    case = http_case(base)
    case['request']['url'] = base + '/data?tag={{$uuid}}'
    first = await runner.execute_case(case, {'baseUrl': base})
    second = await runner.execute_case(case, {'baseUrl': base})
    assert first['status'] == second['status'] == 'passed'
    tags = [parse_qs(urlparse(r['path']).query)['tag'][0] for r in requests]
    assert tags[0] != tags[1]


@pytest.mark.asyncio
async def test_unknown_dynamic_variable_chinese_error(echo_server):
    base, requests = echo_server
    case = http_case(base)
    case['request']['url'] = base + '/data?tag={{$time}}'
    result = await runner.execute_case(case, {'baseUrl': base})
    assert result['status'] == 'error'
    assert '不支持的动态变量' in result['error'] and '$timestamp' in result['error'], result['error']
    assert requests == []


@pytest.mark.asyncio
async def test_random_string_length_bounds(echo_server):
    base, requests = echo_server
    for length in (0, 129):
        case = http_case(base)
        case['request']['url'] = base + '/data?tag={{$randomString(%d)}}' % length
        result = await runner.execute_case(case, {'baseUrl': base})
        assert result['status'] == 'error'
        assert '1 到 128' in result['error'], result['error']
    assert requests == []


@pytest.mark.asyncio
async def test_environment_variable_can_reference_dynamic(echo_server):
    base, requests = echo_server
    case = http_case(base)
    case['request'].update(method='POST', body='orderNo={{orderNo}}')
    result = await runner.execute_case(case, {'baseUrl': base, 'variables': {'orderNo': 'SO-{{$timestamp}}'}})
    assert result['status'] == 'passed', result
    assert re.fullmatch(r'orderNo=SO-\d{10}', requests[0]['body']), requests[0]['body']


@pytest.mark.asyncio
async def test_explicit_variable_overrides_dynamic_name(echo_server):
    base, requests = echo_server
    case = http_case(base)
    case['request']['url'] = base + '/data?tag={{$uuid}}'
    result = await runner.execute_case(case, {'baseUrl': base}, variables={'$uuid': 'fixed-value'})
    assert result['status'] == 'passed', result
    assert parse_qs(urlparse(requests[0]['path']).query)['tag'] == ['fixed-value']


def test_sha256_known_vector():
    scope = {'src': 'abc'}
    assert runner._resolve('{{$sha256(src)}}', scope) == (
        'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')


@pytest.mark.asyncio
async def test_sha256_callback_signature_consistent_within_request(echo_server):
    """回调签名场景：签名原文引用动态时间戳/nonce，须与同一请求体里的取值完全一致。"""
    import hashlib
    base, requests = echo_server
    raw = '{"paymentOrderNo":123,"status":"SUCCESS"}'
    case = http_case(base)
    case['request'].update(method='POST', body=json.dumps({
        'paymentOrderNo': 123, 'status': 'SUCCESS', 'rawBody': raw,
        'timestamp': '{{$timestamp}}', 'nonce': '{{$uuid}}',
        'signature': '{{$sha256(paySignSrc)}}'}))
    env = {'baseUrl': base, 'variables': {
        'payRaw': raw, 'paySignSrc': '{{payRaw}}|{{$timestamp}}|{{$uuid}}|{{callbackSecret}}'},
        'secrets': {'callbackSecret': 'unit-secret'}}
    result = await runner.execute_case(case, env)
    assert result['status'] == 'passed', result
    sent = json.loads(requests[0]['body'])
    expected = hashlib.sha256(('%s|%s|%s|%s' % (raw, sent['timestamp'], sent['nonce'], 'unit-secret'))
                              .encode('utf-8')).hexdigest()
    assert sent['rawBody'] == raw
    assert sent['signature'] == expected, sent


@pytest.mark.asyncio
async def test_sha256_signature_fresh_per_execution(echo_server):
    base, requests = echo_server
    case = http_case(base)
    case['request'].update(method='POST', body='ts={{$timestamp}}&sig={{$sha256(signSrc)}}')
    env = {'baseUrl': base, 'variables': {'signSrc': 'radar|{{$timestamp}}|{{$uuid}}'}}
    first = await runner.execute_case(case, env)
    second = await runner.execute_case(case, env)
    assert first['status'] == second['status'] == 'passed'
    assert requests[0]['body'] != requests[1]['body']


@pytest.mark.asyncio
async def test_sha256_undefined_reference_chinese_error(echo_server):
    base, requests = echo_server
    case = http_case(base)
    case['request']['url'] = base + '/data?tag={{$sha256(missing)}}'
    result = await runner.execute_case(case, {'baseUrl': base})
    assert result['status'] == 'error'
    assert '引用的变量未定义' in result['error'], result['error']
    assert requests == []


@pytest.mark.asyncio
async def test_sha256_non_string_reference_error(echo_server):
    base, requests = echo_server
    case = http_case(base)
    case['request']['url'] = base + '/data?tag={{$sha256(obj)}}'
    result = await runner.execute_case(case, {'baseUrl': base, 'variables': {'obj': {'a': 1}}})
    assert result['status'] == 'error'
    assert '只能对字符串变量求值' in result['error'], result['error']
    assert requests == []