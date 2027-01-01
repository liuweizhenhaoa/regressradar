"""主动复跑探测（G4-1）：N 轮独立执行 → 样本级失败率 → flaky/failing/stable 结论。"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config
from backend.flaky_probe import summarize_probe


def _probe(rounds=5):
    return {'id': 'p1', 'name': '探测', 'caseId': 'c1', 'environmentId': 'e1', 'rounds': rounds}


def _run(identifier, status, statuses, created):
    return {'id': identifier, 'status': status, 'createdAt': created,
            'finishedAt': created if status not in ('queued', 'running') else None,
            'results': [{'id': identifier + '-r%d' % i, 'caseId': 'c1', 'name': '用例', 'status': s, 'assertions': []}
                        for i, s in enumerate(statuses)]}


def test_summarize_probe_verdicts_and_dataset_samples():
    # 3 轮完成 + 1 轮执行中：passed/failed/passed → flaky；数据驱动每轮 2 组样本。
    runs = [
        _run('r3', 'passed', ['passed', 'passed'], '2027-01-01T03:00:00+00:00'),
        _run('r1', 'passed', ['passed', 'passed'], '2027-01-01T01:00:00+00:00'),
        _run('r2', 'failed', ['passed', 'failed'], '2027-01-01T02:00:00+00:00'),
        _run('r4', 'running', [], '2027-01-01T04:00:00+00:00'),
    ]
    report = summarize_probe(_probe(4), runs)
    assert report['verdict'] == 'flaky'
    assert report['samples'] == 6 and report['passed'] == 5 and report['failed'] == 1
    assert report['passRate'] == round(5 / 6, 4)
    assert report['roundsPlanned'] == 4 and report['roundsFinished'] == 3 and report['pendingRounds'] == 1
    assert [item['runId'] for item in report['rounds']] == ['r1', 'r2', 'r3', 'r4']
    assert report['rounds'][1]['outcome'] == 'failed' and report['rounds'][1]['samples'] == 2
    assert report['rounds'][3]['outcome'] == 'running'
    # 全失败 → failing（稳定失败不是 flaky）；全过 → stable；有阻塞无失败 → blocked。
    assert summarize_probe(_probe(2), [_run('a', 'failed', ['failed'], 't1'),
                                       _run('b', 'error', ['error'], 't2')])['verdict'] == 'failing'
    assert summarize_probe(_probe(2), [_run('a', 'passed', ['passed'], 't1'),
                                       _run('b', 'passed', ['skipped'], 't2')])['verdict'] == 'stable'
    blocked = summarize_probe(_probe(2), [_run('a', 'passed', ['passed'], 't1'),
                                          _run('b', 'failed', ['blocked'], 't2')])
    assert blocked['verdict'] == 'blocked' and blocked['blocked'] == 1
    # 没有可用样本：执行中 → pending；取消/跳过 → inconclusive；passRate 为 None。
    assert summarize_probe(_probe(2), [_run('a', 'running', [], 't1')])['verdict'] == 'pending'
    cancelled = summarize_probe(_probe(2), [_run('a', 'cancelled', ['skipped'], 't1')])
    assert cancelled['verdict'] == 'inconclusive' and cancelled['passRate'] is None and cancelled['skipped'] == 1
    assert summarize_probe(_probe(2), [])['verdict'] == 'inconclusive'


def _seed_assets(client, base, automation='http'):
    system = client.post('/api/systems', json={'name': '探测系统', 'code': 'probe-' + str(time.time_ns())}).json()
    env = client.post('/api/environments', json={'name': '靶环境', 'baseUrl': base, 'systemId': system['id']}).json()
    case = client.post('/api/cases', json={
        'title': '偶发接口', 'systemId': system['id'], 'type': 'API', 'automation': automation,
        'request': {'method': 'GET', 'url': base + '/flap', 'timeout': 5},
        'assertions': [{'type': 'status', 'expected': 200}]}).json()
    return system, env, case


def test_probe_entity_guards(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        system, env, case = _seed_assets(client, 'http://127.0.0.1:9')
        manual = client.post('/api/cases', json={'title': '手工用例', 'systemId': system['id'],
                                                 'type': 'MANUAL', 'automation': 'manual'}).json()
        other = client.post('/api/systems', json={'name': '他系统', 'code': 'probe-other-' + str(time.time_ns())}).json()
        other_env = client.post('/api/environments', json={'name': '他环境', 'baseUrl': 'http://127.0.0.1:9',
                                                           'systemId': other['id']}).json()
        ok = client.post('/api/flakyProbes', json={'name': '下单偶发探测', 'caseId': case['id'],
                                                   'environmentId': env['id'], 'rounds': 3})
        assert ok.status_code == 200, ok.text
        probe = ok.json()
        assert probe['rounds'] == 3 and probe['caseId'] == case['id']
        # 默认 5 轮；轮次钳制 2–20。
        assert client.post('/api/flakyProbes', json={'name': '默认轮次', 'caseId': case['id'],
                                                     'environmentId': env['id']}).json()['rounds'] == 5
        assert client.post('/api/flakyProbes', json={'name': '太少', 'caseId': case['id'],
                                                     'environmentId': env['id'], 'rounds': 1}).status_code == 422
        assert client.post('/api/flakyProbes', json={'name': '太多', 'caseId': case['id'],
                                                     'environmentId': env['id'], 'rounds': 21}).status_code == 422
        # 引用守护：用例/环境必须存在；手工用例与环境系统不匹配都拒绝。
        assert client.post('/api/flakyProbes', json={'name': '缺用例', 'caseId': 'nope',
                                                     'environmentId': env['id']}).status_code == 400
        assert client.post('/api/flakyProbes', json={'name': '缺环境', 'caseId': case['id'],
                                                     'environmentId': 'nope'}).status_code == 400
        bad = client.post('/api/flakyProbes', json={'name': '手工', 'caseId': manual['id'], 'environmentId': env['id']})
        assert bad.status_code == 400 and '不可自动执行' in bad.json()['detail']
        mismatch = client.post('/api/flakyProbes', json={'name': '跨系统', 'caseId': case['id'],
                                                         'environmentId': other_env['id']})
        assert mismatch.status_code == 400 and '不匹配' in mismatch.json()['detail']
        # 被探测引用的用例与环境拒删；删除探测后放行。
        assert client.delete('/api/cases/' + case['id']).status_code == 409
        assert client.delete('/api/environments/' + env['id']).status_code == 409
        # 发起探测：3 个独立执行，retries=0、串行、PROBE- 批次、probeId 关联。
        started = client.post('/api/flakyProbes/%s/run' % probe['id'])
        assert started.status_code == 200, started.text
        body = started.json()
        assert body['rounds'] == 3 and len(body['runs']) == 3
        store = app.state.store
        runs = [store.get_run(item['id']) for item in body['runs']]
        for index, run in enumerate(runs):
            assert run['probeId'] == probe['id'] and run['retries'] == 0 and run['parallel'] == 1
            assert run['caseIds'] == [case['id']] and run['status'] == 'queued'
            assert run['batchNo'].startswith('PROBE-') and run['batchNo'].endswith('-%02d' % (index + 1))
            assert '第 %d/3 轮' % (index + 1) in run['name']
        # 报告：全部排队 → pending；运行摘要带 probeId。
        report = client.get('/api/flakyProbes/%s/report' % probe['id']).json()
        assert report['verdict'] == 'pending' and report['pendingRounds'] == 3 and report['samples'] == 0
        assert report['message']
        listing = client.get('/api/runs?limit=10').json()
        assert all(item.get('probeId') == probe['id'] for item in listing['items'][:3])
        # 未知探测 404。
        assert client.post('/api/flakyProbes/nope/run').status_code == 404
        assert client.get('/api/flakyProbes/nope/report').status_code == 404
        assert client.delete('/api/flakyProbes/' + probe['id']).status_code == 200


def test_probe_live_flaky_verdict_and_quarantine_flow(tmp_path):
    """真实执行器：交替 200/500 的靶接口 → 3 轮探测判 flaky；随后隔离并解除。"""
    counter = {'n': 0}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            counter['n'] += 1
            status = 200 if counter['n'] % 2 else 500
            payload = json.dumps({'code': 0}).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = 'http://127.0.0.1:%s' % httpd.server_port
    try:
        config = Config(database_url='sqlite:///' + str(tmp_path / 'probe.db'), data_dir=tmp_path, run_worker=True)
        with TestClient(create_app(config), base_url='http://127.0.0.1') as client:
            _, env, case = _seed_assets(client, base)
            probe = client.post('/api/flakyProbes', json={'name': '偶发探测', 'caseId': case['id'],
                                                          'environmentId': env['id'], 'rounds': 3}).json()
            started = client.post('/api/flakyProbes/%s/run' % probe['id']).json()
            deadline = time.time() + 30
            report = {}
            while time.time() < deadline:
                report = client.get('/api/flakyProbes/%s/report' % probe['id']).json()
                if report['pendingRounds'] == 0 and report['roundsFinished'] == 3:
                    break
                time.sleep(0.2)
            assert report['verdict'] == 'flaky', report
            assert report['samples'] == 3 and report['passed'] >= 1 and report['failed'] >= 1
            assert report['roundsFinished'] == 3 and report['pendingRounds'] == 0
            outcomes = [item['outcome'] for item in report['rounds']]
            assert 'passed' in outcomes and 'failed' in outcomes
            # 探测结论支持一键隔离（复用既有 quarantine 端点），隔离后可解除。
            quarantined = client.post('/api/cases/%s/quarantine' % case['id'],
                                      json={'quarantined': True, 'note': '复跑探测判定 flaky'}).json()
            assert quarantined['quarantined'] and quarantined['quarantineNote'] == '复跑探测判定 flaky'
            released = client.post('/api/cases/%s/quarantine' % case['id'], json={'quarantined': False}).json()
            assert not released['quarantined'] and 'quarantinedAt' not in released
            # 清理：终态执行可删，探测记录可删（用例不再被引用）。
            store = app_store(client)
            for item in started['runs']:
                assert store.delete_run(item['id'])
            assert client.delete('/api/flakyProbes/' + probe['id']).status_code == 200
            assert client.delete('/api/cases/' + case['id']).status_code == 200
    finally:
        httpd.shutdown()
        httpd.server_close()


def app_store(client):
    return client.app.state.store

def test_cli_probe_command_exit_codes(tmp_path):
    """radarctl probe：--no-wait 退出 2；probe-report 对 stable/flaky 给 0/1。"""
    import contextlib
    import importlib.machinery
    import importlib.util
    import io
    import socket

    import uvicorn

    script = __import__('pathlib').Path(__file__).resolve().parents[1] / 'bin' / 'radarctl'
    loader = importlib.machinery.SourceFileLoader('radarctl_probe_cli', str(script))
    spec = importlib.util.spec_from_loader('radarctl_probe_cli', loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)

    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='error'))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    try:
        with TestClient(app, base_url='http://127.0.0.1:%d' % port) as client:
            _, env, case = _seed_assets(client, 'http://127.0.0.1:9')
            case_id = case['id']

            class Args:
                base_url = 'http://127.0.0.1:%d' % port
                json = False
                timeout = 10
                case = case_id
                env = None
                rounds = 3
                name = 'CLI 探测'
                no_wait = True
                wait_timeout = 5

            args = Args()
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = module.cmd_probe(args)
            assert code == 2 and '已发起 3 轮' in buffer.getvalue()
            probe = client.get('/api/flakyProbes').json()[0]
            assert probe['name'] == 'CLI 探测' and probe['environmentId'] == env['id']

            class ReportArgs:
                base_url = args.base_url
                json = False
                timeout = 10
                id = probe['id']

            # 全部排队 → pending → 退出 2。
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                assert module.cmd_probe_report(ReportArgs()) == 2
            assert 'pending' in buffer.getvalue()
            # 手工把三轮执行落成终态（两过一败）→ flaky → 退出 1。
            store = app.state.store
            runs = [run for run in store.iter_runs() if run.get('probeId') == probe['id']]
            assert len(runs) == 3
            for index, run in enumerate(sorted(runs, key=lambda item: item['createdAt'])):
                status = 'failed' if index == 1 else 'passed'
                run['status'] = status
                run['finishedAt'] = run['createdAt']
                run['results'] = [{'id': run['id'] + '-r', 'caseId': case['id'], 'name': case['title'],
                                   'status': status, 'assertions': []}]
                run['stats'] = {'total': 1, 'passed': 1 if status == 'passed' else 0,
                                'failed': 1 if status == 'failed' else 0, 'blocked': 0}
                with store.engine.begin() as conn:
                    from sqlalchemy import update
                    conn.execute(update(store.jobs).where(store.jobs.c.id == run['id'])
                                 .values(status=status, payload=store._encode(run)))
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                assert module.cmd_probe_report(ReportArgs()) == 1
            assert 'flaky' in buffer.getvalue()
            # --rounds 与 parser 默认值。
            parser = module.build_parser()
            parsed = parser.parse_args(['probe', '--case', 'c1'])
            assert parsed.rounds == 5 and parsed.wait_timeout == 300 and not parsed.no_wait
    finally:
        server.should_exit = True
        time.sleep(0.2)
