import asyncio
import importlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]

# A dependency-free smoke test also supports bootstrapping a fresh installation.
if __name__ == '__main__':
    import sys
    import unittest

    sys.path.insert(0, str(ROOT))

    class RunnerContractSmoke(unittest.TestCase):
        def test_manual_case_is_blocked(self):
            self.assertTrue((ROOT / 'backend' / 'runner.py').exists(), 'runner has not been implemented')
            runner = importlib.import_module('backend.runner')
            result = asyncio.run(runner.execute_case({'type': 'MANUAL'}, {}))
            self.assertEqual(result['status'], 'blocked')

    unittest.main()

import pytest


async def execute(*args, **kwargs):
    assert (ROOT / 'backend' / 'runner.py').exists(), 'runner has not been implemented'
    return await importlib.import_module('backend.runner').execute_case(*args, **kwargs)


@pytest.fixture
def server():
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
            if parsed.path == '/slow':
                time.sleep(1.0)
            if parsed.path == '/page':
                data = b'''<html><body><input id="name"><button id="go" onclick="document.querySelector('#result').textContent='Hello '+document.querySelector('#name').value">Go</button><p id="result">Ready</p></body></html>'''
                content_type = 'text/html'
            elif parsed.path == '/navigation':
                data = b'''<html><body><a id="next" href="/navigation-error">Next</a>
                    <a id="large" href="/large">Large response</a></body></html>'''
                content_type = 'text/html'
            elif parsed.path == '/navigation-error':
                data = b'''<html><body><p>Navigation failed</p><a id="data" href="/data">Data</a>
                    <iframe src="/data?frame=1"></iframe><p id="resources">loading</p>
                    <script>window.onload = async () => {
                        await fetch('/data?fetch=1');
                        document.querySelector('#resources').textContent = 'ready';
                    };</script></body></html>'''
                content_type = 'text/html'
            elif parsed.path == '/multi':
                data = b'''<html><body><button class="pick" onclick="document.querySelectorAll('.out')[0].textContent='first'">1</button><button class="pick" onclick="document.querySelectorAll('.out')[0].textContent='second'">2</button><p class="out">ready</p><p class="out">ready too</p></body></html>'''
                content_type = 'text/html'
            elif parsed.path == '/large':
                data = b'x' * 300000
                content_type = 'text/plain'
            else:
                data = json.dumps({'token': 'abc-123', 'nested': {'items': [{'id': 7}]},
                                   'query': parse_qs(parsed.query), 'body': body,
                                   'headers': dict(self.headers)}).encode()
                content_type = 'application/json'
            self.send_response({'/bad': 503, '/navigation-error': 500}.get(parsed.path, 200))
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield 'http://127.0.0.1:%s' % httpd.server_port, requests
    httpd.shutdown()
    httpd.server_close()
    thread.join()


def http_case(path='/data', **kwargs):
    case = {'id': 'http-1', 'title': 'HTTP test', 'type': 'API', 'automation': 'http',
            'request': {'method': 'GET', 'url': '{{baseUrl}}' + path, 'timeout': 5}}
    case.update(kwargs)
    return case


@pytest.mark.asyncio
async def test_http_assertions_extraction_and_precedence(server):
    base, requests = server
    case = http_case('/data?v={{choice}}&secret={{secretOnly}}', assertions=[
        {'type': 'status', 'expected': 200},
        {'type': 'json', 'path': '$.nested.items[0].id', 'expected': 7},
        {'type': 'contains', 'expected': 'abc-123'}],
        extract=[{'name': 'token', 'path': 'token'}, {'name': 'item', 'path': '$.nested.items[0].id'}])
    case['request'].update(method='POST', headers={'X-Choice': '{{choice}}'}, body='value={{choice}}')
    result = await execute(case, {'baseUrl': base, 'variables': {'choice': 'environment'},
                                  'secrets': {'choice': 'secret', 'secretOnly': 'yes'}},
                           variables={'choice': 'runtime'})
    assert result['status'] == 'passed', result
    assert len(result['assertions']) == 3
    assert all(a['passed'] for a in result['assertions'])
    assert result['variables'] == {'token': 'abc-123', 'item': 7}
    assert result['response']['status'] == 200
    assert isinstance(result['durationMs'], (int, float))
    assert requests[0]['path'] == '/data?v=runtime&secret=yes'
    assert requests[0]['body'] == 'value=runtime'
    assert requests[0]['headers']['X-Choice'] == 'runtime'


