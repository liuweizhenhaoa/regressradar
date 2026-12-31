"""接口覆盖率缺口：OpenAPI 声明接口 + 现有用例路径对照，列出无用例/仅骨架/未执行/最近未通过。"""
import json
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import insert

from backend.app import create_app
from backend.config import Config
from backend.gaps import build_gaps, case_executable, match_operation, path_template, request_path


def _case(identifier, system_id, module_id, url='/api/orders', method='GET', tags=None, **extra):
    case = {'id': identifier, 'title': identifier, 'systemId': system_id, 'moduleId': module_id,
            'type': 'API', 'automation': 'http', 'tags': tags or [],
            'request': {'method': method, 'url': url}}
    case.update(extra)
    return case


def _gaps_by_id(payload):
    return {item['id']: item for item in payload['gaps']}


def test_request_path_and_template_normalization():
    assert request_path(_case('c', 's', 'm', url='{{baseUrl}}/api/orders?page=1')) == '/api/orders'
    assert request_path(_case('c', 's', 'm', url='http://127.0.0.1:18080/api/orders/42/')) == '/api/orders/42'
    assert request_path({'request': {'url': 'api/health'}}) == '/api/health'
    assert request_path({'request': {}}) == ''
    assert path_template('/api/orders/42/items') == '/api/orders/{}/items'
    assert path_template('/api/orders/{{orderId}}') == '/api/orders/{}'
    assert path_template('/api/orders/123e4567-e89b-12d3-a456-426614174000') == '/api/orders/{}'


def test_match_operation_prefers_literal_segments():
    operations = [
        {'method': 'GET', 'path': '/api/orders/{orderId}', 'summary': '详情'},
        {'method': 'GET', 'path': '/api/orders/summary', 'summary': '汇总'},
        {'method': 'POST', 'path': '/api/orders/{orderId}', 'summary': '修改'},
    ]
    assert match_operation('GET', '/api/orders/summary', operations)['summary'] == '汇总'
    assert match_operation('GET', '/api/orders/abc', operations)['summary'] == '详情'
    assert match_operation('POST', '/api/orders/abc', operations)['summary'] == '修改'
    assert match_operation('DELETE', '/api/orders/abc', operations) is None
    assert match_operation('GET', '/api/orders/abc/items', operations) is None


def test_case_executable_respects_automation_and_type():
    assert case_executable(_case('c', 's', 'm'))
    assert not case_executable(_case('c', 's', 'm', type='MANUAL'))
    assert not case_executable(_case('c', 's', 'm', automation='manual'))
    assert not case_executable(_case('c', 's', 'm', url=''))
    assert case_executable({'automation': 'browser', 'type': 'API'})
    assert case_executable({'automation': 'postman', 'type': 'API'})


def _fixture():
    systems = [{'id': 's1', 'name': '交易系统'}, {'id': 's2', 'name': '归档系统', 'archived': True}]
    modules = [{'id': 'm1', 'name': '订单能力', 'systemId': 's1'},
               {'id': 'm2', 'name': '空能力', 'systemId': 's1'},
               {'id': 'm3', 'name': '仅手工能力', 'systemId': 's1'},
               {'id': 'm4', 'name': '仅骨架能力', 'systemId': 's1'}]
    docs = [{'id': 'doc1', 'name': '交易 API', 'systemIds': ['s1'], 'operations': [
        {'method': 'GET', 'path': '/api/orders', 'summary': '订单列表', 'capability': '订单能力'},
        {'method': 'POST', 'path': '/api/orders/{orderId}/pay', 'summary': '支付订单', 'capability': '订单能力'},
        {'method': 'GET', 'path': '/api/orders/{orderId}', 'summary': '订单详情', 'capability': '订单能力'},
        {'method': 'GET', 'path': '/api/export', 'summary': '导出订单', 'capability': '订单能力'},
        {'method': 'DELETE', 'path': '/api/orders/{orderId}', 'summary': '取消订单', 'capability': '订单能力'},
    ]}]
    cases = [
        _case('c1', 's1', 'm1', url='{{baseUrl}}/api/orders?page=1'),
        _case('c2', 's1', 'm4', url='{{baseUrl}}/api/orders/abc/pay', method='POST', tags=['断言待校验']),
        _case('c3', 's1', 'm1', url='{{baseUrl}}/api/orders/ord-123'),
        _case('c4', 's1', 'm3', url='{{baseUrl}}/api/export', type='MANUAL'),
        _case('c5', 's1', 'm1', url='{{baseUrl}}/api/health'),
        _case('c6', 's2', 'm1', url='{{baseUrl}}/api/orders'),
    ]
    last_status = {
        'c3': {'status': 'failed', 'at': '2026-12-30T10:00:00+00:00'},
        'c5': {'status': 'passed', 'at': '2026-12-30T10:00:00+00:00'},
    }
    return docs, cases, systems, modules, last_status


