"""契约级 schema 断言：轻量 JSON Schema 校验子集 + 执行集成与输入校验。"""
import asyncio
import socket
import threading
import time

import uvicorn
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config
from backend.jsonschema_lite import check_schema_spec, dumps_example, json_kind, summarize, validate_schema


GOOD_ORDER_SCHEMA = {
    'type': 'object', 'required': ['code', 'data'],
    'properties': {'code': {'type': 'integer'},
                   'data': {'type': 'object', 'required': ['id', 'status'],
                            'properties': {'id': {'type': 'string'}, 'status': {'type': 'string'}}}},
}


def test_json_kind_and_type_matches():
    assert json_kind(True) == 'boolean' and json_kind(1) == 'integer' and json_kind(1.0) == 'number'
    assert validate_schema(1, {'type': 'number'}) == []
    assert validate_schema(1.0, {'type': 'integer'}) != []
    assert validate_schema(None, {'type': ['string', 'null'], 'nullable': True}) == []


def test_validate_schema_reports_all_violations():
    schema = {'type': 'object', 'required': ['id', 'amount', 'status'],
              'properties': {'id': {'type': 'string'}, 'amount': {'type': 'number', 'minimum': 0},
                             'status': {'type': 'string', 'enum': ['PAID', 'CREATED']},
                             'memo': {'type': 'string', 'maxLength': 3}}}
    instance = {'id': 7, 'amount': -1, 'status': 'PROCESSING', 'memo': '太长太长太长'}
    violations = validate_schema(instance, schema)
    assert len(violations) == 4
    assert any('$.id' in v and '字符串' in v for v in violations)
    assert any('$.amount' in v and '小于最小值 0' in v for v in violations)
    assert any('$.status' in v and '枚举' in v for v in violations)
    assert any('$.memo' in v and '最大长度' in v for v in violations)
    text = summarize(violations)
    assert text.count('；') == 3  # 全部列出（4 条，3 个分隔符）。
    assert summarize(violations[:1], limit=1).endswith('（另有 0 处未列出）') is False


def test_validate_schema_arrays_and_additional_properties():
    schema = {'type': 'array', 'minItems': 1, 'maxItems': 2,
              'items': {'type': 'object', 'additionalProperties': False,
                        'required': ['sku'], 'properties': {'sku': {'type': 'string'}}}}
    assert validate_schema([{'sku': 'A'}], schema) == []
    violations = validate_schema([{'sku': 1, 'extra': True}], schema)
    assert any('[0].sku' in v for v in violations)
    assert any('契约外字段 extra' in v for v in violations)
    assert any('maxItems' in v for v in validate_schema([{'sku': 'A'}] * 3, schema))
    assert any('minItems' in v for v in validate_schema([], schema))


def test_check_schema_spec_rejects_unsupported():
    assert check_schema_spec({'type': 'object'}) is None
    assert '不支持的关键字' in check_schema_spec({'oneOf': []})
    assert 'type 只支持' in check_schema_spec({'type': 'object!'})
    assert 'JSON 对象' in check_schema_spec([])
    deep = {}
    node = deep
    for _ in range(25):
        node['properties'] = {'a': {}}
        node = node['properties']['a']
    assert '嵌套超过' in check_schema_spec(deep)
    assert dumps_example({'type': 'object'}) == '{"type":"object"}'


def _free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def _server(tmp_path):
    port = _free_port()
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False, port=port))
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started, '测试服务未能启动'
    return app, server, thread, port


def _execute(client, app, payload):
    from backend.worker import execute_run
    run = client.post('/api/runs', json=payload).json()
    store = app.state.store
    claimed = store.claim_run('schema-test')
    assert claimed and claimed['id'] == run['id'], claimed
    asyncio.run(execute_run(store, claimed))
    return client.get('/api/runs/%s' % run['id']).json()