@pytest.mark.asyncio
async def test_http_injects_run_batch_header_and_resolves_template(server):
    base, requests = server
    case = http_case('/data?batch={{run.batchNo}}', assertions=[
        {'type': 'json', 'path': 'query.batch[0]', 'expected': 'WB-002'}])
    case['request'].update(method='POST', headers={'X-Trade-Batch': 'case-value', 'X-Trace': '{{run.batchNo}}'},
                           body='batch={{run.batchNo}}')
    result = await execute(case, {'baseUrl': base, 'variables': {}, 'secrets': {}},
                           run_batch_no='WB-002')
    assert result['status'] == 'passed', result
    assert requests[0]['path'] == '/data?batch=WB-002'
    assert requests[0]['body'] == 'batch=WB-002'
    assert requests[0]['headers']['X-Trade-Batch'] == 'WB-002'
    assert requests[0]['headers']['X-Trace'] == 'WB-002'
    assert result['request']['headers']['X-Trade-Batch'] == 'WB-002'
    assert result['request']['headers']['X-Trace'] == 'WB-002'


@pytest.mark.asyncio
async def test_http_without_run_batch_keeps_case_headers(server):
    base, requests = server
    case = http_case('/data', assertions=[{'type': 'status', 'expected': 200}])
    case['request'].update(headers={'X-Trade-Batch': 'case-only'})
    result = await execute(case, {'baseUrl': base, 'variables': {}, 'secrets': {}})
    assert result['status'] == 'passed', result
    assert requests[0]['headers']['X-Trade-Batch'] == 'case-only'
    assert result['request']['headers']['X-Trade-Batch'] == 'case-only'


@pytest.mark.asyncio
async def test_http_json_ne_operator(server):
    base, _ = server
    passed = await execute(http_case(assertions=[{'type': 'json', 'path': 'nested.items[0].id', 'op': 'ne', 'expected': 8}]),
                           {'baseUrl': base, 'variables': {}, 'secrets': {}})
    assert passed['status'] == 'passed', passed
    assert passed['assertions'][0]['name'] == 'json≠: nested.items[0].id'
    failed = await execute(http_case(assertions=[{'type': 'json', 'path': 'nested.items[0].id', 'op': 'ne', 'expected': 7}]),
                           {'baseUrl': base, 'variables': {}, 'secrets': {}})
    assert failed['status'] == 'failed'
    assert '期望不等于 7，实际 7' in failed['assertions'][0]['error']


@pytest.mark.asyncio
async def test_http_duration_assertion_uses_measured_elapsed(server):
    base, _ = server
    passed = await execute(http_case('/slow', assertions=[{'type': 'duration', 'expected': [800, 3000]}]),
                           {'baseUrl': base, 'variables': {}, 'secrets': {}})
    assert passed['status'] == 'passed', passed
    assertion = passed['assertions'][0]
    assert assertion['name'] == 'duration'
    assert assertion['expected'] == [800, 3000]
    assert 800 <= assertion['actual'] <= 3000
    failed = await execute(http_case('/slow', assertions=[{'type': 'duration', 'expected': [0, 500]}]),
                           {'baseUrl': base, 'variables': {}, 'secrets': {}})
    assert failed['status'] == 'failed'
    assert '期望 [0, 500]' in failed['assertions'][0]['error']


@pytest.mark.asyncio
async def test_http_captures_resolved_request_and_response_headers(server):
    case = http_case()
    case['request'].update(method='POST', headers={'X-Choice': '{{choice}}'}, body='value={{choice}}')
    result = await execute(case, {'baseUrl': server[0], 'variables': {'choice': 'runtime'}})
    assert result['status'] == 'passed', result
    assert result['request'] == {'method': 'POST', 'url': server[0] + '/data',
                                 'headers': {'X-Choice': 'runtime'}, 'body': 'value=runtime'}
    assert result['response']['headers']['content-type'] == 'application/json'


@pytest.mark.asyncio
async def test_http_bad_assertions_are_failed(server):
    result = await execute(http_case(assertions=[{'type': 'status', 'expected': 201},
                                                {'type': 'json', 'path': '$.missing', 'expected': 7},
                                                {'type': 'contains', 'expected': 'not present'}]),
                           {'baseUrl': server[0]})
    assert result['status'] == 'failed'
    assert len(result['assertions']) == 3
    assert all(not a['passed'] and a['error'] for a in result['assertions'])


@pytest.mark.asyncio
async def test_skip_when_env_missing_never_sends_request(server, monkeypatch):
    base, requests = server
    monkeypatch.delenv('RADAR_TEST_MISSING_KEY', raising=False)
    case = http_case(skipWhen={'envMissing': ['RADAR_TEST_MISSING_KEY']})
    result = await execute(case, {'baseUrl': base, 'variables': {}, 'secrets': {}})
    assert result['status'] == 'skipped'
    assert 'RADAR_TEST_MISSING_KEY' in result['skipReason']
    assert result['assertions'] == [] and requests == []
    supplied = await execute(case, {'baseUrl': base, 'variables': {}, 'secrets': {'RADAR_TEST_MISSING_KEY': 'value'}})
    assert supplied['status'] == 'passed', supplied
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_passed_assertions_record_expected_and_actual(server):
    base, _ = server
    result = await execute(http_case(assertions=[
        {'type': 'status', 'expected': 200},
        {'type': 'json', 'path': 'nested.items[0].id', 'expected': 7},
        {'type': 'contains', 'expected': 'abc-123'}]), {'baseUrl': base, 'variables': {}})
    assert result['status'] == 'passed'
    expected = [a.get('expected') for a in result['assertions']]
    actual = [a.get('actual') for a in result['assertions']]
    assert expected == [200, 7, 'abc-123']
    assert actual[0] == 200 and actual[1] == 7 and 'abc-123' in actual[2]
    # 旧结果缺少 expected/actual 时报告仍应可读，结构扩展保持向后兼容。
    assert all('passed' in assertion for assertion in result['assertions'])


