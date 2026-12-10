import threading
from pathlib import Path

import httpx


def test_demo_target_exists():
    assert Path('scripts/demo_target.py').exists(), 'runnable demo target missing'


def test_demo_chain_makes_real_requests():
    from scripts.demo_target import create_server
    server = create_server(port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with httpx.Client(base_url='http://127.0.0.1:%s' % server.server_port, trust_env=False) as client:
            assert client.post('/orders', json={'total': 10}).status_code == 401
            token = client.post('/login', json={'username': 'demo'}).json()['token']
            headers = {'Authorization': 'Bearer ' + token}
            response = client.post('/orders', json={'total': 10}, headers=headers)
            assert response.status_code == 201
            identifier = response.json()['id']
            assert client.post('/orders/%s/pay' % identifier, headers=headers).json()['status'] == 'paid'
            assert client.get('/orders/' + identifier, headers=headers).json()['total'] == 10
    finally:
        server.shutdown()
        server.server_close()
