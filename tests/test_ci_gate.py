"""PR 合并门禁与发布前全量卡点：范围规划 → 实时执行 → pass/fail 判定与历史记录。"""
import json
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config
from backend.gate import changed_files, dependent_modules, match_modules, pick_environment, plan_gate


def _git(repo: Path, *args: str) -> str:
    completed = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True, check=True)
    return completed.stdout


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / 'service'
    repo.mkdir()
    _git(repo, 'init', '-b', 'main')
    _git(repo, 'config', 'user.email', 'test@example.com')
    _git(repo, 'config', 'user.name', 'Test')
    (repo / 'orders').mkdir()
    (repo / 'billing').mkdir()
    (repo / 'orders' / 'app.py').write_text('price = 1\n', encoding='utf-8')
    (repo / 'billing' / 'app.py').write_text('fee = 1\n', encoding='utf-8')
    (repo / 'README.md').write_text('base\n', encoding='utf-8')
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-m', 'base')
    _git(repo, 'checkout', '-b', 'feature/order')
    (repo / 'orders' / 'app.py').write_text('price = 2\n', encoding='utf-8')
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-m', 'change order')
    _git(repo, 'checkout', 'main')
    _git(repo, 'checkout', '-b', 'feature/docs')
    (repo / 'README.md').write_text('docs\n', encoding='utf-8')
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-m', 'docs only')
    _git(repo, 'checkout', 'feature/order')
    return repo


def test_changed_files_and_module_matching():
    diff = ('diff --git a/orders/app.py b/orders/app.py\nindex 1..2 100644\n'
            'diff --git a/docs/README.md b/docs/README.md\n')
    assert changed_files(diff) == ['docs/README.md', 'orders/app.py']
    assert changed_files('') == []
    modules = [
        {'id': 'a', 'name': 'A 订单', 'systemId': 's1', 'paths': ['orders/app.py']},
        {'id': 'b', 'name': 'B 账单', 'systemId': 's1', 'paths': ['billing']},
        {'id': 'x', 'name': 'X 归档', 'systemId': 's2', 'paths': ['orders/app.py']},
    ]
    matched = match_modules(['orders/app.py', 'billing/pay.py'], modules, {'s1'})
    by_id = {item['moduleId']: item for item in matched}
    assert set(by_id) == {'a', 'b'}
    assert by_id['a']['paths'] == ['orders/app.py'] and by_id['a']['files'] == ['orders/app.py']
    assert by_id['b']['files'] == ['billing/pay.py']
    assert match_modules(['orders/app.py'], modules, set()) == []
    assert match_modules(['other/file.py'], modules, {'s1'}) == []


def test_dependent_modules_closure_and_plan_gate_filters():
    modules = [
        {'id': 'a', 'name': 'A', 'systemId': 's1', 'paths': ['orders/app.py'], 'dependencies': []},
        {'id': 'b', 'name': 'B', 'systemId': 's1', 'paths': ['billing/app.py'], 'dependencies': ['a']},
        {'id': 'c', 'name': 'C', 'systemId': 's1', 'paths': ['report/app.py'], 'dependencies': ['b']},
        {'id': 'd', 'name': 'D', 'systemId': 's1', 'paths': ['other/app.py'], 'dependencies': []},
        {'id': 'x', 'name': 'X', 'systemId': 's2', 'paths': ['orders/app.py'], 'dependencies': []},
    ]
    assert dependent_modules({'a'}, modules, {'s1'}) == {'a', 'b', 'c'}
    systems = [{'id': 's1'}, {'id': 's2', 'archived': True}]

    def case(identifier, module_id, system_id='s1', **extra):
        payload = {'id': identifier, 'systemId': system_id, 'moduleId': module_id, 'type': 'API',
                   'automation': 'http', 'request': {'method': 'GET', 'url': '/x'}}
        payload.update(extra)
        return payload

    cases = [case('ca', 'a'), case('cb', 'b'), case('cd', 'd'), case('cm', 'a', type='MANUAL', automation='manual'),
             case('cx', 'a', system_id='s2')]
    plan = plan_gate(['orders/app.py'], modules, cases, systems)
    assert [item['moduleId'] for item in plan['matchedModules']] == ['a']
    assert {item['moduleId'] for item in plan['dependentModules']} == {'b', 'c'}
    assert set(plan['caseIds']) == {'ca', 'cb'}
    assert plan['changedFiles'] == ['orders/app.py']