@pytest.mark.asyncio
@pytest.mark.parametrize('path,status', [('/data', 'passed'), ('/bad', 'failed')])
async def test_no_assertions_discloses_default_2xx(server, path, status):
    result = await execute(http_case(path), {'baseUrl': server[0]})
    assert result['status'] == status
    assert '2xx' in result['assertions'][0]['name']
    assert 'default' in ' '.join(result['logs']).lower()


@pytest.mark.asyncio
@pytest.mark.parametrize('case', [
    {'type': 'MANUAL', 'automation': 'http', 'request': {'url': 'http://127.0.0.1'}},
    {'type': 'UNIT', 'automation': 'http', 'request': {'url': 'http://127.0.0.1'}},
    {'type': 'API', 'automation': 'manual'}, {'type': 'API'},
    {'type': 'API', 'automation': 'http'}, {'type': 'UI', 'automation': 'browser'},
    {'type': 'API', 'automation': 'postman'}])
async def test_unconfigured_manual_and_unit_are_blocked(case):
    result = await execute(case, {})
    assert result['status'] == 'blocked', result
    assert result['error']
    assert result['assertions'] == []
    assert result['variables'] == {}


@pytest.mark.asyncio
async def test_missing_variables_never_send_request(server):
    for part in ['url', 'body', 'headers']:
        case = http_case()
        case['request'][part] = {'X-Value': '{{missing}}'} if part == 'headers' else '{{missing}}'
        result = await execute(case, {'baseUrl': server[0]})
        assert result['status'] == 'error'
        assert 'missing' in result['error']
    assert server[1] == []


@pytest.mark.asyncio
async def test_http_timeout(server):
    case = http_case('/slow')
    case['request']['timeout'] = .1
    result = await execute(case, {'baseUrl': server[0]})
    assert result['status'] == 'error', result
    assert '超时' in result['error']
    assert result['durationMs'] < 1000


@pytest.mark.asyncio
async def test_http_cancel_inflight_and_before_start(server):
    event = asyncio.Event()
    task = asyncio.create_task(execute(http_case('/slow'), {'baseUrl': server[0]}, cancel_event=event))
    asyncio.get_running_loop().call_later(.1, event.set)
    result = await task
    assert result['status'] == 'cancelled'
    assert result['durationMs'] < 1000
    before = len(server[1])
    result = await execute(http_case(), {'baseUrl': server[0]}, cancel_event=event)
    assert result['status'] == 'cancelled'
    assert len(server[1]) == before


@pytest.mark.asyncio
async def test_response_size_is_bounded_and_truncation_disclosed(server):
    result = await execute(http_case('/large'), {'baseUrl': server[0]})
    assert len(result['response']['body']) <= 65536
    assert 'truncat' in ' '.join(result['logs']).lower()


@pytest.mark.asyncio
async def test_extraction_errors_do_not_silently_pass(server):
    result = await execute(http_case(extract=[{'name': 'x', 'path': '$.missing'}]), {'baseUrl': server[0]})
    assert result['status'] == 'error'
    assert '提取' in result['error']


def collection_for(base, object_url=False, failing=False):
    url = {'raw': '{{baseUrl}}/data?v={{fromFolder}}', 'host': ['{{baseUrl}}'],
           'path': ['data'], 'query': [{'key': 'v', 'value': '{{fromFolder}}'}]} if object_url else '{{baseUrl}}/data?v={{fromFolder}}'
    return {
        'info': {'name': 'Real inherited collection', '_postman_id': 'runner-test',
                 'schema': 'https://schema.getpostman.com/json/collection/v2.1.0/collection.json'},
        'auth': {'type': 'bearer', 'bearer': [{'key': 'token', 'value': '{{authToken}}', 'type': 'string'}]},
        'variable': [{'key': 'authToken', 'value': 'collection-token'},
                     {'key': 'disabled', 'value': 'must-not-export', 'disabled': True}],
        'event': [
            {'listen': 'prerequest', 'script': {'type': 'text/javascript', 'exec': [
                "pm.collectionVariables.set('fromCollection', 'collection-script');",
                "console.log('collection console');"]}},
            {'listen': 'test', 'script': {'type': 'text/javascript', 'exec': [
                "pm.test('collection inherited test', () => pm.expect(pm.response.code).to.eql(200));"]}}],
        'item': [
            {'name': 'duplicate', 'id': 'wrong-top', 'request': {'url': base + '/wrong-top', 'method': 'GET'}},
            {'name': 'folder', 'id': 'folder-id', 'event': [
                {'listen': 'prerequest', 'script': {'type': 'text/javascript', 'exec': [
                    "pm.environment.set('fromFolder', pm.collectionVariables.get('fromCollection') + '-folder');"]}},
                {'listen': 'test', 'script': {'type': 'text/javascript', 'exec': [
                    "pm.test('folder inherited test', () => pm.expect(pm.environment.get('fromFolder')).to.eql('collection-script-folder'));",
                    "pm.environment.set('exported', 'saved-environment');"]}}],
             'item': [
                 {'name': 'duplicate', 'id': 'wrong-folder', 'request': {'url': base + '/wrong-folder', 'method': 'GET'}},
                 {'name': 'duplicate', 'id': 'target-id', 'request': {'method': 'GET', 'url': url, 'header': [
                     {'key': 'X-Disabled', 'value': 'never', 'disabled': True},
                     {'key': 'X-Choice', 'value': '{{choice}}'}]},
                  'event': [{'listen': 'test', 'script': {'type': 'text/javascript', 'exec': [
                      "pm.test('leaf test', () => pm.expect(pm.response.code).to.eql(%s));" % (201 if failing else 200),
                      "pm.collectionVariables.set('savedCollection', 'saved-collection');"]}}]}]}]}


