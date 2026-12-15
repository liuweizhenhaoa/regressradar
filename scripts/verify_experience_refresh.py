import json
import os
import re
import socket
import threading
from datetime import datetime, timezone
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import insert

from backend.app import create_app
from backend.config import Config

ROOT = Path(__file__).resolve().parents[1]


def set_editor_title(dialog, label, value):
    """编辑器标题即入口：点查看态按钮进入输入，填写后 Enter 提交。"""
    dialog.get_by_role('button', name=re.compile('^' + re.escape(label) + '：')).click()
    field = dialog.get_by_label(label, exact=True)
    field.fill(value)
    field.press('Enter')


def title_view(dialog, label):
    return dialog.get_by_role('button', name=re.compile('^' + re.escape(label) + '：'))


@pytest.fixture
def workspace(tmp_path_factory):
    app = create_app(Config(data_dir=tmp_path_factory.mktemp('experience'), run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        system = client.post('/api/systems', json={'name': '体验商城', 'code': 'ux'}).json()
        cap = client.post('/api/modules', json={'name': '付款能力', 'systemId': system['id']}).json()
        case = client.post('/api/cases', json={'title': '付款成功', 'systemId': system['id'], 'moduleId': cap['id'], 'type': 'API', 'automation': 'http', 'request': {'url': '/health', 'method': 'GET'}, 'assertions': [{'type': 'status', 'expected': 200}]}).json()
        env = client.post('/api/environments', json={'name': '隔离测试', 'baseUrl': 'http://127.0.0.1:1', 'variables': {}}).json()
        client.post('/api/changes', json={'title': '付款变更', 'description': '调整付款金额', 'modules': [cap['id']]})
        store = app.state.store
        now = datetime.now(timezone.utc).isoformat()
        with store.engine.begin() as conn:
            for i in range(8):
                run = {'id': f'ux-history-{i}', 'name': '历史唯一任务' if i == 0 else f'最近任务{i}', 'status': 'passed', 'environmentId': env['id'], 'createdAt': now, 'finishedAt': now, 'caseIds': [case['id']], 'scenarioIds': [], 'stats': {'total': 1, 'passed': 1, 'failed': 0, 'blocked': 0}, 'snapshot': {'cases': [case], 'scenarios': [], 'environment': env, 'collections': {}}, 'results': [{'id': f'result-{i}', 'caseId': case['id'], 'name': case['title'], 'status': 'passed', 'assertions': [], 'logs': [], 'durationMs': 1}], 'logs': []}
                conn.execute(insert(store.jobs).values(id=run['id'], status='passed', payload=store._encode(run), created=1000 + i, cancel=0))
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level='error'))
    thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
    thread.start()
    yield f'http://127.0.0.1:{port}', case, env
    server.should_exit = True
    thread.join(timeout=10)
    sock.close()


@pytest.fixture
def page(workspace):
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={'width': 1440, 'height': 900})
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(workspace[0], wait_until='networkidle')
        yield page
        browser.close()
        assert not errors, errors


def test_change_lifecycle_and_empty_filter_recovery(page, workspace):
    page.goto(workspace[0] + '/changes', wait_until='networkidle')
    expect(page.get_by_role('cell', name='未分析')).to_be_visible()
    page.get_by_label('搜索变更').fill('no-match')
    page.get_by_role('button', name='清除筛选').first.click()
    expect(page.get_by_role('button', name='付款变更', exact=True)).to_be_visible()


def test_round1_case_domain_change_releases_capability(page, workspace):
    base, case, _ = workspace
    domain = page.request.post(base + '/api/domains', data={'name': '退款域', 'systemId': case['systemId']}).json()
    cap = page.request.post(base + '/api/modules', data={'name': '退款能力', 'systemId': case['systemId'], 'domainId': domain['id']}).json()
    page.request.post(base + '/api/cases', data={'title': '退款成功', 'systemId': case['systemId'], 'moduleId': cap['id'], 'type': 'API', 'priority': 'P1', 'automation': 'http', 'request': {'url': '/health'}})
    page.goto(base + '/cases?module=' + case['moduleId'] + '&priority=P1&sort=title', wait_until='networkidle')
    expect(page.get_by_role('button', name='付款成功', exact=True)).to_be_visible()
    page.get_by_label('所属域').select_option(domain['id'])
    expect(page.get_by_role('button', name='退款成功', exact=True)).to_be_visible()
    assert 'module=' not in page.url
    assert 'priority=P1' in page.url and 'sort=title' in page.url
    page.get_by_label('所属系统').select_option(case['systemId'])
    assert 'domain=' not in page.url
    expect(page.get_by_role('button', name='付款成功', exact=True)).to_be_visible()


def test_round1_runs_empty_filter_can_reset(page, workspace):
    page.goto(workspace[0] + '/runs?q=does-not-exist&status=failed&size=50', wait_until='networkidle')
    expect(page.get_by_role('heading', name='没有匹配的任务')).to_be_visible()
    page.get_by_role('button', name='清除筛选', exact=True).click(timeout=2000)
    expect(page.get_by_label('搜索任务')).to_have_value('')
    expect(page.get_by_label('执行状态')).to_have_value('')
    expect(page.get_by_label('每页条数')).to_have_value('50')
    expect(page.locator('.runs-table tbody tr')).to_have_count(8)
    page.reload(wait_until='networkidle')
    expect(page.get_by_label('搜索任务')).to_have_value('')
    expect(page.locator('.runs-table tbody tr')).to_have_count(8)


def test_round2_full_json_requires_apply_before_save(page, workspace):
    base, case, _ = workspace
    created = page.request.post(base + '/api/cases', data={**case, 'id': None, 'title': 'JSON 编辑专用'}).json()
    page.goto(base + '/cases/' + created['id'], wait_until='networkidle')
    page.get_by_text('更多操作', exact=True).click()
    page.get_by_role('button', name='编辑用例', exact=True).click()
    dialog = page.get_by_role('dialog', name='编辑分支用例', exact=True)
    dialog.get_by_text('高级：完整用例 JSON', exact=True).click()
    dialog.get_by_role('button', name='读取当前表单', exact=True).click()
    editor = dialog.get_by_label('完整用例 JSON', exact=False)
    payload = json.loads(editor.input_value())
    payload['title'] = 'JSON 修改已保存'
    editor.fill(json.dumps(payload, ensure_ascii=False))
    dialog.get_by_role('button', name='保存', exact=True).click()
    expect(dialog).to_be_visible()
    expect(dialog.get_by_role('alert')).to_contain_text('尚未应用')
    assert page.request.get(base + '/api/cases/' + created['id']).json()['title'] == 'JSON 编辑专用'
    # 失焦会把合法 JSON 格式化为 2 空格缩进：按语义比对，确认 JSON 未被表单状态覆盖。
    assert json.loads(editor.input_value()) == payload
    dialog.get_by_role('button', name='应用到表单', exact=True).click()
    dialog.get_by_role('button', name='保存', exact=True).click()
    expect(dialog).not_to_be_visible()
    expect(page.get_by_role('heading', name='JSON 修改已保存', exact=True)).to_be_visible()


def test_round2_editor_error_is_visible_and_focused(page, workspace):
    page.set_viewport_size({'width': 390, 'height': 844})
    page.goto(workspace[0] + '/cases/' + workspace[1]['id'], wait_until='networkidle')
    page.get_by_text('更多操作', exact=True).click()
    page.get_by_role('button', name='编辑用例', exact=True).click()
    dialog = page.get_by_role('dialog', name='编辑分支用例', exact=True)
    dialog.locator('summary', has_text='高级：请求头与超时').click()
    dialog.get_by_label('请求头 · JSON', exact=False).fill('{')
    dialog.get_by_role('button', name='保存', exact=True).click()
    error = dialog.get_by_role('alert')
    expect(error).to_contain_text('请求头')
    expect(error).to_be_in_viewport()
    expect(dialog.get_by_label('用例编辑错误', exact=True)).to_be_focused()
    dialog.get_by_label('请求头 · JSON', exact=False).fill('{}')
    dialog.get_by_role('button', name='保存', exact=True).click()
    expect(dialog).not_to_be_visible()


