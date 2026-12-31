import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import yaml
from fastapi.testclient import TestClient

from backend.config import Config
from backend.openapi import OpenApiError, build_plan, parse_document, spec_type


def spec(port=None):
    document = {
        'openapi': '3.0.3',
        'info': {'title': 'Items API', 'version': '1.0.0'},
        'paths': {
            '/items': {
                'get': {'tags': ['items'], 'summary': '查询物品列表',
                        'parameters': [{'name': 'limit', 'in': 'query', 'required': True,
                                        'schema': {'type': 'integer', 'minimum': 1, 'maximum': 100}}],
                        'responses': {'200': {'content': {'application/json': {'schema': {
                            'type': 'object', 'required': ['items'],
                            'properties': {'items': {'type': 'array', 'items': {'$ref': '#/components/schemas/Item'}}}}}}}}},
                'post': {'tags': ['items'], 'summary': '创建物品',
                         'requestBody': {'required': True, 'content': {'application/json': {
                             'schema': {'$ref': '#/components/schemas/NewItem'}}}},
                         'responses': {'201': {'content': {'application/json': {'schema': {
                             'type': 'object', 'required': ['id'], 'properties': {'id': {'type': 'string'}}}}}},
                             '400': {'description': '校验失败'}}},
            },
            '/items/{itemId}': {
                'get': {'tags': ['items'], 'summary': '查询物品详情',
                        'parameters': [{'name': 'itemId', 'in': 'path', 'required': True, 'schema': {'type': 'string'}}],
                        'responses': {'200': {'content': {'application/json': {'schema': {
                            'type': 'object', 'required': ['id'], 'properties': {'id': {'type': 'string'}}}}}},
                            '404': {'description': '不存在'}}},
            },
        },
        'components': {'schemas': {
            'Item': {'type': 'object', 'required': ['id'], 'properties': {'id': {'type': 'string'}}},
            'NewItem': {'type': 'object', 'required': ['name', 'quantity'],
                        'properties': {'name': {'type': 'string', 'maxLength': 20},
                                       'quantity': {'type': 'integer', 'minimum': 1, 'maximum': 99}}},
        }},
    }
    if port is not None:
        document['servers'] = [{'url': 'http://127.0.0.1:%d' % port}]
    return document


def swagger2():
    return {
        'swagger': '2.0', 'info': {'title': 'Legacy API', 'version': '1.0'},
        'host': '127.0.0.1:9090', 'basePath': '/v2', 'schemes': ['http'],
        'paths': {'/pets': {
            'get': {'tags': ['pets'], 'parameters': [
                {'name': 'status', 'in': 'query', 'required': True, 'type': 'string', 'enum': ['open', 'closed']}],
                'responses': {'200': {'schema': {'type': 'object', 'required': ['pets']}}}},
            'post': {'tags': ['pets'], 'parameters': [
                {'name': 'body', 'in': 'body', 'required': True,
                 'schema': {'$ref': '#/definitions/NewPet'}}],
                'responses': {'201': {'schema': {'type': 'object', 'required': ['id']}}}},
        }},
        'definitions': {'NewPet': {'type': 'object', 'required': ['name'],
                                   'properties': {'name': {'type': 'string'}}}},
    }


def make_config(tmp_path, worker=False):
    return Config(database_url='sqlite:///' + str(tmp_path / 'openapi.sqlite'), data_dir=tmp_path,
                  mode='local', run_worker=worker)


@pytest.fixture
def client(tmp_path):
    from backend.app import create_app
    with TestClient(create_app(make_config(tmp_path)), base_url='http://127.0.0.1') as instance:
        yield instance


def test_parse_json_and_yaml_and_spec_detection():
    document = spec()
    assert parse_document(json.dumps(document)) == document
    assert parse_document(yaml.safe_dump(document, allow_unicode=True)) == document
    assert spec_type(document) == 'openapi3'
    assert spec_type(swagger2()) == 'swagger2'