def postman_case(**kwargs):
    case = {'id': 'postman-1', 'title': 'Postman', 'type': 'API', 'automation': 'postman',
            'collectionId': 'collection-1', 'itemId': 'target-id', 'request': {'timeout': 10}}
    case.update(kwargs)
    return case


@pytest.mark.asyncio
@pytest.mark.parametrize('object_url', [False, True])
async def test_newman_preserves_inheritance_auth_and_exact_leaf_selection(server, object_url):
    collection = collection_for(server[0], object_url)
    original = json.dumps(collection, sort_keys=True)
    result = await execute(postman_case(), {'baseUrl': server[0], 'variables': {'choice': 'environment'},
                                           'secrets': {'choice': 'secret'}},
                           collection=collection, variables={'choice': 'runtime'})
    assert result['status'] == 'passed', result
    assert {a['name'] for a in result['assertions']} >= {'collection inherited test', 'folder inherited test', 'leaf test'}
    assert result['variables']['exported'] == 'saved-environment'
    assert result['variables']['savedCollection'] == 'saved-collection'
    assert 'disabled' not in result['variables']
    assert len(server[1]) == 1
    assert server[1][0]['path'] == '/data?v=collection-script-folder'
    assert server[1][0]['headers']['Authorization'] == 'Bearer collection-token'
    assert server[1][0]['headers']['X-Choice'] == 'runtime'
    assert 'X-Disabled' not in server[1][0]['headers']
    assert result['request']['method'] == 'GET'
    assert result['request']['url'] == server[0] + '/data?v=collection-script-folder'
    assert result['request']['headers']['Authorization'] == 'Bearer collection-token'
    assert any(key.lower() == 'content-type' for key in result['response']['headers'])
    assert any('collection console' in line for line in result['logs'])
    assert json.dumps(collection, sort_keys=True) == original


@pytest.mark.asyncio
async def test_newman_failing_pm_test_is_failed(server):
    result = await execute(postman_case(), {'baseUrl': server[0], 'variables': {'choice': 'value'}},
                           collection=collection_for(server[0], failing=True))
    assert result['status'] == 'failed', result
    assert any(not a['passed'] and a.get('error') for a in result['assertions'])


@pytest.mark.asyncio
async def test_newman_missing_variable_blocks_request(server):
    result = await execute(postman_case(), {'baseUrl': server[0]}, collection=collection_for(server[0]))
    assert result['status'] == 'error', result
    assert 'choice' in result['error']
    assert not server[1]


@pytest.mark.asyncio
async def test_newman_missing_target_does_not_run_siblings(server):
    result = await execute(postman_case(itemId='unknown'), {'baseUrl': server[0]},
                           collection=collection_for(server[0]))
    assert result['status'] in ('error', 'blocked')
    assert not server[1]


@pytest.mark.asyncio
async def test_newman_default_assertion_and_response_extraction(server):
    collection = {'info': {'name': 'Simple', 'schema': 'https://schema.getpostman.com/json/collection/v2.1.0/collection.json'},
                  'item': [{'id': 'target-id', 'name': 'simple', 'request': {'method': 'GET', 'url': server[0] + '/data'}}]}
    result = await execute(postman_case(extract=[{'name': 'token', 'path': '$.token'}]), {}, collection=collection)
    assert result['status'] == 'passed', result
    assert result['variables']['token'] == 'abc-123'
    assert '2xx' in result['assertions'][0]['name']
    assert 'default' in ' '.join(result['logs']).lower()