def test_build_gaps_classifies_interfaces_and_capabilities():
    docs, cases, systems, modules, last_status = _fixture()
    payload = build_gaps(docs, cases, systems, modules, last_status)
    summary = payload['summary']
    assert summary['total'] == 6
    assert summary['covered'] == 1
    assert summary['noCase'] == 1
    assert summary['notExecutable'] == 1
    assert summary['skeletonOnly'] == 1
    assert summary['notExecuted'] == 1
    assert summary['failing'] == 1
    assert summary['gaps'] == 5 and summary['truncated'] is False
    gaps = _gaps_by_id(payload)
    assert gaps['s1|GET|/api/orders']['gap'] == 'not-executed'
    assert gaps['s1|POST|/api/orders/{orderId}/pay']['gap'] == 'skeleton-only'
    assert gaps['s1|GET|/api/orders/{orderId}']['gap'] == 'failing'
    assert gaps['s1|GET|/api/orders/{orderId}']['lastStatus'] == 'failed'
    assert gaps['s1|GET|/api/export']['gap'] == 'not-executable'
    assert gaps['s1|DELETE|/api/orders/{orderId}']['gap'] == 'no-case'
    # 无文档接口由用例路径归类，并带用例 id 便于跳转（未执行时算缺口；有通过记录时算已覆盖）。
    uncovered = build_gaps(docs, cases, systems, modules, {'c3': last_status['c3']})
    health = _gaps_by_id(uncovered)['s1|GET|/api/health']
    assert health['source'] == 'case' and health['gap'] == 'not-executed'
    assert health['caseIds'] == ['c5']
    assert _gaps_by_id(payload).get('s1|GET|/api/health') is None
    # 归档系统不进入缺口统计。
    assert all(row['systemId'] == 's1' for row in payload['systems'])
    capability = {(row['moduleId'], row['gap']) for row in payload['capabilityGaps']}
    assert ('m1', 'no-executable') not in capability  # m1 有已校准用例 c1/c3/c5，不算缺口
    assert ('m2', 'no-case') in capability
    assert ('m3', 'no-executable') in capability
    assert ('m4', 'skeleton-only') in capability
    assert summary['capabilityTotal'] == 4 and summary['capabilityNoCase'] == 1
    assert summary['capabilityNoExecutable'] == 1 and summary['capabilitySkeletonOnly'] == 1


def test_build_gaps_handles_legacy_doc_without_operations():
    docs = [{'id': 'doc1', 'name': '旧文档', 'systemIds': ['s1'], 'schemas': [
        {'method': 'GET', 'path': '/api/legacy', 'schema': {'type': 'object'}}]}]
    payload = build_gaps(docs, [], [{'id': 's1', 'name': '系统'}], [])
    assert payload['summary']['total'] == 1
    assert payload['gaps'][0]['gap'] == 'no-case'
    assert payload['gaps'][0]['path'] == '/api/legacy'
    empty = build_gaps([], [], [{'id': 's1', 'name': '系统'}], [])
    assert empty['summary']['total'] == 0 and empty['gaps'] == []


