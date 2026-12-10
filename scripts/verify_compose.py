import argparse
import json
import os
from pathlib import Path
import subprocess
import time
import uuid

import httpx


ROOT = Path(__file__).resolve().parent.parent


def main():
    parser = argparse.ArgumentParser(description='Verify an already started local Compose installation using an isolated demo target')
    parser.add_argument('--url', default='http://127.0.0.1:8767')
    parser.add_argument('--restart', action='store_true', help='Restart this Compose project API/worker to verify persistence')
    args = parser.parse_args()
    target = 'radar-verify-' + uuid.uuid4().hex[:10]
    subprocess.run(['docker', 'run', '--rm', '-d', '--name', target, '--network', 'regressradar_default',
                    'regressradar:local', 'python', 'scripts/demo_target.py', '--host', '0.0.0.0'], check=True, capture_output=True)
    try:
        with httpx.Client(base_url=args.url, trust_env=False, timeout=10) as client:
            def post(path, data):
                response = client.post('/api/' + path, json=data)
                response.raise_for_status()
                return response.json()

            health = client.get('/api/health').json()
            assert health == {'status': 'ok', 'mode': 'standalone', 'worker': False}, health
            system = post('systems', {'name': '容器验收 ' + target, 'code': target})
            environment = post('environments', {'name': '独立容器测试目标', 'baseUrl': 'http://' + target + ':8766'})
            imported = post('import/postman', {'systemId': system['id'], 'collection': json.loads((ROOT / 'examples/shop.postman_collection.json').read_text())})
            http_case = post('cases', {'title': '容器 HTTP 健康检查', 'systemId': system['id'], 'automation': 'http',
                                       'request': {'url': '{{baseUrl}}/health'}, 'assertions': [{'type': 'status', 'expected': 200}]})
            browser_case = post('cases', {'title': '容器 Chromium 页面检查', 'systemId': system['id'], 'type': 'UI', 'automation': 'browser',
                                          'browserSteps': [{'action': 'goto', 'value': '{{baseUrl}}/health'},
                                                           {'action': 'expect_text', 'selector': 'body', 'value': 'independent-demo-target'}]})
            run = post('runs', {'name': 'Docker 真实三执行器验收', 'environmentId': environment['id'],
                                'scenarioIds': [imported['scenarioId']], 'caseIds': [http_case['id'], browser_case['id']], 'parallel': 1})
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                actual = client.get('/api/runs/' + run['id']).json()
                if actual['status'] not in ('queued', 'running'):
                    break
                time.sleep(.25)
            assert actual['status'] == 'passed', json.dumps(actual, ensure_ascii=False)
            assert actual['stats']['passed'] == 3
            scenario = next(r for r in actual['results'] if r.get('scenarioId'))
            assert len(scenario['steps']) == 4 and all(s['status'] == 'passed' for s in scenario['steps'])
            serialized = json.dumps(actual)
            assert 'snapshot' not in actual and 'demo-token' not in serialized
            for format in ('html', 'md', 'json'):
                response = client.get('/api/runs/' + run['id'] + '/report', params={'format': format})
                response.raise_for_status()
                assert 'demo-token' not in response.text
                assert '订单' in response.text or 'Docker' in response.text
            if args.restart:
                port = str(httpx.URL(args.url).port)
                subprocess.run(['docker', 'compose', 'restart', 'api', 'worker'], cwd=ROOT,
                               env=dict(os.environ, RADAR_PORT=port), check=True)
                deadline = time.monotonic() + 45
                while time.monotonic() < deadline:
                    try:
                        response = client.get('/api/runs/' + run['id'])
                        if response.status_code == 200:
                            persisted = response.json()
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(.25)
                else:
                    raise AssertionError('API did not restart')
                assert persisted == actual
            print('PASS: standalone PostgreSQL + independent Worker; HTTP, Chromium, four-step Newman, redaction, reports' + (' and restart persistence' if args.restart else ''))
            print('Run ID: ' + run['id'])
    finally:
        subprocess.run(['docker', 'rm', '-f', target], check=False, capture_output=True)


if __name__ == '__main__':
    main()