@pytest.mark.parametrize('text', ['', '   ', '[]', '"text"', 'not: [valid', '{"openapi": "2.0"}',
                                  '{"swagger": "1.2", "paths": {}}', '{"openapi": "3.0.0"}'])
def test_invalid_documents_rejected(text):
    with pytest.raises(OpenApiError):
        build_plan(parse_document(text))


def test_ref_cycle_rejected():
    document = spec()
    document['components']['schemas']['NewItem']['properties']['name'] = {'$ref': '#/components/schemas/NewItem'}
    with pytest.raises(OpenApiError):
        build_plan(document)


def test_plan_variants_and_pending_markers():
    plan = build_plan(spec())
    assert plan['specType'] == 'openapi3'
    assert plan['operationCount'] == 3
    assert plan['sourceTag'] == 'swagger:Items API'
    variants = {(c['method'], c['path'], c['variant']) for c in plan['cases']}
    assert ('POST', '/items', 'normal') in variants
    assert ('POST', '/items', 'missing') in variants
    assert ('POST', '/items', 'boundary') in variants
    assert ('GET', '/items/{itemId}', 'error') in variants
    for case in plan['cases']:
        assert case['expected'].startswith('自动生成骨架')
        assert case['request']['url'].startswith('{{baseUrl}}/')
        assert case['assertions'][0]['type'] == 'status'
    normal_post = next(c for c in plan['cases'] if c['variant'] == 'normal' and c['method'] == 'POST')
    body = json.loads(normal_post['request']['body'])
    assert set(body) == {'name', 'quantity'}
    assert normal_post['request']['headers']['Content-Type'] == 'application/json'
    assert normal_post['assertions'][0]['expected'] == 201
    assert {'type': 'contains', 'expected': '"id"'} in normal_post['assertions']
    missing = [c for c in plan['cases'] if c['variant'] == 'missing' and c['method'] == 'POST']
    assert {frozenset(json.loads(c['request']['body'])) for c in missing} == {frozenset({'quantity'}), frozenset({'name'})}
    assert all(c['assertions'][0]['expected'] == 400 for c in missing)
    boundary = [c for c in plan['cases'] if c['variant'] == 'boundary' and c['method'] == 'POST']
    values = set()
    for case in boundary:
        body = json.loads(case['request']['body'])
        values.update((body['name'], body['quantity']))
    assert 'x' * 21 in values and 100 in values
    probe = next(c for c in plan['cases'] if c['variant'] == 'error')
    assert 'radar-nonexistent-404' in probe['request']['url']
    assert probe['assertions'][0]['expected'] == 404
    assert plan['capabilities'] == [{'name': 'items', 'caseCount': len(plan['cases']), 'normalCount': 3}]


