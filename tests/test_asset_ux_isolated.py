"""Isolated frontend behavior tests. No backend, proxy, build, or real execution.
Run: .venv/bin/python tests/test_asset_ux_isolated.py
Starts a temporary-port Vite server with configFile=False and no API proxy.
"""
import copy
import json
import pathlib
import subprocess
import socket
import tempfile
import threading
import unittest
from collections import deque
from urllib.parse import urlparse, parse_qs
from playwright.sync_api import sync_playwright, expect

ROOT = pathlib.Path(__file__).resolve().parents[1]
WEB = ROOT / 'web'


def fixture():
    systems = [dict(id=f's{i}', name=name, code=f'system-{i}', owner='', description='', dependencies=[])
               for i, name in [(1, '订单系统'), (2, '支付系统')]]
    domains = [dict(id=f'd{i}', name='核心域', systemId=f's{i}', description='') for i in (1, 2)]
    modules = [dict(id=f'm{i}', name='查询', systemId=f's{i}', domainId=f'd{i}', paths=[], dependencies=[])
               for i in (1, 2)]
    cases = [dict(id=f'c{i}', title=title, systemId=system, moduleId=module, type=kind,
                  priority=priority, tags=[], steps='', expected='', automation=automation,
                  request=dict(method='GET', url='https://never-request.invalid/orders', headers={}, body='', timeout=30),
                  assertions=[], extract=[], browserSteps=[])
             for i, title, system, module, kind, priority, automation in [
                 (1, '订单查询成功', 's1', 'm1', 'API', 'P0', 'http'),
                 (2, '订单不存在', 's1', 'm1', 'MANUAL', 'P1', 'manual'),
                 (3, '支付查询成功', 's2', 'm2', 'API', 'P1', 'http')]]
    scenarios = [dict(id='sc1', name='订单回归', description='', systemId='s1', priority='P0',
                      steps=[dict(caseId='c1', variables={}, extract=[]),
                             dict(caseId='c2', variables={'orderId': '{{id}}'}, extract=[])]),
                 dict(id='sc2', name='支付回归', description='', systemId='s2', priority='P1',
                      steps=[dict(caseId='c3', variables={}, extract=[])]),
                 dict(id='sc3', name='跨系统回归', description='', priority='P2',
                      steps=[dict(caseId='c1', variables={}, extract=[])])]
    return dict(mode='local', enterprise=dict(identity='reserved', authorization='reserved', audit='reserved'),
                systems=systems, domains=domains, modules=modules, cases=cases, scenarios=scenarios, suites=[],
                environments=[], changes=[], runs=[dict(id='r1', name='夹具执行', status='running',
                    environmentId='e1', createdAt='2026-01-01T00:00:00Z', stats=dict(total=1, passed=0, failed=0, blocked=0))],
                runCounts=dict(total=1, active=1), settings=dict(ai=dict(enabled=False, baseUrl='', model='', hasKey=False)))