def _seed_run(store, identifier, finished, results):
    stamp = finished.isoformat()
    run = {'id': identifier, 'name': '任务 ' + identifier, 'status': 'failed', 'environmentId': 'env',
           'createdAt': stamp, 'startedAt': stamp, 'finishedAt': stamp, 'cancelRequested': False,
           'stats': {'total': len(results), 'passed': 0, 'failed': len(results), 'blocked': 0},
           'caseIds': [], 'scenarioIds': [], 'snapshot': {}, 'results': results, 'logs': []}
    with store.engine.begin() as conn:
        conn.execute(insert(store.jobs).values(id=identifier, status='failed', payload=store._encode(run),
                                               created=1000.0, cancel=0))


def test_coverage_gaps_endpoint_with_imported_openapi(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    client = TestClient(app, base_url='http://127.0.0.1')
    document = {
        'openapi': '3.0.3', 'info': {'title': '缺口 API', 'version': '1.0.0'},
        'paths': {
            '/items': {'get': {'tags': ['items'], 'summary': '查询列表',
                               'responses': {'200': {'content': {'application/json': {'schema': {
                                   'type': 'object', 'properties': {'id': {'type': 'string'}}}}}}}}},
            '/items/{itemId}': {'get': {'tags': ['items'], 'summary': '查询详情',
                                        'parameters': [{'name': 'itemId', 'in': 'path', 'required': True,
                                                        'schema': {'type': 'string'}}],
                                        'responses': {'200': {'content': {'application/json': {'schema': {
                                            'type': 'object', 'properties': {'id': {'type': 'string'}}}}}}}},
                               'delete': {'tags': ['items'], 'summary': '删除物品',
                                          'parameters': [{'name': 'itemId', 'in': 'path', 'required': True,
                                                          'schema': {'type': 'string'}}],
                                          'responses': {'204': {'description': 'ok'}}}},
        },
    }
    with client:
        imported = client.post('/api/import/openapi', json={'text': json.dumps(document)})
        assert imported.status_code == 200, imported.text
        system_id = imported.json()['systemId']
        cases = client.get('/api/cases').json()
        assert len(cases) >= 3
        # 刚导入的用例带骨架标签：三个接口都是「仅骨架待校准」。
        payload = client.get('/api/coverage/gaps').json()
        assert payload['summary']['total'] == 3
        assert payload['summary']['skeletonOnly'] == 3
        assert payload['summary']['noCase'] == 0
        # 校准一条「查询列表」正常用例并制造一次通过执行：该接口算已覆盖。
        target = next(case for case in cases
                      if case.get('request', {}).get('method') == 'GET'
                      and case.get('request', {}).get('url', '').rstrip('/').endswith('/items'))
        body = {key: value for key, value in target.items() if key not in ('id', 'createdAt', 'updatedAt')}
        body['tags'] = [tag for tag in (target.get('tags') or []) if tag != '断言待校验']
        saved = client.put('/api/cases/%s' % target['id'], json=body)
        assert saved.status_code == 200, saved.text
        store = app.state.store
        finished = datetime.now(timezone.utc) - timedelta(hours=1)
        _seed_run(store, 'run-gap-1', finished, [
            {'id': 'r1', 'caseId': target['id'], 'name': target['title'], 'status': 'failed',
             'durationMs': 3, 'assertions': [], 'error': '期望 200，实际 500'}])
        fresh = client.get('/api/coverage/gaps').json()
        gaps = _gaps_by_id(fresh)
        list_key = next(key for key in gaps if key.endswith('|GET|/items'))
        assert gaps[list_key]['gap'] == 'failing'
        assert gaps[list_key]['lastStatus'] == 'failed'
        assert fresh['summary']['failing'] == 1
        assert fresh['summary']['skeletonOnly'] == 2
        # systemId 过滤：不存在的系统返回空汇总。
        empty = client.get('/api/coverage/gaps?systemId=missing').json()
        assert empty['summary']['total'] == 0 and empty['gaps'] == []
        filtered = client.get('/api/coverage/gaps?systemId=%s' % system_id).json()
        assert filtered['summary']['total'] == 3