def test_200_only_envelope_never_fabricates_400():
    document = {
        'openapi': '3.0.3', 'info': {'title': 'Trade API', 'version': '1.0'},
        'paths': {
            '/orders': {'post': {
                'summary': '创建订单',
                'requestBody': {'required': True, 'content': {'application/json': {'schema': {
                    'type': 'object', 'required': ['env', 'quantity'],
                    'properties': {'env': {'type': 'string'},
                                   'quantity': {'type': 'integer', 'minimum': 1}}}}}},
                'responses': {'200': {'content': {'application/json': {'schema': {
                    'type': 'object', 'required': ['code', 'message'],
                    'properties': {'code': {'type': 'integer'},
                                   'message': {'type': 'string'}}}}}}}}},
            '/orders/{orderNo}': {'get': {
                'summary': '查询订单',
                'parameters': [{'name': 'orderNo', 'in': 'path', 'required': True,
                                'schema': {'type': 'integer'}}],
                'responses': {'200': {'content': {'application/json': {'schema': {
                    'type': 'object', 'properties': {'code': {'type': 'integer'}}}}}}}}},
            '/secure': {'get': {
                'summary': '鉴权查询',
                'parameters': [{'name': 'X-Agent-Auth', 'in': 'header', 'required': True,
                                'schema': {'type': 'string'}}],
                'responses': {'200': {'content': {'application/json': {'schema': {
                    'type': 'object', 'properties': {'code': {'type': 'integer'}}}}}},
                    '401': {'description': '认证失败（code=40100）'}}}},
            '/agent': {'post': {
                'summary': 'Agent 对话',
                'parameters': [{'name': 'X-User-Id', 'in': 'header', 'required': True,
                                'schema': {'type': 'string'}}],
                'responses': {'200': {'content': {'application/json': {'schema': {
                    'type': 'object', 'properties': {'code': {'type': 'integer'}}}}}}}}},
        },
    }
    plan = build_plan(document)
    normal = next(c for c in plan['cases'] if c['variant'] == 'normal' and c['method'] == 'POST')
    assert normal['assertions'][1] == {'type': 'json', 'path': 'code', 'expected': 0}
    missing = next(c for c in plan['cases'] if c['variant'] == 'missing' and c['method'] == 'POST')
    assert missing['assertions'] == [
        {'type': 'status', 'expected': 200},
        {'type': 'json', 'path': 'code', 'op': 'ne', 'expected': 0},
        {'type': 'contains', 'expected': missing['title'].rsplit(' ', 1)[-1]}]
    boundary = next(c for c in plan['cases'] if c['variant'] == 'boundary')
    assert {'type': 'json', 'path': 'code', 'op': 'ne', 'expected': 0} in boundary['assertions']
    assert boundary['assertions'][-1]['type'] == 'contains'
    probe = next(c for c in plan['cases'] if c['variant'] == 'error')
    assert probe['assertions'] == [
        {'type': 'status', 'expected': 200},
        {'type': 'json', 'path': 'code', 'op': 'ne', 'expected': 0}]
    auth_missing = next(c for c in plan['cases'] if c['variant'] == 'missing' and c['path'] == '/secure')
    assert auth_missing['assertions'] == [
        {'type': 'status', 'expected': 401},
        {'type': 'json', 'path': 'code', 'expected': 40100}]
    # 200-only envelope + required header: auth rejection never echoes the header
    # name, so the contains check must not apply to header fields.
    header_missing = next(c for c in plan['cases'] if c['variant'] == 'missing' and c['path'] == '/agent')
    assert header_missing['assertions'] == [
        {'type': 'status', 'expected': 200},
        {'type': 'json', 'path': 'code', 'op': 'ne', 'expected': 0}]
    assert 'X-User-Id' not in header_missing['request']['headers']
    assert any('统一响应包装' in w for w in plan['warnings'])

    spec_mode = build_plan(document, error_mode='spec')
    spec_missing = next(c for c in spec_mode['cases'] if c['variant'] == 'missing' and c['method'] == 'POST')
    assert spec_missing['assertions'] == [{'type': 'status', 'expected': 400}]

    forced = build_plan(document, error_mode='envelope', auth_error_code=40101, success_code=200)
    forced_missing = next(c for c in forced['cases'] if c['variant'] == 'missing' and c['method'] == 'POST')
    assert {'type': 'json', 'path': 'code', 'op': 'ne', 'expected': 200} in forced_missing['assertions']
    forced_normal = next(c for c in forced['cases'] if c['variant'] == 'normal' and c['method'] == 'POST')
    assert forced_normal['assertions'][1] == {'type': 'json', 'path': 'code', 'expected': 200}
    forced_auth = next(c for c in forced['cases'] if c['variant'] == 'missing' and c['path'] == '/secure')
    assert forced_auth['assertions'][-1]['expected'] == 40101
    with pytest.raises(OpenApiError):
        build_plan(document, success_code=-1)


def test_swagger2_body_formdata_and_environment():
    plan = build_plan(swagger2())
    assert plan['specType'] == 'swagger2'
    assert plan['environment']['baseUrl'] == 'http://127.0.0.1:9090/v2'
    normal_get = next(c for c in plan['cases'] if c['variant'] == 'normal' and c['method'] == 'GET')
    assert 'status=open' in normal_get['request']['url']
    normal_post = next(c for c in plan['cases'] if c['variant'] == 'normal' and c['method'] == 'POST')
    assert json.loads(normal_post['request']['body']) == {'name': 'sample'}