def test_round2_repeated_invalid_json_returns_focus_to_error(page, workspace):
    page.set_viewport_size({'width': 390, 'height': 844})
    page.goto(workspace[0] + '/cases/' + workspace[1]['id'], wait_until='networkidle')
    page.get_by_text('更多操作', exact=True).click()
    page.get_by_role('button', name='编辑用例', exact=True).click()
    dialog = page.get_by_role('dialog', name='编辑分支用例', exact=True)
    dialog.get_by_text('高级：完整用例 JSON', exact=True).click()
    for invalid in ['{', '[']:
        dialog.get_by_label('完整用例 JSON', exact=False).fill(invalid)
        dialog.get_by_role('button', name='应用到表单', exact=True).click()
        expect(dialog.get_by_role('alert')).to_contain_text('完整用例：JSON 格式无效')
        expect(dialog.get_by_role('alert')).to_be_in_viewport()
        expect(dialog.get_by_label('用例编辑错误', exact=True)).to_be_focused()
    dialog.get_by_role('button', name='放弃 JSON 修改', exact=True).click()
    dialog.get_by_role('button', name='取消', exact=True).click()
    expect(dialog).not_to_be_visible()


@pytest.mark.parametrize('width', [390, 695, 900, 1440])
def test_round3_more_columns_respects_explicit_choice(page, workspace, width):
    page.set_viewport_size({'width': width, 'height': 844})
    page.goto(workspace[0] + '/cases', wait_until='networkidle')
    table = page.locator('.cases-table')
    expect(table.get_by_role('columnheader')).to_have_count(4)
    page.get_by_role('button', name='显示更多列', exact=True).click()
    expect(table.get_by_role('columnheader')).to_have_count(8)
    expect(table.get_by_role('columnheader', name='最近执行', exact=True)).to_be_visible()
    assert table.locator('summary').first.bounding_box()['height'] < 48, 'More actions must not wrap into a vertical word stack'
    assert page.evaluate('() => document.documentElement.scrollWidth <= innerWidth')
    if width <= 900:
        scroller = table.locator('..')
        assert scroller.evaluate('(el) => el.scrollWidth > el.clientWidth')
        table.get_by_role('button', name='快速执行 付款成功', exact=True).scroll_into_view_if_needed()
        scroller.evaluate('(el) => { el.scrollLeft = el.scrollWidth; }')
        expect(table.get_by_role('button', name='快速执行 付款成功', exact=True)).to_be_in_viewport()
    page.get_by_role('button', name='收起次要列', exact=True).click()
    expect(table.get_by_role('columnheader')).to_have_count(4)
    assert page.evaluate('() => document.documentElement.scrollWidth <= innerWidth')


def test_round3_mobile_navigation_contains_and_restores_focus(page):
    page.set_viewport_size({'width': 390, 'height': 844})
    trigger = page.get_by_role('button', name='打开导航菜单', exact=True)
    trigger.click()
    expect(page.get_by_role('link', name='工作台概览', exact=True)).to_be_focused()
    for _ in range(18):
        page.keyboard.press('Tab')
        assert page.evaluate("() => !!document.activeElement.closest('.sidebar, .mobile-scrim')")
    for _ in range(18):
        page.keyboard.press('Shift+Tab')
        assert page.evaluate("() => !!document.activeElement.closest('.sidebar, .mobile-scrim')")
    page.keyboard.press('Escape')
    expect(trigger).to_be_focused()
    expect(trigger).to_have_attribute('aria-expanded', 'false')
    trigger.click()
    page.get_by_role('link', name='测试用例', exact=False).click()
    expect(trigger).to_be_focused()
    expect(page.get_by_role('heading', name='测试用例', exact=True)).to_be_visible()
    trigger.click()
    page.set_viewport_size({'width': 1440, 'height': 900})
    expect(page.get_by_role('link', name='测试用例', exact=False)).to_be_visible()
    expect(page.get_by_role('button', name='新建用例', exact=True).first).to_be_enabled()
    assert not page.locator('.main-shell').evaluate('(el) => el.inert')


def test_five_round1_scenario_error_is_visible_and_focused(page, workspace):
    base, case, _ = workspace
    scenario = page.request.post(base + '/api/scenarios', data={'name': '长场景校验', 'steps': [{'caseId': case['id'], 'variables': {}, 'extract': []} for _ in range(4)]}).json()
    page.set_viewport_size({'width': 390, 'height': 844})
    page.goto(base + '/scenarios/' + scenario['id'], wait_until='networkidle')
    page.get_by_role('button', name='编辑与排序', exact=True).click()
    dialog = page.get_by_role('dialog', name='编辑回归场景', exact=True)
    dialog.locator('summary', has_text='高级：变量传递').nth(3).click()
    dialog.get_by_label('步骤 4 输入变量 · JSON', exact=False).fill('{')
    dialog.get_by_role('button', name='保存', exact=True).click()
    expect(dialog.get_by_role('alert')).to_contain_text('步骤 4 变量')
    expect(dialog.get_by_role('alert')).to_be_in_viewport()
    expect(dialog.get_by_label('场景编辑错误', exact=True)).to_be_focused()
    if os.environ.get('FIVE_CAPTURE') == '1':
        page.screenshot(path=str(ROOT / 'artifacts' / 'five-round1-scenario-error-390.png'))
    dialog.get_by_label('步骤 4 输入变量 · JSON', exact=False).fill('{}')
    dialog.get_by_role('button', name='保存', exact=True).click()
    expect(dialog).not_to_be_visible()


def test_five_round1_scenario_freezes_pending_save(page, workspace):
    base, case, _ = workspace
    scenario = page.request.post(base + '/api/scenarios', data={'name': '慢保存场景', 'steps': [{'caseId': case['id']}]}).json()
    page.goto(base + '/scenarios/' + scenario['id'], wait_until='networkidle')
    page.get_by_role('button', name='编辑与排序', exact=True).click()
    dialog = page.get_by_role('dialog', name='编辑回归场景', exact=True)
    held = []
    page.route('**/api/scenarios/' + scenario['id'], lambda route: held.append(route))
    set_editor_title(dialog, '场景名称', '待保存名称')
    dialog.get_by_role('button', name='保存', exact=True).click()
    expect(dialog).to_have_attribute('aria-busy', 'true')
    expect(title_view(dialog, '场景名称')).to_be_disabled()
    expect(dialog.get_by_role('button', name='添加步骤', exact=True)).to_be_disabled()
    expect(dialog.get_by_role('button', name='删除步骤 1', exact=True)).to_be_disabled()
    assert held
    held[0].fulfill(status=503, json={'detail': '暂不可用，请重试'})
    expect(dialog.get_by_role('alert')).to_contain_text('暂不可用')
    expect(title_view(dialog, '场景名称')).to_be_enabled()
    expect(title_view(dialog, '场景名称')).to_contain_text('待保存名称')
    page.unroute('**/api/scenarios/' + scenario['id'])
    dialog.get_by_role('button', name='保存', exact=True).click()
    expect(dialog).not_to_be_visible()
    expect(page.get_by_role('heading', name='待保存名称', exact=True)).to_be_visible()


def test_five_round2_stale_json_and_lossless_tags(page, workspace):
    base, case, _ = workspace
    created = page.request.post(base + '/api/cases', data={**case, 'id': None, 'title': '快照冲突用例', 'tags': ['smoke,payment']}).json()
    page.goto(base + '/cases/' + created['id'], wait_until='networkidle')
    page.get_by_text('更多操作', exact=True).click()
    page.get_by_role('button', name='编辑用例', exact=True).click()
    dialog = page.get_by_role('dialog', name='编辑分支用例', exact=True)
    dialog.get_by_text('高级：完整用例 JSON', exact=True).click()
    dialog.get_by_role('button', name='读取当前表单', exact=True).click()
    editor = dialog.get_by_label('完整用例 JSON', exact=False)
    payload = json.loads(editor.input_value())
    assert payload['tags'] == ['smoke,payment']
    payload['priority'] = 'P0'
    dialog.get_by_label('请求 URL *', exact=False).fill('/newer-request')
    editor.fill(json.dumps(payload, ensure_ascii=False))
    prompts = []
    def dismiss(prompt):
        prompts.append(prompt.message)
        prompt.dismiss()
    page.once('dialog', dismiss)
    dialog.get_by_role('button', name='应用到表单', exact=True).click()
    assert len(prompts) == 1 and '覆盖' in prompts[0]
    expect(dialog.get_by_label('请求 URL *', exact=False)).to_have_value('/newer-request')
    # 失焦会把合法 JSON 格式化为 2 空格缩进：按语义比对，确认 JSON 未被表单状态覆盖。
    assert json.loads(editor.input_value()) == payload
    if os.environ.get('FIVE_CAPTURE') == '1':
        page.screenshot(path=str(ROOT / 'artifacts' / 'five-round2-json-retained-1440.png'))
    page.once('dialog', lambda prompt: prompt.accept())
    dialog.get_by_role('button', name='应用到表单', exact=True).click()
    expect(dialog.get_by_label('请求 URL *', exact=False)).to_have_value('/health')
    dialog.get_by_role('button', name='保存', exact=True).click()
    expect(dialog).not_to_be_visible()
    saved = page.request.get(base + '/api/cases/' + created['id']).json()
    assert saved['tags'] == ['smoke,payment'] and saved['priority'] == 'P0'