class AssetUX(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cache = tempfile.TemporaryDirectory(prefix='asset-ux-vite-')
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        code = f"""
          import {{ createServer }} from {json.dumps((WEB / 'node_modules/vite/dist/node/index.js').as_uri())};
          import react from {json.dumps((WEB / 'node_modules/@vitejs/plugin-react/dist/index.js').as_uri())};
          const server = await createServer({{configFile:false, root:{json.dumps(str(WEB))},
            cacheDir:{json.dumps(cls.cache.name)}, plugins:[react()],
            server:{{host:'127.0.0.1',port:{port},strictPort:true,proxy:{{}},hmr:false,watch:null}}, logLevel:'error'}});
          await server.listen(); console.log('READY:' + server.resolvedUrls.local[0]);
        """
        cls.server = subprocess.Popen(['node', '--input-type=module', '-e', code], cwd=str(ROOT),
                                      stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        cls.server_log = deque(maxlen=80)
        for line in cls.server.stdout:
            cls.server_log.append(line)
            if line.startswith('READY:'):
                cls.base = line.strip()[6:].rstrip('/')
                break
        else:
            raise RuntimeError('Isolated Vite server failed to start: ' + ''.join(cls.server_log))
        def drain():
            for line in cls.server.stdout:
                cls.server_log.append(line)
        cls.drain_thread = threading.Thread(target=drain, daemon=True)
        cls.drain_thread.start()
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(headless=True)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.playwright.stop()
        cls.server.terminate()
        try:
            cls.server.wait(timeout=15)
        except subprocess.TimeoutExpired:
            cls.server.kill()
            cls.server.wait(timeout=5)
        cls.drain_thread.join(timeout=5)
        cls.server.stdout.close()
        cls.cache.cleanup()

    def setUp(self):
        self.data = fixture()
        self.last_failed = False
        self.last_requests = 0
        self.last_status = 'running'
        self.imports = []
        self.hold_imports = False
        self.pending_imports = []
        self.import_result = dict(collectionId='collection', count=1, cases=[], warnings=[], scenarioId='sc1')
        self.stability_items = {'c1': dict(executions=4, passed=3, failed=1, passRate=0.75, flips=1, flaky=False,
                                           recent=['failed', 'passed', 'passed', 'passed'], lastStatus='failed', lastRunId='r1')}
        self.stability_queries = []
        self.stability_window_runs = 0
        self.stability_window_items = {}
        self.gate_requests = []
        self.gates_failed = False
        self.gate_items = [
            dict(id='g1', createdAt='2027-01-01T02:00:00Z', repoPath='/srv/orders', range='main...feature/order',
                 baseRef='main', headRef='feature/order', changedFiles=['orders/app.py'],
                 matchedModules=[dict(moduleId='m1', moduleName='查询', systemId='s1',
                                      paths=['orders/app.py'], files=['orders/app.py'])],
                 dependentModules=[], caseIds=['c1'], quarantinedCaseIds=[], environmentId='e1',
                 runId='r1', batchNo='CI-TEST-001', decision='fail', reason='failed',
                 message='受影响用例未全部通过，门禁拦截；请查看执行详情定位失败用例。',
                 runStatus='failed', finishedAt='2027-01-01T02:01:00Z',
                 stats=dict(total=1, passed=0, failed=1, blocked=0)),
            dict(id='g2', createdAt='2027-01-01T01:00:00Z', repoPath='/srv/orders', range='main...feature/docs',
                 baseRef='main', headRef='feature/docs', changedFiles=[], matchedModules=[],
                 dependentModules=[], caseIds=[], quarantinedCaseIds=[], environmentId=None,
                 runId=None, batchNo=None, decision='pass', reason='no-affected-cases',
                 message='变更文件未匹配到任何可自动执行的用例，门禁放行。',
                 runStatus=None, finishedAt=None, stats={}),
        ]
        self.suite_saves = []
        # 覆盖看板并行拉取的统计接口：夹具默认空数据，场景覆盖测试单独填充。
        self.coverage_body = {'days': 7, 'since': '2026-12-25T00:00:00Z', 'environmentId': None,
                              'runCount': 0, 'capabilities': {}}
        self.trends_body = {'days': 7, 'runsConsidered': 0, 'points': [],
                            'calibration': {'total': 3, 'skeleton': 0, 'calibrated': 3, 'progress': 1.0,
                                            'batches': 0, 'batchesInWindow': 0, 'calibratedInWindow': 0}}
        self.gaps_body = {'generatedAt': '2027-01-01T00:00:00Z',
                          'summary': {'total': 0, 'covered': 0, 'noCase': 0, 'notExecutable': 0,
                                      'skeletonOnly': 0, 'notExecuted': 0, 'failing': 0, 'gaps': 0,
                                      'truncated': False, 'capabilityTotal': 0, 'capabilityNoCase': 0,
                                      'capabilityNoExecutable': 0, 'capabilitySkeletonOnly': 0},
                          'systems': [], 'gaps': [], 'capabilityGaps': []}
        self.requirements_body = {'total': 0, 'unassignedCount': 3, 'items': [], 'systemId': None, 'q': ''}
        self.scenario_cov_failed = False
        self.scenario_cov_queries = []
        self.scenario_cov_body = {
            'days': 7, 'systemId': None, 'environmentId': None, 'since': '2026-12-25T00:00:00Z', 'runCount': 2,
            'summary': {'total': 3, 'executed': 1, 'verified': 0, 'neverExecuted': 2, 'unexecutedSteps': 3},
            'scenarios': {
                'sc1': {'runs': 2, 'passed': 1, 'failed': 1, 'blocked': 0, 'skipped': 0,
                        'lastRunAt': '2026-12-30T10:00:00Z', 'lastStatus': 'failed', 'lastRunId': 'r1',
                        'neverExecuted': False,
                        'steps': [
                            {'caseId': 'c1', 'title': '订单查询成功', 'executed': 2, 'passed': 2, 'failed': 0,
                             'blocked': 0, 'skipped': 0, 'lastStatus': 'passed'},
                            {'caseId': 'c2', 'title': '订单不存在', 'executed': 0, 'passed': 0, 'failed': 0,
                             'blocked': 0, 'skipped': 0, 'lastStatus': None}]},
                'sc2': {'runs': 0, 'passed': 0, 'failed': 0, 'blocked': 0, 'skipped': 0, 'lastRunAt': None,
                        'lastStatus': None, 'lastRunId': None, 'neverExecuted': True,
                        'steps': [{'caseId': 'c3', 'title': '支付查询成功', 'executed': 0, 'passed': 0, 'failed': 0,
                                   'blocked': 0, 'skipped': 0, 'lastStatus': None}]},
                'sc3': {'runs': 0, 'passed': 0, 'failed': 0, 'blocked': 0, 'skipped': 0, 'lastRunAt': None,
                        'lastStatus': None, 'lastRunId': None, 'neverExecuted': True,
                        'steps': [{'caseId': 'c1', 'title': '订单查询成功', 'executed': 0, 'passed': 0, 'failed': 0,
                                   'blocked': 0, 'skipped': 0, 'lastStatus': None}]},
            }}
        self.probes = []
        self.probe_failed = False
        self.probe_ok = True
        # 主动复跑探测（G4-1）：实体列表 + 各探测报告 + 发起/隔离请求记录。
        self.flaky_probes = []
        self.probe_reports = {}
        self.probe_report_failed = False
        self.probe_starts = []
        self.quarantine_requests = []
        self.runs_created = []
        self.retries_created = []
        self.last_retry_run = None
        self.diff_body = None
        self.unexpected = []
        self.context = self.browser.new_context(viewport=dict(width=1440, height=1000))
        self.context.route('**/*', self.route)
        self.page = self.context.new_page()
        self.page.set_default_timeout(2500)
        self.page.set_default_navigation_timeout(15000)
        expect.set_options(timeout=2500)
        self.main = self.page.locator('main')

    def tearDown(self):
        self.context.close()
        self.assertEqual(self.unexpected, [], 'Unexpected network request (blocked)')

    def route(self, route):
        request = route.request
        url = urlparse(request.url)
        if not request.url.startswith(self.base + '/'):
            self.unexpected.append(request.url)
            route.abort()
            return
        path = url.path
        body = None
        status = 200
        if path == '/api/bootstrap':
            body = copy.deepcopy(self.data)
        elif path == '/api/health':
            body = {'ok': True}
        elif path == '/api/cases/last-run':
            self.last_requests += 1
            if self.last_failed:
                status, body = 503, {'detail': '夹具暂不可用'}
            else:
                body = {'items': {'c1': dict(runId='r1', runName='夹具执行', status=self.last_status, at='2026-01-01T00:00:00Z')}}
        elif path == '/api/calibration-batches' and request.method == 'GET':
            # 用例库每次全局刷新后拉取校准记录以恢复撤销入口；夹具默认无记录。
            body = []
        elif path == '/api/cases/attention':
            # 用例库并行拉取过期待校准提醒；夹具默认无过期骨架用例。
            body = {'staleDays': 14, 'total': 1, 'skeletonTotal': 0, 'calibratedTotal': 1,
                    'calibrationProgress': 1.0, 'overdueCount': 0, 'overdue': [],
                    'ownerless': 0, 'maxOverdueDays': 0}
        elif path == '/api/cases/stability':
            query = parse_qs(url.query)
            self.stability_queries.append(url.query)
            if 'days' in query:
                body = {'windowDays': int(query['days'][0]), 'runsConsidered': self.stability_window_runs,
                        'items': self.stability_window_items}
            else:
                body = {'limit': 10, 'runsConsidered': 4, 'items': self.stability_items}
        elif path.startswith('/api/environments/') and path.endswith('/probe') and request.method == 'POST':
            self.probes.append((path, request.post_data_json))
            if self.probe_failed:
                status, body = 503, {'detail': '夹具暂不可用'}
            elif not self.probe_ok:
                body = {'ok': False, 'status': None, 'latencyMs': 6, 'at': '2026-12-29T00:00:00Z',
                        'message': '无法连通目标地址（ConnectError）：请确认目标服务已启动、端口正确、容器网络可达。'}
            else:
                body = {'ok': True, 'status': 200, 'latencyMs': 8, 'at': '2026-12-29T00:00:00Z',
                        'message': '目标可达：HTTP 200（8 ms）。任何 HTTP 响应都说明网络连通；401/404 等属业务状态码，不影响连通性判定。'}
            # 与真实后端一致：带 baseUrl 覆盖（快照预检）只探测，不写回环境摘要。
            if status == 200 and not (request.post_data_json or {}).get('baseUrl'):
                env_id = path.split('/')[3]
                for env in self.data['environments']:
                    if env['id'] == env_id:
                        env['probe'] = {k: body[k] for k in ('ok', 'status', 'latencyMs', 'at')}
        elif path == '/api/cases/c1/revisions' and request.method == 'GET':
            # 用例详情并行拉取变更历史；夹具默认没有修订记录。
            body = {'caseId': 'c1', 'total': 0, 'relaxedCount': 0, 'items': []}
        elif path == '/api/defects' and request.method == 'GET':
            # 运行详情会按 runId 拉取已建缺陷单；夹具默认没有缺陷单。
            body = {'limit': 20, 'total': 0, 'items': []}
        elif path == '/api/runs/r1' and request.method == 'GET':
            body = copy.deepcopy(self.data['runs'][0])
        elif path == '/api/runs/r1/retry' and request.method == 'POST':
            self.retries_created.append(request.post_data_json)
            self.last_retry_run = dict(
                id='r10', name='夹具执行 (retry)', status='passed', environmentId='e1',
                createdAt='2026-12-29T00:01:00Z', finishedAt='2026-12-29T00:02:00Z',
                caseIds=['c1'], scenarioIds=[], logs=[],
                stats=dict(total=1, passed=1, failed=0, blocked=0),
                results=[dict(id='res2', caseId='c1', name='订单查询成功', status='passed',
                              durationMs=5, assertions=[], logs=[])])
            body = copy.deepcopy(self.last_retry_run)
        elif path == '/api/runs/r10' and request.method == 'GET':
            body = copy.deepcopy(self.last_retry_run)
        elif path == '/api/runs/r1/diff' and request.method == 'GET':
            body = copy.deepcopy(self.diff_body)
        elif path == '/api/runs' and request.method == 'POST':
            self.runs_created.append(request.post_data_json)
            body = dict(self.data['runs'][0], id='r9', name='预检验证执行', status='passed',
                        finishedAt='2026-12-29T00:01:00Z')
        elif path == '/api/runs/r9':
            body = dict(self.data['runs'][0], id='r9', name='预检验证执行', status='passed',
                        finishedAt='2026-12-29T00:01:00Z')
        elif path in ('/api/import/cases', '/api/import/postman') and request.method == 'POST':
            self.imports.append((path, request.post_data_json))
            body = {'count': 1} if path.endswith('/cases') else self.import_result
            if self.hold_imports:
                self.pending_imports.append((route, body))
                return
        elif path == '/api/ci/gates' and request.method == 'GET':
            self.gate_requests.append(url.query)
            if self.gates_failed:
                status, body = 503, {'detail': '夹具暂不可用'}
            else:
                body = {'limit': 100, 'total': len(self.gate_items), 'items': self.gate_items}
        elif path == '/api/coverage' and request.method == 'GET':
            body = copy.deepcopy(self.coverage_body)
        elif path == '/api/coverage/scenarios' and request.method == 'GET':
            self.scenario_cov_queries.append(url.query)
            if self.scenario_cov_failed:
                status, body = 503, {'detail': '夹具暂不可用'}
            else:
                body = copy.deepcopy(self.scenario_cov_body)
        elif path == '/api/coverage/gaps' and request.method == 'GET':
            body = copy.deepcopy(self.gaps_body)
        elif path == '/api/coverage/requirements' and request.method == 'GET':
            body = copy.deepcopy(self.requirements_body)
        elif path == '/api/metrics/trends' and request.method == 'GET':
            body = copy.deepcopy(self.trends_body)
        elif path == '/api/flakyProbes' and request.method == 'GET':
            body = copy.deepcopy(self.flaky_probes)
        elif path == '/api/flakyProbes' and request.method == 'POST':
            payload = request.post_data_json
            probe = dict(payload, id='fp-new', createdAt='2027-01-01T05:00:00Z', updatedAt='2027-01-01T05:00:00Z')
            self.flaky_probes.append(probe)
            self.data.setdefault('flakyProbes', []).append(copy.deepcopy(probe))
            self.probe_reports[probe['id']] = {
                'probeId': probe['id'], 'name': probe['name'], 'caseId': probe['caseId'],
                'environmentId': probe['environmentId'], 'roundsPlanned': probe['rounds'],
                'roundsFinished': 0, 'pendingRounds': 0, 'samples': 0, 'passed': 0, 'failed': 0,
                'blocked': 0, 'skipped': 0, 'passRate': None, 'verdict': 'inconclusive',
                'message': '没有可用样本（取消 / 跳过 / 无结果）：请重新发起探测。', 'rounds': []}
            body = copy.deepcopy(probe)
        elif path.startswith('/api/flakyProbes/') and path.endswith('/report') and request.method == 'GET':
            probe_id = path.split('/')[3]
            if self.probe_report_failed:
                status, body = 503, {'detail': '夹具暂不可用'}
            else:
                body = copy.deepcopy(self.probe_reports.get(probe_id))
                if body is None:
                    status, body = 404, {'detail': '探测不存在'}
        elif path.startswith('/api/flakyProbes/') and path.endswith('/run') and request.method == 'POST':
            probe_id = path.split('/')[3]
            self.probe_starts.append(probe_id)
            probe = next((p for p in self.flaky_probes if p['id'] == probe_id), None)
            rounds = probe['rounds'] if probe else 3
            body = {'probeId': probe_id, 'rounds': rounds,
                    'runs': [{'id': 'r-probe-%d' % (i + 1), 'name': '复跑探测 · 第 %d/%d 轮' % (i + 1, rounds),
                              'status': 'queued'} for i in range(rounds)]}
        elif path.startswith('/api/flakyProbes/') and request.method == 'DELETE':
            probe_id = path.split('/')[3]
            self.flaky_probes = [p for p in self.flaky_probes if p['id'] != probe_id]
            self.data['flakyProbes'] = [p for p in self.data.get('flakyProbes', []) if p['id'] != probe_id]
            self.probe_reports.pop(probe_id, None)
            body = {'ok': True}
        elif path.startswith('/api/cases/') and path.endswith('/quarantine') and request.method == 'POST':
            case_id = path.split('/')[3]
            payload = request.post_data_json
            self.quarantine_requests.append((case_id, payload))
            case = next((c for c in self.data['cases'] if c['id'] == case_id), None)
            if case is None:
                status, body = 404, {'detail': '用例不存在'}
            else:
                case['quarantined'] = payload['quarantined']
                if payload['quarantined']:
                    case['quarantinedAt'] = '2027-01-01T05:01:00Z'
                    if payload.get('note'):
                        case['quarantineNote'] = payload['note']
                else:
                    case.pop('quarantinedAt', None)
                    case.pop('quarantineNote', None)
                body = copy.deepcopy(case)
        elif path == '/api/report-subscriptions' and request.method == 'GET':
            # 套件页与编辑器拉取报告推送订阅；夹具默认无订阅。
            body = {'items': [], 'deliveries': [], 'smtp': {}, 'onResultLabels': {}}
        elif path == '/api/suites' and request.method == 'POST':
            payload = request.post_data_json
            self.suite_saves.append(payload)
            body = dict(payload, id='su-new', createdAt='2027-01-01T03:00:00Z')
            self.data['suites'].append(body)
        elif path.startswith('/api/') or request.method not in ('GET', 'HEAD'):
            self.unexpected.append(request.method + ' ' + path)
            route.abort()
            return
        if body is None:
            route.continue_()
        else:
            route.fulfill(status=status, content_type='application/json', body=json.dumps(body))

    def go(self, path):
        self.page.goto(self.base + path)
        expect(self.main.locator('h1')).to_be_visible()

    def test_cases_filtered_counts_and_recovery(self):
        self.go('/cases?q=absent&system=s1')
        expect(self.main.get_by_text('筛选内 0 个可自动执行 · 全库 3 个用例')).to_be_visible()
        expect(self.main.get_by_role('heading', name='没有匹配的用例')).to_be_visible()
        expect(self.main.locator('.empty').get_by_role('link', name='导入测试资产')).to_have_count(0)
        self.main.get_by_role('button', name='清除筛选', exact=True).click()
        expect(self.main.locator('tbody tr')).to_have_count(3)
        self.assertEqual(urlparse(self.page.url).query, '')
        self.main.get_by_label('所属系统', exact=False).select_option('s1')
        expect(self.main.get_by_text('筛选内 1 个可自动执行 · 全库 3 个用例')).to_be_visible()

    def test_cases_real_empty_library(self):
        self.data['cases'] = []
        self.go('/cases')
        expect(self.main.get_by_role('heading', name='用例库尚为空')).to_be_visible()
        expect(self.main.locator('.empty').get_by_role('link', name='导入测试资产')).to_be_visible()

    def test_cases_domain_context(self):
        self.go('/cases')
        labels = self.main.get_by_label('所属域', exact=False).locator('option').all_text_contents()
        self.assertIn('订单系统 / 核心域', labels)
        self.assertIn('支付系统 / 核心域', labels)

    def test_last_run_error_and_retry(self):
        self.last_failed = True
        self.go('/cases')
        expect(self.main.get_by_role('alert')).to_contain_text('最近执行加载失败')
        expect(self.main.locator('tbody').get_by_text('未执行', exact=True)).to_have_count(0)
        self.last_failed = False
        self.main.get_by_role('button', name='重试最近执行').click()
        expect(self.main.locator('tbody tr').first.get_by_text('执行中', exact=True)).to_be_attached()
        expect(self.main.get_by_role('alert')).to_have_count(0)

    def test_last_run_refreshes_on_status_not_just_total(self):
        self.go('/cases')
        expect(self.main.locator('tbody tr').first.get_by_text('执行中', exact=True)).to_be_attached()
        before = self.last_requests
        self.last_status = 'passed'
        self.data['runs'][0]['status'] = 'passed'
        self.data['runs'][0]['finishedAt'] = '2026-01-01T00:01:00Z'
        # Total and active counts intentionally unchanged: the status itself must invalidate.
        self.page.get_by_role('button', name='刷新工作区数据', exact=True).click()
        expect(self.main.locator('tbody tr').first.get_by_text('通过', exact=True)).to_be_attached()
        self.assertGreater(self.last_requests, before)

    def test_case_stability_flaky_tag_and_side_panel(self):
        self.stability_items['c1'] = dict(executions=4, passed=2, failed=2, passRate=0.5, flips=3, flaky=True,
                                          recent=['passed', 'failed', 'passed', 'failed'], lastStatus='passed', lastRunId='r1')
        self.go('/cases')
        rows = self.main.locator('tbody tr')
        expect(rows.first.get_by_text('不稳定 · 失败先复跑', exact=True)).to_be_visible()
        # 未标记 flaky 的用例行不出现该标签。
        expect(rows.nth(2).get_by_text('不稳定 · 失败先复跑', exact=True)).to_have_count(0)
        rows.first.get_by_role('button', name='订单查询成功', exact=True).click()
        side = self.main.locator('.md-side')
        expect(side.get_by_text('执行稳定性', exact=True)).to_be_visible()
        expect(side.get_by_text('疑似不稳定（flaky）用例', exact=False)).to_be_visible()
        expect(side.get_by_text('最新 → 更早', exact=True)).to_be_visible()

    def test_case_stability_window_switch_and_empty_window(self):
        self.stability_items['c1'] = dict(executions=4, passed=2, failed=2, passRate=0.5, flips=3, flaky=True,
                                          recent=['passed', 'failed', 'passed', 'failed'], lastStatus='passed', lastRunId='r1')
        self.stability_window_runs = 2
        self.stability_window_items = {'c1': dict(executions=2, passed=1, failed=1, passRate=0.5, flips=1, flaky=False,
                                                  recent=['passed', 'failed'], lastStatus='passed', lastRunId='r9')}
        self.go('/cases')
        rows = self.main.locator('tbody tr')
        expect(rows.first.get_by_text('不稳定 · 失败先复跑', exact=True)).to_be_visible()
        rows.first.get_by_role('button', name='订单查询成功', exact=True).click()
        side = self.main.locator('.md-side')
        window = side.get_by_role('combobox', name='统计窗口', exact=True)
        expect(window).to_have_value('recent')
        window.select_option('7d')
        expect(side.get_by_text('近 7 天窗口 · 覆盖 2 次已完成执行。', exact=True)).to_be_visible()
        expect(side.get_by_text('最近 2 次执行', exact=False)).to_be_visible()
        self.assertIn('days=7', self.stability_queries)
        # 空窗口：全局提示 + 该用例无画像提示，列表 flaky 标签跟随窗口消失。
        self.stability_window_runs = 0
        self.stability_window_items = {}
        window.select_option('30d')
        expect(side.get_by_text('近 30 天内没有已完成执行，换个窗口或先跑一轮回归。', exact=True)).to_be_visible()
        expect(side.get_by_text('统计窗口内没有该用例的已完成执行，换个窗口或先跑一轮回归。', exact=True)).to_be_visible()
        expect(rows.first.get_by_text('不稳定 · 失败先复跑', exact=True)).to_have_count(0)
        self.assertIn('days=30', self.stability_queries)
        window.select_option('recent')
        expect(side.get_by_text('最近 4 次执行', exact=False)).to_be_visible()
        expect(side.get_by_text('近 7 天窗口', exact=False)).to_have_count(0)
        self.assertEqual(self.stability_queries[-1], 'limit=10')

    def test_case_stability_retry_pass_unified_signal(self):
        # G4-4：执行内重试后通过（retryPasses）与跨执行翻转统一口径——
        # flips=0 也标 flaky，列表标签与侧栏摘要都解释重试通过来源。
        self.stability_items['c1'] = dict(executions=2, passed=2, failed=0, passRate=1.0, flips=0, flaky=True,
                                          retryPasses=1, recent=['passed', 'passed'], lastStatus='passed', lastRunId='r1')
        self.go('/cases')
        rows = self.main.locator('tbody tr')
        expect(rows.first.get_by_text('不稳定 · 失败先复跑', exact=True)).to_be_visible()
        rows.first.get_by_role('button', name='订单查询成功', exact=True).click()
        side = self.main.locator('.md-side')
        expect(side.get_by_text('另有 1 次执行内重试后才通过（结果带 flaky 标记），与跨执行切换同口径计入不稳定判定。',
                                exact=False)).to_be_visible()
        expect(side.get_by_text('疑似不稳定（flaky）用例', exact=False)).to_be_visible()

    def _suite_fixture(self):
        for case, tags, owner in ((self.data['cases'][0], ['冒烟'], 'zhang'),
                                  (self.data['cases'][1], ['回归'], 'li')):
            case['tags'] = tags
            case['owner'] = owner
        self.data['environments'] = [dict(id='e1', name='订单环境', systemId='s1', baseUrl='http://orders.test',
                                          variables={}, secretKeys=[], changeLog=[])]

    def test_suite_dynamic_selection_create_and_preview(self):
        # G3-1：动态筛选集——按标签圈定用例，实时预览命中数，纯规则即可创建套件。
        self._suite_fixture()
        self.go('/suites')
        self.main.get_by_role('button', name='新建套件', exact=True).first.click()
        modal = self.page.get_by_role('dialog')
        modal.get_by_label('套件名称', exact=False).fill('冒烟动态集')
        modal.get_by_label('归属系统', exact=False).select_option('s1')
        modal.get_by_label('执行环境', exact=False).select_option('e1')
        modal.get_by_label('开启动态筛选', exact=False).check()
        expect(modal.get_by_text('尚未设置条件：至少选择标签、责任人、优先级或能力模块之一。', exact=True)).to_be_visible()
        # 开启但没有任何条件：前端拦截，不发请求。
        modal.get_by_role('button', name='创建套件', exact=True).click()
        expect(modal.get_by_role('alert')).to_contain_text('未设置任何条件')
        self.assertEqual(self.suite_saves, [])
        modal.get_by_role('group', name='标签（任一命中）').get_by_label('冒烟', exact=True).check()
        expect(modal.get_by_text('当前命中 1 条用例：订单查询成功', exact=True)).to_be_visible()
        modal.get_by_role('button', name='创建套件', exact=True).click()
        expect(self.page.get_by_role('dialog')).to_have_count(0)
        self.assertEqual(len(self.suite_saves), 1)
        saved = self.suite_saves[0]
        self.assertEqual(saved['caseIds'], [])
        self.assertEqual(saved['selection'], dict(enabled=True, tags=['冒烟'], owner='', priorities=[], moduleIds=[]))
        row = self.main.locator('tbody tr').first
        expect(row.get_by_text('动态筛选', exact=True)).to_be_visible()
        expect(row.get_by_text('当前命中 1 条', exact=False)).to_be_visible()
        expect(row.get_by_text('标签含 冒烟', exact=True)).to_be_visible()

    def test_suite_dynamic_selection_zero_match_blocked(self):
        # 有条件但零命中且无固定内容：前端给出中文原因并拦截保存。
        self._suite_fixture()
        self.go('/suites')
        self.main.get_by_role('button', name='新建套件', exact=True).first.click()
        modal = self.page.get_by_role('dialog')
        modal.get_by_label('套件名称', exact=False).fill('零命中集')
        modal.get_by_label('执行环境', exact=False).select_option('e1')
        modal.get_by_label('开启动态筛选', exact=False).check()
        modal.locator('select:has(option[value="zhang"])').select_option('zhang')
        modal.get_by_role('group', name='优先级').get_by_label('P2', exact=True).check()
        expect(modal.get_by_text('当前命中 0 条用例，请调整条件', exact=True)).to_be_visible()
        modal.get_by_role('button', name='创建套件', exact=True).click()
        expect(modal.get_by_role('alert')).to_contain_text('没有命中任何用例')
        self.assertEqual(self.suite_saves, [])

        self.data['environments'] = [dict(id='e1', name='订单环境', systemId='s1', baseUrl='http://orders.test',
                                          variables={}, secretKeys=[], changeLog=[])]
        self.go('/environments')
        self.main.get_by_role('button', name='订单环境', exact=True).click()
        side = self.main.locator('.md-side')
        expect(side.get_by_text('已配置基础地址 · 连通性未验证', exact=True)).to_be_visible()
        side.get_by_role('button', name='测试连接', exact=True).click()
        expect(side.get_by_text('连通性已验证 · HTTP 200', exact=True)).to_be_visible()
        expect(side.get_by_text('连通性正常：HTTP 200', exact=False)).to_be_visible()
        self.assertEqual(len(self.probes), 1)

    def test_regression_preflight_gates_unreachable_env_until_acknowledged(self):
        self.data['environments'] = [dict(id='e1', name='订单环境', systemId='s1', baseUrl='http://orders.test',
                                          variables={}, secretKeys=[], changeLog=[])]
        self.probe_ok = False
        self.go('/regression?case=c1')
        self.main.get_by_role('button', name='下一步', exact=True).click()
        self.main.get_by_role('combobox', name='执行环境 *').select_option('e1')
        expect(self.main.get_by_text('无法连通目标地址（ConnectError）', exact=False)).to_be_visible()
        submit = self.main.get_by_role('button', name='创建并开始执行', exact=True)
        expect(submit).to_be_disabled()
        self.assertEqual(len(self.runs_created), 0)
        self.main.get_by_label('我已知晓环境不可达，仍要创建执行（结果可能全部失败）').check()
        expect(submit).to_be_enabled()
        submit.click()
        self.assertEqual(len(self.runs_created), 1)
        self.assertEqual(len(self.probes), 1)

    def test_quick_run_preflight_pass_allows_submit(self):
        self.data['environments'] = [dict(id='e1', name='订单环境', systemId='s1', baseUrl='http://orders.test',
                                          variables={}, secretKeys=[], changeLog=[])]
        self.go('/cases')
        self.main.locator('tbody tr').first.get_by_role('button', name='快速执行 订单查询成功').click()
        modal = self.page.get_by_role('dialog')
        modal.get_by_role('combobox', name='执行环境 *').select_option('e1')
        expect(modal.get_by_text('连通性预检通过：HTTP 200', exact=False)).to_be_visible()
        submit = modal.get_by_role('button', name='开始执行', exact=True)
        expect(submit).to_be_enabled()
        submit.click()
        self.assertEqual(len(self.runs_created), 1)
        self.assertEqual(len(self.probes), 1)

    def test_environment_batch_probe_and_connectivity_column(self):
        self.data['environments'] = [
            dict(id='e1', name='订单环境', systemId='s1', baseUrl='http://orders.test',
                 variables={}, secretKeys=[], changeLog=[]),
            dict(id='e2', name='支付环境', systemId='s2', baseUrl='http://pay.test',
                 variables={}, secretKeys=[], changeLog=[]),
            dict(id='e3', name='无址环境', systemId='s1', baseUrl='',
                 variables={}, secretKeys=[], changeLog=[]),
        ]
        self.go('/environments')
        expect(self.main.get_by_role('columnheader', name='连通性', exact=True).first).to_be_visible()
        expect(self.main.get_by_text('未测试', exact=True).first).to_be_visible()
        self.main.get_by_role('button', name='测试全部连通性', exact=True).click()
        expect(self.main.get_by_text('可达 · HTTP 200', exact=True).first).to_be_visible()
        expect(self.main.get_by_text('无基础地址', exact=True).first).to_be_visible()
        self.assertEqual(len(self.probes), 2)
        expect(self.page.get_by_text('批量连通性测试完成：可达 2 · 不可达 0（共 2 个环境）', exact=True)).to_be_visible()

    def _failed_run_with_snapshot(self, snapshot_base_url):
        self.data['runs'][0] = dict(
            id='r1', name='夹具执行', status='failed', environmentId='e1',
            createdAt='2026-01-01T00:00:00Z', finishedAt='2026-01-01T00:01:00Z',
            caseIds=['c1'], scenarioIds=[], logs=[],
            stats=dict(total=1, passed=0, failed=1, blocked=0),
            results=[dict(id='res1', caseId='c1', name='订单查询成功', status='failed',
                          durationMs=5, assertions=[], logs=[], error='无法连通目标地址')],
            retryEnvironment=dict(baseUrl=snapshot_base_url))

    def test_retry_preflight_gates_unreachable_snapshot_until_acknowledged(self):
        self.data['environments'] = [dict(id='e1', name='订单环境', systemId='s1', baseUrl='http://current.test',
                                          variables={}, secretKeys=[], changeLog=[])]
        self._failed_run_with_snapshot('http://snapshot.test')
        self.probe_ok = False
        self.go('/runs/r1')
        self.main.get_by_role('button', name='按原快照重试失败项', exact=True).click()
        modal = self.page.get_by_role('dialog')
        expect(modal.get_by_text('预检目标（原快照地址）：http://snapshot.test', exact=False)).to_be_visible()
        expect(modal.get_by_text('当前环境配置为 http://current.test，重试不会使用它', exact=False)).to_be_visible()
        expect(modal.get_by_text('无法连通目标地址（ConnectError）', exact=False)).to_be_visible()
        submit = modal.get_by_role('button', name='按原快照重试失败项', exact=True)
        expect(submit).to_be_disabled()
        self.assertEqual(len(self.retries_created), 0)
        modal.get_by_label('我已知晓环境不可达，仍要创建执行（结果可能全部失败）').check()
        expect(submit).to_be_enabled()
        submit.click()
        self.assertEqual(len(self.retries_created), 1)
        # 预检对准快照地址，且覆盖探测不写回环境记录摘要。
        self.assertEqual(self.probes[-1], ('/api/environments/e1/probe', {'baseUrl': 'http://snapshot.test'}))
        self.assertNotIn('probe', self.data['environments'][0])

    def test_retry_preflight_pass_allows_retry_without_persisting(self):
        self.data['environments'] = [dict(id='e1', name='订单环境', systemId='s1', baseUrl='http://orders.test',
                                          variables={}, secretKeys=[], changeLog=[])]
        self._failed_run_with_snapshot('http://orders.test')
        self.go('/runs/r1')
        self.main.get_by_role('button', name='按原快照重试失败项', exact=True).click()
        modal = self.page.get_by_role('dialog')
        expect(modal.get_by_text('连通性预检通过：HTTP 200', exact=False)).to_be_visible()
        submit = modal.get_by_role('button', name='按原快照重试失败项', exact=True)
        expect(submit).to_be_enabled()
        submit.click()
        self.assertEqual(len(self.retries_created), 1)
        self.assertEqual(self.probes[-1][1], {'baseUrl': 'http://orders.test'})
        self.assertNotIn('probe', self.data['environments'][0])

    def test_retry_without_env_record_skips_preflight_with_note(self):
        self._failed_run_with_snapshot('http://snapshot.test')
        self.go('/runs/r1')
        self.main.get_by_role('button', name='按原快照重试失败项', exact=True).click()
        modal = self.page.get_by_role('dialog')
        expect(modal.get_by_text('原环境记录已删除，无法预检连通性', exact=False)).to_be_visible()
        submit = modal.get_by_role('button', name='按原快照重试失败项', exact=True)
        expect(submit).to_be_enabled()
        self.assertEqual(len(self.probes), 0)
        submit.click()
        self.assertEqual(len(self.retries_created), 1)

    def test_run_diff_assertion_changes_collapsed_then_expand(self):
        self._failed_run_with_snapshot('http://orders.test')
        self.diff_body = {
            'target': dict(id='r1', name='夹具执行', status='failed', finishedAt='2026-01-01T00:01:00Z'),
            'base': dict(id='r0', name='基线执行', status='passed', finishedAt='2025-12-31T00:01:00Z'),
            'newlyFailed': [dict(caseId='c1', name='订单查询成功', baseStatus='passed', targetStatus='failed',
                                 error='期望 200，实际 500',
                                 assertionChanges=[
                                     dict(kind='flipped', name='status', expected=200,
                                          basePassed=True, targetPassed=False, message='期望 200，实际 500'),
                                     dict(kind='added', name='json: code', expected=0,
                                          basePassed=None, targetPassed=False, message='期望 0，实际 500')])],
            'newlyPassed': [dict(caseId='c3', name='支付查询成功', baseStatus='failed', targetStatus='passed',
                                 assertionChanges=[dict(kind='flipped', name='status', expected=200,
                                                        basePassed=False, targetPassed=True, message=None)])],
            'stillFailed': [], 'added': [], 'removed': [], 'comparedCases': 2, 'note': None}
        self.go('/runs/r1')
        self.main.get_by_text('回归差异 · 与上一次执行对比', exact=True).click()
        expect(self.main.get_by_text('断言变化 2', exact=True)).to_be_visible()
        expect(self.main.get_by_text('断言变化 1', exact=True)).to_be_visible()
        # 默认收起：断言明细不可见，点击 summary 才展开。
        expect(self.main.get_by_text('status：通过 → 失败', exact=True)).not_to_be_visible()
        self.main.get_by_text('断言变化 2', exact=True).click()
        expect(self.main.get_by_text('status：通过 → 失败', exact=True)).to_be_visible()
        expect(self.main.get_by_text('json: code：新增断言 · 失败', exact=True)).to_be_visible()
        expect(self.main.get_by_text('期望 200，实际 500', exact=True).first).to_be_visible()
        self.main.get_by_text('断言变化 1', exact=True).click()
        expect(self.main.get_by_text('status：失败 → 通过', exact=True)).to_be_visible()

    def test_gate_history_page_lists_filters_and_details(self):
        self.go('/ci/gate')
        expect(self.main.get_by_role('heading', name='门禁记录', exact=True)).to_be_visible()
        rows = self.main.locator('tbody tr')
        expect(rows).to_have_count(2)
        expect(rows.first.get_by_text('main...feature/order', exact=True)).to_be_visible()
        expect(rows.first.get_by_text('拦截', exact=True)).to_be_visible()
        expect(rows.first.get_by_text('失败 · 通过 0 / 失败 1 / 共 1', exact=True)).to_be_visible()
        expect(rows.nth(1).get_by_text('放行', exact=True)).to_be_visible()
        expect(rows.nth(1).get_by_text('未创建执行', exact=True)).to_be_visible()
        # 结论筛选：只看拦截。
        self.main.get_by_role('combobox', name='结论').select_option('fail')
        expect(rows).to_have_count(1)
        self.main.get_by_role('button', name='清除筛选', exact=True).click()
        expect(rows).to_have_count(2)
        # 关键词按变更文件命中。
        self.main.get_by_role('textbox', name='搜索').fill('orders/app.py')
        expect(rows).to_have_count(1)
        self.main.get_by_role('button', name='清除筛选', exact=True).click()
        # 行点击 → 右侧详情：结论原因、命中能力、执行入口与变更文件。
        rows.first.get_by_role('button', name='main...feature/order', exact=True).click()
        side = self.main.locator('.md-side')
        expect(side.get_by_text('存在失败用例', exact=True)).to_be_visible()
        expect(side.get_by_role('link', name='查看执行详情与失败定位')).to_have_attribute('href', '/runs/r1')
        expect(side.get_by_role('link', name='订单查询成功', exact=True)).to_be_visible()
        expect(side.get_by_text('orders/app.py', exact=True).first).to_be_visible()
        self.assertIn('limit=100', self.gate_requests[0])

    def test_gate_history_empty_and_load_failure_recovery(self):
        self.gate_items = []
        self.go('/ci/gate')
        expect(self.main.get_by_role('heading', name='还没有门禁记录')).to_be_visible()
        self.gates_failed = True
        self.main.get_by_role('button', name='刷新', exact=True).click()
        expect(self.main.get_by_text('门禁记录加载失败：夹具暂不可用', exact=False)).to_be_visible()
        self.gates_failed = False
        self.gate_items = [dict(id='g3', createdAt='2027-01-01T03:00:00Z', repoPath=None,
                                range='调用方提供的变更文件', changedFiles=['a.py'], matchedModules=[],
                                dependentModules=[], caseIds=[], quarantinedCaseIds=[], environmentId=None,
                                runId=None, batchNo=None, decision='pass', reason='no-changes',
                                message='变更范围内没有文件改动，门禁放行。', runStatus=None, stats={})]
        self.main.get_by_role('button', name='重试', exact=True).click()
        expect(self.main.locator('tbody tr')).to_have_count(1)
        expect(self.main.get_by_text('范围内没有文件改动', exact=True)).to_be_visible()

    def test_gate_history_release_scope_column_filter_and_details(self):
        # G6-4：发布全量卡点记录与 PR 变更记录同页展示；类型列 / 筛选 / 详情口径区分。
        self.gate_items = [
            dict(id='g-rel', createdAt='2027-01-01T04:00:00Z', scope='release', repoPath=None,
                 range='发布全量 · 全部在用系统', changedFiles=[], matchedModules=[], dependentModules=[],
                 caseIds=['c1', 'c2'], quarantinedCaseIds=['c3'], environmentId='e1',
                 runId='r1', batchNo='REL-20270101-040000', decision='fail', reason='failed',
                 message='全量用例未全部通过，门禁拦截；请查看执行详情定位失败用例。',
                 runStatus='failed', finishedAt='2027-01-01T04:01:00Z',
                 stats=dict(total=2, passed=1, failed=1, blocked=0)),
            dict(id='g-rel-empty', createdAt='2027-01-01T03:30:00Z', scope='release', repoPath=None,
                 range='发布全量 · 归档系统', changedFiles=[], matchedModules=[], dependentModules=[],
                 caseIds=[], quarantinedCaseIds=[], environmentId=None,
                 runId=None, batchNo=None, decision='pass', reason='no-executable-cases',
                 message='范围内没有可自动执行的用例，发布卡点未执行即放行；请先补齐自动化用例再依赖该卡点。',
                 runStatus=None, stats={}),
        ] + self.gate_items
        self.go('/ci/gate')
        rows = self.main.locator('tbody tr')
        expect(rows).to_have_count(4)
        # 类型列：release 徽标 + 范围副标题；旧记录（无 scope）按 PR 变更展示。
        expect(rows.first.get_by_text('发布全量', exact=True)).to_be_visible()
        expect(rows.first.get_by_text('发布前全量回归', exact=True)).to_be_visible()
        expect(rows.nth(2).get_by_text('PR 变更', exact=True)).to_be_visible()
        expect(rows.nth(2).get_by_text('/srv/orders', exact=True)).to_be_visible()
        # 类型筛选：只看发布全量。
        self.main.get_by_role('combobox', name='类型').select_option('release')
        expect(rows).to_have_count(2)
        expect(rows.nth(1).get_by_text('范围内无可自动执行用例', exact=True)).to_be_visible()
        self.main.get_by_role('button', name='清除筛选', exact=True).click()
        expect(rows).to_have_count(4)
        # release 详情：结论带类型徽标；隐藏命中能力与变更文件 Panel；用例清单标题为「全量用例」。
        rows.first.get_by_role('button', name='发布全量 · 全部在用系统', exact=True).click()
        side = self.main.locator('.md-side')
        expect(side.get_by_text('发布全量', exact=True).first).to_be_visible()
        expect(side.get_by_text('存在失败用例', exact=True)).to_be_visible()
        expect(side.get_by_role('heading', name='全量用例 · 2', exact=True)).to_be_visible()
        expect(side.get_by_role('heading', name='命中能力 · 0', exact=True)).not_to_be_visible()
        expect(side.get_by_role('heading', name='变更文件 · 0', exact=True)).not_to_be_visible()
        expect(side.get_by_text('已隔离（flaky）未纳入：支付查询成功', exact=False)).to_be_visible()
        expect(side.get_by_role('link', name='查看执行详情与失败定位')).to_have_attribute('href', '/runs/r1')
        # 空范围 release 详情：全量用例 0 条 + 空态文案。
        rows.nth(1).get_by_role('button', name='发布全量 · 归档系统', exact=True).click()
        expect(side.get_by_role('heading', name='全量用例 · 0', exact=True)).to_be_visible()
        expect(side.get_by_text('范围内没有可自动执行的用例。', exact=True)).to_be_visible()
        # change 详情仍保留命中能力与变更文件 Panel。
        rows.nth(2).get_by_role('button', name='main...feature/order', exact=True).click()
        expect(side.get_by_role('heading', name='命中能力 · 1', exact=True)).to_be_visible()
        expect(side.get_by_role('heading', name='变更文件 · 1', exact=True)).to_be_visible()
        expect(side.get_by_role('heading', name='受影响用例 · 1', exact=True)).to_be_visible()

    def test_coverage_scenario_panel_steps_filters_and_recovery(self):
        self.go('/coverage?view=all')
        panel = self.main.locator('section.panel').filter(has=self.page.get_by_role('heading', name='场景 / 流程覆盖'))
        expect(panel.get_by_text('3 个场景 · 窗口执行 1 · 最近通过 0 · 从未执行 2 · 未执行步骤 3', exact=False)).to_be_visible()
        rows = panel.locator('tbody tr')
        # 缺口优先排序：从未执行 → 最近失败；失败行带执行计数与步骤摘要。
        expect(rows).to_have_count(3)
        expect(rows.nth(2).get_by_role('link', name='订单回归', exact=True)).to_be_visible()
        expect(rows.nth(2).get_by_text('执行 1/2 · 最近通过 1 · 未执行 1', exact=False)).to_be_visible()
        expect(rows.nth(0).get_by_text('从未执行', exact=True)).to_be_visible()
        expect(rows.nth(2).get_by_text('窗口未执行', exact=True)).to_have_count(0)
        # 逐步明细：已执行步骤带状态徽标，未执行步骤明确标记（G5-5）。
        rows.nth(2).locator('summary').get_by_text('逐步明细', exact=True).click()
        detail = rows.nth(2).locator('.details-content')
        expect(detail.get_by_role('link', name='订单查询成功', exact=True)).to_be_visible()
        expect(detail.get_by_text('执行 2 · 通过 2 / 失败 0 / 阻塞 0 / 跳过 0', exact=True)).to_be_visible()
        expect(detail.get_by_text('未执行', exact=True)).to_be_visible()
        expect(rows.nth(2).get_by_role('link', name='查看场景', exact=True)).to_have_attribute('href', '/scenarios/sc1')
        # 系统筛选透传到场景覆盖接口。
        self.main.get_by_label('所属系统', exact=False).select_option('s1')
        expect(self.main.locator('h1')).to_be_visible()
        self.assertTrue(any('systemId=s1' in q for q in self.scenario_cov_queries), self.scenario_cov_queries)
        # 加载失败给出行内告警而非整页崩溃。
        self.scenario_cov_failed = True
        self.go('/coverage?view=all')
        expect(self.main.get_by_text('场景覆盖统计加载失败：夹具暂不可用', exact=False)).to_be_visible()

    def test_coverage_probe_panel_verdict_quarantine_and_create(self):
        # G4-1：主动复跑探测面板——结论徽标 / 样本摘要 / 逐轮明细 / 隔离与解除 / 新建并发起。
        self.data['environments'] = [dict(id='e1', name='订单环境', systemId='s1', baseUrl='http://orders.test',
                                          variables={}, secretKeys=[], changeLog=[])]
        probe = dict(id='fp1', name='下单偶发超时探测', caseId='c1', environmentId='e1', rounds=3,
                     createdAt='2027-01-01T04:00:00Z', updatedAt='2027-01-01T04:00:00Z')
        self.flaky_probes = [probe]
        self.data['flakyProbes'] = [copy.deepcopy(probe)]
        self.probe_reports['fp1'] = {
            'probeId': 'fp1', 'name': probe['name'], 'caseId': 'c1', 'environmentId': 'e1',
            'roundsPlanned': 3, 'roundsFinished': 3, 'pendingRounds': 0,
            'samples': 3, 'passed': 2, 'failed': 1, 'blocked': 0, 'skipped': 0, 'passRate': 0.6667,
            'verdict': 'flaky', 'message': '同样输入反复横跳：建议隔离并排查偶发成因（超时 / 数据冲突 / 并发竞争）。',
            'rounds': [
                {'runId': 'r1', 'status': 'passed', 'finishedAt': '2027-01-01T04:01:00Z', 'outcome': 'passed', 'samples': 1},
                {'runId': 'r-p2', 'status': 'failed', 'finishedAt': '2027-01-01T04:02:00Z', 'outcome': 'failed', 'samples': 1},
                {'runId': 'r-p3', 'status': 'passed', 'finishedAt': '2027-01-01T04:03:00Z', 'outcome': 'passed', 'samples': 1}]}
        self.go('/coverage?view=all')
        panel = self.main.locator('section.panel').filter(has=self.page.get_by_role('heading', name='主动复跑探测'))
        rows = panel.locator('tbody tr')
        expect(rows).to_have_count(1)
        expect(rows.first.get_by_role('link', name='订单查询成功', exact=True)).to_have_attribute('href', '/cases/c1')
        expect(rows.first.get_by_text('订单环境', exact=True)).to_be_visible()
        expect(rows.first.get_by_text('3/3', exact=True)).to_be_visible()
        expect(rows.first.get_by_text('不稳定 · 建议隔离', exact=True)).to_be_visible()
        expect(rows.first.get_by_text('样本 3 · 通过 2 / 失败 1 · 3/3 轮完成 · 通过率 67%', exact=False)).to_be_visible()
        # 逐轮明细：每轮状态徽标 + 执行链接。
        rows.first.locator('summary').get_by_text('逐轮明细', exact=True).click()
        detail = rows.first.locator('.details-content')
        expect(detail.get_by_text('第 2 轮', exact=True)).to_be_visible()
        expect(detail.get_by_role('link', name='查看执行', exact=True).first).to_have_attribute('href', '/runs/r1')
        # flaky 且未隔离：出现「隔离用例」；点击后带 note 调 quarantine，行内出现已隔离标记与解除按钮。
        rows.first.get_by_role('button', name='隔离用例', exact=True).click()
        expect(rows.first.get_by_text('已隔离', exact=True)).to_be_visible()
        expect(rows.first.get_by_role('button', name='解除隔离', exact=True)).to_be_visible()
        expect(rows.first.get_by_role('button', name='隔离用例', exact=True)).to_have_count(0)
        self.assertEqual(self.quarantine_requests,
                         [('c1', {'quarantined': True, 'note': '复跑探测判定 flaky（下单偶发超时探测）'})])
        rows.first.get_by_role('button', name='解除隔离', exact=True).click()
        expect(rows.first.get_by_role('button', name='隔离用例', exact=True)).to_be_visible()
        self.assertEqual(self.quarantine_requests[-1], ('c1', {'quarantined': False}))
        # 再跑一轮：POST run 后给出通知。
        rows.first.get_by_role('button', name='再跑一轮', exact=True).click()
        expect(self.page.get_by_text('已发起 3 轮复跑：下单偶发超时探测', exact=True)).to_be_visible()
        self.assertEqual(self.probe_starts, ['fp1'])
        # 新建探测：只列可自动执行用例；选用例自动填名；创建后立即发起。
        panel.get_by_role('button', name='新建探测', exact=True).click()
        modal = self.page.get_by_role('dialog')
        case_select = modal.get_by_role('combobox', name='用例 只列可自动执行的用例；手工与待校准骨架不可探测', exact=True)
        expect(case_select).to_be_visible()
        options = case_select.locator('option').all_text_contents()
        self.assertIn('订单查询成功（订单系统）', options)
        self.assertNotIn('订单不存在（订单系统）', options)
        case_select.select_option('c3')
        expect(modal.get_by_label('探测名称', exact=False)).to_have_value('复跑探测 · 支付查询成功')
        # 跨系统环境被过滤：c3 属 s2，只剩共享环境可选——夹具无共享环境时下拉只有占位。
        env_select = modal.get_by_role('combobox', name='执行环境 环境归属系统须与用例一致（共享环境不限）', exact=True)
        env_options = env_select.locator('option').all_text_contents()
        self.assertNotIn('订单环境', env_options)
        case_select.select_option('c1')
        # 名称已自动填过（支付），改回 c1 不会重写——手动改成对应名称再创建。
        modal.get_by_label('探测名称', exact=False).fill('复跑探测 · 订单查询成功')
        env_select.select_option('e1')
        modal.get_by_role('spinbutton', name='复跑轮次 2–20 轮，每轮一个独立执行任务（不重试）；数据驱动用例每轮按组展开', exact=True).fill('1')
        modal.get_by_role('button', name='创建并发起', exact=True).click()
        expect(modal.get_by_text('轮次必须是 2–20 的整数。', exact=True)).to_be_visible()
        modal.get_by_role('spinbutton', name='复跑轮次 2–20 轮，每轮一个独立执行任务（不重试）；数据驱动用例每轮按组展开', exact=True).fill('4')
        modal.get_by_role('button', name='创建并发起', exact=True).click()
        expect(self.page.get_by_role('dialog')).to_have_count(0)
        expect(self.page.get_by_text('已发起 4 轮复跑：复跑探测 · 订单查询成功', exact=True)).to_be_visible()
        self.assertEqual(self.probe_starts, ['fp1', 'fp-new'])
        expect(rows).to_have_count(2)
        # 删除探测：原生 confirm 接受后行消失。
        self.page.on('dialog', lambda dialog: dialog.accept())
        rows.first.get_by_role('button', name='删除', exact=True).click()
        expect(rows).to_have_count(1)
        # 报告加载失败给出行内告警而非整页崩溃。
        self.probe_report_failed = True
        self.go('/coverage?view=all')
        expect(self.main.get_by_text('探测报告加载失败：夹具暂不可用', exact=False)).to_be_visible()

    def test_cases_progressive_columns_and_actions(self):
        self.go('/cases')
        expect(self.main.get_by_role('columnheader', name='执行方式', exact=True)).not_to_be_visible()
        self.main.get_by_role('button', name='显示更多列').click()
        expect(self.main.get_by_role('columnheader', name='执行方式', exact=True)).to_be_visible()
        row = self.main.locator('tbody tr').first
        expect(row.get_by_role('button', name='编辑用例 订单查询成功')).not_to_be_visible()
        expect(row.get_by_role('button', name='快速执行 订单查询成功')).to_be_visible()
        row.locator('summary').get_by_text('更多操作', exact=True).click()
        expect(row.get_by_role('button', name='编辑用例 订单查询成功')).to_be_visible()

    def test_case_detail_back_history_and_secondary_actions(self):
        self.go('/cases?system=s1&priority=P0')
        self.main.get_by_role('button', name='订单查询成功', exact=True).click()
        self.main.get_by_role('link', name='完整详情', exact=True).click()
        expect(self.main.get_by_role('link', name='执行用例', exact=True)).to_be_visible()
        expect(self.main.get_by_role('button', name='编辑用例', exact=True)).not_to_be_visible()
        self.main.locator('.page-header summary').click()
        expect(self.main.get_by_role('button', name='编辑用例', exact=True)).to_be_visible()
        self.main.get_by_role('button', name='返回上一页', exact=True).click()
        expect(self.main.locator('tbody tr')).to_have_count(1)
        self.assertEqual(parse_qs(urlparse(self.page.url).query),
                         {'system': ['s1'], 'priority': ['P0'], 'sel': ['c1']})

    def test_duplicate_catalogue_actions_have_system_context(self):
        self.go('/systems')
        expect(self.main.get_by_role('button', name='编辑能力 订单系统 / 查询', exact=True)).to_have_count(1)
        expect(self.main.get_by_role('button', name='编辑能力 支付系统 / 查询', exact=True)).to_have_count(1)
        expect(self.main.get_by_role('button', name='编辑域 订单系统 / 核心域', exact=True)).to_have_count(1)
        expect(self.main.get_by_role('button', name='删除 支付系统 / 核心域', exact=True)).to_have_count(1)

    def test_scenarios_url_filters_recovery_and_history(self):
        self.go('/scenarios?system=s2&priority=P0&q=回归')
        expect(self.main.get_by_role('heading', name='没有匹配的场景')).to_be_visible()
        self.main.get_by_role('button', name='清除筛选', exact=True).click()
        self.main.get_by_label('所属系统', exact=False).select_option('s1')
        self.main.get_by_label('优先级', exact=False).select_option('P0')
        # master-detail 列表：场景名是表格行内的 cell-title 按钮，不再是面板标题按钮。
        expect(self.main.locator('tbody .cell-title')).to_have_text(['订单回归'])
        self.assertEqual(parse_qs(urlparse(self.page.url).query), {'system': ['s1'], 'priority': ['P0']})
        self.main.get_by_role('button', name='订单回归', exact=True).click()
        expect(self.main.locator('.md-side')).to_have_attribute('aria-label', '订单回归')
        self.main.get_by_role('link', name='完整详情', exact=True).click()
        self.main.get_by_role('button', name='返回上一页', exact=True).click()
        expect(self.main.get_by_label('所属系统', exact=False)).to_have_value('s1')
        expect(self.main.get_by_label('优先级', exact=False)).to_have_value('P0')

    def test_scenario_step_names_and_nonempty_advanced_details(self):
        self.go('/scenarios')
        # 列表行只给步骤数；步骤名在选中后的右栏「步骤最近执行」里逐条展示。
        expect(self.main.locator('tbody tr').filter(has_text='订单回归')).to_contain_text('2 步')
        self.main.get_by_role('button', name='订单回归', exact=True).click()
        side = self.main.locator('.md-side')
        expect(side.get_by_text('1. 订单查询成功', exact=True)).to_be_visible()
        expect(side.get_by_text('2. 订单不存在', exact=True)).to_be_visible()
        side.get_by_role('link', name='完整详情', exact=True).click()
        expect(self.main.locator('pre')).to_have_count(1)
        expect(self.main.locator('pre')).not_to_be_visible()
        self.main.locator('summary').filter(has_text='变量传递').click()
        expect(self.main.locator('pre')).to_contain_text('orderId')
        expect(self.main.locator('pre')).to_be_visible()

    def test_system_search_and_selection_constrain_catalogues(self):
        self.go('/systems')
        self.main.get_by_label('搜索系统', exact=True).fill('订单')
        expect(self.main.locator('#capability-directory tbody tr')).to_have_count(1)
        expect(self.main.locator('#capability-directory tbody')).to_contain_text('订单系统')
        self.main.get_by_label('搜索系统', exact=True).fill('')
        self.main.get_by_label('筛选所属系统', exact=False).select_option('s2')
        expect(self.main.locator('#capability-directory tbody tr')).to_have_count(1)
        expect(self.main.locator('#capability-directory tbody')).to_contain_text('支付系统')
        self.main.get_by_label('搜索系统', exact=True).fill('订单')
        expect(self.main.locator('#capability-directory tbody tr')).to_have_count(1)
        expect(self.main.locator('#capability-directory tbody')).to_contain_text('订单系统')
        self.main.get_by_label('搜索系统', exact=True).fill('not-a-system')
        expect(self.main.locator('#capability-directory tbody tr')).to_have_count(0)

    def test_system_domain_labels_and_case_preset(self):
        self.go('/systems')
        labels = self.main.get_by_label('筛选所属域', exact=False).locator('option').all_text_contents()
        self.assertIn('订单系统 / 核心域', labels)
        self.assertIn('支付系统 / 核心域', labels)
        self.main.get_by_role('button', name='支付系统 / 查询', exact=True).click()
        self.main.get_by_role('link', name='完整详情', exact=True).click()
        self.main.get_by_role('button', name='新建分支用例', exact=True).click()
        dialog = self.page.get_by_role('dialog')
        expect(dialog.get_by_label('所属系统 *', exact=False)).to_have_value('s2')
        expect(dialog.get_by_label('所属能力', exact=False)).to_have_value('m2')
        dialog.get_by_role('button', name='取消', exact=True).click()
        self.main.get_by_role('button', name='返回上一页', exact=True).click()
        expect(self.main.get_by_role('heading', name='系统 · 域 · 能力', exact=True)).to_be_visible()

    def test_impact_default_idle_focus_and_explicit_all(self):
        self.go('/impact')
        # 默认不自动聚焦第一个能力：空闲态 + 空选择，选择结果写进 URL，刷新可恢复。
        expect(self.main.get_by_label('聚焦能力', exact=False)).to_have_value('')
        expect(self.main.get_by_role('heading', name='选择要聚焦的能力', exact=True)).to_be_visible()
        expect(self.main.locator('.relationship')).to_have_count(0)
        self.main.get_by_label('聚焦能力', exact=False).select_option('m1')
        expect(self.main.locator('.relationship')).to_have_count(1)
        self.main.get_by_label('聚焦能力', exact=False).select_option('all')
        expect(self.main.locator('.relationship')).to_have_count(2)
        self.page.reload()
        expect(self.main.locator('.relationship')).to_have_count(2)
        self.go('/impact?module=m2')
        expect(self.main.get_by_label('聚焦能力', exact=False)).to_have_value('m2')
        expect(self.main.locator('.relationship')).to_have_count(1)
        self.go('/impact?module=deleted')
        expect(self.main.get_by_label('聚焦能力', exact=False)).to_have_value('')
        expect(self.main.get_by_role('heading', name='能力不存在', exact=True)).to_be_visible()
        expect(self.main.locator('.relationship')).to_have_count(0)
        expect(self.main.get_by_role('link', name='带这些用例发起回归', exact=True)).to_have_count(0)
        self.main.get_by_role('link', name='显示全部能力', exact=True).click()
        expect(self.main.locator('.relationship')).to_have_count(2)

    def test_import_type_switch_preserves_logic_and_result(self):
        self.go('/import')
        expect(self.main.get_by_role('heading', name='导入测试资产', exact=True)).to_be_visible()
        picker = self.main.get_by_label('资产类型', exact=False)
        expect(self.main.locator('form:visible')).to_have_count(0)
        picker.select_option('postman')
        self.main.get_by_label('或粘贴 Collection JSON *', exact=True).fill(json.dumps({
            'info': {'name': '隔离 Collection'}, 'item': [{'name': '查询', 'request': {'method': 'GET', 'url': 'https://never-request.invalid'}}]}))
        self.main.get_by_label('目标系统 *', exact=False).select_option('s1')
        self.main.get_by_role('button', name='确认映射并导入', exact=True).click()
        expect(self.main.get_by_text('已从真实 Collection 导入 1 个用例。', exact=True)).to_be_visible()
        picker.select_option('json')
        form = self.main.locator('form:visible')
        expect(form).to_have_count(1)
        expect(self.main.get_by_label('或粘贴 Collection JSON *', exact=True)).not_to_be_visible()
        form.get_by_label('导入目标系统', exact=False).select_option('s1')
        form.get_by_label('用例 JSON 内容', exact=True).fill('[{"title":"夹具 JSON"}]')
        form.get_by_role('button', name='导入用例', exact=True).click()
        expect(form.get_by_text('已导入 1 条用例。', exact=True)).to_be_visible()
        picker.select_option('csv')
        expect(form.get_by_role('button', name='下载 CSV 模板')).to_be_visible()
        form.get_by_label('导入目标系统', exact=False).select_option('s2')
        form.get_by_label('用例 CSV 内容', exact=True).fill('标题,类型\n夹具 CSV,MANUAL')
        form.get_by_role('button', name='导入用例', exact=True).click()
        expect(form.get_by_text('已导入 1 条用例。', exact=True)).to_be_visible()
        for kind in ('json', 'csv'):
            picker.select_option(kind)
            expect(form.get_by_text('已导入 1 条用例。', exact=True)).to_be_visible()
            expect(form.get_by_role('button', name='导入用例', exact=True)).to_be_disabled()
        self.assertEqual([p for p, _ in self.imports], ['/api/import/postman', '/api/import/cases', '/api/import/cases'])
        json_import = self.imports[1][1]
        self.assertEqual(set(json_import), {'text', 'systemId'})
        self.assertEqual(json_import['systemId'], 's1')
        # 失焦格式化只调整展示文本；提交的 JSON 必须与原始内容语义等价。
        self.assertEqual(json.loads(json_import['text']), [{'title': '夹具 JSON'}])
        self.assertEqual(self.imports[2][1], {'text': '标题,类型\n夹具 CSV,MANUAL', 'systemId': 's2'})
        self.page.reload()
        expect(self.main.get_by_text('已从真实 Collection 导入 1 个用例。', exact=True)).to_be_visible()

    def prepare_import(self, kind):
        self.main.get_by_label('资产类型', exact=False).select_option(kind)
        form = self.main.locator('form:visible')
        expect(form).to_have_count(1)
        if kind == 'postman':
            collection = {'info': {'name': '内存 Collection'}, 'item': [{'name': '查询', 'request': {
                'method': 'POST', 'url': 'https://never-request.invalid',
                'body': {'mode': 'raw', 'raw': 'collection-body-secret'}}}]}
            environment = {'name': '内存环境', 'values': [{'key': 'token', 'value': 'environment-secret'}]}
            form.get_by_role('textbox', name='或粘贴 Collection JSON *', exact=True).fill(json.dumps(collection))
            form.locator('summary').get_by_text('可选：导入 Postman Environment 变量', exact=True).click()
            form.get_by_role('textbox', name='Environment JSON', exact=True).fill(json.dumps(environment))
            form.get_by_label('目标系统 *', exact=False).select_option('s1')
            form.get_by_label('目标能力（可选）', exact=False).select_option('m1')
            return dict(collection=collection, environment=environment, systemId='s1', moduleId='m1')
        text = '[{"title":"json-draft-secret"}]' if kind == 'json' else '标题,类型\ncsv-draft-secret,MANUAL'
        system = 's1' if kind == 'json' else 's2'
        form.get_by_label('导入目标系统', exact=False).select_option(system)
        form.get_by_role('textbox', name=f'用例 {kind.upper()} 内容', exact=True).fill(text)
        return dict(text=text, systemId=system)

    def assert_import_locked(self):
        expect(self.main.get_by_label('资产类型', exact=False)).to_be_disabled()
        for control in self.main.locator('form:visible').locator('input, textarea, select, button').all():
            expect(control).to_be_disabled()
        example = self.main.get_by_role('button', name='载入商城示例', exact=True)
        if example.count():
            expect(example).to_be_disabled()

    def test_import_drafts_survive_type_round_trips_only_in_memory(self):
        self.go('/import')
        drafts = {kind: self.prepare_import(kind) for kind in ('json', 'csv', 'postman')}
        picker = self.main.get_by_label('资产类型', exact=False)
        form = self.main.locator('form:visible')
        for kind in ('json', 'csv', 'postman', 'csv', 'json'):
            picker.select_option(kind)
            expect(form).to_have_count(1)
            if kind == 'postman':
                collection = form.get_by_role('textbox', name='或粘贴 Collection JSON *', exact=True)
                environment = form.get_by_role('textbox', name='Environment JSON', exact=True)
                # 失焦格式化会重排缩进，比较解析后的值而不是原始文本。
                self.assertEqual(json.loads(collection.input_value()), drafts[kind]['collection'])
                self.assertEqual(json.loads(environment.input_value()), drafts[kind]['environment'])
                expect(form.get_by_label('目标系统 *', exact=False)).to_have_value('s1')
                expect(form.get_by_label('目标能力（可选）', exact=False)).to_have_value('m1')
            else:
                control = form.get_by_role('textbox', name=f'用例 {kind.upper()} 内容', exact=True)
                if kind == 'json':
                    self.assertEqual(json.loads(control.input_value()), json.loads(drafts[kind]['text']))
                else:
                    expect(control).to_have_value(drafts[kind]['text'])
                expect(form.get_by_label('导入目标系统', exact=False)).to_have_value(drafts[kind]['systemId'])
        storage = self.page.evaluate('() => JSON.stringify([Object.entries(sessionStorage), Object.entries(localStorage)])')
        for secret in ('json-draft-secret', 'csv-draft-secret', 'collection-body-secret', 'environment-secret'):
            self.assertNotIn(secret, storage)
        self.page.reload()
        for kind in ('json', 'csv', 'postman'):
            picker.select_option(kind)
            expect(form.locator('textarea').first).to_have_value('')
            expect(form.locator('select').first).to_have_value('')
        self.assertEqual(self.imports, [])

    def test_import_submit_locks_type_and_all_editable_fields(self):
        self.hold_imports = True
        for kind in ('json', 'csv', 'postman'):
            with self.subTest(kind=kind):
                self.go('/import')
                payload = self.prepare_import(kind)
                form = self.main.locator('form:visible')
                submit = form.locator('button[type="submit"]')
                path = '/api/import/postman' if kind == 'postman' else '/api/import/cases'
                with self.page.expect_request(lambda r: urlparse(r.url).path == path and r.method == 'POST'):
                    submit.click()
                expect(submit).to_have_attribute('aria-busy', 'true')
                try:
                    self.assert_import_locked()
                    actual_path, actual_payload = self.imports[-1]
                    self.assertEqual(actual_path, path)
                    if kind == 'json':
                        # 提交文本可能被格式化，但解析后的 JSON 必须与输入完全一致。
                        self.assertEqual(set(actual_payload), set(payload))
                        self.assertEqual(actual_payload['systemId'], payload['systemId'])
                        self.assertEqual(json.loads(actual_payload['text']), json.loads(payload['text']))
                    else:
                        self.assertEqual(actual_payload, payload)
                    self.assertEqual(len(self.imports), ('json', 'csv', 'postman').index(kind) + 1)
                finally:
                    route, body = self.pending_imports.pop()
                    route.fulfill(content_type='application/json', body=json.dumps(body))
                expect(self.main.get_by_label('资产类型', exact=False)).to_be_enabled()
                expect(form.locator('textarea').first).to_be_enabled()
                message = '已从真实 Collection 导入 1 个用例。' if kind == 'postman' else '已导入 1 条用例。'
                expect((self.main if kind == 'postman' else form).get_by_text(message, exact=True)).to_be_visible()

    def test_import_file_read_locks_type_and_form_and_recovers(self):
        for kind, label in (('json', 'JSON 文件'), ('csv', 'CSV 文件'),
                            ('postman', 'Collection JSON 文件'), ('postman', 'Environment JSON 文件')):
            with self.subTest(kind=kind, label=label):
                self.go('/import')
                self.prepare_import(kind)
                form = self.main.locator('form:visible')
                self.page.evaluate('''() => {
                    const read = File.prototype.text;
                    File.prototype.text = function () {
                        return new Promise((resolve, reject) => {
                            window.finishFileRead = error => error ? reject(new Error(error)) : read.call(this).then(resolve, reject);
                        });
                    };
                }''')
                file = form.get_by_label(label, exact=True)
                file.set_input_files(dict(name='isolated.' + ('csv' if kind == 'csv' else 'json'),
                                          mimeType='text/plain', buffer=b'file-draft-secret'))
                try:
                    self.assert_import_locked()
                finally:
                    self.page.evaluate('() => { window.finishFileRead(); }')
                expect(self.main.get_by_label('资产类型', exact=False)).to_be_enabled()
                target = ('Environment JSON' if label.startswith('Environment') else '或粘贴 Collection JSON *') if kind == 'postman' else f'用例 {kind.upper()} 内容'
                expect(form.get_by_role('textbox', name=target, exact=True)).to_have_value('file-draft-secret')
                self.main.get_by_label('资产类型', exact=False).select_option('csv' if kind != 'csv' else 'json')
                self.main.get_by_label('资产类型', exact=False).select_option(kind)
                expect(form.get_by_role('textbox', name=target, exact=True)).to_have_value('file-draft-secret')
                self.assertEqual(file.evaluate('(el) => el.files[0]?.name'), 'isolated.' + ('csv' if kind == 'csv' else 'json'))
                file.set_input_files(dict(name='failed.json', mimeType='application/json', buffer=b'{}'))
                try:
                    self.assert_import_locked()
                finally:
                    self.page.evaluate('() => { window.finishFileRead("夹具文件读取失败"); }')
                expect(self.main.get_by_label('资产类型', exact=False)).to_be_enabled()
                expect(self.main.get_by_role('alert').filter(has_text='夹具文件读取失败')).to_be_visible()
                self.main.get_by_label('资产类型', exact=False).select_option('csv' if kind != 'csv' else 'json')
                self.main.get_by_label('资产类型', exact=False).select_option(kind)
                expect(self.main.get_by_role('alert').filter(has_text='夹具文件读取失败')).to_be_visible()
                expect(form.get_by_role('textbox', name=target, exact=True)).to_be_enabled()
        self.assertEqual(self.imports, [])

    def test_import_failed_submit_unlocks_and_preserves_feedback(self):
        self.hold_imports = True
        for kind in ('json', 'csv', 'postman'):
            with self.subTest(kind=kind):
                self.go('/import')
                self.prepare_import(kind)
                form = self.main.locator('form:visible')
                with self.page.expect_request(lambda r: '/api/import/' in r.url and r.method == 'POST'):
                    form.locator('button[type="submit"]').click()
                try:
                    self.assert_import_locked()
                finally:
                    route, _ = self.pending_imports.pop()
                    route.fulfill(status=422, content_type='application/json', body=json.dumps({'detail': '夹具导入失败'}))
                picker = self.main.get_by_label('资产类型', exact=False)
                expect(picker).to_be_enabled()
                expect(form.locator('button[type="submit"]')).to_be_enabled()
                expect(self.main.get_by_role('alert').filter(has_text='夹具导入失败')).to_be_visible()
                picker.select_option('csv' if kind != 'csv' else 'json')
                picker.select_option(kind)
                expect(self.main.get_by_role('alert').filter(has_text='夹具导入失败')).to_be_visible()

    def test_import_result_persists_only_summary_and_keeps_navigation(self):
        self.import_result.update(cases=[dict(request=dict(body='response-body-secret', headers={'Authorization': 'header-secret'}))],
                                  warnings=['warning-secret'], collection={'raw': 'response-collection-secret'},
                                  environment={'raw': 'response-environment-secret'})
        self.go('/import')
        self.prepare_import('postman')
        self.main.get_by_role('button', name='确认映射并导入', exact=True).click()
        expect(self.main.get_by_text('已从真实 Collection 导入 1 个用例。', exact=True)).to_be_visible()
        expect(self.main.get_by_text('warning-secret', exact=True)).to_be_visible()
        stored = self.page.evaluate('() => sessionStorage.getItem("radar-last-import")')
        self.assertEqual(json.loads(stored), dict(collectionId='collection', count=1, scenarioId='sc1'))
        storage = self.page.evaluate('() => JSON.stringify([Object.entries(sessionStorage), Object.entries(localStorage)])')
        for secret in ('response-body-secret', 'header-secret', 'warning-secret', 'response-collection-secret',
                       'response-environment-secret', 'collection-body-secret', 'environment-secret'):
            self.assertNotIn(secret, storage)
        self.main.get_by_role('link', name='查看用例库', exact=True).click()
        expect(self.main.get_by_role('heading', name='测试用例', exact=True)).to_be_visible()
        self.page.go_back()
        expect(self.main.get_by_role('link', name='查看生成的场景', exact=True)).to_have_attribute('href', '/scenarios/sc1')
        expect(self.main.get_by_text('warning-secret', exact=True)).not_to_be_visible()
        self.page.reload()
        expect(self.main.get_by_text('已从真实 Collection 导入 1 个用例。', exact=True)).to_be_visible()
        expect(self.main.get_by_role('link', name='配置执行环境', exact=True)).to_have_attribute('href', '/environments')

    def test_import_legacy_result_is_projected_before_display_and_rewrite(self):
        legacy = dict(collectionId='legacy', count=2, scenarioId='sc2',
                      cases=[{'request': {'body': 'legacy-body-secret'}}], warnings=['legacy-warning-secret'],
                      environment={'token': 'legacy-env-secret'}, request={'body': 'legacy-request-secret'})
        self.context.add_init_script('sessionStorage.setItem("radar-last-import", ' + json.dumps(json.dumps(legacy)) + ');')
        self.go('/import')
        expect(self.main.get_by_text('已从真实 Collection 导入 2 个用例。', exact=True)).to_be_visible()
        expect(self.main.get_by_text('legacy-warning-secret', exact=True)).not_to_be_visible()
        stored = json.loads(self.page.evaluate('() => sessionStorage.getItem("radar-last-import")'))
        self.assertEqual(stored, dict(collectionId='legacy', count=2, scenarioId='sc2'))
        expect(self.main.get_by_role('link', name='查看生成的场景', exact=True)).to_have_attribute('href', '/scenarios/sc2')
        self.main.get_by_role('button', name='收起', exact=True).click()
        self.assertIsNone(self.page.evaluate('() => sessionStorage.getItem("radar-last-import")'))

    def test_invalid_json_blur_shows_inline_hint_without_dialog(self):
        self.go('/quick')
        body = self.main.get_by_label('请求体', exact=False)
        field = body.locator('xpath=ancestor::div[contains(@class,"json-field")]')
        status = field.get_by_role('status')
        body.fill('{"a":1, "b": }')
        self.main.get_by_label('路径或完整 URL *', exact=False).click()
        expect(status).to_have_text('不是合法 JSON，已保持原样。')
        self.assertEqual(self.page.get_by_role('dialog').count(), 0)
        body.fill('hello plain text')
        self.main.get_by_label('路径或完整 URL *', exact=False).click()
        expect(status).to_have_count(0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