@pytest.mark.asyncio
async def test_newman_deadline_and_cancellation(server):
    collection = collection_for(server[0])
    collection['event'][0]['script']['exec'] = ["setTimeout(() => {}, 5000);"]
    case = postman_case(request={'timeout': .3})
    result = await execute(case, {'baseUrl': server[0]}, collection=collection)
    assert result['status'] == 'error', result
    assert '超时' in result['error']
    assert result['durationMs'] < 2000
    event = asyncio.Event()
    asyncio.get_running_loop().call_later(.2, event.set)
    result = await execute(postman_case(), {'baseUrl': server[0]}, collection=collection, cancel_event=event)
    assert result['status'] == 'cancelled', result
    assert result['durationMs'] < 2000
    assert not server[1]


@pytest.mark.asyncio
async def test_newman_bridge_stdout_is_json_and_environment_isolated(server, monkeypatch):
    monkeypatch.setenv('BACKEND_API_SECRET', 'must-never-leak')
    monkeypatch.setenv('NODE_OPTIONS', '--this-must-not-be-inherited')
    collection = collection_for(server[0])
    collection['event'][0]['script']['exec'] += ["for (let i=0;i<200;i++) console.log('x'.repeat(5000));"]
    result = await execute(postman_case(), {'baseUrl': server[0], 'variables': {'choice': 'runtime'}}, collection=collection)
    assert result['status'] == 'passed', result
    assert len(result['logs']) <= 101
    assert all(len(line) <= 2048 for line in result['logs'])
    assert 'must-never-leak' not in json.dumps(result)


def has_local_browser():
    chrome = Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
    if chrome.exists():
        return True
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as playwright:
            return Path(playwright.chromium.executable_path).exists()
    except ImportError:
        return False


@pytest.mark.asyncio
@pytest.mark.skipif(not has_local_browser(), reason='No installed browser; tests never download one')
async def test_browser_real_local_actions(server):
    case = {'type': 'UI', 'automation': 'browser', 'request': {'timeout': 10}, 'browserSteps': [
        {'action': 'goto', 'value': '{{baseUrl}}/page'}, {'action': 'fill', 'selector': '#name', 'value': '{{name}}'},
        {'action': 'click', 'selector': '#go'}, {'action': 'expect_text', 'selector': '#result', 'value': 'Hello Runner'},
        {'action': 'expect_url', 'value': '{{baseUrl}}/page'}]}
    result = await execute(case, {'baseUrl': server[0], 'variables': {'name': 'Runner'}})
    assert result['status'] == 'passed', result
    assert len(result['assertions']) == 2
    assert all(a['passed'] for a in result['assertions'])
    assert result['browserSteps'][0] == {'action': 'goto', 'value': server[0] + '/page'}
    assert result['browserSteps'][1]['value'] == 'Runner'
    assert any(request['path'] == '/page' for request in server[1])


@pytest.mark.asyncio
@pytest.mark.skipif(not has_local_browser(), reason='No installed browser; tests never download one')
async def test_browser_multi_match_selector_acts_on_first(server):
    case = {'type': 'UI', 'automation': 'browser', 'request': {'timeout': 10}, 'browserSteps': [
        {'action': 'goto', 'value': '{{baseUrl}}/multi'},
        {'action': 'click', 'selector': '.pick'},
        {'action': 'expect_text', 'selector': '.out', 'value': 'first'}]}
    result = await execute(case, {'baseUrl': server[0]})
    assert result['status'] == 'passed', result
    assert all(a['passed'] for a in result['assertions'])


@pytest.mark.asyncio
@pytest.mark.skipif(not has_local_browser(), reason='No installed browser; tests never download one')
async def test_browser_expect_failure_and_cancel(server):
    case = {'type': 'UI', 'automation': 'browser', 'request': {'timeout': 5}, 'browserSteps': [
        {'action': 'goto', 'value': '{{baseUrl}}/page'},
        {'action': 'expect_text', 'selector': '#result', 'value': 'Never there'}]}
    result = await execute(case, {'baseUrl': server[0]})
    assert result['status'] == 'failed', result
    assert any(not a['passed'] for a in result['assertions'])
    event = asyncio.Event()
    case['request']['timeout'] = 10
    asyncio.get_running_loop().call_later(.3, event.set)
    result = await execute(case, {'baseUrl': server[0]}, cancel_event=event)
    assert result['status'] == 'cancelled', result
    assert result['durationMs'] < 2500


@pytest.mark.asyncio
async def test_newman_subprocess_isolated_and_reaped_on_cancel(server, monkeypatch):
    import backend.runner as runner
    original = asyncio.create_subprocess_exec
    launched = []
    event = asyncio.Event()
    monkeypatch.setenv('BACKEND_API_SECRET', 'private-backend-secret')

    async def spawn(*args, **kwargs):
        process = await original(*args, **kwargs)
        launched.append((process, kwargs))
        asyncio.get_running_loop().call_later(.1, event.set)
        return process

    monkeypatch.setattr(runner.asyncio, 'create_subprocess_exec', spawn)
    collection = collection_for(server[0])
    collection['event'][0]['script']['exec'] = ['setTimeout(() => {}, 5000);']
    result = await execute(postman_case(), {'baseUrl': server[0]}, collection=collection, cancel_event=event)
    assert result['status'] == 'cancelled'
    assert len(launched) == 1
    process, options = launched[0]
    assert process.returncode is not None
    assert 'BACKEND_API_SECRET' not in options['env']
    assert 'NODE_OPTIONS' not in options['env']
    assert options['env']['HOME'] == options['cwd']
    assert not Path(options['cwd']).exists()
    assert not server[1]


