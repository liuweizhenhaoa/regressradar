import json
import threading
from pathlib import Path

import pytest

from backend.config import Config
from backend.store import Store
from backend.worker import execute_run
from scripts.demo_target import create_server


@pytest.mark.asyncio
async def test_real_collection_runs_through_persistent_scheduler(tmp_path):
    server = create_server(port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    collection = json.loads(Path('examples/shop.postman_collection.json').read_text())
    cases = []
    for index, item in enumerate(collection['item']):
        item['id'] = 'request-%d' % index
        cases.append({'id': 'case-%d' % index, 'title': item['name'], 'type': 'API', 'automation': 'postman', 'collectionId': 'collection', 'itemId': item['id'], 'request': {'timeout': 20}})
    scenario = {'id': 'chain', 'name': '真实交易链路', 'steps': [{'caseId': case['id']} for case in cases]}
    store = Store(Config(data_dir=tmp_path, database_url='sqlite:///' + str(tmp_path / 'workflow.db')))
    try:
        run = store.create_run({'name': 'newman real', 'caseIds': [], 'scenarioIds': ['chain'], 'parallel': 2, 'retries': 0, 'snapshot': {'environment': {'baseUrl': 'http://127.0.0.1:%d' % server.server_port}, 'cases': cases, 'scenarios': [scenario], 'collections': {'collection': collection}}})
        await execute_run(store, store.claim_run('test'))
        actual = store.get_run(run['id'])
        assert actual['status'] == 'passed', json.dumps(actual['results'], ensure_ascii=False)
        assert len(actual['results'][0]['steps']) == 4
        assert actual['results'][0]['steps'][1]['variables']['orderId']
        assert all(assertion['passed'] for step in actual['results'][0]['steps'] for assertion in step['assertions'])
    finally:
        store.close()
        server.shutdown()
        server.server_close()