def test_operation_cap_rejected():
    document = spec()
    document['paths'] = {'/p%d' % i: {'get': {'responses': {'200': {}}}} for i in range(201)}
    with pytest.raises(OpenApiError):
        build_plan(document)


def test_preview_is_read_only(client):
    before = client.get('/api/bootstrap').json()
    response = client.post('/api/import/openapi/preview', json={'text': json.dumps(spec())})
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan['system']['willCreate'] is True
    assert plan['caseCount'] == len(plan['cases']) == 10
    after = client.get('/api/bootstrap').json()
    for kind in ('systems', 'domains', 'modules', 'cases', 'scenarios', 'environments'):
        assert after[kind] == before[kind]


def test_commit_creates_tagged_assets_and_is_idempotent(client):
    existing = client.post('/api/systems', json={'name': '既有系统', 'code': 'existing'}).json()
    kept = client.post('/api/cases', json={'title': '既有用例', 'systemId': existing['id']}).json()
    payload = {'text': json.dumps(spec())}
    response = client.post('/api/import/openapi', json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['count'] == 10
    assert result['sourceTag'] == 'swagger:Items API'
    assert result['capabilityCount'] == 1
    assert len(result['scenarioIds']) == 1
    systems = client.get('/api/systems').json()
    created = next(s for s in systems if s['id'] == result['systemId'])
    assert created['name'] == 'Items API'
    cases = client.get('/api/cases').json()
    imported = [c for c in cases if c['id'] != kept['id']]
    assert len(imported) == 10
    for case in imported:
        assert 'swagger:Items API' in case['tags'] and '断言待校验' in case['tags']
        assert case['automation'] == 'http' and case['systemId'] == result['systemId']
        assert case['expected'].startswith('自动生成骨架')
    scenarios = client.get('/api/scenarios').json()
    assert len(scenarios) == 1 and scenarios[0]['systemId'] == result['systemId']
    assert 'swagger:Items API' in scenarios[0]['description']
    assert len(scenarios[0]['steps']) == 3
    # 幂等：重复导入被拦截，资产数量不变
    again = client.post('/api/import/openapi', json=payload)
    assert again.status_code == 409 and '本次导入已跳过' in again.json()['detail']
    assert len(client.get('/api/cases').json()) == 11
    assert len(client.get('/api/scenarios').json()) == 1
    assert client.get('/api/cases/' + kept['id']).json()['title'] == '既有用例'


def test_commit_selection_subset_and_validation(client):
    preview = client.post('/api/import/openapi/preview', json={'text': json.dumps(spec())}).json()
    keys = [c['key'] for c in preview['cases'] if c['variant'] == 'normal']
    assert client.post('/api/import/openapi', json={'text': json.dumps(spec()), 'keys': ['nope']}).status_code == 400
    assert client.post('/api/import/openapi', json={'text': json.dumps(spec()), 'keys': []}).status_code == 400
    result = client.post('/api/import/openapi', json={'text': json.dumps(spec()), 'keys': keys}).json()
    assert result['count'] == 3
    assert all('正常请求' in c['tags'] for c in result['cases'])
    both = client.post('/api/import/openapi', json={'text': '{}', 'url': 'http://127.0.0.1/x'})
    assert both.status_code == 422
    assert '只能提供一个' in both.text


def test_commit_reuses_system_and_cross_system_reimport(client):
    system = client.post('/api/systems', json={'name': 'Items API', 'code': 'items-api'}).json()
    payload = {'text': json.dumps(spec())}
    first = client.post('/api/import/openapi', json=payload).json()
    assert first['systemId'] == system['id']
    other = client.post('/api/systems', json={'name': '另一系统', 'code': 'other'}).json()
    second = client.post('/api/import/openapi', json={**payload, 'systemId': other['id']})
    assert second.status_code == 200
    assert second.json()['systemId'] == other['id']
    assert len(client.get('/api/cases').json()) == 20


class StubTarget(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == '/v3/api-docs':
            body = json.dumps(spec()).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith('/items?') or self.path == '/items':
            from urllib.parse import parse_qs, urlsplit
            query = parse_qs(urlsplit(self.path).query)
            try:
                limit = int(query['limit'][0])
                assert 1 <= limit <= 100
            except (KeyError, ValueError, IndexError, AssertionError):
                self._send(400, {'error': 'limit 必须是 1..100'})
                return
            self._send(200, {'items': []})
            return
        if self.path.startswith('/items/'):
            identifier = self.path.rsplit('/', 1)[-1]
            if identifier == 'radar-nonexistent-404':
                self._send(404, {'error': 'not found'})
            else:
                self._send(200, {'id': identifier})
            return
        self._send(404, {'error': 'unknown path'})

    def do_POST(self):
        if self.path != '/items':
            self._send(404, {'error': 'unknown path'})
            return
        try:
            data = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))))
            assert isinstance(data.get('name'), str) and len(data['name']) <= 20
            assert isinstance(data.get('quantity'), int) and 1 <= data['quantity'] <= 99
        except (ValueError, KeyError, AssertionError, TypeError):
            self._send(400, {'error': 'name/quantity 校验失败'})
            return
        self._send(201, {'id': 'it-1', 'name': data['name']})


