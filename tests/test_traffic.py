"""录制流量生成用例草稿：HAR / mock 录制列表解析、同接口合并、敏感头剥离与骨架标签。"""
import json

import pytest
from fastapi.testclient import TestClient

from backend.acceptance import is_skeleton
from backend.app import create_app
from backend.config import Config
from backend.traffic import TrafficError, build_drafts, parse_traffic


def _har():
    return {'log': {'entries': [
        {'request': {'method': 'POST', 'url': 'https://mock.local/api/orders/123?channel=web',
                     'headers': [{'name': 'Content-Type', 'value': 'application/json'},
                                 {'name': 'Authorization', 'value': 'Bearer secret-token'},
                                 {'name': 'Cookie', 'value': 'sid=abc'},
                                 {'name': 'X-Trace-Id', 'value': 'trace-1'}],
                     'postData': {'text': '{"sku":"A1"}'}},
         'response': {'status': 200, 'content': {'text': json.dumps(
             {'code': 0, 'message': 'ok', 'data': {'orderId': '1001', 'status': 'PAID', 'amount': 99}})}}},
        {'request': {'method': 'POST', 'url': 'https://mock.local/api/orders/123?channel=app',
                     'headers': {'Content-Type': 'application/json'}, 'body': {'sku': 'A2'}},
         'response': {'status': 200, 'body': json.dumps(
             {'code': 0, 'message': 'ok', 'data': {'orderId': '1002', 'status': 'PAID', 'amount': 199}})}},
        {'request': {'method': 'GET', 'url': 'https://mock.local/api/health',
                     'headers': {'Accept': 'application/json'}},
         'response': {'status': 200, 'body': '{"status":"ok"}'}},
    ]}}


def test_parse_har_and_build_drafts_merges_same_endpoint():
    exchanges, errors, total = parse_traffic(text=json.dumps(_har()))
    assert errors == [] and total == 3 and len(exchanges) == 3
    first = exchanges[0]
    assert first['method'] == 'POST' and first['path'] == '/api/orders/123'
    assert first['url'] == '{{baseUrl}}/api/orders/123?channel=web'
    assert first['headers'] == {'Content-Type': 'application/json', 'X-Trace-Id': 'trace-1'}
    assert 'Authorization' not in first['headers'] and 'Cookie' not in first['headers']
    assert first['body'] == '{"sku":"A1"}'
    drafts = build_drafts(exchanges)
    assert [item['path'] for item in drafts] == ['/api/orders/123', '/api/health']
    merged = drafts[0]
    assert merged['recordings'] == 2 and merged['tags'] == ['录制流量', '断言待校验']
    assert merged['title'] == 'POST /api/orders/123 · 录制草稿'
    assert merged['request']['url'] == '{{baseUrl}}/api/orders/123?channel=web'
    assert merged['request']['headers'] == {'Content-Type': 'application/json', 'X-Trace-Id': 'trace-1'}
    assert '由 2 条录制流量生成' in merged['steps']
    assertions = merged['assertions']
    assert assertions[0] == {'type': 'status', 'expected': 200, 'op': 'eq', 'source': 'traffic'}
    assert any(item.get('path') == 'code' and item.get('expected') == 0 for item in assertions)
    assert any(str(item.get('path', '')).startswith('data.') for item in assertions)
    assert all(item.get('source') == 'traffic' for item in assertions)
    assert 'secret-token' not in json.dumps(merged, ensure_ascii=False)
    assert '移除「断言待校验」标签' in merged['expected']


