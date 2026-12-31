"""flaky 隔离：隔离端点、门禁排除已隔离用例、stability 榜带隔离标记。"""
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config
from backend.gate import plan_gate


def _setup(client):
    system = client.post('/api/systems', json={'name': '订单系统', 'code': 'quar-trade'}).json()
    environment = client.post('/api/environments', json={
        'name': '测试环境', 'baseUrl': 'http://127.0.0.1:9', 'systemId': system['id']}).json()
    module = client.post('/api/modules', json={
        'name': '订单', 'systemId': system['id'], 'paths': ['services/orders']}).json()

    def case(title, **extra):
        payload = {'title': title, 'systemId': system['id'], 'moduleId': module['id'],
                   'type': 'API', 'automation': 'http',
                   'request': {'method': 'GET', 'url': '{{baseUrl}}/api/orders'},
                   'assertions': [{'type': 'status', 'expected': 200}]}
        payload.update(extra)
        return client.post('/api/cases', json=payload).json()

    return system, environment, module, case


def test_quarantine_endpoint_sets_and_clears_trace(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    client = TestClient(app, base_url='http://127.0.0.1')
    with client:
        _system, _env, _module, case = _setup(client)
        item = case('查询订单')
        assert item['quarantined'] is False

        quarantined = client.post('/api/cases/%s/quarantine' % item['id'],
                                  json={'quarantined': True, 'note': '近 7 天翻转 4 次，先隔离观察'})
        assert quarantined.status_code == 200, quarantined.text
        body = quarantined.json()
        assert body['quarantined'] is True and body['quarantineNote'] == '近 7 天翻转 4 次，先隔离观察'
        assert body['quarantinedAt']

        # 普通用例编辑不丢隔离标记（全量 PUT 路径）。
        updated = client.put('/api/cases/%s' % item['id'], json={
            'title': '查询订单', 'systemId': _system['id'], 'moduleId': _module['id'],
            'type': 'API', 'automation': 'http',
            'request': {'method': 'GET', 'url': '{{baseUrl}}/api/orders'},
            'assertions': [{'type': 'status', 'expected': 200}], 'quarantined': True}).json()
        assert updated['quarantined'] is True

        cleared = client.post('/api/cases/%s/quarantine' % item['id'], json={'quarantined': False}).json()
        assert cleared['quarantined'] is False
        assert 'quarantinedAt' not in cleared and 'quarantineNote' not in cleared

        missing = client.post('/api/cases/nope/quarantine', json={'quarantined': True})
        assert missing.status_code == 404


def test_gate_excludes_quarantined_cases(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    client = TestClient(app, base_url='http://127.0.0.1')
    with client:
        system, _env, module, case = _setup(client)
        healthy = case('健康用例')
        flaky = case('不稳定用例')
        flaky_quarantined = client.post('/api/cases/%s/quarantine' % flaky['id'],
                                        json={'quarantined': True, 'note': 'flaky'}).json()

        # 纯规划层：隔离用例移出 caseIds，单独计入 quarantinedCaseIds。
        plan = plan_gate(['services/orders/query.py'], [module], [healthy, flaky_quarantined], [system])
        assert plan['caseIds'] == [healthy['id']]
        assert plan['quarantinedCaseIds'] == [flaky['id']]

        # dry-run：放行但回报隔离数量与提示。
        preview = client.post('/api/ci/gate', json={
            'changedFiles': ['services/orders/query.py'], 'environmentId': _env['id'] if False else environment_id,
            'dryRun': True}) if False else None
        preview = client.post('/api/ci/gate', json={
            'changedFiles': ['services/orders/query.py'],
            'environmentId': client.get('/api/environments').json()[0]['id'], 'dryRun': True})
        assert preview.status_code == 200, preview.text
        body = preview.json()
        assert body['decision'] == 'planned' and body['quarantinedCount'] == 1
        assert body['quarantinedCaseIds'] == [flaky['id']]
        assert '另有 1 条已隔离（flaky）用例未纳入本次门禁' in body['message']
        assert '不稳定用例' in body['message']

        # 全部隔离：不创建执行直接放行，reason=quarantined-only。
        client.post('/api/cases/%s/quarantine' % healthy['id'], json={'quarantined': True})
        only = client.post('/api/ci/gate', json={'changedFiles': ['services/orders/query.py'],
                                                 'environmentId': client.get('/api/environments').json()[0]['id'],
                                                 'dryRun': True})
        body = only.json()
        assert body['decision'] == 'pass' and body['reason'] == 'quarantined-only'
        assert body['caseCount'] == 0 and body['quarantinedCount'] == 2
        assert '均已隔离' in body['message'] and body['run'] is None

        # 解除隔离后回到正常门禁范围。
        client.post('/api/cases/%s/quarantine' % healthy['id'], json={'quarantined': False})
        restored = client.post('/api/ci/gate', json={
            'changedFiles': ['services/orders/query.py'],
            'environmentId': client.get('/api/environments').json()[0]['id'], 'dryRun': True}).json()
        assert restored['caseIds'] == [healthy['id']] and restored['quarantinedCount'] == 1


def test_stability_reports_quarantined_flag(tmp_path):
    from sqlalchemy import insert
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    client = TestClient(app, base_url='http://127.0.0.1')
    with client:
        _system, _env, _module, case = _setup(client)
        item = case('翻转用例')
        other = case('稳定用例')
        # stability 只统计有执行历史的用例：造一次包含两条结果的已完成执行。
        store = app.state.store
        stamp = client.get('/api/selfcheck').json()['checkedAt']
        run = {'id': 'rq1', 'name': '历史执行', 'status': 'passed', 'environmentId': _env['id'],
               'createdAt': stamp, 'startedAt': stamp, 'finishedAt': stamp, 'cancelRequested': False,
               'stats': {'total': 2, 'passed': 2, 'failed': 0, 'blocked': 0, 'skipped': 0},
               'caseIds': [item['id'], other['id']], 'scenarioIds': [], 'snapshot': {}, 'logs': [],
               'results': [{'id': 'r1', 'caseId': item['id'], 'name': item['title'], 'status': 'passed', 'assertions': []},
                           {'id': 'r2', 'caseId': other['id'], 'name': other['title'], 'status': 'passed', 'assertions': []}]}
        with store.engine.begin() as conn:
            conn.execute(insert(store.jobs).values(id='rq1', status='passed', payload=store._encode(run),
                                                   created=1000.0, cancel=0))
        client.post('/api/cases/%s/quarantine' % item['id'], json={'quarantined': True})
        report = client.get('/api/cases/stability').json()
        assert report['items'][item['id']]['quarantined'] is True
        assert report['items'][other['id']]['quarantined'] is False


def test_cli_import_traffic_posts_and_reports(tmp_path):
    """import-traffic 子命令：--file 读取后 POST 草稿端点，人类输出含跳过与明细；缺来源报用法错误。"""
    import importlib.machinery
    import importlib.util
    import json as json_module
    import socket
    import threading
    import time

    import uvicorn

    script = Path(__file__).resolve().parents[1] / 'bin' / 'radarctl'
    loader = importlib.machinery.SourceFileLoader('radarctl_traffic_cli', str(script))
    spec = importlib.util.spec_from_loader('radarctl_traffic_cli', loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)

    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    try:
        client = TestClient(app, base_url='http://127.0.0.1:%d' % port)
        with client:
            system = client.post('/api/systems', json={'name': '订单系统', 'code': 'cli-traffic'}).json()
            har = tmp_path / 'capture.har'
            har.write_text(json_module.dumps({'log': {'entries': [
                {'request': {'method': 'GET', 'url': 'https://mock.local/api/orders/1',
                             'headers': {'Authorization': 'Bearer cli-secret'}},
                 'response': {'status': 200, 'body': json_module.dumps({'code': 0, 'data': {'id': '1'}})}},
                {'request': {'method': 'GET', 'url': ''}, 'response': {'status': 200}},
            ]}}, ensure_ascii=False), encoding='utf-8')

            class Args:
                base_url = 'http://127.0.0.1:%d' % port
                json = False
                timeout = 10
                module = None
                file = str(har)
                text = None

            args = Args()
            args.system = system['id']

            import io
            import contextlib
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = module.cmd_import_traffic(args)
            assert code == 0
            out = buffer.getvalue()
            assert '已从 1 条录制生成 1 条骨架用例草稿' in out
            assert '跳过：第 2 条录制缺少请求地址' in out
            assert 'cli-secret' not in out
            stored = client.get('/api/cases').json()
            assert len(stored) == 1 and stored[0]['tags'] == ['录制流量', '断言待校验']

            # 缺少来源：argparse 层拦截（退出码 2），这里直接校验 die 路径。
            class NoSource(Args):
                file = None
            no_source = NoSource()
            no_source.system = system['id']
            try:
                module.cmd_import_traffic(no_source)
                raised = False
            except SystemExit as exc:
                raised = exc.code == 2
            assert raised
    finally:
        server.should_exit = True
        thread.join(timeout=5)
