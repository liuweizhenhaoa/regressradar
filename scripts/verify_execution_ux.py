#!/usr/bin/env python3
"""Execution UX contract tests. Vite only; every API request is intercepted; no worker/data writes."""
import copy
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import unittest
from urllib.parse import urlparse

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
DRAFT_KEY = 'radar-regression-draft'


def fixture():
    cases = [dict(id=f'c{i}', title=f'用例 {i}', systemId='sys', moduleId='cap', type='API', priority='P0',
                  automation='http', tags=[], steps='', expected='', request={'method': 'GET', 'url': '/health', 'headers': {}, 'body': '', 'timeout': 10},
                  assertions=[], extract=[], browserSteps=[]) for i in (1, 2)]
    env = dict(id='env', name='prod-like 演练', systemId='sys', baseUrl='https://example.invalid/testing', variables={}, secretKeys=[])
    scenario = dict(id='scenario', name='下单场景', systemId='sys', priority='P0', description='', steps=[{'caseId': 'c1', 'variables': {}, 'extract': []}])
    results = []
    for rid in ('r1', 'r2'):
        leaves = [dict(id=f's{i}', caseId='c1', name=f'{rid} 步骤 {i}', status='failed' if i == 1 else 'passed', durationMs=3,
                       error='首个原因' if i == 1 else '', assertions=[{'name': 'status', 'passed': i != 1, 'error': 'Expected 200; received 500' if i == 1 else ''}],
                       response={'status': 500 if i == 1 else 200, 'body': {'ok': i != 1}}, logs=['fixture log']) for i in (1, 2)]
        results.append(dict(id=rid, scenarioId='scenario', name=f'场景结果 {rid}', status='failed', durationMs=6, assertions=[], logs=[], steps=leaves))
    run = dict(id='run', name='隔离执行记录', status='failed', caseIds=[], scenarioIds=['scenario'], environmentId='env',
               createdAt='2026-11-19T00:00:00Z', finishedAt='2026-11-19T00:01:00Z', results=results, logs=[],
               stats={'total': 2, 'passed': 0, 'failed': 2, 'blocked': 0}, configurationChanges=['用例配置已更新'],
               capabilitySummary=[dict(moduleId='cap', capability='下单能力', system='示例系统', status='failed', total=4, passed=2, failed=2, blocked=0,
                                       items=[dict(resultId=r['id'], stepId=s['id'], name=s['name'], status=s['status'], source='场景步骤', error=s['error']) for r in results for s in r['steps']])])
    data = dict(mode='local', enterprise={'identity': 'reserved', 'authorization': 'reserved', 'audit': 'reserved'},
                systems=[dict(id='sys', name='示例系统', code='sys', owner='', description='', dependencies=[])], domains=[],
                modules=[dict(id='cap', name='下单能力', systemId='sys', paths=[], dependencies=[])], environments=[env], cases=cases,
                scenarios=[scenario], changes=[dict(id='change', title='待验证变更', description='', diff='+test', modules=['cap'], validation={'status': 'unanalysed'})],
                runs=[run], runCounts={'total': 1, 'active': 0}, settings={'ai': {'enabled': False, 'baseUrl': '', 'model': '', 'hasKey': False}})
    return data, run


