#!/usr/bin/env python3
"""Check capability, scope and history UI against an isolated real API."""
import argparse
import csv
import io
import json
import traceback
from pathlib import Path
import sys
import tempfile

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app import create_app
from backend.config import Config


def verify_import_analysis(page, client, system, report, passed, url):
    """R4: browser interactions and unchanged responses from the isolated real API."""
    report.update(consoleErrors=[], requestFailures=[], r4Evidence={})
    evidence = report['r4Evidence']
    page.on('console', lambda message: report['consoleErrors'].append(
        {'text': message.text, 'location': message.location}) if message.type == 'error' else None)
    page.on('requestfailed', lambda request: report['requestFailures'].append(
        {'method': request.method, 'url': request.url, 'failure': request.failure}))

    def screenshot(name):
        path = ROOT / ('artifacts/r4-' + name + '.png')
        page.screenshot(path=str(path), full_page=True, animations='disabled')
        report['screenshots'].append(str(path))

    def create(kind, payload):
        response = client.post('/api/' + kind, json=payload)
        assert response.status_code == 200, response.text
        return response.json()

    def matches(response, method, endpoint):
        return response.request.method == method and response.url == url + endpoint

    def analyze_count():
        return sum(entry['method'] == 'POST' and entry['url'] == url + '/api/analyze'
                   for entry in report['responses'])

    def cases():
        response = client.get('/api/cases')
        assert response.status_code == 200, response.text
        return sorted(response.json(), key=lambda item: item['id'])

    module = create('modules', {'name': 'R4 中文订单模块', 'systemId': system['id']})
    page.set_viewport_size({'width': 1440, 'height': 1000})
    page.goto(url + '/import')
    page.get_by_label('资产类型').select_option(label='CSV 用例表格')
    section = page.get_by_role('region', name='CSV 用例导入', exact=True)
    expect(section).to_be_visible()
    with page.expect_download() as pending_download:
        section.get_by_role('button', name='下载 CSV 模板', exact=True).click()
    download = pending_download.value
    assert download.failure() is None
    assert download.suggested_filename == '用例导入模板.csv'
    template = Path(download.path()).read_bytes()
    assert template.startswith(b'\xef\xbb\xbf'), 'Downloaded CSV must contain a UTF-8 BOM'
    rows = list(csv.reader(io.StringIO(template.decode('utf-8-sig'), newline='')))
    assert rows == [['标题', '能力', '类型', '优先级', '步骤', '预期'],
                    ['查询订单', '', 'API', 'P1', '打开订单列表，查询订单', '显示订单详情']]
    evidence['template'] = {'filename': download.suggested_filename, 'bomHex': template[:3].hex(),
                            'rows': rows, 'bytes': len(template)}
    # Field wraps the select; its label text also contains option names.
    evidence['importSystemLabel'] = section.get_by_role('combobox').evaluate('(select) => select.labels[0].textContent')
    section.get_by_label('导入目标系统').select_option(system['id'])
    section.get_by_label('CSV 文件', exact=True).set_input_files(
        {'name': download.suggested_filename, 'mimeType': 'text/csv', 'buffer': template})
    expect(section.get_by_role('textbox', name='用例 CSV 内容', exact=True)).to_have_value(template.decode('utf-8-sig').replace('\r\n', '\n'))
    before = cases()
    with page.expect_response(lambda response: matches(response, 'POST', '/api/import/cases')) as imported:
        section.get_by_role('button', name='导入用例', exact=True).click()
    assert imported.value.status == 200, imported.value.text()
    expect(section.get_by_role('status').filter(has_text='已导入 1 条用例。')).to_be_visible()
    template_case = imported.value.json()['cases'][0]
    assert (template_case['title'], template_case['automation'], template_case['steps'], template_case['expected']) == (
        '查询订单', 'manual', rows[1][4], rows[1][5])
    assert len(cases()) == len(before) + 1
    screenshot('csv-template-import')
    passed('R4 CSV 模板真实下载、UTF-8 BOM、中文表头及文件上传导入')

    reordered = '\ufeff预期,pri,标题,steps,moduleId\r\n"显示""成功""",P0,"R4 重排,订单","第一步\n第二步",' + module['name'] + '\r\n'
    section.get_by_role('textbox', name='用例 CSV 内容', exact=True).fill(reordered)
    with page.expect_response(lambda response: matches(response, 'POST', '/api/import/cases')) as imported:
        section.get_by_role('button', name='导入用例', exact=True).click()
    assert imported.value.status == 200, imported.value.text()
    assert imported.value.request.post_data_json['text'].startswith('\ufeff')
    expect(section.get_by_role('status').filter(has_text='已导入 1 条用例。')).to_be_visible()
    case = imported.value.json()['cases'][0]
    expected = {'title': 'R4 重排,订单', 'expected': '显示"成功"', 'steps': '第一步\n第二步',
                'priority': 'P0', 'type': 'API', 'automation': 'manual', 'moduleId': module['id'], 'systemId': system['id']}
    assert {key: case[key] for key in expected} == expected
    assert client.get('/api/cases/' + case['id']).json() == case
    assert len(cases()) == len(before) + 2
    evidence['reorderedCase'] = case
    screenshot('csv-reordered')
    passed('R4 BOM 中英混合表头可重排/省略，逗号、引号、换行及中文模块正确落库')

    evidence['invalidBatches'] = []
    for field, invalid, error in (
        ('priority', 'P9', '字段 priority 无效'),
        ('type', 'NOT_A_CASE_TYPE', '字段 type 无效'),
        ('module', 'R4 不存在的模块', '字段 module 必须唯一匹配所选系统的能力名称或 ID'),
    ):
        values = {'priority': 'P1', 'type': 'API', 'module': module['name']}
        values[field] = invalid
        text = 'title,module,type,priority\nR4 不应部分写入,' + module['name'] + ',API,P1\nR4 坏行,{module},{type},{priority}\n'.format(**values)
        snapshot = cases()
        section.get_by_role('textbox', name='用例 CSV 内容', exact=True).fill(text)
        with page.expect_response(lambda response: matches(response, 'POST', '/api/import/cases')) as rejected:
            section.get_by_role('button', name='导入用例', exact=True).click()
        expected_error = '导入失败：第 2 条用例：' + error
        assert rejected.value.status == 400, rejected.value.text()
        assert rejected.value.json()['detail'] == expected_error
        expect(section.get_by_role('alert')).to_have_text(expected_error)
        expect(section.get_by_role('status').filter(has_text='已导入')).to_have_count(0)
        assert cases() == snapshot, 'Invalid batch partially wrote or changed existing assets'
        evidence['invalidBatches'].append({'field': field, 'status': rejected.value.status,
            'message': expected_error, 'beforeCount': len(snapshot), 'afterCount': len(cases()), 'allAssetsUnchanged': True})
        screenshot('csv-error-' + field)
    passed('R4 坏行准确显示第 2 条及 priority/type/module 字段，三批均无部分写入或原资产变更')

    other_module = create('modules', {'name': 'R4 中文库存模块', 'systemId': system['id']})
    other_case = create('cases', {'title': 'R4 库存验收', 'systemId': system['id'], 'moduleId': other_module['id']})
    change = create('changes', {'title': 'R4 订单变更', 'description': 'R4 原始输入', 'modules': [module['id']]})
    other_change = create('changes', {'title': 'R4 库存变更', 'modules': [other_module['id']]})
    endpoint = '/api/changes/' + change['id'] + '/analysis'
    page.goto(url + '/changes/' + change['id'])
    expect(page.get_by_role('heading', name=change['title'], exact=True)).to_be_visible()
    expect(page.get_by_role('status').filter(has_text='正在读取已保存的分析')).to_have_count(0)
    panel = page.locator('section.panel').filter(has=page.get_by_role('heading', name='影响分析结果', exact=True))
    expect(panel).to_have_count(0)
    assert client.get(endpoint).json() is None
    with page.expect_response(lambda response: matches(response, 'POST', '/api/analyze')) as analyzed:
        page.get_by_role('button', name='运行规则分析', exact=True).click()
    assert analyzed.value.status == 200, analyzed.value.text()
    saved = analyzed.value.json()
    assert saved['provider'] == 'rules' and saved['stale'] is False
    assert saved == client.get(endpoint).json()
    reason = '覆盖能力「' + module['name'] + '」：显式选择的变更能力。'

    def assert_analysis(result, selected_case, selected_module, expected_reason):
        expect(panel).to_be_visible()
        expect(panel.get_by_role('link', name=selected_module['name'], exact=True)).to_have_attribute(
            'href', '/impact?module=' + selected_module['id'])
        row = panel.locator('tbody tr').filter(has=page.get_by_role('link', name=selected_case['title'], exact=True))
        expect(row.locator('td').nth(2)).to_have_text(expected_reason)
        assert selected_module['id'] not in row.locator('td').nth(2).inner_text()
        expect(panel.locator('time')).to_have_attribute('datetime', result['analyzedAt'])
        localized = page.evaluate('(value) => new Date(value).toLocaleString("zh-CN")', result['analyzedAt'])
        expect(panel.locator('time')).to_have_text(localized)
        expect(panel).to_contain_text(result['summary'])

    assert_analysis(saved, case, module, reason)
    posted = analyze_count()
    with page.expect_response(lambda response: matches(response, 'GET', endpoint)) as restored:
        page.reload()
    assert restored.value.status == 200 and restored.value.json() == saved
    assert_analysis(saved, case, module, reason)
    assert analyze_count() == posted, 'Reload must not implicitly run analysis'
    evidence['restoredAnalysis'] = saved
    screenshot('analysis-restored')
    passed('R4 历史分析刷新后从真实 GET 恢复，中文模块推荐理由/分析时间一致且未隐式重算')

    page.get_by_role('button', name='编辑', exact=True).click()
    dialog = page.get_by_role('dialog', name='编辑变更', exact=True)
    dialog.get_by_role('textbox', name='变更说明', exact=True).fill('R4 修改输入后必须标记过期')
    with page.expect_response(lambda response: matches(response, 'PUT', '/api/changes/' + change['id'])) as edited:
        dialog.get_by_role('button', name='保存', exact=True).click()
    assert edited.value.status == 200, edited.value.text()
    expect(dialog).not_to_be_visible()
    with page.expect_response(lambda response: matches(response, 'GET', endpoint)) as restored:
        page.reload()
    stale = restored.value.json()
    assert restored.value.status == 200 and stale['stale'] is True
    assert stale['sourceFingerprint'] == saved['sourceFingerprint'] and stale['analyzedAt'] == saved['analyzedAt']
    warning = panel.get_by_role('status').filter(has_text='此分析已过期')
    expect(warning).to_contain_text('不会自动选入回归范围；请重新分析。')
    assert_analysis(stale, case, module, reason)
    assert analyze_count() == posted
    evidence['staleAnalysis'] = stale
    screenshot('analysis-stale')
    passed('R4 界面修改输入再刷新后保留历史结果并显示过期，未自动重新分析')

    with page.expect_response(lambda response: matches(response, 'POST', '/api/analyze')) as analyzed:
        page.get_by_role('button', name='重新分析', exact=True).click()
    assert analyzed.value.status == 200, analyzed.value.text()
    renewed = analyzed.value.json()
    assert renewed['stale'] is False and renewed['sourceFingerprint'] != saved['sourceFingerprint']
    assert renewed['analyzedAt'] != saved['analyzedAt']
    assert renewed == client.get(endpoint).json()
    assert_analysis(renewed, case, module, reason)
    expect(warning).to_have_count(0)
    expect(page.get_by_role('button', name='运行规则分析', exact=True)).to_be_enabled()
    assert analyze_count() == posted + 1
    page.reload()
    assert_analysis(renewed, case, module, reason)
    expect(warning).to_have_count(0)
    assert analyze_count() == posted + 1
    evidence['renewedAnalysis'] = renewed
    screenshot('analysis-renewed')
    passed('R4 显式重新分析更新指纹/时间并清除过期，刷新后仍有效')

    def open_change(target):
        page.get_by_role('link', name='返回变更管理', exact=True).click()
        page.get_by_role('link', name=target['title'], exact=True).click()
        expect(page.get_by_role('heading', name=target['title'], exact=True)).to_be_visible()

    open_change(other_change)
    with page.expect_response(lambda response: matches(response, 'POST', '/api/analyze')) as analyzed:
        page.get_by_role('button', name='运行规则分析', exact=True).click()
    assert analyzed.value.status == 200, analyzed.value.text()
    other_saved = analyzed.value.json()
    other_reason = '覆盖能力「' + other_module['name'] + '」：显式选择的变更能力。'
    assert_analysis(other_saved, other_case, other_module, other_reason)
    evidence['delayedResponses'] = []
    for method in ('GET', 'POST'):
        held = []
        pattern = '**' + (endpoint if method == 'GET' else '/api/analyze')

        def hold_real_response(route):
            request = route.request
            if request.method != method or (method == 'POST' and request.post_data_json.get('changeId') != change['id']):
                route.fallback()
                return
            response = client.request(request.method, request.url, content=request.post_data_buffer, headers=request.headers)
            report['responses'].append({'method': request.method, 'url': request.url, 'status': response.status_code, 'delayed': True})
            held.append((route, response))

        page.route(pattern, hold_real_response)
        try:
            open_change(change)
            if method == 'GET':
                expect(page.get_by_role('status').filter(has_text='正在读取已保存的分析')).to_be_visible()
            else:
                assert_analysis(renewed, case, module, reason)
                page.get_by_role('button', name='运行规则分析', exact=True).click()
                expect(page.get_by_role('button', name='运行规则分析', exact=True)).to_be_disabled()
            assert held, method + ' response was not delayed'
            open_change(other_change)
            assert_analysis(other_saved, other_case, other_module, other_reason)
            for route, response in held:
                assert response.status_code == 200, response.text
                assert response.json()['impactedModuleIds'] == [module['id']]
                route.fulfill(status=response.status_code, body=response.content,
                    headers={k: v for k, v in response.headers.items() if k not in ('content-length', 'content-encoding')})
            # Drain rendering after releasing the old response; no fixed delay or fabricated body.
            page.evaluate('() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))')
            assert_analysis(other_saved, other_case, other_module, other_reason)
            expect(panel.get_by_role('link', name=case['title'], exact=True)).to_have_count(0)
            expect(panel.get_by_role('link', name=module['name'], exact=True)).to_have_count(0)
            evidence['delayedResponses'].append({'method': method, 'count': len(held), 'status': 200,
                'sourceChange': change['id'], 'currentChange': other_change['id'], 'crossContamination': False})
            screenshot('analysis-delayed-' + method.lower())
        finally:
            page.unroute(pattern, hold_real_response)
    passed('R4 真实历史 GET/分析 POST 延迟至切换变更路由后释放，均未串入另一变更结果')
    evidence['unexpectedConsoleErrors'] = [entry for entry in report['consoleErrors'] if not (
        entry['location'].get('url') == url + '/api/import/cases'
        and 'the server responded with a status of 400' in entry['text'])]
    assert not evidence['unexpectedConsoleErrors'], evidence['unexpectedConsoleErrors']
    unexpected_failures = [entry for entry in report['requestFailures'] if not (
        entry['failure'] == 'net::ERR_ABORTED' and
        (entry['url'].endswith('/analysis') or entry['url'].endswith('/api/analyze')))]
    assert not unexpected_failures, unexpected_failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8765')
    parser.add_argument('--check', choices=['capability', 'scope', 'history', 'provenance', 'import_analysis'], action='append')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/optimization-ui.json')
    args = parser.parse_args()
    report = {'checks': [], 'pageErrors': [], 'responses': [], 'screenshots': []}
    with tempfile.TemporaryDirectory(prefix='radar-optimization-ui-') as directory:
        with TestClient(create_app(Config(data_dir=Path(directory), run_worker=False)), base_url=args.url) as client:
            store = client.app.state.store
            system = client.post('/api/systems', json={'name': '优化验证系统', 'code': 'iteration-test'}).json()
            environment = client.post('/api/environments', json={'name': '隔离验证环境'}).json()
            with sync_playwright() as p:
                browser = p.chromium.launch(executable_path=p.chromium.executable_path)
                page = browser.new_page(viewport={'width': 1440, 'height': 1000})
                page.on('pageerror', lambda e: report['pageErrors'].append(str(e)))

                def real_api(route):
                    request = route.request
                    response = client.request(request.method, request.url, content=request.post_data_buffer,
                                              headers=request.headers)
                    report['responses'].append({'method': request.method, 'url': request.url, 'status': response.status_code})
                    route.fulfill(status=response.status_code, body=response.content,
                                  headers={k: v for k, v in response.headers.items() if k not in ('content-length', 'content-encoding')})

                page.route('**/api/**', real_api)

                def passed(name):
                    report['checks'].append(name)
                    print('PASS:', name, flush=True)

                if not args.check or 'capability' in args.check:
                    page.goto(args.url + '/cases')
                    for kind in ('UNIT', 'MANUAL', 'API'):
                        page.get_by_role('button', name='新建用例', exact=True).click()
                        dialog = page.get_by_role('dialog')
                        dialog.get_by_label('用例标题').fill('隔离验证 ' + kind)
                        dialog.get_by_label('所属系统').select_option(system['id'])
                        dialog.get_by_label('用例类型').select_option(kind)
                        executor = dialog.get_by_label('执行方式')
                        if kind in ('UNIT', 'MANUAL'):
                            expect(executor).to_have_value('manual')
                            assert executor.locator('option[value=http]').count() == 0
                            expect(dialog.get_by_text('当前未接入 UNIT 执行器', exact=False)).to_be_visible()
                        else:
                            executor.select_option('http')
                            dialog.get_by_label('请求 URL').fill('/health')
                        dialog.get_by_role('button', name='保存', exact=True).click()
                        expect(dialog).not_to_be_visible()
                    legacy = dict(client.get('/api/cases').json()[0], id='legacy-unit', type='UNIT', automation='http', title='历史不支持组合')
                    store.put('cases', legacy)
                    page.goto(args.url + '/')
                    expect(page.locator('.workspace-inventory a[href="/cases"]')).to_contain_text('1 可执行')
                    page.goto(args.url + '/cases')
                    row = page.locator('tr').filter(has=page.get_by_role('link', name='历史不支持组合', exact=True))
                    expect(row).to_contain_text('需人工处理')
                    row.locator('summary', has_text='更多操作').click()
                    row.get_by_role('button', name='编辑用例 历史不支持组合', exact=True).click()
                    legacy_dialog = page.get_by_role('dialog')
                    expect(legacy_dialog.get_by_label('执行方式')).to_have_value('manual')
                    legacy_dialog.get_by_role('button', name='保存', exact=True).click()
                    expect(legacy_dialog).not_to_be_visible()
                    assert client.get('/api/cases/legacy-unit').json()['automation'] == 'manual'
                    passed('UNIT/MANUAL 自动切换手动、历史组合准确计数和编辑修正')

                if not args.check or 'scope' in args.check:
                    for index in range(1001):
                        store.put('cases', {'id': 'scope-%04d' % index, 'title': 'scope-%04d' % index,
                            'systemId': system['id'], 'type': 'API', 'automation': 'manual', 'priority': 'P1',
                            'tags': [], 'steps': '', 'expected': '', 'request': {}, 'assertions': [], 'extract': [], 'browserSteps': []})
                    page.goto(args.url + '/regression')
                    page.get_by_role('button', name='下一步', exact=True).click()
                    page.get_by_label('搜索回归资产').fill('scope-')
                    page.get_by_role('button', name='全选 / 清除此筛选', exact=True).click()
                    page.get_by_role('button', name='下一步', exact=True).click()
                    expect(page.get_by_role('alert').filter(has_text='1000')).to_be_visible()
                    assert page.get_by_label('任务名称').count() == 0
                    passed('1001个独立用例在选择阶段拦截并提示分批')
                    for index in range(201):
                        store.put('scenarios', {'id': 'scope-scenario-%03d' % index, 'name': 'scope-scenario-%03d' % index,
                            'priority': 'P1', 'steps': [{'caseId': 'scope-0000', 'variables': {}, 'extract': []}]})
                    page.goto(args.url + '/regression')
                    page.get_by_role('button', name='下一步', exact=True).click()
                    page.get_by_label('搜索回归资产').fill('scope-scenario-')
                    for checkbox in page.locator('.check-card input[type=checkbox]').all():
                        checkbox.check()
                    page.get_by_role('button', name='下一步', exact=True).click()
                    expect(page.get_by_role('alert').filter(has_text='200')).to_be_visible()
                    assert page.get_by_label('任务名称').count() == 0
                    expect(page.get_by_role('status').filter(has_text='不支持自动执行')).to_be_visible()
                    passed('201个场景在选择阶段拦截，场景内手动用例显式警告')

                if not args.check or 'history' in args.check:
                    for index in range(25):
                        run = store.create_run({'name': 'history-%03d' % index, 'environmentId': environment['id'],
                                                'caseIds': [], 'scenarioIds': []})
                        active = store.claim_run('isolated-ui')
                        assert active['id'] == run['id']
                        active.update(status='failed' if index == 0 else 'passed', results=[{'name': '实际持久化结果',
                            'status': 'failed' if index == 0 else 'passed', 'assertions': [], 'logs': ['detail evidence'],
                            'durationMs': 1}], stats={'total': 1, 'passed': 0 if index == 0 else 1, 'failed': 1 if index == 0 else 0, 'blocked': 0})
                        store.update_run(active)
                    page.goto(args.url + '/runs')
                    expect(page.locator('tbody tr')).to_have_count(20)
                    expect(page.get_by_role('link', name='history-024', exact=True)).to_be_visible()
                    expect(page.locator('.nav-link[href="/runs"] .nav-count')).to_have_text('25')
                    page.get_by_role('button', name='下一页', exact=True).click()
                    expect(page.locator('tbody tr')).to_have_count(5)
                    page.get_by_label('搜索任务').fill('history-000')
                    expect(page.locator('tbody tr')).to_have_count(1)
                    page.get_by_role('link', name='history-000', exact=True).click()
                    expect(page.get_by_role('button', name='按原快照重试失败项', exact=True)).to_be_visible()
                    expect(page.get_by_role('heading', name='执行结果 · 1')).to_be_visible()
                    page.goto(args.url + '/runs')
                    page.get_by_label('执行状态').select_option('failed')
                    expect(page.locator('tbody tr')).to_have_count(1)
                    page.get_by_label('搜索任务').fill('no-such-run')
                    expect(page.get_by_role('heading', name='没有匹配的任务')).to_be_visible()
                    page.get_by_label('搜索任务').fill('')
                    page.get_by_label('执行状态').select_option('')
                    expect(page.locator('tbody tr')).to_have_count(20)
                    for width in (1440, 390):
                        page.set_viewport_size({'width': width, 'height': 1000 if width == 1440 else 844})
                        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                        screenshot = ROOT / ('artifacts/optimized-history-%d.png' % width)
                        page.screenshot(path=str(screenshot), full_page=True, animations='disabled')
                        report['screenshots'].append(str(screenshot))
                    passed('运行分页、跨页搜索、状态筛选、空状态、历史详情和移动布局')
                    from sqlalchemy import update
                    old = store.create_run({'name': 'older-active', 'environmentId': environment['id'], 'caseIds': [], 'scenarioIds': []})
                    with store.engine.begin() as connection:
                        connection.execute(update(store.jobs).where(store.jobs.c.id == old['id']).values(created=0))
                    page.set_viewport_size({'width': 1440, 'height': 1000})
                    page.goto(args.url + '/')
                    expect(page.locator('.hero')).to_contain_text('1 个任务进行中')
                    assert page.get_by_role('link', name='older-active', exact=True).count() == 0
                    store.cancel_run(old['id'])
                    expect(page.locator('.hero a', has_text='个任务进行中')).to_have_count(0, timeout=10000)
                    passed('最近五条之外的活动任务仍驱动概览轮询并更新终态')
                if not args.check or 'provenance' in args.check:
                    provenance_system = client.post('/api/systems', json={'name': '范围版本系统', 'code': 'PROVENANCE'}).json()
                    module = client.post('/api/modules', json={'name': '范围模块', 'systemId': provenance_system['id']}).json()
                    case_a, case_b = [client.post('/api/cases', json={'title': title, 'systemId': provenance_system['id'],
                        'moduleId': module['id'], 'automation': 'manual'}).json() for title in ('范围 A', '范围 B')]
                    scenario = client.post('/api/scenarios', json={'name': '会变更的场景', 'systemId': provenance_system['id'],
                        'steps': [{'caseId': case_a['id']}, {'caseId': case_b['id']}]}).json()
                    change = client.post('/api/changes', json={'title': '范围版本验证', 'modules': [module['id']]}).json()
                    page.set_viewport_size({'width': 1440, 'height': 1000})
                    page.goto(args.url + '/regression?change=' + change['id'])
                    expect(page.get_by_label('关联变更')).to_have_value(change['id'])
                    client.put('/api/scenarios/' + scenario['id'], json={'name': scenario['name'],
                        'systemId': system['id'], 'steps': [{'caseId': case_a['id']}]})
                    page.get_by_role('button', name='运行规则分析', exact=True).click()
                    expect(page.get_by_role('button', name='下一步', exact=True)).to_be_enabled()
                    page.get_by_role('button', name='下一步', exact=True).click()
                    expect(page.get_by_role('alert')).to_contain_text('分析')
                    assert page.get_by_label('搜索回归资产').count() == 0
                    page.get_by_role('button', name='运行规则分析', exact=True).click()
                    expect(page.get_by_role('heading', name='影响分析结果', exact=True)).to_be_visible()
                    page.get_by_role('button', name='下一步', exact=True).click()
                    expect(page.get_by_text('1 个独立用例', exact=True)).to_be_visible()
                    expect(page.get_by_text('1 个场景', exact=True)).to_be_visible()
                    expect(page.locator('.check-card').filter(has_text='范围 B').get_by_role('checkbox')).to_be_checked()
                    client.put('/api/changes/' + change['id'], json={'title': change['title'], 'description': '输入已变更', 'modules': []})
                    page.get_by_role('button', name='刷新工作区数据', exact=True).click()
                    expect(page.get_by_text('0 个独立用例', exact=True)).to_be_visible()
                    expect(page.get_by_text('0 个场景', exact=True)).to_be_visible()
                    page.get_by_role('button', name='下一步', exact=True).click()
                    expect(page.get_by_role('alert')).to_contain_text('分析')
                    assert page.get_by_label('任务名称').count() == 0
                    passed('旧场景缓存与同变更输入更新后清除旧推荐，重新分析保留完整范围')
                # Opt-in R4 coverage keeps the existing full-check run and its assets independent.
                if args.check and 'import_analysis' in args.check:
                    try:
                        verify_import_analysis(page, client, system, report, passed, args.url)
                    except Exception:
                        report['failure'] = traceback.format_exc()
                        print(report['failure'], file=sys.stderr, flush=True)
                        screenshot = ROOT / 'artifacts/r4-failure.png'
                        page.screenshot(path=str(screenshot), full_page=True, animations='disabled')
                        report['screenshots'].append(str(screenshot))
                browser.close()
    report['temporaryDatabaseRemoved'] = not Path(directory).exists()
    report['status'] = 'failed' if report.get('failure') or report['pageErrors'] else 'passed'
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    assert not report.get('failure'), report.get('failure')
    assert not report['pageErrors'], report['pageErrors']


if __name__ == '__main__':
    main()