@pytest.mark.asyncio
@pytest.mark.parametrize('object_url', [False, True])
async def test_newman_missing_url_variable_never_sends(server, object_url):
    collection = collection_for(server[0], object_url)
    leaf = collection['item'][1]['item'][1]
    url = server[0] + '/{{unknownPath}}'
    leaf['request']['url'] = {'raw': url, 'host': [server[0]], 'path': ['{{unknownPath}}']} if object_url else url
    result = await execute(postman_case(), {'baseUrl': server[0], 'variables': {'choice': 'yes'}}, collection=collection)
    assert result['status'] == 'error', result
    assert 'unknownPath' in result['error']
    assert not server[1]


@pytest.mark.asyncio
async def test_newman_disabled_environment_and_collection_variables_are_unavailable(server):
    collection = collection_for(server[0])
    collection['item'][1]['item'][1]['request']['header'] = [{'key': 'X-Test', 'value': '{{disabled}}'}]
    result = await execute(postman_case(), {'baseUrl': server[0], 'values': [
        {'key': 'disabled', 'value': 'also-disabled', 'disabled': True}]}, collection=collection)
    assert result['status'] == 'error', result
    assert not server[1]
    assert 'disabled' not in result['variables']


@pytest.mark.asyncio
async def test_newman_folder_auth_and_script_control_do_not_run_twice(server):
    collection = collection_for(server[0])
    folder = collection['item'][1]
    folder['auth'] = {'type': 'bearer', 'bearer': [{'key': 'token', 'value': 'folder-token'}]}
    folder['item'][1]['event'][0]['script']['exec'].append("pm.execution.setNextRequest('target-id');")
    result = await execute(postman_case(), {'baseUrl': server[0], 'variables': {'choice': 'yes'}}, collection=collection)
    assert result['status'] == 'passed', result
    assert len(server[1]) == 1
    assert server[1][0]['headers']['Authorization'] == 'Bearer folder-token'


@pytest.mark.asyncio
async def test_newman_case_assertions_and_default_failure(server):
    collection = {'info': {'name': 'Simple'}, 'item': [
        {'id': 'target-id', 'name': 'simple', 'request': {'method': 'GET', 'url': server[0] + '/bad'}}]}
    result = await execute(postman_case(), {}, collection=collection)
    assert result['status'] == 'failed', result
    assert result['assertions'][0]['passed'] is False
    collection['item'][0]['request']['url'] = server[0] + '/data'
    result = await execute(postman_case(assertions=[{'type': 'json', 'path': '$.token', 'expected': 'wrong'}]), {}, collection=collection)
    assert result['status'] == 'failed', result
    assert len(result['assertions']) == 1


@pytest.mark.asyncio
async def test_newman_script_exception_is_error(server):
    collection = collection_for(server[0])
    collection['event'][0]['script']['exec'] = ["throw new Error('script broke');"]
    result = await execute(postman_case(), {'baseUrl': server[0], 'variables': {'choice': 'yes'}}, collection=collection)
    assert result['status'] == 'error', result
    assert 'script broke' in result['error']


@pytest.mark.asyncio
async def test_http_timeout_is_capped_at_60_seconds(server, monkeypatch):
    import backend.runner as runner
    controlled = runner._controlled
    observed = []

    async def control(operation, timeout, event):
        observed.append(timeout)
        return await controlled(operation, timeout, event)

    monkeypatch.setattr(runner, '_controlled', control)
    case = http_case()
    case['request']['timeout'] = 900
    result = await execute(case, {'baseUrl': server[0]})
    assert result['status'] == 'passed'
    assert observed == [60]


@pytest.mark.asyncio
@pytest.mark.skipif(not has_local_browser(), reason='No installed browser; tests never download one')
async def test_browser_response_assertions_are_not_ignored(server):
    case = {'type': 'UI', 'automation': 'browser', 'request': {'timeout': 10}, 'browserSteps': [
        {'action': 'goto', 'value': '{{baseUrl}}/page'}],
        'assertions': [{'type': 'status', 'expected': 201}, {'type': 'contains', 'expected': 'Ready'}]}
    result = await execute(case, {'baseUrl': server[0]})
    assert result['status'] == 'failed', result
    assert len(result['assertions']) == 2
    assert result['assertions'][0]['passed'] is False
    assert result['assertions'][1]['passed'] is True


