"""Isolated fixture-only editing UX checks; run against an already started Vite.
Usage: .venv/bin/python web/editing_ux_check.py http://127.0.0.1:5174
Never builds, launches the backend, or contacts port 8765. All /api traffic is fulfilled here.
"""
import copy
import json
import sys
from collections import deque
from urllib.parse import urlparse
from playwright.sync_api import sync_playwright, expect

BASE = sys.argv[1].rstrip('/') if len(sys.argv) > 1 else 'http://127.0.0.1:5174'
parsed = urlparse(BASE)
assert parsed.hostname in ('127.0.0.1', 'localhost') and parsed.port != 8765, 'Use isolated local Vite, never 8765'
CASE = {'id': 'c1', 'title': '读取订单', 'systemId': 's1', 'moduleId': 'm1', 'type': 'API', 'priority': 'P1',
        'tags': [], 'steps': '', 'expected': '', 'automation': 'http',
        'request': {'method': 'GET', 'url': '/orders', 'headers': {'Authorization': '{{token}}'}, 'body': '', 'timeout': 30},
        'assertions': [{'type': 'status', 'expected': 200}], 'extract': [], 'browserSteps': []}
FIXTURE = {'mode': 'local', 'enterprise': {'identity': 'reserved', 'authorization': 'reserved', 'audit': 'reserved'},
           'systems': [{'id': 's1', 'name': '订单系统', 'code': 'orders', 'owner': '', 'description': '', 'dependencies': []}],
           'domains': [{'id': 'd1', 'name': '交易域', 'systemId': 's1', 'description': ''}],
           'modules': [{'id': 'm1', 'name': '订单能力', 'systemId': 's1', 'domainId': 'd1', 'paths': [], 'dependencies': []}],
           'environments': [{'id': 'e1', 'name': 'prod 演练副本', 'systemId': 's1', 'baseUrl': 'https://fixture.invalid', 'variables': {}, 'secretKeys': []}],
           'cases': [CASE], 'scenarios': [], 'changes': [], 'runs': [], 'runCounts': {'total': 0, 'active': 0},
           'settings': {'ai': {'enabled': False, 'baseUrl': '', 'model': '', 'hasKey': False}}}
state = copy.deepcopy(FIXTURE)
held = []
hold_environment = False
unexpected = []


def respond(route):
    global hold_environment
    request = route.request
    url = urlparse(request.url)
    if url.netloc != parsed.netloc:
        unexpected.append(request.url)
        route.abort()
        return
    if not url.path.startswith('/api/'):
        route.continue_()
        return
    path = url.path[4:]
    body = request.post_data_json if request.post_data else None
    if path == '/bootstrap':
        result = state
    elif path == '/health':
        result = {'status': 'ok', 'mode': 'local'}
    elif path == '/cases/last-run':
        result = {'items': {}}
    elif path == '/settings' and request.method == 'PUT':
        ai = body['ai']
        state['settings']['ai'] = {k: ai[k] for k in ('enabled', 'baseUrl', 'model')}
        state['settings']['ai']['hasKey'] = bool(ai.get('apiKey'))
        result = state['settings']
    elif path.startswith('/environments') and request.method in ('POST', 'PUT'):
        if hold_environment:
            held.append(route)
            return
        result = {**state['environments'][0], **body}
        result['secretKeys'] = list(result.pop('secrets', {}))
        state['environments'][0] = result
    elif path.startswith('/cases') and request.method in ('POST', 'PUT'):
        result = {**body, 'id': 'c2'}
        state['cases'].append(result)
    else:
        unexpected.append(request.method + ' ' + path)
        route.fulfill(status=404, json={'detail': 'Unexpected fixture request'})
        return
    route.fulfill(json=result)