def test_five_round3_import_recovers_from_file_error(page, workspace, tmp_path):
    oversized = tmp_path / 'too-large.json'
    with oversized.open('wb') as output:
        output.truncate(20 * 1024 * 1024 + 1)
    page.set_viewport_size({'width': 390, 'height': 844})
    page.goto(workspace[0] + '/import', wait_until='networkidle')
    page.get_by_role('combobox', name='资产类型', exact=True).select_option('postman')
    page.get_by_label('Collection JSON 文件', exact=True).set_input_files(str(oversized))
    expect(page.get_by_role('alert')).to_contain_text('文件超过 20MB')
    page.get_by_label('或粘贴 Collection JSON *', exact=True).fill((ROOT / 'examples' / 'shop.postman_collection.json').read_text())
    page.get_by_role('combobox', name='目标系统 *', exact=True).select_option(workspace[1]['systemId'])
    page.get_by_text('可选：导入 Postman Environment 变量', exact=True).click()
    page.get_by_role('textbox', name='Environment JSON', exact=True).fill('[]')
    page.get_by_role('button', name='确认映射并导入', exact=True).click()
    expect(page.get_by_role('alert')).to_contain_text('Postman Environment 必须为 JSON 对象')
    expect(page.get_by_role('alert')).to_be_in_viewport()
    expect(page.get_by_label('导入错误', exact=True)).to_be_focused()
    if os.environ.get('FIVE_CAPTURE') == '1':
        page.screenshot(path=str(ROOT / 'artifacts' / 'five-round3-import-error-390.png'))
    page.get_by_role('textbox', name='Environment JSON', exact=True).fill('')
    page.get_by_role('button', name='确认映射并导入', exact=True).click()
    expect(page.get_by_role('heading', name='导入完成', exact=True)).to_be_visible()
    expect(page.get_by_role('alert')).to_have_count(0)
    expect(page.get_by_role('button', name='此 Collection 已导入', exact=True)).to_be_disabled()


def test_five_round4_run_filters_never_show_previous_query(page, workspace):
    page.goto(workspace[0] + '/runs?status=passed&size=50', wait_until='networkidle')
    expect(page.locator('.runs-table tbody tr')).to_have_count(8)
    held = []
    pattern = '**/api/runs?*status=failed*'
    page.route(pattern, lambda route: held.append(route))
    page.get_by_role('button', name='仅看失败', exact=True).click()
    expect(page.get_by_role('button', name='仅看失败', exact=True)).to_have_attribute('aria-pressed', 'true')
    expect(page.locator('.runs-table tbody tr')).to_have_count(0)
    expect(page.get_by_text('正在加载真实工作区数据…', exact=True)).to_be_visible()
    expect(page.get_by_role('navigation', name='执行记录分页')).to_have_count(0)
    assert held
    held[0].fulfill(status=503, json={'detail': '筛选查询暂不可用'})
    expect(page.get_by_role('alert')).to_contain_text('筛选查询暂不可用')
    expect(page.get_by_role('heading', name='无法加载执行记录', exact=True)).to_be_visible()
    expect(page.locator('.runs-table tbody tr')).to_have_count(0)
    if os.environ.get('FIVE_CAPTURE') == '1':
        page.screenshot(path=str(ROOT / 'artifacts' / 'five-round4-query-failed-1440.png'), full_page=True)
    page.unroute(pattern)
    page.get_by_role('button', name='重试', exact=True).click()
    expect(page.get_by_role('heading', name='没有匹配的任务', exact=True)).to_be_visible()
    page.get_by_role('button', name='清除筛选', exact=True).click()
    expect(page.locator('.runs-table tbody tr')).to_have_count(8)
    expect(page.get_by_label('每页条数')).to_have_value('50')


def test_five_round4_same_query_failure_keeps_labeled_last_result(page, workspace):
    page.goto(workspace[0] + '/runs?status=passed', wait_until='networkidle')
    expect(page.locator('.runs-table tbody tr')).to_have_count(8)
    pattern = '**/api/runs?*status=passed*'
    page.route(pattern, lambda route: route.fulfill(status=503, json={'detail': '同步暂不可用'}))
    page.get_by_role('button', name='刷新', exact=True).click()
    expect(page.get_by_role('alert')).to_contain_text('同步中断，显示最后收到的数据')
    expect(page.locator('.runs-table tbody tr')).to_have_count(8)
    page.unroute(pattern)
    page.get_by_role('button', name='重试', exact=True).click()
    expect(page.get_by_role('alert')).to_have_count(0)
    expect(page.locator('.runs-table tbody tr')).to_have_count(8)


def test_global_search_includes_history_and_capability(page):
    search = page.get_by_role('search').locator('input')
    search.fill('历史唯一任务')
    expect(page.get_by_role('button', name='历史唯一任务')).to_be_visible()
    search.fill('付款能力')
    expect(page.get_by_role('button', name='付款能力')).to_be_visible()
    search.press('ArrowDown')
    search.press('Enter')
    expect(page).to_have_url(__import__('re').compile(r'/capabilities/'))


def test_search_failure_is_not_reported_as_no_results(page):
    pattern = '**/api/runs?limit=4&q=*'
    page.route(pattern, lambda route: route.fulfill(status=503, json={'detail': '暂不可用'}))
    search = page.get_by_role('search').locator('input')
    search.fill('历史唯一任务')
    expect(page.get_by_role('alert')).to_contain_text('历史任务搜索失败')
    expect(page.get_by_text('没有匹配结果，请换一个名称、标签或 ID。')).to_have_count(0)
    page.unroute(pattern)
    page.get_by_role('button', name='重试', exact=True).click()
    expect(page.get_by_role('button', name='历史唯一任务')).to_be_visible()
    search.fill('不存在的记录')
    expect(page.get_by_role('button', name='历史唯一任务')).to_have_count(0)
    expect(page.get_by_text('没有匹配结果，请换一个名称、标签或 ID。')).to_be_visible()
    search.press('Enter')
    assert page.url.endswith('/'), 'An empty global search must not silently open the cases page'


def test_search_keeps_tab_focus_inside_suggestions(page):
    search = page.get_by_role('search').locator('input')
    search.fill('付款能力')
    suggestion = page.get_by_role('button', name='付款能力')
    expect(suggestion).to_be_visible()
    search.press('Tab')
    expect(suggestion).to_be_focused()
    page.wait_for_function("() => document.querySelector('.search-pop') && !document.querySelector('.search-pop [role=status]')")
    expect(suggestion).to_be_focused()
    page.keyboard.press('Enter')
    expect(page).to_have_url(__import__('re').compile(r'/capabilities/'))


def test_delayed_history_does_not_change_keyboard_selection(page):
    held = []
    page.route('**/api/runs?limit=4&q=*', lambda route: held.append(route))
    search = page.get_by_role('search').locator('input')
    search.fill('付款变更')
    selected = page.get_by_role('button', name='付款变更', exact=True)
    expect(selected).to_be_visible()
    search.press('ArrowDown')
    expect(selected).to_have_class(__import__('re').compile('active'))
    page.wait_for_function("() => document.querySelector('.search-pop [role=status]') !== null")
    for _ in range(20):
        if held:
            break
        page.wait_for_timeout(25)
    assert held
    held[0].fulfill(json={'items': [{'id': 'late-run', 'name': '付款变更执行记录', 'status': 'passed'}], 'total': 1, 'activeTotal': 0, 'limit': 4, 'offset': 0})
    expect(page.get_by_role('button', name='付款变更执行记录')).to_be_visible()
    expect(selected).to_have_class(__import__('re').compile('active'))
    search.press('Enter')
    expect(page).to_have_url(__import__('re').compile(r'/changes/'))