def test_pick_environment_requires_unique_match():
    cases = [{'id': 'c1', 'systemId': 's1'}, {'id': 'c2', 'systemId': 's2'}]
    envs = [{'id': 'e1', 'systemId': 's1'}, {'id': 'e2', 'systemId': 's1'}, {'id': 'e3', 'systemId': 's3'}]
    chosen, candidates = pick_environment(['c1'], cases, envs[:1])
    assert chosen == 'e1' and len(candidates) == 1
    chosen, candidates = pick_environment(['c1'], cases, envs)
    assert chosen is None and len(candidates) == 2
    chosen, candidates = pick_environment(['c2'], cases, envs)
    assert chosen is None and candidates == []


def _setup(client):
    system = client.post('/api/systems', json={'name': '交易系统', 'code': 'ci-trade'}).json()
    order = client.post('/api/modules', json={'name': 'A 订单能力', 'systemId': system['id'],
                                              'paths': ['orders/app.py']}).json()
    bill = client.post('/api/modules', json={'name': 'B 账单能力', 'systemId': system['id'],
                                             'paths': ['billing/app.py'], 'dependencies': [order['id']]}).json()
    report = client.post('/api/modules', json={'name': 'C 报表能力', 'systemId': system['id'],
                                               'paths': ['reports/app.py']}).json()
    env = client.post('/api/environments', json={'name': '本地环境', 'baseUrl': 'http://127.0.0.1:18080',
                                                 'systemId': system['id']}).json()

    def make_case(title, module_id, **extra):
        payload = {'title': title, 'systemId': system['id'], 'moduleId': module_id, 'type': 'API',
                   'automation': 'http', 'tags': [], 'steps': '查询', 'expected': '200',
                   'request': {'method': 'GET', 'url': 'http://127.0.0.1:18080/orders'},
                   'assertions': [{'type': 'status', 'expected': 200}]}
        payload.update(extra)
        response = client.post('/api/cases', json=payload)
        assert response.status_code == 200, response.text
        return response.json()

    order_case = make_case('订单查询', order['id'])
    bill_case = make_case('账单查询', bill['id'])
    make_case('报表查询', report['id'])
    make_case('订单手工验证', order['id'], type='MANUAL', automation='manual',
              request={'method': 'GET', 'url': '/manual'})
    return system, env, order, bill, order_case, bill_case


