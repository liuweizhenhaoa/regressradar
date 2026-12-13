from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config
from backend.version import VERSION


def test_version_endpoint_and_health_contract(tmp_path):
    config = Config(data_dir=tmp_path, run_worker=False)
    with TestClient(create_app(config), base_url='http://127.0.0.1') as client:
        response = client.get('/api/version')
        assert response.status_code == 200
        data = response.json()
        assert data['version'] == VERSION
        assert data['mode'] == config.mode
        assert set(data) == {'version', 'release', 'mode'}
        assert client.get('/api/health').json() == {'status': 'ok', 'mode': config.mode, 'worker': False}
        bootstrap = client.get('/api/bootstrap').json()
        assert bootstrap['version']['version'] == VERSION