def test_schema_case_passes_against_demo_api(tmp_path):
    """示例契约用例对内置演示接口真实执行：schema 断言通过。"""
    app, server, thread, port = _server(tmp_path)
    try:
        client = TestClient(app, base_url='http://127.0.0.1:%d' % port)
        with client:
            loaded = client.post('/api/examples/demo').json()
            case = client.get('/api/cases/%s' % loaded['caseIds'][6]).json()
            assert case['title'] == '查询订单 · 契约校验（schema 断言）'
            finished = _execute(client, app, {
                'name': '契约通过', 'environmentId': loaded['environmentId'],
                'caseIds': [case['id']], 'scenarioIds': []})
            result = finished['results'][0]
            assert result['status'] == 'passed', result
            entry = next(item for item in result['assertions'] if item['name'] == 'schema')
            assert entry['passed'] is True
            assert entry['actual'] == '契约校验通过'
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_schema_case_fails_with_all_violations(tmp_path):
    """契约破坏：失败摘要逐条列出违反点（路径 + 中文原因）。"""
    app, server, thread, port = _server(tmp_path)
    try:
        client = TestClient(app, base_url='http://127.0.0.1:%d' % port)
        with client:
            loaded = client.post('/api/examples/demo').json()
            bad_schema = {'type': 'object', 'required': ['code', 'data', 'signature'],
                          'properties': {'code': {'type': 'string'},  # 演示接口实际是整数。
                                         'data': {'type': 'object', 'required': ['weight'],
                                                  'properties': {'weight': {'type': 'number'}}}}}
            case = client.post('/api/cases', json={
                'title': '契约破坏用例', 'systemId': loaded['systemId'], 'automation': 'http',
                'request': {'method': 'GET', 'url': '{{baseUrl}}/api/demo/orders/1001'},
                'assertions': [{'type': 'schema', 'schema': bad_schema}]}).json()
            finished = _execute(client, app, {
                'name': '契约破坏', 'environmentId': loaded['environmentId'],
                'caseIds': [case['id']], 'scenarioIds': []})
            result = finished['results'][0]
            assert result['status'] == 'failed', result
            entry = next(item for item in result['assertions'] if item['name'] == 'schema')
            assert entry['passed'] is False
            assert '$.code' in entry['message'] and '缺少必填字段 signature' in entry['message']
            assert '缺少必填字段 weight' in entry['message']
            assert entry['actual'] == '契约违反 3 处'
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_schema_input_validation(tmp_path):
    """schema 字段必须是支持子集的对象；断言建议不再为已有 schema 断言堆逐字段建议。"""
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    client = TestClient(app, base_url='http://127.0.0.1')
    with client:
        system = client.post('/api/systems', json={'name': 's', 'code': 'sc'}).json()
        base = {'title': 't', 'systemId': system['id'], 'automation': 'http',
                'request': {'method': 'GET', 'url': '{{baseUrl}}/x'}}
        bad = client.post('/api/cases', json={**base, 'assertions': [{'type': 'schema'}]})
        assert bad.status_code == 422
        bad = client.post('/api/cases', json={**base, 'assertions': [
            {'type': 'schema', 'schema': {'foo': {'type': 'string'}}}]})
        assert bad.status_code == 422 and '只支持 type / required' in bad.json()['detail'][0]['msg']
        bad = client.post('/api/cases', json={**base, 'assertions': [
            {'type': 'schema', 'schema': {'type': 'integerx'}}]})
        assert bad.status_code == 422 and '契约断言 schema 无效' in bad.json()['detail'][0]['msg']
        # 合法 schema 可保存，且带契约断言时执行后不生成重复的逐字段建议。
        ok = client.post('/api/cases', json={**base, 'assertions': [
            {'type': 'schema', 'schema': GOOD_ORDER_SCHEMA}]})
        assert ok.status_code == 200, ok.text
        suggestions = client.get('/api/cases/%s/assertion-suggestions' % ok.json()['id'])
        assert suggestions.status_code == 200
        body = suggestions.json()
        items = body.get('items') if isinstance(body, dict) else body
        kinds = [item.get('type') for item in items or []]
        assert all(kind != 'json' for kind in kinds), kinds