def test_ci_gate_dry_run_no_affected_and_auto_environment(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    client = TestClient(app, base_url='http://127.0.0.1')
    repo = _repo(tmp_path)
    with client:
        system, env, order, bill, order_case, bill_case = _setup(client)
        payload = {'repoPath': str(repo), 'baseRef': 'main', 'headRef': 'feature/order', 'dryRun': True}
        response = client.post('/api/ci/gate', json=payload)
        assert response.status_code == 200, response.text
        data = response.json()
        assert data['decision'] == 'planned' and data['reason'] == 'dry-run'
        assert data['changedFiles'] == ['orders/app.py'] and data['fileCount'] == 1
        assert [item['moduleId'] for item in data['matchedModules']] == [order['id']]
        assert [item['moduleId'] for item in data['dependentModules']] == [bill['id']]
        assert set(data['caseIds']) == {order_case['id'], bill_case['id']}
        assert data['caseCount'] == 2 and data['environmentId'] == env['id']
        assert data['run'] is None
        # 只改文档：没有受影响用例，门禁直接放行。
        docs = client.post('/api/ci/gate', json={**payload, 'headRef': 'feature/docs'}).json()
        assert docs['decision'] == 'pass' and docs['reason'] == 'no-affected-cases'
        assert docs['caseIds'] == [] and docs['matchedModules'] == []
        # 多环境无法自动选择：要求显式指定 environmentId。
        client.post('/api/environments', json={'name': '预发环境', 'baseUrl': 'http://127.0.0.1:18081',
                                               'systemId': system['id']})
        ambiguous = client.post('/api/ci/gate', json=payload)
        assert ambiguous.status_code == 400 and '多个环境' in ambiguous.json()['detail']
        explicit = client.post('/api/ci/gate', json={**payload, 'environmentId': env['id']})
        assert explicit.status_code == 200 and explicit.json()['environmentId'] == env['id']
        # 非法仓库路径返回 400 中文原因。
        bad = client.post('/api/ci/gate', json={**payload, 'repoPath': str(tmp_path / 'missing')})
        assert bad.status_code == 400 and '仓库路径不存在' in bad.json()['detail']


def test_ci_gate_creates_run_without_waiting_and_records_history(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    client = TestClient(app, base_url='http://127.0.0.1')
    repo = _repo(tmp_path)
    with client:
        _, env, _, _, order_case, bill_case = _setup(client)
        response = client.post('/api/ci/gate', json={
            'repoPath': str(repo), 'baseRef': 'main', 'headRef': 'feature/order',
            'environmentId': env['id'], 'waitSeconds': 0, 'parallel': 2, 'batchNo': 'CI-TEST-001',
            'name': 'PR 门禁 · 测试', 'dryRun': False})
        assert response.status_code == 200, response.text
        data = response.json()
        assert data['decision'] == 'pending' and data['reason'] == 'not-waited'
        assert data['run']['id'] and data['run']['batchNo'] == 'CI-TEST-001'
        run = app.state.store.get_run(data['run']['id'])
        assert run['status'] == 'queued'
        assert set(run['caseIds']) == {order_case['id'], bill_case['id']}
        assert run['name'] == 'PR 门禁 · 测试' and run['environmentId'] == env['id']
        assert data['gateId']
        history = client.get('/api/ci/gates').json()
        assert history['total'] == 1
        record = history['items'][0]
        assert record['runId'] == data['run']['id'] and record['decision'] == 'pending'
        assert record['changedFiles'] == ['orders/app.py']
        # 超时：worker 未启动，1 秒内等不到终态，返回 timeout 而不是假装通过。
        timed = client.post('/api/ci/gate', json={
            'repoPath': str(repo), 'baseRef': 'main', 'headRef': 'feature/order',
            'environmentId': env['id'], 'waitSeconds': 1})
        assert timed.status_code == 200
        assert timed.json()['decision'] == 'timeout' and timed.json()['reason'] == 'still-running'
        assert client.get('/api/ci/gates').json()['total'] == 2


def test_ci_gate_accepts_changed_files_from_caller_without_repo(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    client = TestClient(app, base_url='http://127.0.0.1')
    with client:
        _, env, order, bill, order_case, bill_case = _setup(client)
        response = client.post('/api/ci/gate', json={
            'changedFiles': ['orders/app.py', './README.md', 'orders/app.py', '.github/workflows/ci.yml'],
            'baseRef': 'main', 'headRef': 'feature/x', 'dryRun': True})
        assert response.status_code == 200, response.text
        data = response.json()
        assert data['decision'] == 'planned' and data['environmentId'] == env['id']
        # 路径归一去重排序，且保留 .github 这类隐藏目录（不能把开头的点当 ./ 去掉）。
        assert data['changedFiles'] == ['.github/workflows/ci.yml', 'README.md', 'orders/app.py']
        assert data['fileCount'] == 3
        assert data['range'] == 'main...feature/x'
        assert [item['moduleId'] for item in data['matchedModules']] == [order['id']]
        assert set(data['caseIds']) == {order_case['id'], bill_case['id']}
        # 调用方给空列表：没有改动，直接放行。
        empty = client.post('/api/ci/gate', json={'changedFiles': [], 'baseRef': 'main'}).json()
        assert empty['decision'] == 'pass' and empty['reason'] == 'no-changes'
        # 既没有 changedFiles 也没有 repoPath + baseRef：422 且给出中文提示。
        missing = client.post('/api/ci/gate', json={'dryRun': True})
        assert missing.status_code == 422
        assert 'changedFiles' in missing.json()['detail'][0]['msg']


def test_cli_local_changed_files_uses_worktree_git(tmp_path):
    import importlib.machinery
    import importlib.util

    repo = _repo(tmp_path)
    script = Path(__file__).resolve().parents[1] / 'bin' / 'radarctl'
    loader = importlib.machinery.SourceFileLoader('radarctl_cli', str(script))
    spec = importlib.util.spec_from_loader('radarctl_cli', loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    assert module.local_changed_files(str(repo), 'main', 'feature/order') == ['orders/app.py']
    assert module.local_changed_files(str(repo), 'main', 'feature/docs') == ['README.md']
    assert module.local_changed_files(str(tmp_path / 'missing'), 'main', 'HEAD') is None
    assert module.local_changed_files(str(repo), '-bad', 'HEAD') is None


def test_ci_gates_history_ordering_limit_and_record_shape(tmp_path):
    """门禁历史页数据契约：倒序、limit 钳制、记录字段完整（前端 /ci/gate 只读消费）。"""
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    client = TestClient(app, base_url='http://127.0.0.1')
    with client:
        _, env, order, _, order_case, _ = _setup(client)
        for index in range(3):
            response = client.post('/api/ci/gate', json={
                'changedFiles': ['orders/app.py'], 'baseRef': 'main', 'headRef': 'feature/%d' % index,
                'environmentId': env['id'], 'waitSeconds': 0, 'batchNo': 'CI-HIST-%d' % index})
            assert response.status_code == 200, response.text
        history = client.get('/api/ci/gates').json()
        assert history['total'] == 3 and history['limit'] == 20
        items = history['items']
        # 倒序：最新一条在前。
        assert items[0]['batchNo'] == 'CI-HIST-2' and items[2]['batchNo'] == 'CI-HIST-0'
        record = items[0]
        # 前端页面消费的字段全部在场。
        for key in ('id', 'createdAt', 'range', 'changedFiles', 'matchedModules', 'dependentModules',
                    'caseIds', 'quarantinedCaseIds', 'decision', 'reason', 'message',
                    'runId', 'batchNo', 'runStatus', 'stats'):
            assert key in record, key
        assert record['decision'] == 'pending' and record['runStatus'] == 'queued'
        assert record['matchedModules'][0]['moduleId'] == order['id']
        assert record['caseIds'] and order_case['id'] in record['caseIds']
        limited = client.get('/api/ci/gates?limit=1').json()
        assert limited['total'] == 3 and len(limited['items']) == 1
        assert client.get('/api/ci/gates?limit=0').status_code == 422
        assert client.get('/api/ci/gates?limit=101').status_code == 422


def test_release_gate_plan_pure_scope_and_quarantine():
    from backend.gate import plan_release_gate

    systems = [{'id': 's1'}, {'id': 's2'}, {'id': 's3', 'archived': True}]
    cases = [
        {'id': 'c1', 'systemId': 's1', 'automation': 'http', 'type': 'API',
         'request': {'method': 'GET', 'url': '/orders'}},
        {'id': 'c2', 'systemId': 's2', 'automation': 'http', 'type': 'API',
         'request': {'method': 'GET', 'url': '/pay'}, 'quarantined': True},
        {'id': 'c3', 'systemId': 's1', 'automation': 'manual', 'type': 'MANUAL'},
        {'id': 'c4', 'systemId': 's3', 'automation': 'http', 'type': 'API',
         'request': {'method': 'GET', 'url': '/archived'}},
    ]
    plan = plan_release_gate(cases, systems)
    assert plan['caseIds'] == ['c1'] and plan['quarantinedCaseIds'] == ['c2']
    scoped = plan_release_gate(cases, systems, system_id='s2')
    assert scoped['caseIds'] == [] and scoped['quarantinedCaseIds'] == ['c2']
    assert plan_release_gate(cases, systems, system_id='s3') == {'caseIds': [], 'quarantinedCaseIds': []}


def test_release_gate_dry_run_history_and_guards(tmp_path):
    app = create_app(Config(data_dir=tmp_path / 'data', run_worker=False))
    client = TestClient(app, base_url='http://127.0.0.1')
    with client:
        system, env, order, bill, order_case, bill_case = _setup(client)
        # 发布卡点不需要变更来源：全量圈定在用系统可执行用例（含与变更无关的报表用例）。
        dry = client.post('/api/ci/gate', json={'scope': 'release', 'dryRun': True})
        assert dry.status_code == 200, dry.text
        data = dry.json()
        assert data['scope'] == 'release' and data['decision'] == 'planned'
        assert data['range'] == '发布全量 · 全部在用系统'
        assert data['changedFiles'] == [] and data['matchedModules'] == [] and data['fileCount'] == 0
        report_case = next(c for c in client.get('/api/cases').json() if c['title'] == '报表查询')
        assert set(data['caseIds']) == {order_case['id'], bill_case['id'], report_case['id']}
        assert data['environmentId'] == env['id'] and data['run'] is None
        # 收敛到不存在 / 归档系统：引用校验 400（与平台其余引用守护同口径）/ 空范围放行。
        missing = client.post('/api/ci/gate', json={'scope': 'release', 'systemId': 'nope', 'dryRun': True})
        assert missing.status_code == 400 and 'systems' in missing.json()['detail']
        archived = client.post('/api/systems', json={'name': '归档系统', 'code': 'ci-arch', 'archived': True}).json()
        empty = client.post('/api/ci/gate', json={'scope': 'release', 'systemId': archived['id']}).json()
        assert empty['decision'] == 'pass' and empty['reason'] == 'no-executable-cases'
        assert '没有可自动执行的用例' in empty['message']
        # 真实创建：默认名称与 REL- 批次前缀；历史记录带 scope。
        created = client.post('/api/ci/gate', json={'scope': 'release', 'waitSeconds': 0})
        assert created.status_code == 200, created.text
        body = created.json()
        assert body['decision'] == 'pending' and body['scope'] == 'release'
        assert body['run']['name'] == '发布卡点 · 全量回归'
        assert body['run']['batchNo'].startswith('REL-')
        record = client.get('/api/ci/gates').json()['items'][0]
        assert record['scope'] == 'release' and record['range'] == '发布全量 · 全部在用系统'
        assert record['changedFiles'] == [] and set(record['caseIds']) == set(body['caseIds'])
        # change 门禁记录显式带 scope=change；旧记录缺省由前端按 change 处理。
        change = client.post('/api/ci/gate', json={'changedFiles': ['orders/app.py'], 'waitSeconds': 0}).json()
        assert change['scope'] == 'change'
        # 隔离用例不进入发布卡点，单独回报；全部隔离时未执行即放行。
        for case_id in (order_case['id'], bill_case['id'], report_case['id']):
            assert client.post('/api/cases/%s/quarantine' % case_id, json={'quarantined': True}).status_code == 200
        all_q = client.post('/api/ci/gate', json={'scope': 'release'}).json()
        assert all_q['decision'] == 'pass' and all_q['reason'] == 'quarantined-only'
        assert set(all_q['quarantinedCaseIds']) == {order_case['id'], bill_case['id'], report_case['id']}


def test_release_gate_live_pass_and_fail_decisions(tmp_path):
    """真实执行器下的发布卡点判定：全量通过放行；任一失败拦截（不看变更范围）。"""
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            status = 200 if self.path == '/ok' else 500
            payload = json.dumps({'code': 0}).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = 'http://127.0.0.1:%s' % httpd.server_port
    try:
        config = Config(database_url='sqlite:///' + str(tmp_path / 'rel.db'), data_dir=tmp_path, run_worker=True)
        with TestClient(create_app(config), base_url='http://127.0.0.1') as client:
            system = client.post('/api/systems', json={'name': '发布系统', 'code': 'rel-' + str(time.time_ns())}).json()
            env = client.post('/api/environments', json={'name': '靶环境', 'baseUrl': base, 'systemId': system['id']}).json()

            def make_case(title, path):
                return client.post('/api/cases', json={
                    'title': title, 'systemId': system['id'], 'type': 'API', 'automation': 'http',
                    'request': {'method': 'GET', 'url': base + path, 'timeout': 5},
                    'assertions': [{'type': 'status', 'expected': 200}]}).json()

            good = make_case('全量·正常接口', '/ok')
            passed = client.post('/api/ci/gate', json={'scope': 'release', 'waitSeconds': 30})
            assert passed.status_code == 200, passed.text
            body = passed.json()
            assert body['decision'] == 'pass' and body['reason'] == 'passed'
            assert body['message'].startswith('全量用例全部通过')
            assert body['caseIds'] == [good['id']]
            assert body['run']['stats']['passed'] == 1
            # 新增一条必失败用例：与任何变更无关，发布卡点也必须拦截。
            make_case('全量·异常接口', '/boom')
            failed = client.post('/api/ci/gate', json={'scope': 'release', 'waitSeconds': 30}).json()
            assert failed['decision'] == 'fail' and failed['reason'] == 'failed'
            assert failed['message'].startswith('全量用例未全部通过')
            assert failed['run']['stats']['failed'] == 1
            history = client.get('/api/ci/gates').json()
            assert history['total'] == 2
            assert [item['decision'] for item in history['items']] == ['fail', 'pass']
            assert all(item['scope'] == 'release' for item in history['items'])
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join()


def test_cli_release_gate_command_payload_and_exit_codes(tmp_path):
    """radarctl release-gate：无需 repo/base；payload 带 scope=release；退出码与 gate 同口径。"""
    import contextlib
    import importlib.machinery
    import importlib.util
    import io
    import socket
    import threading
    import time

    import uvicorn

    script = Path(__file__).resolve().parents[1] / 'bin' / 'radarctl'
    loader = importlib.machinery.SourceFileLoader('radarctl_release_cli', str(script))
    spec = importlib.util.spec_from_loader('radarctl_release_cli', loader)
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
        with TestClient(app, base_url='http://127.0.0.1:%d' % port) as client:
            system, env, _, _, order_case, bill_case = _setup(client)

            class Args:
                base_url = 'http://127.0.0.1:%d' % port
                json = False
                timeout = 10
                system = None
                env = None
                parallel = 2
                retries = 0
                fail_fast = False
                dry_run = True
                no_wait = False
                wait_seconds = 300
                name = None
                batch = None

            args = Args()
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = module.cmd_release_gate(args)
            assert code == 0
            out = buffer.getvalue()
            assert 'release-gate planned · 发布全量 · 全部在用系统' in out
            assert '全量用例 3 条' in out
            # --system 收敛 + --no-wait：创建 REL- 批次执行，退出码 2（未等待）。
            args.dry_run = False
            args.no_wait = True
            args.system = system['id']
            args.batch = 'REL-CLI-001'
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = module.cmd_release_gate(args)
            assert code == 2
            assert 'release-gate pending' in buffer.getvalue()
            record = client.get('/api/ci/gates').json()['items'][0]
            assert record['scope'] == 'release' and record['batchNo'] == 'REL-CLI-001'
            assert set(record['caseIds']) == {order_case['id'], bill_case['id']} | {
                c['id'] for c in client.get('/api/cases').json() if c['title'] == '报表查询'}
            # 空范围（归档系统）：pass 退出码 0，人类输出给出补齐提示。
            archived = client.post('/api/systems', json={'name': '归档系统', 'code': 'cli-arch', 'archived': True}).json()
            args.no_wait = False
            args.system = archived['id']
            args.batch = None
            buffer = io.StringIO()
            with contextlib.redirect_stdout(buffer):
                code = module.cmd_release_gate(args)
            assert code == 0
            assert '没有可自动执行的用例' in buffer.getvalue()
            # parser：release-gate 不要求 --repo/--base，默认等待 300 秒。
            parsed = module.build_parser().parse_args(['release-gate'])
            assert parsed.command == 'release-gate' and parsed.wait_seconds == 300
            assert parsed.system is None and parsed.dry_run is False
    finally:
        server.should_exit = True
        thread.join(timeout=10)