def test_parse_mock_records_and_errors():
    records = [
        {'name': '查询订单', 'method': 'GET', 'path': '/api/orders/1',
         'response': {'status': 200, 'body': {'code': 0, 'data': {'id': '1'}}}},
        {'request': {'method': 'GET', 'url': 'https://mock.local/health'}, 'response': {'status': 200, 'body': '{}'}},
        {'request': {'method': 'GET', 'url': ''}, 'response': {'status': 200}},
        {'request': {'method': 'GET', 'url': '/x'}, 'response': {'status': 0}},
    ]
    exchanges, errors, total = parse_traffic(records=records)
    assert len(exchanges) == 2 and len(errors) == 2 and total == 4
    assert '缺少请求地址' in errors[0] and '响应状态码' in errors[1]
    drafts = build_drafts(exchanges)
    assert drafts[0]['title'] == '查询订单 · 录制草稿'
    assert drafts[0]['request']['url'] == '{{baseUrl}}/api/orders/1'
    assert drafts[1]['title'] == 'GET /health · 录制草稿'
    assert drafts[1]['request']['url'] == '{{baseUrl}}/health'
    with pytest.raises(TrafficError, match='不是合法 JSON'):
        parse_traffic(text='{bad json')
    with pytest.raises(TrafficError, match='无法识别的录制格式'):
        parse_traffic(text='{"hello": 1}')
    with pytest.raises(TrafficError, match='没有请求记录'):
        parse_traffic(text='{"log": {"entries": []}}')
    with pytest.raises(TrafficError, match='缺少请求地址'):
        parse_traffic(records=[{'request': {'method': 'GET'}, 'response': {'status': 200}}])


def test_api_creates_skeleton_drafts_and_rejects_bad_input(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    client = TestClient(app, base_url='http://127.0.0.1')
    with client:
        system = client.post('/api/systems', json={'name': '订单系统', 'code': 'traffic-trade'}).json()
        other = client.post('/api/systems', json={'name': '支付系统', 'code': 'traffic-pay'}).json()
        module = client.post('/api/modules', json={'name': '订单', 'systemId': system['id'],
                                                   'paths': ['services/orders']}).json()
        foreign = client.post('/api/modules', json={'name': '支付', 'systemId': other['id'], 'paths': []}).json()

        bad_json = client.post('/api/cases/drafts/from-traffic', json={'systemId': system['id'], 'text': '{bad'})
        assert bad_json.status_code == 400 and '不是合法 JSON' in bad_json.json()['detail']
        missing = client.post('/api/cases/drafts/from-traffic', json={'systemId': system['id']})
        assert missing.status_code == 422 and '请提供录制内容' in missing.text
        mismatch = client.post('/api/cases/drafts/from-traffic', json={
            'systemId': system['id'], 'moduleId': foreign['id'], 'records': []})
        assert mismatch.status_code == 400

        created = client.post('/api/cases/drafts/from-traffic', json={
            'systemId': system['id'], 'moduleId': module['id'], 'text': json.dumps(_har())})
        assert created.status_code == 200, created.text
        result = created.json()
        assert result['created'] == 2 and result['recordings'] == 3 and result['skipped'] == []
        assert '已从 3 条录制生成 2 条骨架用例草稿' in result['message']
        assert result['items'][0]['method'] == 'POST' and result['items'][0]['url'] == '{{baseUrl}}/api/orders/123?channel=web'
        assert result['items'][0]['recordings'] == 2
        stored = client.get('/api/cases').json()
        assert len(stored) == 2
        for case in stored:
            assert is_skeleton(case) is True
            assert '录制流量' in case['tags'] and '断言待校验' in case['tags']
            assert case['moduleId'] == module['id'] and case['systemId'] == system['id']
            assert case['automation'] == 'http' and len(case['assertions']) >= 2
        dumped = json.dumps(stored, ensure_ascii=False)
        assert 'secret-token' not in dumped and 'sid=abc' not in dumped

        # records 变体：mock 录制数组，允许部分坏条目被跳过并回报。
        mixed = client.post('/api/cases/drafts/from-traffic', json={
            'systemId': system['id'],
            'records': [
                {'name': '查询订单', 'method': 'GET', 'path': '/api/orders/1',
                 'response': {'status': 200, 'body': {'code': 0, 'data': {'id': '1'}}}},
                {'request': {'method': 'GET', 'url': ''}, 'response': {'status': 200}},
            ]})
        assert mixed.status_code == 200, mixed.text
        report = mixed.json()
        assert report['created'] == 1 and report['recordings'] == 1 and report['totalRecordings'] == 2
        assert len(report['skipped']) == 1 and '缺少请求地址' in report['skipped'][0]
        assert len(client.get('/api/cases').json()) == 3
