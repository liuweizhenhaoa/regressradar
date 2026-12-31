"""自监控 /api/selfcheck：数据库、队列、定时巡检到期与执行器状态的只读摘要。"""
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config


def test_selfcheck_reports_queue_patrol_and_warnings(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    client = TestClient(app, base_url='http://127.0.0.1')
    with client:
        fresh = client.get('/api/selfcheck').json()
        assert fresh['status'] == 'ok' and fresh['worker'] is False
        assert fresh['database'] == {'kind': 'sqlite', 'ok': True}
        assert fresh['queue'] == {'queued': 0, 'running': 0, 'completed': 0, 'total': 0}
        assert fresh['patrol'] == {'suites': 0, 'enabled': 0, 'due': 0, 'dueNames': []}
        assert fresh['warnings'] == [] and fresh['checkedAt']
        assert fresh['version']['version']

        system = client.post('/api/systems', json={'name': '订单', 'code': 'selfcheck-trade'}).json()
        environment = client.post('/api/environments', json={
            'name': '环境', 'baseUrl': 'http://127.0.0.1:9', 'systemId': system['id']}).json()
        case = client.post('/api/cases', json={
            'title': '自监控用例', 'systemId': system['id'], 'automation': 'manual', 'type': 'MANUAL'}).json()
        suite = client.post('/api/suites', json={
            'name': '巡检套件', 'purpose': 'patrol', 'environmentId': environment['id'],
            'caseIds': [case['id']], 'schedule': {'enabled': True, 'intervalMinutes': 30}}).json()
        client.post('/api/suites/%s/run' % suite['id'])
        report = client.get('/api/selfcheck').json()
        assert report['queue']['queued'] == 1 and report['queue']['total'] == 1
        assert report['patrol'] == {'suites': 1, 'enabled': 1, 'due': 1, 'dueNames': ['巡检套件']}
        joined = ' '.join(report['warnings'])
        assert '未启用执行器' in joined and '定时巡检套件已到期' in joined and '巡检套件' in joined
