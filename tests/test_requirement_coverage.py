"""需求 / 单据关联与覆盖矩阵：按 requirementKey 汇总最近执行状态。"""
import asyncio

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config
from backend.worker import execute_run


def test_requirement_key_validation_and_coverage_matrix(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': 'req', 'code': 'req'}).json()
        base = {'systemId': system['id'], 'automation': 'http',
                'request': {'method': 'GET', 'url': '{{baseUrl}}/api/orders'}}
        ok = client.post('/api/cases', json={**base, 'title': '通过用例', 'requirementKey': 'REQ-100',
                                             'assertions': [{'type': 'status', 'expected': 200}]}).json()
        bad = client.post('/api/cases', json={**base, 'title': '失败用例', 'requirementKey': 'REQ-100',
                                              'assertions': [{'type': 'status', 'expected': 201}]}).json()
        pending = client.post('/api/cases', json={**base, 'title': '未执行用例', 'requirementKey': 'REQ-200'}).json()
        unassigned = client.post('/api/cases', json={**base, 'title': '未关联用例'}).json()
        assert ok['requirementKey'] == 'REQ-100' and unassigned.get('requirementKey', '') == ''
        too_long = client.post('/api/cases', json={**base, 'title': '超长', 'requirementKey': 'R' * 201})
        assert too_long.status_code == 422
        assert client.get('/api/cases/%s' % ok['id']).json()['requirementKey'] == 'REQ-100'

        store = app.state.store
        run = store.create_run({
            'name': '需求矩阵执行', 'caseIds': [ok['id'], bad['id']], 'scenarioIds': [],
            'parallel': 1, 'retries': 0, 'failFast': False,
            'snapshot': {'cases': [ok, bad], 'scenarios': [], 'environment': {}, 'collections': {}},
        })
        claimed = store.claim_run('req-test')

        async def executor(case, environment, **kwargs):
            if case['id'] == ok['id']:
                return {'status': 'passed', 'durationMs': 2, 'assertions': [], 'request': {}, 'response': {'status': 200}}
            return {'status': 'failed', 'durationMs': 2, 'assertions': [
                {'name': 'status', 'passed': False, 'message': '期望 201，实际 200'}],
                'request': {}, 'response': {'status': 200}}

        asyncio.run(execute_run(store, claimed, executor=executor))

        matrix = client.get('/api/coverage/requirements').json()
        assert matrix['total'] == 2 and matrix['unassignedCount'] == 1
        by_key = {item['requirementKey']: item for item in matrix['items']}
        assert by_key['REQ-100']['caseCount'] == 2
        assert by_key['REQ-100']['passed'] == 1 and by_key['REQ-100']['failed'] == 1
        assert by_key['REQ-100']['coverageRate'] == 1
        assert by_key['REQ-200']['caseCount'] == 1 and by_key['REQ-200']['unexecuted'] == 1
        assert by_key['REQ-200']['coverageRate'] == 0
        assert sorted(item['caseId'] for item in by_key['REQ-100']['cases']) == sorted([ok['id'], bad['id']])
        assert [item['requirementKey'] for item in client.get('/api/coverage/requirements?q=200').json()['items']] == ['REQ-200']
        assert client.get('/api/coverage/requirements?systemId=%s' % system['id']).json()['total'] == 2