class ExecutionUX(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        cls.url = f'http://127.0.0.1:{port}'
        cls.server = subprocess.Popen(['node', str(ROOT / 'web/node_modules/vite/bin/vite.js'), '--host', '127.0.0.1', '--port', str(port), '--strictPort'],
                                      cwd=ROOT / 'web', stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for line in cls.server.stdout:
            if 'Local:' in line:
                break
            if cls.server.poll() is not None:
                raise RuntimeError(line)
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(headless=True)
        expect.set_options(timeout=3500)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.terminate()
        cls.server.wait(timeout=10)
        cls.server.stdout.close()

    def setUp(self):
        self.data, self.run = fixture()
        self.posts = []
        self.errors = []
        self.analysis = None
        self.hold_analysis = False
        self.pending_analysis = []
        self.hold_run = False
        self.pending_runs = []
        self.hold_bootstrap = False
        self.pending_bootstrap = []
        self.context = self.browser.new_context(viewport={'width': 1440, 'height': 1000}, reduced_motion='reduce')
        self.context.route('**/api/**', self.api)
        self.page = self.context.new_page()
        self.page.set_default_timeout(4000)
        self.page.set_default_navigation_timeout(15000)
        self.page.on('pageerror', lambda e: self.errors.append(str(e)))

    def tearDown(self):
        self.context.close()
        self.assertEqual(self.errors, [])

    def api(self, route):
        req = route.request
        path = urlparse(req.url).path.removeprefix('/api')
        body = None
        if req.method != 'GET':
            body = req.post_data_json if req.post_data else None
            self.posts.append((path, body))
        if path == '/bootstrap':
            if self.hold_bootstrap:
                self.pending_bootstrap.append(route)
                return
            response = self.data
        elif path == '/health':
            response = {'ok': True}
        elif path == '/runs/run':
            response = self.run
        elif path == '/runs':
            if req.method == 'POST' and self.hold_run:
                self.pending_runs.append(route)
                return
            response = {'items': [self.run], 'total': 1, 'activeTotal': 0, 'offset': 0, 'limit': 25} if req.method == 'GET' else {**self.run, 'id': 'new'}
        elif path == '/runs/new':
            response = {**self.run, 'id': 'new'}
        elif path == '/runs/run/retry':
            response = {**self.run, 'id': 'new'}
        elif path == '/environments' and req.method == 'POST':
            response = {**body, 'id': 'created-env', 'variables': {}, 'secretKeys': []}
            self.data['environments'].append(response)
        elif path.endswith('/analysis'):
            if self.hold_analysis:
                self.pending_analysis.append(route)
                return
            response = self.analysis
        elif path == '/analyze':
            # Real bootstrap derives validation from the newly saved analysis.
            self.data['changes'][0]['validation'] = {'status': 'unrun'}
            response = self.analysis
        else:
            raise AssertionError(f'Unexpected isolated API request: {req.method} {path}')
        route.fulfill(status=200, content_type='application/json', body=json.dumps(response))

    def goto(self, path):
        self.page.goto(self.url + path, wait_until='networkidle')

    def open_first_failure(self):
        """详情默认全部收起：只有点「定位失败详情」才展开顶层结果与失败步骤。"""
        self.page.get_by_role('button', name='定位失败详情', exact=True).first.click()
        root = self.page.locator('.result-row').filter(has=self.page.locator(':scope > summary > .result-name', has_text='场景结果 r1')).first
        expect(root).to_have_attribute('open', '')
        return root, root.locator('.result-row').first

    def draft(self):
        return self.page.evaluate('(key) => JSON.parse(sessionStorage.getItem(key))', DRAFT_KEY)

    def test_latest_configuration_and_snapshot_confirmation(self):
        self.goto('/runs/run')
        expect(self.page.get_by_role('button', name='按最新配置重跑', exact=True)).to_be_visible()
        expect(self.page.get_by_text('用例配置已更新', exact=True)).to_be_visible()
        self.page.get_by_role('button', name='按原快照重试失败项', exact=True).click()
        dialog = self.page.get_by_role('dialog')
        expect(dialog).to_contain_text('不会读取源用例的改动')
        expect(dialog).to_contain_text('环境快照')
        expect(dialog).to_contain_text('并发')
        expect(dialog).to_contain_text('重试次数')
        self.assertEqual(self.posts, [])
        dialog.get_by_role('button', name='取消', exact=True).click()
        self.assertEqual(self.posts, [])
        self.page.get_by_role('button', name='按原快照重试失败项', exact=True).click()
        self.page.get_by_role('dialog').get_by_role('button', name='按原快照重试失败项', exact=True).click()
        expect(self.page).to_have_url(self.url + '/runs/new')
        self.assertEqual(self.posts, [('/runs/run/retry', None)])

    def test_configuration_notice_requires_evidence(self):
        self.run.pop('configurationChanges')
        self.goto('/runs/run')
        expect(self.page.get_by_text('配置变更提示', exact=True)).to_have_count(0)
        self.run['configurationChanges'] = []
        self.page.reload(wait_until='networkidle')
        expect(self.page.get_by_text('配置变更提示', exact=True)).to_have_count(0)

    def test_units_first_failure_and_precise_capability_step_jump(self):
        self.goto('/runs/run')
        expect(self.page.get_by_text('总计（执行项）', exact=True)).to_be_visible()
        expect(self.page.get_by_text(re.compile('叶子用例 / 步骤'))).to_be_visible()
        expect(self.page.get_by_role('heading', name='首个失败 / 错误')).to_be_visible()
        panel = self.page.locator('.panel').filter(has=self.page.get_by_role('heading', name='首个失败 / 错误'))
        expect(panel).to_contain_text('r1 步骤 1')
        expect(panel).to_contain_text('首个原因')
        expect(panel.get_by_role('link', name='检查并修改源用例')).to_have_attribute('href', '/cases/c1')
        expect(panel).to_contain_text('原快照')
        # 能力汇总默认收起，点击组标题后才出现成员。
        group = self.page.locator('.capability-row').first
        expect(group).not_to_have_attribute('open', '')
        group.locator(':scope > summary').click()
        self.page.locator('.capability-item', has_text='r2 步骤 2').click()
        target = self.page.locator('details.result-row').filter(has=self.page.locator('summary > .result-name', has_text='r2 步骤 2')).last
        expect(target).to_have_attribute('open', '')
        expect(target.locator(':scope > summary')).to_be_in_viewport()
        # Same step IDs in two scenario results must not collide.
        ids = self.page.locator('[id]').evaluate_all('(els) => els.map(e => e.id)')
        self.assertEqual(len(ids), len(set(ids)))
        target.locator(':scope > summary').click()
        self.page.locator('.capability-item', has_text='r2 步骤 2').click()
        expect(target).to_have_attribute('open', '')

    def assert_live_failure_stays_collapsed(self, with_placeholders, width):
        finished = copy.deepcopy(self.run)
        self.run['status'] = 'running'
        self.run['finishedAt'] = None
        self.run['stats'] = {'total': 2, 'passed': 0, 'failed': 0, 'blocked': 0}
        if with_placeholders:
            for result in self.run['results']:
                result['status'] = 'running'
                for step in result['steps']:
                    step.update(status='queued', error='', assertions=[])
        else:
            self.run['results'] = []
        for group in self.run['capabilitySummary']:
            group.update(status='pending', passed=0, failed=0, items=[])
        self.page.set_viewport_size({'width': width, 'height': 900})
        self.goto('/runs/run')
        expect(self.page.get_by_role('button', name='取消执行', exact=True)).to_be_visible()
        expect(self.page.locator('.result-row[open]')).to_have_count(0)
        self.run = finished
        expect(self.page.get_by_role('button', name='按最新配置重跑', exact=True)).to_be_visible()
        root = self.page.locator('.result-row').filter(has=self.page.locator(':scope > summary > .result-name', has_text='场景结果 r1')).first
        step = root.locator('.result-row').first
        group = self.page.locator('.capability-row').first
        # 失败到达后也不自动展开：列表保持紧凑，常驻失败面板给出下一步。
        expect(root).not_to_have_attribute('open', '')
        expect(group).not_to_have_attribute('open', '')
        expect(self.page.get_by_role('heading', name='首个失败 / 错误')).to_be_visible()
        expect(self.page.get_by_text('失败项已自动展开', exact=False)).to_have_count(0)
        assert self.page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        if os.environ.get('CYCLE3_CAPTURE') == '1':
            self.page.screenshot(path=str(ROOT / f'artifacts/cycle3-live-failure-{width}.png'), animations='disabled')
        # 点击才展开：失败面板定位顶层 + 失败步骤，能力面板定位失败组。
        self.page.get_by_role('button', name='定位失败详情', exact=True).first.click()
        expect(root).to_have_attribute('open', '')
        expect(step).to_have_attribute('open', '')
        self.page.get_by_role('button', name='定位首个失败能力', exact=True).click()
        expect(group).to_have_attribute('open', '')
        step.locator(':scope > summary').scroll_into_view_if_needed()
        assert self.page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        step.locator(':scope > summary').click()
        root.locator(':scope > summary').click()
        group.locator(':scope > summary').click()
        with self.page.expect_response(lambda response: response.url.endswith('/api/runs/run')):
            self.page.get_by_role('button', name='刷新', exact=True).click()
        expect(self.page.get_by_role('button', name='刷新', exact=True)).to_be_enabled()
        expect(root).not_to_have_attribute('open', '')
        expect(step).not_to_have_attribute('open', '')
        expect(group).not_to_have_attribute('open', '')
        self.page.get_by_role('button', name='定位失败详情', exact=True).first.click()
        expect(root).to_have_attribute('open', '')
        expect(step).to_have_attribute('open', '')
        # 换任务：上一任务展开的项收起，新任务同样默认全收起。
        self.goto('/runs/new')
        expect(self.page.locator('.capability-row').first).not_to_have_attribute('open', '')
        expect(root).not_to_have_attribute('open', '')
        expect(self.page.locator('.result-row[open]')).to_have_count(0)
        other = self.page.locator('.result-row').filter(has=self.page.locator(':scope > summary > .result-name', has_text='场景结果 r2')).first
        expect(other).not_to_have_attribute('open', '')
        self.assertEqual(self.posts, [])

    def test_cycle3_overview_history_error_keeps_known_failure(self):
        self.page.route('**/api/runs?limit=50', lambda route: route.fulfill(status=503, json={'detail': 'history unavailable'}))
        self.page.set_viewport_size({'width': 390, 'height': 900})
        self.goto('/')
        expect(self.page.get_by_role('heading', name='查看最近未通过的回归', exact=True)).to_be_visible()
        expect(self.page.get_by_role('link', name='定位失败', exact=True)).to_have_attribute('href', '/runs/run')
        assert self.page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        if os.environ.get('CYCLE3_CAPTURE') == '1':
            self.page.screenshot(path=str(ROOT / 'artifacts/cycle3-overview-history-error-mobile.png'), animations='disabled')

    def test_cycle3_live_failure_from_empty_results(self):
        self.assert_live_failure_stays_collapsed(False, 1440)

    def test_cycle3_live_failure_from_queued_steps_mobile(self):
        self.assert_live_failure_stays_collapsed(True, 390)

    def test_result_tabs_full_keyboard_and_aria(self):
        self.goto('/runs/run')
        self.open_first_failure()
        tabs = self.page.locator('details.result-row[open] > .result-body [role="tablist"]').first
        buttons = tabs.get_by_role('tab')
        first = buttons.nth(0)
        expect(first).to_have_attribute('tabindex', '0')
        first.focus()
        for key, index in [('ArrowRight', 1), ('End', 2), ('ArrowRight', 0), ('ArrowLeft', 2), ('Home', 0)]:
            self.page.keyboard.press(key)
            expect(buttons.nth(index)).to_be_focused()
            expect(buttons.nth(index)).to_have_attribute('aria-selected', 'true')
            self.assertEqual(tabs.locator('[tabindex="0"]').count(), 1)
            panel_id = buttons.nth(index).get_attribute('aria-controls')
            panel = self.page.locator(f'[id="{panel_id}"]')
            expect(panel).to_be_visible()
            expect(panel).to_have_attribute('aria-labelledby', buttons.nth(index).get_attribute('id'))

    def test_quickrun_target_preferences_current_assets_and_no_match_recovery(self):
        self.goto('/runs/run')
        self.page.get_by_role('button', name='按最新配置重跑', exact=True).click()
        dialog = self.page.get_by_role('dialog', name='快速执行 · 一步发起')
        expect(dialog).to_contain_text('当前资产')
        expect(dialog).to_contain_text('https://example.invalid/testing')
        expect(dialog).to_contain_text('1 个场景')
        expect(dialog).to_contain_text('并行 1')
        expect(dialog).to_contain_text('确认用途')
        dialog.get_by_role('button', name='取消', exact=True).click()
        self.data['environments'][0]['systemId'] = 'other'
        self.page.reload(wait_until='networkidle')
        self.page.get_by_role('button', name='按最新配置重跑', exact=True).click()
        dialog.get_by_role('button', name='创建执行环境', exact=True).click()
        expect(self.page.get_by_role('dialog', name='新建环境')).to_be_visible()
        self.assertEqual(self.posts, [])

    def test_valid_entry_skips_analysis_and_selected_only_is_nondestructive(self):
        self.goto('/regression?case=c1&scenario=scenario')
        expect(self.page.get_by_label('搜索回归资产')).to_be_visible()
        expect(self.page.locator('.stepper [aria-current="step"]')).to_contain_text('选择回归范围')
        self.page.get_by_role('button', name='仅看已选', exact=True).click()
        expect(self.page.locator('.check-card')).to_have_count(2)
        self.page.get_by_role('button', name='仅看已选', exact=True).click()
        expect(self.page.locator('.check-card')).to_have_count(3)
        expect(self.page.locator('.check-card input:checked')).to_have_count(2)
        self.page.get_by_role('button', name='上一步', exact=True).click()
        expect(self.page.get_by_role('combobox', name='关联变更', exact=True)).to_be_visible()
        self.assertEqual(self.posts, [])

    def test_wizard_inline_environment_keeps_scope(self):
        self.data['environments'] = []
        self.goto('/regression?case=c1')
        self.page.get_by_role('button', name='下一步', exact=True).click()
        self.page.get_by_role('button', name='创建执行环境', exact=True).click()
        dialog = self.page.get_by_role('dialog', name='新建环境')
        dialog.get_by_label('环境名称 *', exact=True).fill('隔离测试环境')
        dialog.get_by_role('textbox', name=re.compile('^基础 URL')).fill('https://example.invalid/inline')
        dialog.get_by_role('button', name='保存', exact=True).click()
        expect(self.page.get_by_label('执行环境 *')).to_have_value('created-env')
        expect(self.page.locator('.panel').filter(has=self.page.get_by_role('heading', name='执行范围确认', exact=True))).to_contain_text('用例 1')
        self.assertEqual([p for p, _ in self.posts], ['/environments'])

    def test_draft_refresh_leave_and_whitelist(self):
        self.goto('/regression?case=c1&scenario=scenario')
        self.page.get_by_role('button', name='下一步', exact=True).click()
        self.page.get_by_label('任务名称 *').fill('DO_NOT_STORE_SECRET_NAME')
        self.page.get_by_label('执行环境 *').select_option('env')
        self.page.get_by_label('并发数（1–8）').fill('3')
        self.page.get_by_label('失败重试次数（0–2）').fill('2')
        self.page.reload(wait_until='networkidle')
        expect(self.page.get_by_label('并发数（1–8）')).to_have_value('3')
        expect(self.page.get_by_label('执行环境 *')).to_have_value('env')
        expect(self.page.locator('.panel').filter(has=self.page.get_by_role('heading', name='执行范围确认', exact=True))).to_contain_text('用例 1')
        draft = self.draft()
        self.assertEqual(set(draft), {'caseIds', 'scenarioIds', 'envId', 'changeId', 'parallel', 'retries', 'failFast', 'step'})
        self.assertNotIn('DO_NOT_STORE_SECRET_NAME', json.dumps(draft))
        self.goto('/environments')
        self.goto('/regression')
        expect(self.page.get_by_label('并发数（1–8）')).to_have_value('3')
        self.page.get_by_role('button', name='创建并开始执行', exact=True).click()
        expect(self.page).to_have_url(self.url + '/runs/new')
        self.assertIsNone(self.draft())

    def assert_late_submit_preserves_new_draft(self, hold_bootstrap=False):
        self.goto('/regression?case=c1')
        self.page.get_by_role('button', name='下一步', exact=True).click()
        self.page.get_by_label('执行环境 *').select_option('env')
        self.page.get_by_label('并发数（1–8）').fill('2')
        self.hold_bootstrap = hold_bootstrap
        self.hold_run = not hold_bootstrap
        held_path = '/bootstrap' if hold_bootstrap else '/runs'
        with self.page.expect_request('**/api' + held_path):
            self.page.get_by_role('button', name='创建并开始执行', exact=True).click()
        pending = self.pending_bootstrap if hold_bootstrap else self.pending_runs

        # Use client-side links: a full reload would discard the pending submit closure.
        self.page.get_by_role('link', name='环境管理', exact=True).click()
        expect(self.page).to_have_url(self.url + '/environments')
        self.page.get_by_role('link', name='发起回归', exact=True).click()
        self.page.get_by_role('button', name='上一步', exact=True).click()
        self.page.locator('.check-card').filter(has_text='用例 1').locator('input').uncheck()
        self.page.locator('.check-card').filter(has_text='用例 2').locator('input').check()
        self.page.get_by_role('button', name='下一步', exact=True).click()
        self.page.get_by_label('任务名称 *').fill('NEW_DRAFT_DO_NOT_STORE')
        self.page.get_by_label('并发数（1–8）').fill('4')
        self.page.get_by_label('失败重试次数（0–2）').fill('1')
        new_draft = self.draft()
        self.assertEqual(new_draft['caseIds'], ['c2'])
        self.assertEqual(new_draft['parallel'], 4)
        self.assertNotIn('NEW_DRAFT_DO_NOT_STORE', json.dumps(new_draft))
        prefs = self.page.evaluate('JSON.stringify(localStorage)')

        # Also cover an already-saved run whose mutate is still awaiting bootstrap.
        self.assertEqual(len(pending), 1)
        self.assertEqual([p for p, _ in self.posts], ['/runs'])
        self.hold_bootstrap = False
        self.hold_run = False
        with self.page.expect_response('**/api/bootstrap'):
            pending.pop().fulfill(status=200, content_type='application/json',
                                  body=json.dumps(self.data if hold_bootstrap else {**self.run, 'id': 'new'}))
        expect(self.page.get_by_role('button', name='刷新工作区数据', exact=True)).to_be_enabled()
        self.page.wait_for_load_state('networkidle')
        self.assertEqual(self.draft(), new_draft)
        expect(self.page).to_have_url(self.url + '/regression')
        expect(self.page.get_by_label('任务名称 *')).to_have_value('NEW_DRAFT_DO_NOT_STORE')
        self.assertEqual(self.page.evaluate('JSON.stringify(localStorage)'), prefs)
        self.assertEqual([p for p, _ in self.posts], ['/runs'])

    def test_slow_submit_cannot_clear_reentered_draft_or_navigate(self):
        self.assert_late_submit_preserves_new_draft()

    def test_completed_submit_awaiting_bootstrap_cannot_navigate_new_wizard(self):
        self.assert_late_submit_preserves_new_draft(hold_bootstrap=True)

    def test_draft_validates_deleted_ids_and_never_restores_analysis(self):
        self.goto('/regression')
        raw = dict(caseIds=['c1', 'deleted-case'], scenarioIds=['deleted-scenario'], envId='deleted-env', changeId='deleted-change', parallel=99, retries=-1, failFast=True, step=2,
                   analysis={'provider': 'llm', 'secret': 'DO_NOT_KEEP'}, request={'headers': {'Authorization': 'DO_NOT_KEEP'}})
        self.page.evaluate('([key, value]) => sessionStorage.setItem(key, JSON.stringify(value))', [DRAFT_KEY, raw])
        self.page.reload(wait_until='networkidle')
        draft = self.draft()
        self.assertEqual(draft['caseIds'], ['c1'])
        self.assertEqual(draft['scenarioIds'], [])
        self.assertEqual(draft['envId'], '')
        self.assertEqual(draft['changeId'], '')
        self.assertLessEqual(draft['parallel'], 8)
        self.assertGreaterEqual(draft['retries'], 0)
        self.assertNotIn('DO_NOT_KEEP', json.dumps(draft))
        expect(self.page.get_by_role('status').filter(has_text='已删除')).to_be_visible()

    def test_stale_analysis_cannot_execute_restored_scope(self):
        self.goto('/regression')
        self.page.evaluate('([key, value]) => sessionStorage.setItem(key, JSON.stringify(value))', [DRAFT_KEY, dict(caseIds=['c1'], scenarioIds=[], envId='env', changeId='change', parallel=1, retries=0, failFast=False, step=2)])
        self.analysis = dict(provider='rules', recommendations=[{'caseId': 'c2', 'score': 1, 'reason': 'cached'}], scenarioIds=[], impactedModuleIds=[], risks=[], summary='old', stale=True)
        self.page.reload(wait_until='networkidle')
        expect(self.page.get_by_role('combobox', name='关联变更', exact=True)).to_have_value('change')
        self.page.get_by_role('button', name='下一步', exact=True).click()
        expect(self.page.get_by_role('alert')).to_contain_text('请先分析')
        self.assertEqual(self.posts, [])

    def test_cached_analysis_response_cannot_override_new_change_selection(self):
        self.hold_analysis = True
        with self.page.expect_request('**/changes/change/analysis', timeout=15000):
            self.page.goto(self.url + '/regression?change=change', wait_until='domcontentloaded')
        self.page.get_by_role('combobox', name='关联变更', exact=True).select_option('')
        self.assertTrue(self.pending_analysis)
        response = dict(provider='rules', recommendations=[{'caseId': 'c2', 'score': 1, 'reason': 'old request'}], scenarioIds=[], impactedModuleIds=[], risks=[], summary='stale response', stale=False)
        for route in self.pending_analysis:
            route.fulfill(status=200, content_type='application/json', body=json.dumps(response))
        self.page.get_by_role('button', name='下一步', exact=True).click()
        expect(self.page.locator('.check-card input:checked')).to_have_count(0)
        self.assertEqual(self.draft()['changeId'], '')
        self.assertEqual(self.posts, [])

    def test_restored_scope_survives_valid_cached_analysis(self):
        self.goto('/regression')
        self.page.evaluate('([key, value]) => sessionStorage.setItem(key, JSON.stringify(value))', [DRAFT_KEY, dict(caseIds=['c1'], scenarioIds=[], envId='env', changeId='change', parallel=1, retries=0, failFast=False, step=2)])
        self.analysis = dict(provider='rules', recommendations=[{'caseId': 'c2', 'score': 1, 'reason': 'cached'}], scenarioIds=[], impactedModuleIds=[], risks=[], summary='valid', stale=False)
        self.page.reload(wait_until='networkidle')
        self.page.get_by_role('button', name='下一步', exact=True).click()
        expect(self.page.locator('.check-card').filter(has_text='用例 1').locator('input')).to_be_checked()
        expect(self.page.locator('.check-card').filter(has_text='用例 2').locator('input')).not_to_be_checked()
        self.assertEqual(self.draft()['caseIds'], ['c1'])

    def test_explicit_empty_scope_survives_cached_analysis_on_reload(self):
        self.analysis = dict(provider='rules', recommendations=[{'caseId': 'c2', 'score': 1, 'reason': 'cached'}], scenarioIds=['scenario'], impactedModuleIds=[], risks=[], summary='valid', stale=False)
        self.goto('/regression?change=change')
        self.page.get_by_role('button', name='下一步', exact=True).click()
        expect(self.page.locator('.check-card input:checked')).to_have_count(2)
        for checkbox in self.page.locator('.check-card input').all():
            checkbox.uncheck()
        self.assertEqual(self.draft()['caseIds'], [])
        self.assertEqual(self.draft()['scenarioIds'], [])
        self.page.reload(wait_until='networkidle')
        expect(self.page.get_by_role('button', name='重新分析', exact=True)).to_be_visible()
        self.page.get_by_role('button', name='下一步', exact=True).click()
        expect(self.page.locator('.check-card input:checked')).to_have_count(0)
        self.assertEqual(self.draft()['caseIds'], [])
        self.assertEqual(self.draft()['scenarioIds'], [])
        self.page.get_by_role('button', name='下一步', exact=True).click()
        expect(self.page.locator('.stepper [aria-current="step"]')).to_contain_text('选择回归范围')
        expect(self.page.get_by_role('alert')).to_be_visible()
        self.assertEqual(self.posts, [])

    def test_analysis_survives_validation_only_bootstrap_refresh(self):
        self.goto('/regression?change=change')
        self.analysis = dict(provider='rules', recommendations=[{'caseId': 'c2', 'score': 1, 'reason': 'fresh'}], scenarioIds=['scenario'], impactedModuleIds=[], risks=[], summary='fresh analysis', stale=False)
        with self.page.expect_response('**/api/bootstrap'):
            self.page.get_by_role('button', name='运行规则分析', exact=True).click()
        expect(self.page.get_by_role('button', name='刷新工作区数据', exact=True)).to_be_enabled()
        expect(self.page.get_by_role('button', name='重新分析', exact=True)).to_be_visible()
        self.page.get_by_role('button', name='下一步', exact=True).click()
        expect(self.page.locator('.check-card input:checked')).to_have_count(2)
        self.assertEqual(self.draft()['caseIds'], ['c2'])
        self.assertEqual(self.draft()['scenarioIds'], ['scenario'])
        self.data['changes'][0]['validation'] = {'status': 'passed', 'lastRunId': 'run'}
        with self.page.expect_response('**/api/bootstrap'):
            self.page.get_by_role('button', name='刷新工作区数据', exact=True).click()
        expect(self.page.get_by_role('button', name='刷新工作区数据', exact=True)).to_be_enabled()
        expect(self.page.locator('.check-card input:checked')).to_have_count(2)
        self.page.get_by_role('button', name='上一步', exact=True).click()
        expect(self.page.get_by_role('button', name='重新分析', exact=True)).to_be_visible()
        expect(self.page.get_by_role('alert')).to_have_count(0)
        self.assertEqual(self.posts, [('/analyze', {'changeId': 'change'})])

    def test_real_diff_bootstrap_refresh_invalidates_analysis_and_scope(self):
        self.analysis = dict(provider='rules', recommendations=[{'caseId': 'c2', 'score': 1, 'reason': 'cached'}], scenarioIds=['scenario'], impactedModuleIds=[], risks=[], summary='valid', stale=False)
        self.goto('/regression?change=change')
        self.page.get_by_role('button', name='下一步', exact=True).click()
        expect(self.page.locator('.check-card input:checked')).to_have_count(2)
        self.data['changes'][0]['diff'] = '+changed business input'
        with self.page.expect_response('**/api/bootstrap'):
            self.page.get_by_role('button', name='刷新工作区数据', exact=True).click()
        expect(self.page.locator('.check-card input:checked')).to_have_count(0)
        expect(self.page.get_by_role('alert')).to_contain_text('变更或关联资产已更新')
        self.assertEqual(self.draft()['caseIds'], [])
        self.assertEqual(self.draft()['scenarioIds'], [])
        self.page.get_by_role('button', name='下一步', exact=True).click()
        expect(self.page.get_by_role('alert')).to_contain_text('请先分析')
        expect(self.page.locator('.stepper [aria-current="step"]')).to_contain_text('选择回归范围')
        self.assertEqual(self.posts, [])

    def test_tab_keyboard_when_response_and_logs_are_absent(self):
        for result in self.run['results']:
            for step in result['steps']:
                step.pop('response')
                step['logs'] = []
        self.goto('/runs/run')
        self.open_first_failure()
        tabs = self.page.get_by_role('tablist').first
        expect(tabs.get_by_role('tab')).to_have_count(1)
        tab = tabs.get_by_role('tab')
        tab.focus()
        for key in ('End', 'ArrowRight', 'ArrowLeft', 'Home'):
            self.page.keyboard.press(key)
            expect(tab).to_be_focused()
            expect(tab).to_have_attribute('tabindex', '0')

    def test_empty_draft_preserves_analysis_step(self):
        self.goto('/regression')
        expect(self.page.locator('.stepper [aria-current="step"]')).to_contain_text('变更分析')
        self.page.reload(wait_until='networkidle')
        expect(self.page.locator('.stepper [aria-current="step"]')).to_contain_text('变更分析')

    def test_mobile_no_horizontal_overflow(self):
        self.page.set_viewport_size({'width': 390, 'height': 844})
        for path in ('/runs/run', '/regression?case=c1'):
            self.goto(path)
            self.assertTrue(self.page.evaluate('document.documentElement.scrollWidth <= innerWidth'), path)


if __name__ == '__main__':
    unittest.main(verbosity=2)