def test_narrow_navigation_releases_content_width(page):
    page.set_viewport_size({'width': 695, 'height': 700})
    expect(page.get_by_role('button', name='打开导航菜单')).to_be_visible()
    assert page.locator('.main-shell').evaluate('(el) => el.getBoundingClientRect().left') == 0
    page.get_by_role('button', name='打开导航菜单').click()
    expect(page.get_by_role('link', name='测试用例')).to_be_visible()


def test_workspace_prioritizes_next_action_over_inventory(page):
    hero = page.locator('.hero').bounding_box()
    expect(page.locator('.workspace-inventory')).to_be_visible()
    stats = page.locator('.workspace-inventory').bounding_box()
    assert hero['y'] < stats['y']
    expect(page.get_by_text('工作区快捷入口', exact=True)).to_have_count(0)


def test_real_analysis_refresh_preserves_wizard_selection(page, workspace):
    response = page.request.post(workspace[0] + '/api/changes', data={'title': '联调变更', 'description': '付款行为调整', 'modules': [workspace[1]['moduleId']]})
    assert response.ok
    change = response.json()
    page.goto(workspace[0] + '/regression?change=' + change['id'], wait_until='networkidle')
    page.get_by_role('button', name='运行规则分析', exact=True).click()
    expect(page.get_by_role('button', name='重新分析', exact=True)).to_be_visible()
    page.get_by_role('button', name='下一步', exact=True).click()
    expect(page.get_by_role('button', name='仅看已选')).to_be_visible()
    expect(page.get_by_role('checkbox', name=__import__('re').compile('付款成功'))).to_be_checked()
    page.get_by_role('button', name='下一步', exact=True).click()
    expect(page.get_by_role('button', name='创建并开始执行', exact=True)).to_be_visible()
    assert page.request.get(workspace[0] + '/api/runs').json()['total'] == 8


def test_coverage_exposes_environment_and_distinct_units(page, workspace):
    page.goto(workspace[0] + '/coverage', wait_until='networkidle')
    expect(page.get_by_label('执行环境')).to_be_visible()
    expect(page.get_by_text('执行覆盖', exact=True).first).to_be_visible()
    expect(page.get_by_text('最近通过', exact=True).first).to_be_visible()
    expect(page.get_by_text('只看缺口与最近未通过')).to_be_visible()
    expect(page.get_by_text('当前环境与时间窗口内共有 8 个完成任务', exact=False)).to_be_visible()
    page.get_by_label('执行环境').select_option(workspace[2]['id'])
    expect(page).to_have_url(__import__('re').compile('environment='))
    expect(page.get_by_text('当前环境与时间窗口内共有 8 个完成任务', exact=False)).to_be_visible()
    page.get_by_label('执行环境').select_option('')
    expect(page.get_by_text('当前环境与时间窗口内共有 8 个完成任务', exact=False)).to_be_visible()


def test_round1_first_run_empty_state_has_next_action(page, workspace):
    page.route('**/api/runs?*', lambda route: route.fulfill(json={'items': [], 'total': 0, 'activeTotal': 0, 'limit': 20, 'offset': 0}))
    page.goto(workspace[0] + '/runs', wait_until='networkidle')
    page.locator('main .empty').get_by_role('link', name='发起回归', exact=True).click()
    expect(page).to_have_url(__import__('re').compile(r'/regression$'))


@pytest.mark.parametrize('entry', ['list', 'detail'])
def test_five_round5_rerun_preserves_change_and_uses_latest_case(page, workspace, entry):
    base, template, env = workspace
    created = page.request.post(base + '/api/cases', data={**template, 'id': None, 'title': '重跑链路用例-' + entry}).json()
    change = page.request.post(base + '/api/changes', data={'title': '重跑关联变更-' + entry, 'description': '重跑验证归属', 'modules': [template['moduleId']]}).json()
    original = page.request.post(base + '/api/runs', data={'name': '重跑来源-' + entry, 'environmentId': env['id'], 'caseIds': [created['id']], 'scenarioIds': [], 'changeId': change['id']}).json()
    assert page.request.post(base + '/api/runs/' + original['id'] + '/cancel').ok
    assert page.request.put(base + '/api/cases/' + created['id'], data={**created, 'request': {**created['request'], 'url': '/latest-request'}}).ok
    page.goto(base + ('/runs?q=' + original['name'] if entry == 'list' else '/runs/' + original['id']), wait_until='networkidle')
    page.get_by_role('button', name='按最新配置重跑 ' + original['name'] if entry == 'list' else '按最新配置重跑', exact=True).click()
    dialog = page.get_by_role('dialog', name='快速执行 · 一步发起', exact=True)
    expect(dialog.get_by_role('combobox', name='执行环境 *', exact=True)).to_have_value(env['id'])
    if os.environ.get('FIVE_CAPTURE') == '1':
        page.screenshot(path=str(ROOT / 'artifacts' / f'five-round5-rerun-{entry}-1440.png'))
        page.set_viewport_size({'width': 390, 'height': 844})
        page.evaluate('() => { document.documentElement.dataset.theme = "dark"; }')
        expect(dialog.get_by_role('button', name='开始执行', exact=True)).to_be_in_viewport()
        assert dialog.evaluate('(el) => el.scrollWidth <= el.clientWidth + 1')
        page.screenshot(path=str(ROOT / 'artifacts' / f'five-round5-rerun-{entry}-dark-390.png'), animations='disabled')
    with page.expect_response(lambda response: response.url == base + '/api/runs' and response.request.method == 'POST') as response:
        dialog.get_by_role('button', name='开始执行', exact=True).click()
    rerun = response.value.json()
    assert rerun.get('changeId') == change['id'], 'Latest-config reruns must retain their original change association'
    assert rerun['id'] != original['id']
    expect(dialog).not_to_be_visible()
    expect(page.locator('.meta-row').get_by_role('link', name=change['title'], exact=True)).to_be_visible()
    assert page.request.get(base + '/api/runs/' + original['id']).json()['configurationChanges']
    assert page.request.get(base + '/api/runs/' + rerun['id']).json()['configurationChanges'] == []
    assert page.request.post(base + '/api/runs/' + rerun['id'] + '/cancel').ok


@pytest.mark.skipif(os.environ.get('FIVE_CAPTURE') != '1', reason='Opt-in five-round visual evidence capture')
def test_capture_five_round_surfaces(page, workspace):
    for theme in ['light', 'dark']:
        page.evaluate('(theme) => localStorage.setItem("radar-theme", theme)', theme)
        for width in [390, 1440]:
            page.set_viewport_size({'width': width, 'height': 900})
            for route, surface in [('/scenarios', 'scenarios'), ('/import', 'import'), ('/runs?status=passed', 'runs')]:
                page.goto(workspace[0] + route, wait_until='networkidle')
                expect(page.locator('main h1')).to_be_visible()
                expect(page.locator('html')).to_have_attribute('data-theme', theme)
                assert page.evaluate('() => document.documentElement.scrollWidth <= innerWidth')
                page.screenshot(path=str(ROOT / 'artifacts' / f'five-round-{surface}-{theme}-{width}.png'), full_page=True)


@pytest.mark.skipif(os.environ.get('UX_CAPTURE') != '1', reason='Opt-in visual evidence capture')
def test_capture_three_round_states(page, workspace):
    for theme in ['light', 'dark']:
        page.evaluate('(theme) => { localStorage.setItem("radar-theme", theme); document.documentElement.dataset.theme = theme; }', theme)
        for width in [390, 1440]:
            page.set_viewport_size({'width': width, 'height': 900})
            page.goto(workspace[0] + '/cases', wait_until='networkidle')
            page.get_by_role('button', name='显示更多列', exact=True).click()
            page.screenshot(path=str(ROOT / 'artifacts' / f'three-round-cases-{theme}-{width}.png'), full_page=True)
            if width == 390:
                page.get_by_role('button', name='打开导航菜单', exact=True).click()
                page.wait_for_function("() => Math.abs(document.querySelector('.sidebar').getBoundingClientRect().x) < 1")
                page.screenshot(path=str(ROOT / 'artifacts' / f'three-round-navigation-{theme}.png'), animations='disabled')
                page.keyboard.press('Escape')
            page.goto(workspace[0] + '/runs?q=not-found', wait_until='networkidle')
            page.screenshot(path=str(ROOT / 'artifacts' / f'three-round-empty-{theme}-{width}.png'), full_page=True)
            page.goto(workspace[0] + '/cases/' + workspace[1]['id'], wait_until='networkidle')
            page.get_by_text('更多操作', exact=True).click()
            page.get_by_role('button', name='编辑用例', exact=True).click()
            dialog = page.get_by_role('dialog', name='编辑分支用例', exact=True)
            dialog.locator('summary', has_text='高级：请求头与超时').click()
            dialog.get_by_label('请求头 · JSON', exact=False).fill('{')
            dialog.get_by_role('button', name='保存', exact=True).click()
            expect(dialog.get_by_role('alert')).to_be_in_viewport()
            page.screenshot(path=str(ROOT / 'artifacts' / f'three-round-error-{theme}-{width}.png'))
            dialog.get_by_label('请求头 · JSON', exact=False).fill('{}')
            dialog.get_by_role('button', name='取消', exact=True).click()
            expect(dialog).not_to_be_visible()