@pytest.mark.asyncio
@pytest.mark.skipif(not has_local_browser(), reason='No installed browser; tests never download one')
@pytest.mark.parametrize('assertions,status', [
    ([{'type': 'status', 'expected': 200}], 'failed'),
    ([{'type': 'status', 'expected': 500}, {'type': 'contains', 'expected': 'Navigation failed'}], 'passed'),
    ([], 'failed')])
async def test_browser_click_navigation_uses_latest_response(server, assertions, status):
    case = {'type': 'UI', 'automation': 'browser', 'request': {'timeout': 10}, 'browserSteps': [
        {'action': 'goto', 'value': '{{baseUrl}}/navigation'},
        {'action': 'click', 'selector': '#next'}], 'assertions': assertions}
    result = await execute(case, {'baseUrl': server[0]})
    assert any(request['path'] == '/navigation-error' for request in server[1])
    assert result['status'] == status, result
    assert result['response']['status'] == 500
    assert 'Navigation failed' in result['response']['body']
    assert all(a['passed'] == (status == 'passed') for a in result['assertions'])


@pytest.mark.asyncio
@pytest.mark.skipif(not has_local_browser(), reason='No installed browser; tests never download one')
async def test_browser_navigation_ignores_subresources_and_child_frames(server):
    case = {'type': 'UI', 'automation': 'browser', 'request': {'timeout': 10}, 'browserSteps': [
        {'action': 'goto', 'value': '{{baseUrl}}/navigation'},
        {'action': 'click', 'selector': '#next'},
        {'action': 'expect_text', 'selector': '#resources', 'value': 'ready'}],
        'assertions': [{'type': 'status', 'expected': 500}, {'type': 'contains', 'expected': 'Navigation failed'}]}
    result = await execute(case, {'baseUrl': server[0]})
    assert result['status'] == 'passed', result
    assert result['response']['status'] == 500
    assert {'/data?frame=1', '/data?fetch=1'} <= {request['path'] for request in server[1]}
    assert all(a['passed'] for a in result['assertions'])


@pytest.mark.asyncio
@pytest.mark.skipif(not has_local_browser(), reason='No installed browser; tests never download one')
async def test_browser_multiple_navigations_use_last_response_for_extraction(server):
    case = {'type': 'UI', 'automation': 'browser', 'request': {'timeout': 10}, 'browserSteps': [
        {'action': 'goto', 'value': '{{baseUrl}}/navigation'},
        {'action': 'click', 'selector': '#next'},
        {'action': 'click', 'selector': '#data'}],
        'assertions': [{'type': 'status', 'expected': 200}, {'type': 'json', 'path': '$.token', 'expected': 'abc-123'}],
        'extract': [{'name': 'token', 'path': '$.token'}]}
    result = await execute(case, {'baseUrl': server[0]})
    assert result['status'] == 'passed', result
    assert result['response']['status'] == 200
    assert result['variables'] == {'token': 'abc-123'}


@pytest.mark.asyncio
@pytest.mark.skipif(not has_local_browser(), reason='No installed browser; tests never download one')
async def test_browser_click_navigation_body_is_bounded(server):
    case = {'type': 'UI', 'automation': 'browser', 'request': {'timeout': 10}, 'browserSteps': [
        {'action': 'goto', 'value': '{{baseUrl}}/navigation'},
        {'action': 'click', 'selector': '#large'}]}
    result = await execute(case, {'baseUrl': server[0]})
    assert result['status'] == 'passed', result
    assert result['response']['body'] == 'x' * 65536
    assert 'truncat' in ' '.join(result['logs']).lower()


@pytest.mark.asyncio
@pytest.mark.skipif(not has_local_browser(), reason='No installed browser; tests never download one')
async def test_browser_cancels_while_waiting_for_action(server, monkeypatch):
    import backend.runner as runner
    original_log = runner._log
    event = asyncio.Event()

    def log(result, message):
        original_log(result, message)
        if message == 'Browser action: click':
            asyncio.get_running_loop().call_later(.05, event.set)

    monkeypatch.setattr(runner, '_log', log)
    case = {'type': 'UI', 'automation': 'browser', 'request': {'timeout': 10}, 'browserSteps': [
        {'action': 'goto', 'value': '{{baseUrl}}/page'}, {'action': 'click', 'selector': '#never-present'}]}
    import gc
    loop = asyncio.get_running_loop()
    errors = []
    previous_handler = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, context: errors.append(context))
    try:
        result = await execute(case, {'baseUrl': server[0]}, cancel_event=event)
        gc.collect()
        await asyncio.sleep(0)
    finally:
        loop.set_exception_handler(previous_handler)
    assert result['status'] == 'cancelled', result
    assert 'Browser action: click' in result['logs']
    # 浏览器冷启动在慢机器上可超 4s；此断言验证取消及时生效，不是绝对速度基准
    assert result['durationMs'] < 8000
    assert not errors, errors