@pytest.fixture
def target():
    server = ThreadingHTTPServer(('127.0.0.1', 0), StubTarget)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield 'http://127.0.0.1:%d' % server.server_port
    server.shutdown()
    server.server_close()


def test_url_preview_and_fetch_errors(client, target):
    response = client.post('/api/import/openapi/preview', json={'url': target + '/v3/api-docs'})
    assert response.status_code == 200, response.text
    assert response.json()['source'] == 'url'
    assert response.json()['operationCount'] == 3
    assert client.post('/api/import/openapi/preview', json={'url': 'ftp://x/y'}).status_code == 400
    missing = client.post('/api/import/openapi/preview', json={'url': target + '/absent'})
    assert missing.status_code == 400 and 'HTTP 404' in missing.json()['detail']


def test_generated_cases_execute_against_real_target(tmp_path, target):
    from backend.app import create_app
    config = make_config(tmp_path, worker=True)
    with TestClient(create_app(config), base_url='http://127.0.0.1') as client:
        result = client.post('/api/import/openapi', json={'text': json.dumps(spec())}).json()
        environment = client.post('/api/environments', json={
            'name': 'stub 靶', 'baseUrl': target, 'systemId': result['systemId']}).json()
        created = client.post('/api/runs', json={
            'name': 'OpenAPI 骨架真实执行', 'environmentId': environment['id'],
            'caseIds': [c['id'] for c in result['cases']], 'parallel': 2}).json()
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline:
            run = client.get('/api/runs/' + created['id']).json()
            if run['status'] not in ('queued', 'running'):
                break
            time.sleep(0.1)
        assert run['status'] == 'passed', json.dumps(run, ensure_ascii=False)
        assert run['stats']['total'] == 10 and run['stats']['passed'] == 10
        report = client.get('/api/runs/%s/report?format=md' % created['id'])
        assert report.status_code == 200 and '能力汇总' in report.text


def envelope_spec(port):
    """200-only envelope contract: /orders validates quantity but NOT env (server defect),
    /sloppy rejects a missing field with the WRONG field name in the message."""
    envelope = {'type': 'object', 'required': ['code', 'message'],
                'properties': {'code': {'type': 'integer'}, 'message': {'type': 'string'}}}
    return {
        'openapi': '3.0.3', 'info': {'title': 'Envelope API', 'version': '1.0'},
        'servers': [{'url': 'http://127.0.0.1:%d' % port}],
        'paths': {
            '/orders': {'post': {'summary': '创建订单',
                'requestBody': {'required': True, 'content': {'application/json': {'schema': {
                    'type': 'object', 'required': ['env', 'quantity'],
                    'properties': {'env': {'type': 'string'},
                                   'quantity': {'type': 'integer', 'minimum': 1}}}}}},
                'responses': {'200': {'content': {'application/json': {'schema': envelope}}}}}},
            '/sloppy': {'post': {'summary': ' sloppy 校验',
                'requestBody': {'required': True, 'content': {'application/json': {'schema': {
                    'type': 'object', 'required': ['alpha', 'beta'],
                    'properties': {'alpha': {'type': 'string'}, 'beta': {'type': 'string'}}}}}},
                'responses': {'200': {'content': {'application/json': {'schema': envelope}}}}}},
        },
    }