@pytest.mark.skipif(os.environ.get('UX_CAPTURE') != '1', reason='Opt-in visual evidence capture')
def test_capture_responsive_surfaces(page, workspace):
    for width, height, route, surface in [(1440, 900, '/', 'overview'), (1440, 900, '/cases', 'cases'), (1440, 900, '/coverage?view=all', 'coverage'), (695, 850, '/', 'overview'), (390, 844, '/', 'overview'), (390, 844, '/cases', 'cases'), (390, 844, '/import', 'import')]:
        page.set_viewport_size({'width': width, 'height': height})
        page.goto(workspace[0] + route, wait_until='networkidle')
        expect(page.locator('main h1')).to_be_visible()
        assert page.evaluate('() => document.documentElement.scrollWidth <= innerWidth')
        page.screenshot(path=str(ROOT / 'artifacts' / f'experience-refresh-{surface}-{width}.png'), full_page=True)
    page.goto(workspace[0] + '/cases', wait_until='networkidle')
    page.get_by_role('button', name='新建用例', exact=True).first.click()
    dialog = page.get_by_role('dialog', name='新建分支用例', exact=True)
    expect(dialog).to_be_visible()
    assert dialog.evaluate('(el) => el.scrollWidth <= el.clientWidth + 1')
    page.screenshot(path=str(ROOT / 'artifacts' / 'experience-refresh-editor-390.png'))


@pytest.mark.parametrize('entity,opener,dialog_name,field', [
    ('systems', '编辑系统 体验商城', '编辑系统', '系统名称'),
    ('domains', '编辑域 体验商城 / 核心域', '编辑域', '域名称'),
    ('modules', '编辑能力 体验商城 / 付款能力', '编辑能力', '能力名称'),
    ('changes', '编辑', '编辑变更', '变更标题'),
])
def test_cycle2_round1_editors_freeze_pending_save(page, workspace, entity, opener, dialog_name, field):
    base, case, _ = workspace
    records = page.request.get(base + '/api/' + entity).json()
    record = records[0]
    route = '/changes/' + record['id'] if entity == 'changes' else '/systems'
    page.goto(base + route, wait_until='networkidle')
    page.get_by_role('button', name=opener, exact=True).click()
    dialog = page.get_by_role('dialog', name=dialog_name, exact=True)
    held = []
    endpoint = '**/api/' + entity + '/' + record['id']
    page.route(endpoint, lambda route: held.append(route))
    set_editor_title(dialog, field, '提交前的修改')
    dialog.get_by_role('button', name='保存', exact=True).click()
    expect(dialog).to_have_attribute('aria-busy', 'true')
    expect(title_view(dialog, field)).to_be_disabled()
    assert dialog.locator('input:enabled:not([type=hidden]), textarea:enabled, select:enabled').count() == 0
    assert held[0].request.post_data_json['title' if entity == 'changes' else 'name'] == '提交前的修改'
    held[0].fulfill(status=503, json={'detail': '隔离慢保存失败，请重试'})
    expect(dialog.get_by_role('alert')).to_contain_text('慢保存失败')
    expect(title_view(dialog, field)).to_be_enabled()
    expect(title_view(dialog, field)).to_contain_text('提交前的修改')
    if os.environ.get('CYCLE2_CAPTURE') == '1':
        page.screenshot(path=str(ROOT / 'artifacts' / f'cycle2-round1-{entity}.png'), animations='disabled')
    page.unroute(endpoint)
    dialog.get_by_role('button', name='保存', exact=True).click()
    expect(dialog).not_to_be_visible()
    assert page.request.get(base + '/api/' + entity + '/' + record['id']).json()['title' if entity == 'changes' else 'name'] == '提交前的修改'


def test_cycle2_round1_quick_run_freezes_target(page, workspace):
    base, case, env = workspace
    page.goto(base + '/cases', wait_until='networkidle')
    page.get_by_role('button', name='快速执行 付款成功', exact=True).click()
    dialog = page.get_by_role('dialog', name='快速执行 · 一步发起', exact=True)
    dialog.get_by_role('combobox', name='执行环境 *', exact=True).select_option(env['id'])
    held = []
    page.route('**/api/runs', lambda route: held.append(route))
    dialog.get_by_role('button', name='开始执行', exact=True).click()
    expect(dialog).to_have_attribute('aria-busy', 'true')
    expect(dialog.get_by_role('combobox', name='执行环境 *', exact=True)).to_be_disabled()
    expect(dialog.get_by_role('textbox', name='任务名称 *', exact=True)).to_be_disabled()
    assert held[0].request.post_data_json['environmentId'] == env['id']
    held[0].fulfill(status=503, json={'detail': '隔离任务提交失败'})
    expect(dialog.get_by_role('alert').first).to_contain_text('提交失败')
    expect(dialog.get_by_role('combobox', name='执行环境 *', exact=True)).to_be_enabled()
    page.unroute('**/api/runs')
    with page.expect_response(lambda r: r.request.method == 'POST' and r.url.endswith('/api/runs')) as response:
        dialog.get_by_role('button', name='开始执行', exact=True).click()
    run = response.value.json()
    assert run['environmentId'] == env['id']
    expect(dialog).not_to_be_visible()
    assert page.request.post(base + '/api/runs/' + run['id'] + '/cancel').ok


def test_cycle2_round2_case_selection_survives_detail_and_stays_scoped(page, workspace):
    base, case, env = workspace
    second = page.request.post(base + '/api/cases', data={**case, 'id': None, 'title': '付款失败'}).json()
    page.goto(base + '/cases?q=付款&sort=title', wait_until='networkidle')
    page.get_by_role('checkbox', name='全选筛选结果', exact=True).check()
    # 列表选中不再跳整页：标题按钮选中写入 ?sel=，回退恢复未选中但保留勾选。
    page.get_by_role('button', name='付款成功', exact=True).click()
    expect(page).to_have_url(re.compile(r'[?&]sel='))
    page.go_back()
    expect(page.get_by_role('checkbox', name='选择用例 付款成功', exact=True)).to_be_checked()
    expect(page.get_by_role('checkbox', name='选择用例 付款失败', exact=True)).to_be_checked()
    assert 'q=' in page.url and 'sort=title' in page.url
    page.get_by_role('textbox', name='搜索用例', exact=True).fill('付款成功')
    page.get_by_role('button', name='批量执行', exact=True).click()
    dialog = page.get_by_role('dialog', name='快速执行 · 一步发起', exact=True)
    expect(dialog.get_by_text('1 个独立用例', exact=True)).to_be_visible()
    dialog.get_by_role('combobox', name='执行环境 *', exact=True).select_option(env['id'])
    with page.expect_response(lambda r: r.request.method == 'POST' and r.url.endswith('/api/runs')) as response:
        dialog.get_by_role('button', name='开始执行', exact=True).click()
    run = response.value.json()
    assert run['caseIds'] == [case['id']]
    assert page.request.post(base + '/api/runs/' + run['id'] + '/cancel').ok
    page.locator('nav a[href="/cases"]').click()
    expect(page.get_by_role('checkbox', name='选择用例 付款失败', exact=True)).to_be_checked()
    assert page.request.delete(base + '/api/cases/' + second['id']).ok
    page.get_by_role('button', name='刷新工作区数据', exact=True).click()
    expect(page.get_by_role('checkbox', name='选择用例 付款失败', exact=True)).to_have_count(0)
    expect(page.get_by_text('1 个已选', exact=True)).to_be_visible()
    if os.environ.get('CYCLE2_CAPTURE') == '1':
        page.screenshot(path=str(ROOT / 'artifacts' / 'cycle2-round2-selection.png'), animations='disabled')
    page.get_by_role('button', name='清除选择', exact=True).click()
    expect(page.get_by_role('button', name='批量执行', exact=True)).to_have_count(0)


