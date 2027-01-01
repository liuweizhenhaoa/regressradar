"""用例变更历史：字段级 diff、操作人、断言放松标记。"""
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config
from backend.revisions import diff_cases


def test_diff_cases_ignores_server_fields():
    changes = diff_cases({'id': 'c1', 'title': '旧', 'createdAt': 't1', 'updatedAt': 't1'},
                         {'id': 'c1', 'title': '新', 'createdAt': 't1', 'updatedAt': 't2'})
    assert [item['field'] for item in changes] == ['title']


def test_revisions_record_updates_and_assertion_relaxation(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': 'rev', 'code': 'rev'}).json()
        payload = {
            'title': '变更用例', 'systemId': system['id'], 'automation': 'http',
            'request': {'method': 'GET', 'url': '{{baseUrl}}/api/orders'},
            'assertions': [
                {'type': 'status', 'expected': 200},
                {'type': 'json', 'path': 'data.amount', 'op': 'gte', 'expected': 100},
                {'type': 'schema', 'schema': {'type': 'object', 'required': ['code', 'data']}},
            ],
        }
        case = client.post('/api/cases', json=payload).json()
        assert client.get('/api/cases/%s/revisions' % case['id']).json()['total'] == 0

        # 收紧边界 + 加强契约：不算断言放松。
        tightened = {**payload, 'assertions': [
            {'type': 'status', 'expected': 200},
            {'type': 'json', 'path': 'data.amount', 'op': 'gte', 'expected': 200},
            {'type': 'schema', 'schema': {'type': 'object', 'required': ['code', 'data', 'message']}},
        ]}
        r = client.put('/api/cases/%s' % case['id'], json=tightened, headers={'X-Radar-Actor': 'zhangsan'})
        assert r.status_code == 200
        rev = client.get('/api/cases/%s/revisions' % case['id']).json()
        assert rev['total'] == 1 and rev['relaxedCount'] == 0
        assert rev['items'][0]['actor'] == 'zhangsan'
        assert 'assertions' in [item['field'] for item in rev['items'][0]['changes']]

        # 放宽下界 + 减少 schema 必填字段 + 删除 status 断言：标记断言放松并列出原因。
        relaxed = {**payload, 'owner': '李四', 'assertions': [
            {'type': 'json', 'path': 'data.amount', 'op': 'gte', 'expected': 10},
            {'type': 'schema', 'schema': {'type': 'object', 'required': ['code']}},
        ]}
        r2 = client.put('/api/cases/%s' % case['id'], json=relaxed, headers={'X-Radar-Actor': 'wangwu'})
        assert r2.status_code == 200
        rev2 = client.get('/api/cases/%s/revisions' % case['id']).json()
        assert rev2['total'] == 2 and rev2['relaxedCount'] == 1
        latest = rev2['items'][0]
        assert latest['assertionRelaxed'] is True and latest['actor'] == 'wangwu'
        reasons = '；'.join(latest['relaxationReasons'])
        assert '断言条数' in reasons and '下界由 200 降为 10' in reasons and '必填字段减少' in reasons
        assert 'owner' in [item['field'] for item in latest['changes']]
        assert client.get('/api/cases/other/revisions').status_code == 404
