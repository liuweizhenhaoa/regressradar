"""断言强度评分与 attention 待办：弱断言用例纳入校准优先级。"""
from backend.assertion_strength import score_assertions
from backend.app import create_app
from backend.config import Config
from fastapi.testclient import TestClient


def test_score_assertions_levels():
    assert score_assertions([])['level'] == 'weak'
    assert score_assertions([{'type': 'status', 'expected': 200}])['weak'] is True
    assert score_assertions([{'type': 'status', 'expected': 200}, {'type': 'duration', 'expected': [0, 1000]}])['weak'] is True
    assert score_assertions([{'type': 'status', 'expected': 200}, {'type': 'contains', 'expected': 'ok'}])['level'] == 'weak'
    assert score_assertions([{'type': 'status', 'expected': 200}, {'type': 'json', 'path': 'code', 'expected': 0}])['level'] == 'medium'
    assert score_assertions([{'type': 'status', 'expected': 200},
                             {'type': 'json', 'path': 'code', 'expected': 0},
                             {'type': 'json', 'path': 'data.status', 'expected': 'PAID'}])['level'] == 'strong'
    assert score_assertions([{'type': 'schema', 'schema': {'type': 'object'}}])['level'] == 'strong'
    assert score_assertions([{'type': 'sql', 'connection': 'demo', 'sql': 'SELECT 1', 'expected': 1}])['level'] == 'strong'
    ev = score_assertions([{'type': 'eventually', 'poll': {'maxSeconds': 10, 'intervalSeconds': 1},
                            'assertions': [{'type': 'json', 'path': 'data.status', 'expected': 'SUCCESS'}]}])
    assert ev['level'] == 'strong' and ev['weak'] is False


def test_attention_lists_weak_assertions_excluding_skeleton(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': 'weak', 'code': 'weak'}).json()
        base = {'systemId': system['id'], 'automation': 'http',
                'request': {'method': 'GET', 'url': '{{baseUrl}}/api/orders'}}
        client.post('/api/cases', json={**base, 'title': '仅状态码', 'priority': 'P0',
                                        'assertions': [{'type': 'status', 'expected': 200}]})
        client.post('/api/cases', json={**base, 'title': '骨架弱断言', 'tags': ['断言待校验'],
                                        'assertions': [{'type': 'status', 'expected': 200}]})
        client.post('/api/cases', json={**base, 'title': '契约充分',
                                        'assertions': [{'type': 'schema', 'schema': {'type': 'object'}}]})
        payload = client.get('/api/cases/attention').json()
        assert payload['weakCount'] == 1
        assert [item['title'] for item in payload['weakAssertions']] == ['仅状态码']
        assert payload['weakAssertions'][0]['score'] == 20
        assert '状态码' in ''.join(payload['weakAssertions'][0]['reasons'])