@pytest.mark.parametrize('return_early', [False, True], ids=['return-after', 'return-before'])
def test_cycle2_round3_import_result_survives_pending_navigation(page, workspace, return_early):
    base, case, _ = workspace
    page.goto(base + '/import', wait_until='networkidle')
    page.get_by_role('combobox', name='资产类型', exact=True).select_option('postman')
    page.get_by_role('combobox', name='目标系统 *', exact=True).select_option(case['systemId'])
    collection = {'info': {'name': '跨页导入', 'schema': 'https://schema.getpostman.com/json/collection/v2.1.0/collection.json'}, 'item': [{'name': '跨页请求', 'request': {'method': 'GET', 'url': 'http://127.0.0.1:1/health', 'header': [{'key': 'Authorization', 'value': 'cycle2-private-import-token'}]}}]}
    page.get_by_role('textbox', name='或粘贴 Collection JSON *', exact=True).fill(json.dumps(collection))
    held = []
    page.route('**/api/import/postman', lambda route: held.append(route))
    page.get_by_role('button', name='确认映射并导入', exact=True).click()
    expect(page.locator('fieldset[aria-busy="true"]')).to_be_visible()
    page.get_by_role('link', name='环境管理', exact=True).click()
    expect(page.get_by_role('heading', name='环境管理', exact=True)).to_be_visible()
    if return_early:
        page.get_by_role('link', name='导入测试资产', exact=True).click()
        expect(page.get_by_role('heading', name='导入测试资产', exact=True)).to_be_visible()
    assert held
    reply = held[0].fetch()
    assert reply.ok
    result = reply.json()
    held[0].fulfill(response=reply)
    page.wait_for_function('() => sessionStorage.getItem("radar-last-import") !== null')
    summary = page.evaluate('() => JSON.parse(sessionStorage.getItem("radar-last-import"))')
    assert summary == {key: result[key] for key in ['collectionId', 'count', 'scenarioId']}
    assert 'cycle2-private-import-token' not in page.evaluate('() => JSON.stringify(sessionStorage)')
    if not return_early:
        page.get_by_role('link', name='导入测试资产', exact=True).click()
    expect(page.get_by_role('heading', name='导入完成', exact=True)).to_be_visible()
    expect(page.get_by_role('link', name='查看生成的场景', exact=True)).to_have_attribute('href', '/scenarios/' + result['scenarioId'])
    page.reload(wait_until='networkidle')
    expect(page.get_by_role('heading', name='导入完成', exact=True)).to_be_visible()
    if os.environ.get('CYCLE2_CAPTURE') == '1':
        page.screenshot(path=str(ROOT / 'artifacts' / 'cycle2-round3-restored-import.png'), animations='disabled')
    page.get_by_role('button', name='收起', exact=True).click()
    page.reload(wait_until='networkidle')
    expect(page.get_by_role('heading', name='导入完成', exact=True)).to_have_count(0)


def test_cycle2_round4_reserved_target_secret_is_rejected(page, workspace):
    base, _, _ = workspace
    page.goto(base + '/environments', wait_until='networkidle')
    page.get_by_role('button', name='新建环境', exact=True).click()
    dialog = page.get_by_role('dialog', name='新建环境', exact=True)
    set_editor_title(dialog, '环境名称', '目标防混淆')
    dialog.get_by_role('textbox', name='基础 URL', exact=False).fill('http://127.0.0.1:1')
    dialog.locator('summary', has_text='密钥：新增 / 替换 / 删除').click()
    dialog.get_by_role('textbox', name='新增 / 替换密钥 · JSON', exact=False).fill('{"baseUrl":"http://127.0.0.1:2"}')
    submissions = []
    page.on('request', lambda request: submissions.append(request) if request.method == 'POST' and request.url.endswith('/api/environments') else None)
    dialog.get_by_role('button', name='保存', exact=True).click()
    expect(dialog.get_by_role('alert').first).to_contain_text('baseUrl')
    assert not submissions
    if os.environ.get('CYCLE2_CAPTURE') == '1':
        page.screenshot(path=str(ROOT / 'artifacts' / 'cycle2-round4-target-error.png'), animations='disabled')
    dialog.get_by_role('textbox', name='新增 / 替换密钥 · JSON', exact=False).fill('{"apiToken":"cycle2-test-token"}')
    dialog.get_by_role('button', name='保存', exact=True).click()
    expect(dialog).not_to_be_visible()
    saved = next(e for e in page.request.get(base + '/api/environments').json() if e['name'] == '目标防混淆')
    assert saved['baseUrl'] == 'http://127.0.0.1:1' and saved['secretKeys'] == ['apiToken']


def test_cycle2_round5_clean_settings_follow_refresh(page, workspace):
    base, _, _ = workspace
    page.goto(base + '/settings', wait_until='networkidle')
    assert page.request.put(base + '/api/settings', data={'ai': {'enabled': False, 'baseUrl': 'http://127.0.0.1:1/v1', 'model': 'remote-model'}}).ok
    page.get_by_role('button', name='刷新工作区数据', exact=True).click()
    expect(page.get_by_role('textbox', name='模型名称', exact=True)).to_have_value('remote-model')
    expect(page.get_by_role('button', name='保存 AI 配置', exact=True)).to_be_disabled()
    page.get_by_role('textbox', name='模型名称', exact=True).fill('local-model')
    page.get_by_role('button', name='保存 AI 配置', exact=True).click()
    expect(page.get_by_text('AI 配置已保存到后端。', exact=True)).to_be_visible()
    assert page.request.get(base + '/api/bootstrap').json()['settings']['ai']['model'] == 'local-model'


def test_cycle2_round5_dirty_settings_require_explicit_conflict_resolution(page, workspace):
    base, _, _ = workspace
    page.goto(base + '/settings', wait_until='networkidle')
    page.get_by_role('textbox', name='模型名称', exact=True).fill('unsaved-model')
    page.get_by_role('textbox', name='API Key（新增 / 替换）', exact=False).fill('cycle2-private-setting-key')
    assert page.request.put(base + '/api/settings', data={'ai': {'enabled': False, 'baseUrl': 'http://127.0.0.1:1/v1', 'model': 'newer-model'}}).ok
    page.get_by_role('button', name='刷新工作区数据', exact=True).click()
    expect(page.get_by_text('服务端 AI 配置已更新，当前修改尚未保存。请载入最新配置后重新编辑。', exact=True)).to_be_visible()
    expect(page.get_by_role('textbox', name='模型名称', exact=True)).to_have_value('unsaved-model')
    expect(page.get_by_role('button', name='保存 AI 配置', exact=True)).to_be_disabled()
    page.once('dialog', lambda dialog: dialog.dismiss())
    page.get_by_role('button', name='载入最新配置', exact=True).click()
    expect(page.get_by_role('textbox', name='模型名称', exact=True)).to_have_value('unsaved-model')
    if os.environ.get('CYCLE2_CAPTURE') == '1':
        page.screenshot(path=str(ROOT / 'artifacts' / 'cycle2-round5-settings-conflict.png'), animations='disabled')
    page.once('dialog', lambda dialog: dialog.accept())
    page.get_by_role('button', name='载入最新配置', exact=True).click()
    expect(page.get_by_role('textbox', name='模型名称', exact=True)).to_have_value('newer-model')
    expect(page.get_by_role('textbox', name='API Key（新增 / 替换）', exact=False)).to_have_value('')
    expect(page.get_by_role('button', name='保存 AI 配置', exact=True)).to_be_disabled()
    assert 'cycle2-private-setting-key' not in page.evaluate('() => JSON.stringify([localStorage, sessionStorage])')