with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, channel='chrome')
    context = browser.new_context(viewport={'width': 1440, 'height': 1000}, service_workers='block')
    context.route('**/*', respond)
    page = context.new_page()
    errors, prompts = [], []
    decisions = deque()
    page.on('pageerror', lambda error: errors.append(str(error)))

    def dialog_response(dialog):
        prompts.append(dialog.message)
        dialog.accept() if decisions and decisions.popleft() else dialog.dismiss()

    page.on('dialog', dialog_response)

    def unload_blocked():
        return page.evaluate("() => {const e = new Event('beforeunload', {cancelable:true}); window.dispatchEvent(e); return e.defaultPrevented;}")

    # Settings: navigation cancellation, reverting to baseline, secret never persisted, save resets dirty.
    page.goto(BASE + '/settings')
    expect(page.get_by_text('日常 AI 配置', exact=True)).to_be_visible()
    expect(page.get_by_role('button', name='检查后端健康状态')).not_to_be_visible()
    page.get_by_label('模型名称', exact=True).fill('fixture-model')
    assert unload_blocked()
    index = len(prompts)
    page.get_by_role('link', name='环境管理', exact=True).click()
    assert len(prompts) == index + 1 and page.url.endswith('/settings')
    page.get_by_label('模型名称', exact=True).fill('')
    assert not unload_blocked()
    page.get_by_label('API Key（新增 / 替换）').fill('NEVER_STORE_THIS_KEY')
    assert 'NEVER_STORE_THIS_KEY' not in page.evaluate('JSON.stringify({...localStorage,...sessionStorage})')
    page.get_by_role('button', name='保存 AI 配置', exact=True).click()
    expect(page.get_by_text('AI 配置已保存到后端。')).to_be_visible()
    assert not unload_blocked()
    index = len(prompts)
    page.get_by_role('link', name='环境管理', exact=True).click()
    assert len(prompts) == index

    # Environment: factual destination, name warning, missing references, all cancel surfaces.
    expect(page.get_by_text('https://fixture.invalid', exact=True)).to_be_visible()
    expect(page.get_by_text('待补充变量 / 密钥：1 项', exact=True)).to_be_visible()
    expect(page.get_by_text('名称含生产 / prod：执行前请核实用途。', exact=True)).to_be_visible()
    page.get_by_role('button', name='编辑环境', exact=True).click()
    modal = page.get_by_role('dialog', name='编辑环境', exact=True)
    modal.get_by_label('环境名称 *').fill('changed')
    for close in ('x', 'esc', 'footer', 'backdrop'):
        index = len(prompts)
        if close == 'x':
            modal.get_by_role('button', name='关闭对话框', exact=True).click()
        elif close == 'esc':
            page.keyboard.press('Escape')
        elif close == 'footer':
            modal.get_by_role('button', name='取消', exact=True).click()
        else:
            page.mouse.click(2, 2)
        assert len(prompts) == index + 1, close
        expect(modal).to_be_visible()
    modal.get_by_label('环境名称 *').fill('prod 演练副本')
    index = len(prompts)
    modal.get_by_role('button', name='取消', exact=True).click()
    expect(modal).not_to_be_visible()
    assert len(prompts) == index
    page.get_by_role('button', name='编辑环境', exact=True).click()
    modal.get_by_label('环境名称 *').fill('changed')
    hold_environment = True
    modal.get_by_role('button', name='保存', exact=True).click()
    expect(modal.get_by_role('button', name='关闭对话框')).to_be_disabled()
    expect(modal.get_by_role('button', name='取消', exact=True)).to_be_disabled()
    page.keyboard.press('Escape')
    page.mouse.click(2, 2)
    expect(modal).to_be_visible()
    page.wait_for_function("document.querySelector('dialog')?.getAttribute('aria-busy') === 'true'")
    assert held
    held.pop().fulfill(status=503, json={'detail': 'fixture save failure'})
    hold_environment = False
    expect(modal.get_by_text('fixture save failure', exact=False)).to_be_visible()
    index = len(prompts)
    modal.get_by_role('button', name='保存', exact=True).click()
    expect(modal).not_to_be_visible()
    assert len(prompts) == index
    page.wait_for_function("() => {const e = new Event('beforeunload', {cancelable:true}); window.dispatchEvent(e); return !e.defaultPrevented;}")

    # Generic Modal without explicit dirty prop: unchanged / changed / reverted.
    page.goto(BASE + '/systems')
    page.get_by_role('button', name='新建系统', exact=True).first.click()
    generic = page.get_by_role('dialog').last
    title = generic.locator('input').first
    initial = title.input_value()
    title.fill('临时修改')
    index = len(prompts)
    generic.get_by_role('button', name='取消', exact=True).click()
    assert len(prompts) == index + 1
    title.fill(initial)
    generic.get_by_role('button', name='取消', exact=True).click()
    expect(generic).not_to_be_visible()

    # New case draft: structured defaults, JSON parity, whitelist, explicit restore, cancel choices.
    page.goto(BASE + '/cases')
    page.get_by_role('button', name='新建用例', exact=True).click()
    case = page.get_by_role('dialog', name='新建分支用例', exact=True)
    expect(case.get_by_role('group', name='断言结构化编辑', exact=True)).to_be_visible()
    expect(case.get_by_role('group', name='提取结构化编辑', exact=True)).to_be_visible()
    expect(case.get_by_label('断言 · JSON 数组', exact=False)).not_to_be_visible()
    case.get_by_label('用例标题 *').fill('基础草稿标题')
    case.get_by_label('所属系统 *').select_option('s1')
    case.get_by_label('请求 URL *').fill('/secret-url')
    case.get_by_label('请求体', exact=False).fill('NEVER_STORE_REQUEST')
    case.get_by_label('测试步骤说明', exact=True).fill('NEVER_STORE_STEPS')
    case.get_by_role('button', name='保存基础草稿', exact=True).click()
    stored = page.evaluate("localStorage.getItem('radar-case-basic-draft-v1')")
    assert set(json.loads(stored)['metadata']) == {'title', 'systemId', 'moduleId', 'type', 'priority'}
    assert all(token not in stored for token in ('NEVER_STORE', 'secret-url', 'headers', 'request', 'browserSteps'))
    case.get_by_role('button', name='取消', exact=True).click()
    choice = page.get_by_role('dialog', name='关闭前处理基础草稿', exact=True)
    decisions.append(True)
    choice.get_by_role('button', name='保留基础草稿并关闭', exact=True).click()
    expect(case).not_to_be_visible()
    page.get_by_role('button', name='新建用例', exact=True).click()
    expect(case.get_by_label('用例标题 *')).to_have_value('')
    index = len(prompts)
    case.get_by_role('button', name='取消', exact=True).click()
    choice.get_by_role('button', name='保留基础草稿并关闭', exact=True).click()
    expect(case).not_to_be_visible()
    assert len(prompts) == index
    assert page.evaluate("localStorage.getItem('radar-case-basic-draft-v1')") == stored
    page.get_by_role('button', name='新建用例', exact=True).click()
    case.get_by_label('用例标题 *').fill('不覆盖已有草稿')
    case.get_by_role('button', name='取消', exact=True).click()
    choice.get_by_role('button', name='保留基础草稿并关闭', exact=True).click()
    expect(choice).not_to_be_visible()
    expect(case).to_be_visible()
    assert page.evaluate("localStorage.getItem('radar-case-basic-draft-v1')") == stored
    decisions.append(True)
    case.get_by_role('button', name='恢复基础草稿', exact=True).click()
    expect(case.get_by_label('用例标题 *')).to_have_value('基础草稿标题')
    expect(case.get_by_label('请求 URL *')).to_have_value('')
    expect(case.get_by_label('请求体', exact=False)).to_have_value('')
    expect(case.get_by_label('测试步骤说明', exact=True)).to_have_value('')
    case.get_by_label('断言 1 期望值', exact=True).fill('201')
    case.get_by_text('高级：断言 JSON', exact=True).click()
    assert json.loads(case.get_by_label('断言 · JSON 数组', exact=False).input_value())[0]['expected'] == 201
    case.get_by_label('断言 · JSON 数组', exact=False).fill('[{"type":"status","expected":202}]')
    expect(case.get_by_label('断言 1 期望值', exact=True)).to_have_value('202')
    case.get_by_label('断言 · JSON 数组', exact=False).fill('[{"type":"json","path":"data.id","expected":1}]')
    case.get_by_label('断言 1 期望值', exact=True).fill('2')
    assert json.loads(case.get_by_label('断言 · JSON 数组', exact=False).input_value())[0]['expected'] == 2
    case.get_by_label('断言 1 期望值', exact=True).fill('false')
    assert json.loads(case.get_by_label('断言 · JSON 数组', exact=False).input_value())[0]['expected'] is False
    case.get_by_label('请求 URL *').fill('/orders')
    case.get_by_label('断言 1 期望值', exact=True).fill('{')
    count_before = len(state['cases'])
    case.get_by_role('button', name='保存', exact=True).click()
    expect(case.get_by_label('断言 1 期望值', exact=True)).to_have_attribute('aria-invalid', 'true')
    expect(case.get_by_text('断言 1 期望值：JSON 字面量无效或数字超出范围，请修正后再保存。', exact=True)).to_be_visible()
    assert len(state['cases']) == count_before
    case.get_by_label('断言 1 期望值', exact=True).fill('2')
    page.set_viewport_size({'width': 390, 'height': 844})
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert case.evaluate('(el) => el.scrollWidth <= el.clientWidth + 1')
    case.get_by_role('button', name='取消', exact=True).click()
    choice.get_by_role('button', name='清除基础草稿并关闭', exact=True).click()
    expect(case).not_to_be_visible()
    assert page.evaluate("localStorage.getItem('radar-case-basic-draft-v1')") is None
    page.get_by_role('button', name='新建用例', exact=True).click()
    case.get_by_label('用例标题 *').fill('保存后不再确认')
    case.get_by_label('所属系统 *').select_option('s1')
    case.get_by_label('请求 URL *').fill('/orders')
    case.get_by_role('button', name='保存基础草稿', exact=True).click()
    index = len(prompts)
    case.get_by_role('button', name='保存', exact=True).click()
    expect(case).not_to_be_visible()
    assert len(prompts) == index
    assert page.evaluate("localStorage.getItem('radar-case-basic-draft-v1')") is None
    assert not errors, errors
    assert not unexpected, unexpected
    print('PASS: settings/navigation/save, modal X/Esc/backdrop/footer/busy, safe draft/restore, JSON parity, mobile overflow')
    print('LIMIT: native browser Back/Forward and direct history API are intentionally not guarded; no popstate repair.')
    context.close()
    browser.close()