@pytest.mark.asyncio
async def test_newman_missing_inherited_auth_variable_is_not_sent(server):
    collection = collection_for(server[0])
    collection['variable'] = []
    result = await execute(postman_case(), {'baseUrl': server[0], 'variables': {'choice': 'yes'}}, collection=collection)
    assert result['status'] == 'error', result
    assert 'authToken' in result['error']
    assert not server[1]


@pytest.mark.asyncio
async def test_newman_legacy_disabled_environment_variables_are_ignored(server):
    collection = collection_for(server[0])
    result = await execute(postman_case(), {'baseUrl': server[0], 'values': [
        {'key': 'choice', 'value': 'disabled', 'enabled': False}]}, collection=collection)
    assert result['status'] == 'error', result
    assert not server[1]


@pytest.mark.asyncio
async def test_newman_skipped_request_never_passes(server):
    collection = collection_for(server[0])
    collection['event'][0]['script']['exec'] = ['pm.execution.skipRequest();']
    result = await execute(postman_case(), {'baseUrl': server[0]}, collection=collection)
    assert result['status'] == 'blocked', result
    assert not server[1]


@pytest.mark.asyncio
@pytest.mark.parametrize('timeout', [0, -1, float('nan'), float('inf'), 'invalid'])
async def test_invalid_timeout_rejected_without_request(server, timeout):
    case = http_case()
    case['request']['timeout'] = timeout
    result = await execute(case, {'baseUrl': server[0]})
    assert result['status'] == 'error'
    assert not server[1]


@pytest.mark.asyncio
async def test_http_json_contract_operators_exist_type_in_boundary_match(server):
    base, _ = server
    env = {'baseUrl': base, 'variables': {}, 'secrets': {}}
    passed = await execute(http_case(assertions=[
        {'type': 'json', 'path': 'nested.items[0].id', 'op': 'exists', 'expected': True},
        {'type': 'json', 'path': 'nested.missing', 'op': 'exists', 'expected': False},
        {'type': 'json', 'path': 'token', 'op': 'type', 'expected': 'string'},
        {'type': 'json', 'path': 'nested.items[0].id', 'op': 'type', 'expected': 'integer'},
        {'type': 'json', 'path': 'nested.items[0].id', 'op': 'type', 'expected': 'number'},
        {'type': 'json', 'path': 'token', 'op': 'in', 'expected': ['abc-123', 'other']},
        {'type': 'json', 'path': 'nested.items[0].id', 'op': 'gte', 'expected': 7},
        {'type': 'json', 'path': 'nested.items[0].id', 'op': 'lte', 'expected': 7},
        {'type': 'json', 'path': 'token', 'op': 'matches', 'expected': r'^abc-\d+$'},
    ]), env)
    assert passed['status'] == 'passed', passed
    names = [entry['name'] for entry in passed['assertions']]
    assert names[0] == 'json存在: nested.items[0].id'
    assert names[2] == 'json类型: token'
    assert names[5] == 'json∈: token'
    assert names[6] == 'json≥: nested.items[0].id'
    assert names[7] == 'json≤: nested.items[0].id'
    assert names[8] == 'json匹配: token'

    failed = await execute(http_case(assertions=[
        {'type': 'json', 'path': 'nested.missing', 'op': 'exists', 'expected': True},
        {'type': 'json', 'path': 'token', 'op': 'type', 'expected': 'number'},
        {'type': 'json', 'path': 'token', 'op': 'in', 'expected': ['x']},
        {'type': 'json', 'path': 'nested.items[0].id', 'op': 'gte', 'expected': 8},
        {'type': 'json', 'path': 'nested.items[0].id', 'op': 'lte', 'expected': 6},
        {'type': 'json', 'path': 'token', 'op': 'matches', 'expected': '^zzz'},
    ]), env)
    assert failed['status'] == 'failed'
    errors = [entry['error'] for entry in failed['assertions']]
    assert all(not entry['passed'] for entry in failed['assertions'])
    assert '期望字段 nested.missing 存在且不为 null' in errors[0]
    assert '期望字段 token 类型为 number（数字），实际为 string' in errors[1]
    assert '期望字段 token 取值属于' in errors[2]
    assert '期望字段 nested.items[0].id ≥ 8，实际 7' in errors[3]
    assert '期望字段 nested.items[0].id ≤ 6，实际 7' in errors[4]
    assert '期望字段 token 匹配 /^zzz/' in errors[5]


@pytest.mark.asyncio
async def test_http_in_operator_is_strict_about_booleans(server):
    base, _ = server
    env = {'baseUrl': base, 'variables': {}, 'secrets': {}}
    # id=7 不应命中 [true] / ["7"]，只命中数值 7。
    result = await execute(http_case(assertions=[
        {'type': 'json', 'path': 'nested.items[0].id', 'op': 'in', 'expected': [True, '7']},
    ]), env)
    assert result['status'] == 'failed'
    result = await execute(http_case(assertions=[
        {'type': 'json', 'path': 'nested.items[0].id', 'op': 'in', 'expected': [7]},
    ]), env)
    assert result['status'] == 'passed'
