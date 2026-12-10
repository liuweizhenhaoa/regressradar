import json

import pytest


def test_json_and_csv_legacy_cases_remain_manual_until_bound():
    from backend.case_import import parse_cases
    modules = [{'id': 'm', 'name': '订单', 'systemId': 's'}]
    result = parse_cases(json.dumps([{'title': '订单取消', 'module': '订单', 'pri': 'P0', 'type': 'API', 'steps': '发起取消', 'expect': '库存恢复'}]), 's', modules)
    assert result[0]['moduleId'] == 'm'
    assert result[0]['priority'] == 'P0'
    assert result[0]['automation'] == 'manual'
    assert result[0]['expected'] == '库存恢复'
    csv = '标题,模块,类型,优先级,耗时\n查询订单,订单,API,P1,20\n'
    assert parse_cases(csv, 's', modules)[0]['title'] == '查询订单'


def test_structured_http_definition_is_retained():
    from backend.case_import import parse_cases
    data = {'cases': [{'title': 'health', 'request': {'method': 'GET', 'url': '{{baseUrl}}/health'}, 'assertions': [{'type': 'status', 'expected': 200}]}]}
    result = parse_cases(json.dumps(data), 's', [])
    assert result[0]['automation'] == 'http'
    assert result[0]['assertions'][0]['expected'] == 200


def test_api_import_validates_entire_batch_before_writing(tmp_path):
    from fastapi.testclient import TestClient
    from backend.app import create_app
    from backend.config import Config
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': '交易', 'code': 'SHOP'}).json()
        payload = {'systemId': system['id'], 'text': '标题,模块,类型,优先级\n查询订单,,API,P0'}
        response = client.post('/api/import/cases', json=payload)
        assert response.status_code == 200, response.text
        assert response.json()['count'] == 1
        assert response.json()['cases'][0]['automation'] == 'manual'
        payload['text'] = json.dumps([{'title': 'valid'}, {'title': 'invalid', 'assertions': [{'type': 'unsupported'}]}])
        assert client.post('/api/import/cases', json=payload).status_code == 400
        assert len(client.get('/api/cases').json()) == 1
        payload['systemId'] = 'not-found'
        assert client.post('/api/import/cases', json=payload).status_code == 400


@pytest.mark.parametrize('header,row', [
    ('预期,优先级,标题,步骤,模块', '库存恢复,P0,取消订单,提交取消,订单'),
    ('expected,priority,title,steps,moduleId', '库存恢复,P0,取消订单,提交取消,m'),
])
def test_csv_maps_reordered_subset_headers(header, row):
    from backend.case_import import parse_cases
    case = parse_cases(header + '\n' + row, 's', [{'id': 'm', 'name': '订单', 'systemId': 's'}])[0]
    assert (case['title'], case['priority'], case['expected'], case['moduleId']) == ('取消订单', 'P0', '库存恢复', 'm')


@pytest.mark.parametrize('text,field', [
    ('title,title\na,b', '重复'),
    ('title,标题\na,b', '重复'),
    ('title,token-secret\na,credential-secret', '未知'),
    ('module,priority\nm,P0', 'title'),
    ('title,\na,b', '空'),
    ('title,steps\na,b,c', '列数'),
    ('title,steps\na', '列数'),
    ('title,steps\na,"unclosed', 'CSV'),
    ('a,b,c', '表头'),
])
def test_csv_rejects_ambiguous_or_malformed_structure_without_values(text, field):
    from backend.case_import import parse_cases
    with pytest.raises(ValueError) as error:
        parse_cases(text, 's', [])
    assert field in str(error.value)
    assert 'token-secret' not in str(error.value) and 'credential-secret' not in str(error.value)


def test_json_bom_followed_by_whitespace():
    from backend.case_import import parse_cases
    assert parse_cases('\ufeff \r\n[{"title":"带 BOM 的用例"}]', 's', [])[0]['title'] == '带 BOM 的用例'


def test_csv_bom_quotes_multiline_and_legacy_seven_columns():
    from backend.case_import import parse_cases
    case = parse_cases('\ufefftitle,steps,expected\r\n"查询,订单","第一步\n第二步","显示""成功"""\r\n', 's', [])[0]
    assert case['title'] == '查询,订单'
    assert case['steps'] == '第一步\n第二步'
    assert case['expected'] == '显示"成功"'
    assert parse_cases('旧用例,,API,P1,20,执行,成功', 's', [])[0]['title'] == '旧用例'


@pytest.mark.parametrize('invalid,field', [
    ({'assertions': [{'type': 'credential-secret'}]}, 'assertions.1.type'),
    ({'request': {'url': 'https://example.test', 'timeout': 'credential-secret'}}, 'request.timeout'),
    ({'tags': {'token-secret': 'credential-secret'}}, 'tags'),
    ({'request': 'credential-secret'}, 'request'),
    ({'type': False}, 'type'),
    ({'priority': []}, 'priority'),
    ({'module': {}}, 'module'),
    ({'unexpected-secret-key': 'credential-secret'}, '未知字段'),
])
def test_json_schema_errors_identify_row_and_field_without_secrets(tmp_path, invalid, field):
    from fastapi.testclient import TestClient
    from backend.app import create_app
    from backend.config import Config
    with TestClient(create_app(Config(data_dir=tmp_path, run_worker=False)), base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': '交易', 'code': 'SHOP'}).json()
        response = client.post('/api/import/cases', json={'systemId': system['id'], 'text': json.dumps([
            {'title': 'valid'}, {'title': 'invalid', **invalid}
        ])})
        assert response.status_code == 400
        assert '第 2 条' in response.json()['detail'] and field in response.json()['detail']
        assert 'credential-secret' not in response.text and 'token-secret' not in response.text
        assert 'unexpected-secret-key' not in response.text
        assert client.get('/api/cases').json() == []


def test_invalid_import_rejected_without_partial_rows():
    from backend.case_import import parse_cases
    for text in ('[{}]', '[null]', '[]', '{"item": []}', json.dumps([{'title': 'a'}] * 201)):
        with pytest.raises(ValueError):
            parse_cases(text, 's', [])