def test_cycle2_round5_saved_settings_survive_failed_refresh(page, workspace):
    base, _, _ = workspace
    page.goto(base + '/settings', wait_until='networkidle')
    page.get_by_role('textbox', name='模型名称', exact=True).fill('saved-despite-refresh')
    page.route('**/api/bootstrap', lambda route: route.fulfill(status=503, json={'detail': '隔离刷新失败'}))
    page.get_by_role('button', name='保存 AI 配置', exact=True).click()
    expect(page.get_by_text('AI 配置已保存到后端。', exact=True)).to_be_visible()
    expect(page.get_by_role('textbox', name='模型名称', exact=True)).to_have_value('saved-despite-refresh')
    assert page.request.get(base + '/api/settings').json()['ai']['model'] == 'saved-despite-refresh'
    page.get_by_role('textbox', name='模型名称', exact=True).fill('next-edit')
    expect(page.get_by_role('button', name='保存 AI 配置', exact=True)).to_be_enabled()
    page.unroute('**/api/bootstrap')
    page.get_by_role('button', name='保存 AI 配置', exact=True).click()
    expect(page.get_by_text('AI 配置已保存到后端。', exact=True)).to_be_visible()
    assert page.request.get(base + '/api/settings').json()['ai']['model'] == 'next-edit'
    assert page.request.put(base + '/api/settings', data={'ai': {'enabled': False, 'baseUrl': '', 'model': 'new-after-recovery'}}).ok
    page.get_by_role('button', name='刷新工作区数据', exact=True).click()
    expect(page.get_by_role('textbox', name='模型名称', exact=True)).to_have_value('new-after-recovery')


@pytest.mark.parametrize('partial_failure', [False, True])
def test_cycle2_round2_bulk_delete_preserves_hidden_selection(page, workspace, partial_failure):
    base, case, _ = workspace
    visible = page.request.post(base + '/api/cases', data={**case, 'id': None, 'title': '付款可删除'}).json()
    hidden = page.request.post(base + '/api/cases', data={**case, 'id': None, 'title': '退款隐藏选择'}).json()
    page.goto(base + '/cases', wait_until='networkidle')
    page.get_by_role('checkbox', name='选择用例 付款可删除', exact=True).check()
    page.get_by_role('checkbox', name='选择用例 退款隐藏选择', exact=True).check()
    if partial_failure:
        page.get_by_role('checkbox', name='选择用例 付款成功', exact=True).check()
        page.route('**/api/cases/' + case['id'], lambda route: route.fulfill(status=409, json={'detail': '隔离引用约束拒绝删除'}) if route.request.method == 'DELETE' else route.continue_())
    page.get_by_role('textbox', name='搜索用例', exact=True).fill('付款')
    page.get_by_role('button', name='批量删除', exact=True).click()
    dialog = page.get_by_role('dialog', name='批量删除用例', exact=True)
    dialog.get_by_role('button', name='确认删除', exact=True).click()
    expect(dialog).not_to_be_visible()
    assert page.request.get(base + '/api/cases/' + visible['id']).status == 404
    assert page.request.get(base + '/api/cases/' + hidden['id']).ok
    page.get_by_role('textbox', name='搜索用例', exact=True).fill('')
    expect(page.get_by_role('checkbox', name='选择用例 退款隐藏选择', exact=True)).to_be_checked()
    if partial_failure:
        expect(page.get_by_role('checkbox', name='选择用例 付款成功', exact=True)).to_be_checked()


@pytest.mark.parametrize('width,theme', [(390, 'light'), (390, 'dark'), (1440, 'dark')])
def test_cycle2_responsive_key_states(page, workspace, width, theme):
    base, case, env = workspace
    page.set_viewport_size({'width': width, 'height': 900 if width == 1440 else 844})
    page.add_init_script('localStorage.setItem("radar-theme", ' + json.dumps(theme) + ')')

    def capture(name):
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        if os.environ.get('CYCLE2_CAPTURE') == '1':
            page.screenshot(path=str(ROOT / 'artifacts' / f'cycle2-{name}-{theme}-{width}.png'), animations='disabled')

    page.goto(base + '/cases', wait_until='networkidle')
    selected = page.get_by_role('checkbox', name='选择用例 付款成功', exact=True)
    selected.focus()
    page.keyboard.press('Space')
    expect(selected).to_be_checked()
    page.get_by_role('button', name='付款成功', exact=True).click()
    expect(page).to_have_url(re.compile(r'[?&]sel='))
    page.go_back()
    expect(selected).to_be_checked()
    page.get_by_role('button', name='批量执行', exact=True).scroll_into_view_if_needed()
    capture('selection')
    page.get_by_role('button', name='批量执行', exact=True).click()
    dialog = page.get_by_role('dialog', name='快速执行 · 一步发起', exact=True)
    dialog.get_by_role('combobox', name='执行环境 *', exact=True).select_option(env['id'])
    held = []
    page.route('**/api/runs', lambda route: held.append(route))
    dialog.get_by_role('button', name='开始执行', exact=True).click()
    expect(dialog.get_by_role('combobox', name='执行环境 *', exact=True)).to_be_disabled()
    capture('pending-run')
    held[0].fulfill(status=503, json={'detail': '提交失败，请重试'})
    expect(dialog.get_by_role('combobox', name='执行环境 *', exact=True)).to_be_enabled()
    page.unroute('**/api/runs')
    dialog.get_by_role('button', name='取消', exact=True).click()

    page.goto(base + '/environments', wait_until='networkidle')
    page.get_by_role('button', name='新建环境', exact=True).click()
    dialog = page.get_by_role('dialog', name='新建环境', exact=True)
    set_editor_title(dialog, '环境名称', '窄屏目标校验')
    dialog.locator('summary', has_text='密钥：新增 / 替换 / 删除').click()
    dialog.get_by_role('textbox', name='新增 / 替换密钥 · JSON', exact=False).fill('{"baseUrl":"private"}')
    dialog.get_by_role('button', name='保存', exact=True).click()
    expect(dialog.get_by_role('alert').first).to_contain_text('baseUrl')
    error = dialog.get_by_role('alert').first
    expect(error).to_be_in_viewport(ratio=1)
    page.wait_for_function('''() => {
        const dialog = document.querySelector('dialog[open]');
        const alert = dialog.querySelector('[role="alert"]').getBoundingClientRect();
        const header = dialog.querySelector('.modal-header').getBoundingClientRect();
        return alert.top >= header.bottom && alert.bottom <= dialog.getBoundingClientRect().bottom;
    }''', timeout=5000)
    expect(dialog.get_by_label('环境编辑错误', exact=True)).to_be_focused()
    capture('target-error')
    dialog.get_by_role('textbox', name='新增 / 替换密钥 · JSON', exact=False).fill('{}')
    dialog.get_by_role('button', name='保存', exact=True).click()
    expect(dialog).not_to_be_visible()

    page.goto(base + '/settings', wait_until='networkidle')
    page.get_by_role('textbox', name='模型名称', exact=True).fill('mobile-unsaved')
    assert page.request.put(base + '/api/settings', data={'ai': {'enabled': False, 'baseUrl': '', 'model': 'mobile-new'}}).ok
    page.get_by_role('button', name='刷新工作区数据', exact=True).click()
    latest = page.get_by_role('button', name='载入最新配置', exact=True)
    expect(latest).to_be_visible()
    latest.scroll_into_view_if_needed()
    capture('settings-conflict')
    page.once('dialog', lambda dialog: dialog.accept())
    latest.click()
    expect(page.get_by_role('textbox', name='模型名称', exact=True)).to_have_value('mobile-new')

    page.goto(base + '/import', wait_until='networkidle')
    page.get_by_role('combobox', name='资产类型', exact=True).select_option('postman')
    page.get_by_role('combobox', name='目标系统 *', exact=True).select_option(case['systemId'])
    collection = {'info': {'name': '窄屏导入', 'schema': 'https://schema.getpostman.com/json/collection/v2.1.0/collection.json'}, 'item': [{'name': '请求', 'request': {'method': 'GET', 'url': 'http://127.0.0.1:1'}}]}
    page.get_by_role('textbox', name='或粘贴 Collection JSON *', exact=True).fill(json.dumps(collection))
    page.get_by_role('button', name='确认映射并导入', exact=True).click()
    expect(page.get_by_role('heading', name='导入完成', exact=True)).to_be_visible()
    page.reload(wait_until='networkidle')
    expect(page.get_by_role('link', name='查看生成的场景', exact=True)).to_be_visible()
    capture('import-restored')