class EnvelopeStub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))))
        if self.path == '/orders':
            if 'quantity' not in data:
                payload = {'code': 40000, 'message': 'quantity:不能为空'}
            elif data['quantity'] < 1:
                payload = {'code': 40000, 'message': 'quantity:必须为正数'}
            elif 'env' not in data:
                payload = {'code': 0, 'message': 'success'}  # 服务端未校验必填 env
            else:
                payload = {'code': 0, 'message': 'success'}
        elif self.path == '/sloppy':
            if 'alpha' not in data or 'beta' not in data:
                payload = {'code': 40000, 'message': 'beta:不能为空'}  # 报错字段张冠李戴
            else:
                payload = {'code': 0, 'message': 'success'}
        else:
            payload = {'code': 40401, 'message': '未知路径'}
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_envelope_missing_cases_fail_on_unvalidated_or_wrong_field(tmp_path):
    from backend.app import create_app
    server = ThreadingHTTPServer(('127.0.0.1', 0), EnvelopeStub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        config = make_config(tmp_path, worker=True)
        with TestClient(create_app(config), base_url='http://127.0.0.1') as client:
            result = client.post('/api/import/openapi',
                                 json={'text': json.dumps(envelope_spec(server.server_port))}).json()
            created = client.post('/api/runs', json={
                'name': '包装契约负向校验', 'environmentId': result['environmentId'],
                'caseIds': [c['id'] for c in result['cases']], 'parallel': 2}).json()
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline:
                run = client.get('/api/runs/' + created['id']).json()
                if run['status'] not in ('queued', 'running'):
                    break
                time.sleep(0.1)
            by_title = {r['name']: r for r in run['results']}
            # 服务端未校验必填 env（返回成功码）→ 必须失败，不能因 HTTP 200 通过
            unvalidated = by_title['创建订单 · 缺少必填 env']
            assert unvalidated['status'] == 'failed'
            assert any('期望不等于' in (a.get('error') or '') for a in unvalidated['assertions'])
            # 报错提及错误字段 → 必须失败（通用业务码相同也不放行）
            wrong_field = by_title['sloppy 校验 · 缺少必填 alpha']
            assert wrong_field['status'] == 'failed'
            # 正确拒绝目标字段 → 通过
            assert by_title['创建订单 · 缺少必填 quantity']['status'] == 'passed'
            assert by_title['sloppy 校验 · 缺少必填 beta']['status'] == 'passed'
            # 正常请求断言业务成功码
            assert by_title['创建订单 · 正常请求']['status'] == 'passed'
    finally:
        server.shutdown()
        server.server_close()


def test_interior_numeric_sample_avoids_bound_contamination():
    plan = build_plan(spec())
    normal_post = next(c for c in plan['cases'] if c['variant'] == 'normal' and c['method'] == 'POST')
    assert json.loads(normal_post['request']['body'])['quantity'] == 2  # minimum 1 的内部值，而非边界 1


def test_prerequisite_data_and_signature_warnings():
    plan = build_plan(spec())
    assert any('需预先存在的资源' in w and 'GET /items/{itemId}' in w for w in plan['warnings']), plan['warnings']
    document = spec()
    document['paths']['/callback/pay'] = {
        'post': {'tags': ['callback'], 'summary': '支付回调',
                 'requestBody': {'required': True, 'content': {'application/json': {'schema': {
                     'type': 'object', 'required': ['signature'],
                     'properties': {'signature': {'type': 'string'}, 'timestamp': {'type': 'string'}}}}}},
                 'responses': {'200': {'description': 'ok'}}}}
    plan = build_plan(document)
    assert any('签名字段' in w and 'POST /callback/pay' in w and '$sha256' in w for w in plan['warnings']), plan['warnings']


def test_assertion_op_validation(client):
    system = client.post('/api/systems', json={'name': '断言校验', 'code': 'op-check'}).json()
    bad = client.post('/api/cases', json={'title': '非法 op', 'systemId': system['id'],
                                          'assertions': [{'type': 'status', 'expected': 200, 'op': 'ne'}]})
    assert bad.status_code == 422 and '只有 JSON 断言支持 ne' in bad.text
    ok = client.post('/api/cases', json={'title': '合法 ne', 'systemId': system['id'],
                                         'assertions': [{'type': 'json', 'path': 'code', 'expected': 0, 'op': 'ne'}]})
    assert ok.status_code == 200, ok.text
    assert ok.json()['assertions'][0]['op'] == 'ne'
    bad_duration = client.post('/api/cases', json={'title': '非法耗时区间', 'systemId': system['id'],
                                                   'assertions': [{'type': 'duration', 'expected': [2000, 1000]}]})
    assert bad_duration.status_code == 422 and '耗时断言' in bad_duration.text
    duration = client.post('/api/cases', json={'title': '合法耗时区间', 'systemId': system['id'],
                                               'assertions': [{'type': 'duration', 'expected': [4500, 15000]}]})
    assert duration.status_code == 200, duration.text
    assert duration.json()['assertions'][0]['expected'] == [4500, 15000]
    null_expected = client.post('/api/cases', json={'title': '空值断言', 'systemId': system['id'],
                                                    'assertions': [{'type': 'json', 'path': 'data.payUrl',
                                                                    'expected': None}]})
    assert null_expected.status_code == 200, null_expected.text
    assert 'expected' in null_expected.json()['assertions'][0]
    assert null_expected.json()['assertions'][0]['expected'] is None

def test_assertion_operator_shape_validation_messages_are_safe(client):
    system = client.post('/api/systems', json={'name': '断言算子', 'code': 'op-shape'}).json()
    def post(assertion):
        return client.post('/api/cases', json={'title': '算子校验', 'systemId': system['id'],
                                               'assertions': [assertion]})
    cases = [
        ({'type': 'json', 'path': 'a', 'op': 'exists', 'expected': 'yes'}, 'exists 断言的 expected 必须是 true 或 false。'),
        ({'type': 'json', 'path': 'a', 'op': 'type', 'expected': 'date'}, 'type 断言的 expected 必须是 string / integer / number / boolean / array / object / null 之一。'),
        ({'type': 'json', 'path': 'a', 'op': 'in', 'expected': []}, 'in 断言的 expected 必须是 1-50 个取值的数组（枚举集合）。'),
        ({'type': 'json', 'path': 'a', 'op': 'gte', 'expected': '0'}, 'gte 断言的 expected 必须是数字（边界值）。'),
        ({'type': 'json', 'path': 'a', 'op': 'lte', 'expected': True}, 'lte 断言的 expected 必须是数字（边界值）。'),
        ({'type': 'json', 'path': 'a', 'op': 'matches', 'expected': '('}, 'matches 断言的 expected 必须是有效的正则表达式字符串（1-500 字符）。'),
        ({'type': 'json', 'path': 'a', 'op': 'eq', 'expected': 1}, None),
        ({'type': 'json', 'path': 'a', 'op': 'exists', 'expected': True}, None),
        ({'type': 'json', 'path': 'a', 'op': 'matches', 'expected': '^ord-'}, None),
    ]
    for assertion, message in cases:
        response = post(assertion)
        if message is None:
            assert response.status_code == 200, response.text
        else:
            assert response.status_code == 422, (assertion, response.text)
            assert message in response.text, response.text