def test_cycle3_overview_keeps_failure_visible_beyond_recent_five(page, workspace):
    base, case, env = workspace
    for index in range(5):
        response = page.request.post(base + '/api/runs', data={'name': f'排队任务 {index}', 'environmentId': env['id'], 'caseIds': [case['id']]})
        assert response.ok
    failing = True

    def history(route):
        response = route.fetch()
        payload = response.json()
        completed = next(item for item in payload['items'] if item['status'] == 'passed')
        completed['status'] = 'failed' if failing else 'passed'
        completed['stats'] = {'total': 1, 'passed': 0 if failing else 1, 'failed': 1 if failing else 0, 'blocked': 0}
        route.fulfill(response=response, json=payload)

    page.route('**/api/runs?limit=50', history)
    page.goto(base + '/', wait_until='networkidle')
    expect(page.get_by_role('heading', name='查看最近未通过的回归', exact=True)).to_be_visible()
    expect(page.get_by_role('link', name='定位失败', exact=True)).to_have_attribute('href', '/runs/ux-history-7')
    assert page.locator('.runs-table tbody tr').count() == 5
    if os.environ.get('CYCLE3_CAPTURE') == '1':
        page.screenshot(path=str(ROOT / 'artifacts/cycle3-overview-failure.png'), animations='disabled')
    failing = False
    page.get_by_role('button', name='刷新工作区数据', exact=True).click()
    expect(page.get_by_role('heading', name='发起回归验证', exact=True)).to_be_visible()


@pytest.mark.parametrize('width', [1440, 390])
def test_cycle3_invalid_impact_link_never_selects_unrelated_work(page, workspace, width):
    base, case, _ = workspace
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(base + '/impact?module=deleted-capability', wait_until='networkidle')
    expect(page.get_by_role('heading', name='能力不存在', exact=True)).to_be_visible()
    expect(page.get_by_role('combobox', name='聚焦能力', exact=True)).to_have_value('')
    expect(page.get_by_role('link', name='带这些用例发起回归', exact=True)).to_have_count(0)
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    if os.environ.get('CYCLE3_CAPTURE') == '1':
        page.screenshot(path=str(ROOT / f'artifacts/cycle3-impact-missing-{width}.png'), animations='disabled')
    page.get_by_role('link', name='显示全部能力', exact=True).click()
    expect(page.get_by_role('combobox', name='聚焦能力', exact=True)).to_have_value('all')
    expect(page.get_by_role('link', name='带这些用例发起回归', exact=True)).to_have_attribute('href', '/regression?cases=' + case['id'])
    page.get_by_role('combobox', name='聚焦能力', exact=True).select_option(case['moduleId'])
    expect(page).to_have_url(base + '/impact?module=' + case['moduleId'])
    page.reload(wait_until='networkidle')
    expect(page.get_by_role('combobox', name='聚焦能力', exact=True)).to_have_value(case['moduleId'])
    page.goto(base + '/impact', wait_until='networkidle')
    # 默认不自动聚焦任何能力：未选择时给空闲态与下一步，不替用户挑范围。
    expect(page.get_by_role('combobox', name='聚焦能力', exact=True)).to_have_value('')
    expect(page.get_by_role('heading', name='选择要聚焦的能力', exact=True)).to_be_visible()
    expect(page.get_by_role('link', name='带这些用例发起回归', exact=True)).to_have_count(0)


@pytest.mark.parametrize('width', [1440, 390])
def test_cycle3_import_ambiguity_recovers_with_visible_domain_and_boolean_values(page, workspace, width):
    base, case, _ = workspace
    modules = []
    for domain_name in ('交易域', '售后域'):
        domain = page.request.post(base + '/api/domains', data={'name': domain_name, 'systemId': case['systemId']}).json()
        modules.append(page.request.post(base + '/api/modules', data={'name': '退款能力', 'systemId': case['systemId'], 'domainId': domain['id']}).json())
    kinds = ['domains', 'modules', 'cases', 'scenarios', 'environments']
    before = {kind: page.request.get(base + '/api/' + kind).json() for kind in kinds}
    collection = {'info': {'name': '退款能力', 'schema': 'https://schema.getpostman.com/json/collection/v2.1.0/collection.json'}, 'item': [{'name': '布尔请求', 'request': {'method': 'POST', 'url': '{{baseUrl}}/flags', 'body': {'mode': 'raw', 'raw': '{"enabled":{{flag}},"dryRun":{{dryRun}}}'}}}]}
    environment = {'name': '布尔导入环境', 'values': [{'key': 'flag', 'value': True}, {'key': 'dryRun', 'value': False}, {'key': 'literal', 'value': 'True'}]}
    page.set_viewport_size({'width': width, 'height': 900})
    page.goto(base + '/import', wait_until='networkidle')
    page.get_by_role('combobox', name='资产类型', exact=True).select_option('postman')
    page.get_by_role('combobox', name='目标系统 *', exact=True).select_option(case['systemId'])
    page.get_by_role('textbox', name='或粘贴 Collection JSON *', exact=True).fill(json.dumps(collection))
    page.get_by_text('可选：导入 Postman Environment 变量', exact=True).click()
    page.get_by_role('textbox', name='Environment JSON', exact=True).fill(json.dumps(environment))
    page.get_by_role('button', name='确认映射并导入', exact=True).click()
    error = page.get_by_label('导入错误', exact=True)
    expect(error).to_contain_text('同名能力')
    expect(error).to_be_focused()
    expect(error).to_be_in_viewport()
    for kind in kinds:
        assert page.request.get(base + '/api/' + kind).json() == before[kind]
    if os.environ.get('CYCLE3_CAPTURE') == '1':
        page.screenshot(path=str(ROOT / f'artifacts/cycle3-import-ambiguity-{width}.png'), animations='disabled')
    select = page.get_by_role('combobox', name='目标能力（可选）', exact=True)
    expect(select.locator('option').filter(has_text='退款能力 · 售后域')).to_have_count(1)
    select.select_option(label='退款能力 · 售后域')
    page.get_by_role('button', name='确认映射并导入', exact=True).click()
    expect(page.get_by_role('heading', name='导入完成', exact=True)).to_be_visible()
    imported = next(row for row in page.request.get(base + '/api/cases').json() if row['title'] == '布尔请求')
    assert imported['moduleId'] == modules[1]['id']
    imported_env = next(row for row in page.request.get(base + '/api/environments').json() if row['name'] == '布尔导入环境')
    assert imported_env['variables'] == {'flag': 'true', 'dryRun': 'false', 'literal': 'True'}
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


@pytest.mark.parametrize('same_domain', [True, False])
def test_cycle3_import_duplicate_display_labels_have_unique_identity(page, workspace, same_domain):
    base, case, _ = workspace
    first = page.request.post(base + '/api/domains', data={'name': '交易域', 'systemId': case['systemId']}).json()
    second = first if same_domain else page.request.post(base + '/api/domains', data={'name': '交易域', 'systemId': case['systemId']}).json()
    modules = [page.request.post(base + '/api/modules', data={'name': '退款能力', 'systemId': case['systemId'], 'domainId': domain['id']}).json() for domain in (first, second)]
    collection = {'info': {'name': '退款能力', 'schema': 'https://schema.getpostman.com/json/collection/v2.1.0/collection.json'}, 'item': [{'name': '精确能力导入', 'request': {'method': 'GET', 'url': 'http://127.0.0.1:1'}}]}
    page.set_viewport_size({'width': 390, 'height': 900})
    page.goto(base + '/import', wait_until='networkidle')
    page.get_by_role('combobox', name='资产类型', exact=True).select_option('postman')
    page.get_by_role('combobox', name='目标系统 *', exact=True).select_option(case['systemId'])
    page.get_by_role('textbox', name='或粘贴 Collection JSON *', exact=True).fill(json.dumps(collection))
    select = page.get_by_role('combobox', name='目标能力（可选）', exact=True)
    for module in modules:
        expect(select.locator('option').filter(has_text='退款能力 · 交易域 · ' + module['id'])).to_have_count(1)
    select.select_option(label='退款能力 · 交易域 · ' + modules[1]['id'])
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    page.get_by_role('button', name='确认映射并导入', exact=True).click()
    expect(page.get_by_role('heading', name='导入完成', exact=True)).to_be_visible()
    imported = next(row for row in page.request.get(base + '/api/cases').json() if row['title'] == '精确能力导入')
    assert imported['moduleId'] == modules[1]['id']
