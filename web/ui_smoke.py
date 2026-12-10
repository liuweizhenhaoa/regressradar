"""Frontend-only smoke checks. Uses an isolated browser and contract fixtures, never the real database.
Run after Vite starts: .venv/bin/python web/ui_smoke.py
"""
import copy
import json
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE = 'http://127.0.0.1:5174'
ROOT = Path(__file__).resolve().parent
EMPTY = {
    'mode': 'local', 'enterprise': {'identity': 'reserved', 'authorization': 'reserved', 'audit': 'reserved'},
    'systems': [], 'modules': [], 'environments': [], 'cases': [], 'scenarios': [], 'changes': [], 'runs': [],
    'settings': {'ai': {'enabled': False, 'baseUrl': '', 'model': '', 'hasKey': False}},
}
state = copy.deepcopy(EMPTY)
requests = []
errors = []
fail_runs = False


def respond(route):
    req = route.request
    path = req.url.split('/api', 1)[1].split('?')[0]
    body = req.post_data_json if req.post_data else None
    requests.append((req.method, path, body))
    if path == '/runs' and fail_runs:
        route.fulfill(status=503, content_type='application/json', body=json.dumps({'detail': '测试：执行列表暂不可用'}))
        return
    if path == '/health':
        value = {'status': 'ok', 'mode': 'local'}
    elif path == '/bootstrap':
        value = state
    elif path == '/runs' and req.method == 'GET':
        value = state['runs']
    elif path == '/runs' and req.method == 'POST':
        value = dict(body, id='run-test', status='running', createdAt='2026-11-17T10:00:00Z', results=[], logs=['真实 API 合约测试夹具'], stats={'total': 1, 'passed': 0, 'failed': 0, 'blocked': 0})
        state['runs'].append(value)
    elif path == '/runs/run-test/cancel':
        state['runs'][0]['status'] = 'cancelled'
        value = state['runs'][0]
    elif path == '/runs/run-test':
        value = state['runs'][0]
    elif path == '/runs/run-test/report':
        route.fulfill(content_type='text/html', body='<html><body>Fixture report</body></html>')
        return
    elif path == '/analyze':
        value = {'provider': 'rules', 'recommendations': [{'caseId': 'cases-test', 'score': 0.9, 'reason': '测试：模块映射匹配'}], 'scenarioIds': ['scenarios-test'], 'impactedModuleIds': ['modules-test'], 'risks': [], 'summary': '测试夹具分析结果'}
    elif path == '/import/postman':
        imported = {**state['cases'][0], 'id': 'cases-import', 'automation': 'postman', 'collectionId': 'collection-test', 'itemId': 'item-test'}
        state['cases'].append(imported)
        value = {'collectionId': 'collection-test', 'cases': [imported], 'count': 1, 'warnings': ['测试：保留原始脚本'], 'scenarioId': 'scenarios-test'}
    elif path == '/settings':
        state['settings']['ai'] = {**body['ai'], 'hasKey': bool(body['ai'].get('apiKey')) or state['settings']['ai']['hasKey']}
        state['settings']['ai'].pop('apiKey', None)
        value = state['settings']
    elif path.split('/')[1] in ('systems', 'modules', 'cases', 'environments', 'scenarios', 'changes'):
        entity = path.split('/')[1]
        if req.method == 'POST':
            value = {**body, 'id': entity + '-test'}
            if entity == 'environments':
                value['secretKeys'] = list(value.pop('secrets', {}))
            state[entity].append(value)
        elif req.method == 'PUT':
            index = next(i for i, item in enumerate(state[entity]) if item['id'] == path.split('/')[2])
            value = {**state[entity][index], **body}
            if entity == 'environments':
                value['secretKeys'] = list((set(value['secretKeys']) | set(value.pop('secrets', {}))) - set(value.pop('deleteSecretKeys', [])))
            state[entity][index] = value
        else:
            value = state[entity]
    else:
        route.fulfill(status=404, content_type='application/json', body=json.dumps({'detail': 'Test fixture route unavailable: ' + path}))
        return
    route.fulfill(content_type='application/json', body=json.dumps(value, ensure_ascii=False))


with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, channel='chrome')
    page = browser.new_page(viewport={'width': 1440, 'height': 1000}, device_scale_factor=1)
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.route('**/api/**', respond)
    page.goto(BASE)
    page.get_by_role('heading', name='回归工作台').wait_for()
    page.get_by_role('heading', name='等待第一次真实执行').wait_for()
    for route, title in [('/systems', '系统与模块'), ('/cases', '测试用例'), ('/scenarios', '回归场景'), ('/environments', '环境管理'), ('/changes', '变更管理'), ('/impact', '影响关系'), ('/runs', '执行记录'), ('/settings', '工作区设置'), ('/import', '导入 Postman'), ('/regression', '发起回归测试')]:
        page.goto(BASE + route)
        page.get_by_role('heading', name=title, exact=True).wait_for()
    fail_runs = True
    page.goto(BASE + '/runs')
    page.get_by_role('heading', name='无法加载执行记录').wait_for(timeout=5000)
    fail_runs = False
    page.goto(BASE + '/systems')
    page.get_by_role('button', name='新建系统', exact=True).first.click()
    dialog = page.get_by_role('dialog')
    dialog.get_by_label('系统名称').fill('前端测试系统')
    dialog.get_by_label('系统标识').fill('frontend-test')
    dialog.get_by_role('button', name='保存', exact=True).click()
    dialog.wait_for(state='hidden')
    page.get_by_role('button', name='新建模块', exact=True).click()
    dialog.get_by_label('模块名称').fill('订单模块')
    dialog.get_by_label('所属系统').select_option('systems-test')
    dialog.get_by_label('代码路径').fill('src/orders/')
    dialog.get_by_role('button', name='保存', exact=True).click()
    dialog.wait_for(state='hidden')
    page.goto(BASE + '/cases')
    page.get_by_role('button', name='新建用例').click()
    dialog.get_by_label('用例标题').fill('验证订单接口')
    dialog.get_by_label('所属系统').select_option('systems-test')
    dialog.get_by_label('所属模块').select_option('modules-test')
    dialog.get_by_label('请求 URL').fill('/orders')
    dialog.get_by_role('button', name='保存', exact=True).click()
    dialog.wait_for(state='hidden')
    page.get_by_role('link', name='验证订单接口', exact=True).click()
    page.get_by_role('heading', name='HTTP 请求', exact=True).wait_for()
    page.goto(BASE + '/environments')
    page.get_by_role('button', name='新建环境').click()
    dialog.get_by_label('环境名称').fill('测试环境')
    dialog.get_by_label('基础 URL').fill('http://127.0.0.1:8888')
    dialog.get_by_label('新增 / 替换密钥').fill('{"token":"fixture-secret"}')
    dialog.get_by_role('button', name='保存', exact=True).click()
    dialog.wait_for(state='hidden')
    assert 'fixture-secret' not in page.inner_text('body')
    page.get_by_role('button', name='编辑环境').click()
    assert dialog.get_by_label('新增 / 替换密钥').input_value() == '{}'
    dialog.get_by_role('button', name='保存', exact=True).click()
    dialog.wait_for(state='hidden')
    update = next(x[2] for x in reversed(requests) if x[0] == 'PUT' and x[1].startswith('/environments/'))
    assert 'secrets' not in update
    page.goto(BASE + '/scenarios')
    page.get_by_role('button', name='新建场景').click()
    dialog.get_by_label('场景名称').fill('订单验证场景')
    dialog.get_by_role('button', name='添加步骤').click()
    dialog.get_by_label('步骤 1 用例').select_option('cases-test')
    dialog.get_by_label('步骤 1 输入变量').fill('{"customer":"Alice"}')
    dialog.get_by_role('button', name='添加步骤').click()
    dialog.get_by_label('步骤 2 用例').select_option('cases-test')
    dialog.get_by_label('步骤 2 输入变量').fill('{"customer":"Bob"}')
    dialog.get_by_role('button', name='上移步骤 2').click()
    assert 'Bob' in dialog.get_by_label('步骤 1 输入变量').input_value()
    dialog.get_by_role('button', name='保存', exact=True).click()
    dialog.wait_for(state='hidden')
    assert state['scenarios'][0]['steps'][0]['variables']['customer'] == 'Bob'
    page.goto(BASE + '/import')
    collection = {'info': {'name': 'Frontend fixture'}, 'item': [{'name': 'Scripted request', 'request': {'method': 'GET', 'url': '{{baseUrl}}/orders'}, 'event': [{'listen': 'test', 'script': {'exec': ['pm.test("ok", () => pm.response.to.have.status(200));']}}]}]}
    page.get_by_label('Collection JSON 文件').set_input_files({'name': 'test.collection.json', 'mimeType': 'application/json', 'buffer': json.dumps(collection).encode()})
    page.get_by_text('Scripted request', exact=True).wait_for()
    page.get_by_label('目标系统').select_option('systems-test')
    page.get_by_role('button', name='确认映射并导入').click()
    page.get_by_role('heading', name='导入完成').wait_for()
    imported_body = next(x[2] for x in reversed(requests) if x[1] == '/import/postman')
    assert imported_body['collection'] == collection
    page.goto(BASE + '/changes')
    page.get_by_role('button', name='登记变更', exact=True).click()
    dialog.get_by_label('变更标题').fill('测试订单变更')
    dialog.get_by_label('粘贴代码 Diff').fill('diff --git a/src/orders/test.py b/src/orders/test.py\n+ new behavior')
    dialog.get_by_role('button', name='保存', exact=True).click()
    dialog.wait_for(state='hidden')
    page.goto(BASE + '/regression?change=changes-test')
    page.get_by_role('button', name='运行规则分析', exact=True).click()
    page.get_by_text('规则分析（未启用模型）', exact=True).wait_for()
    page.get_by_role('button', name='下一步').click()
    page.get_by_role('button', name='下一步').click()
    page.get_by_label('执行环境').select_option('environments-test')
    page.get_by_role('button', name='创建并开始执行').click()
    page.get_by_role('heading', name='执行摘要').wait_for()
    page.get_by_role('button', name='取消执行').click()
    page.get_by_role('link', name='新建回归', exact=True).wait_for()
    assert state['runs'][0]['status'] == 'cancelled'
    with page.expect_download() as download_info:
        page.get_by_role('button', name='HTML 报告').click()
    assert download_info.value.suggested_filename == 'regress-radar-run-test.html'
    page.goto(BASE + '/settings')
    page.get_by_label('模型服务 Base URL').fill('https://example.test/v1')
    page.get_by_label('模型名称').fill('fixture-model')
    page.get_by_label('API Key（新增 / 替换）').fill('fixture-ai-secret')
    page.get_by_role('button', name='保存 AI 配置').click()
    page.get_by_text('AI 配置已保存到后端。', exact=True).wait_for()
    assert page.get_by_label('API Key（新增 / 替换）').input_value() == ''
    page.get_by_role('button', name='保存 AI 配置').click()
    page.wait_for_function('!document.querySelector("button[aria-busy=true]")')
    settings_update = next(x[2] for x in reversed(requests) if x[1] == '/settings')
    assert 'apiKey' not in settings_update['ai']
    page.goto(BASE)
    (ROOT / '.artifacts').mkdir(exist_ok=True)
    page.screenshot(path=str(ROOT / '.artifacts' / 'desktop.png'), full_page=True)
    page.set_viewport_size({'width': 390, 'height': 844})
    page.get_by_role('heading', name='回归工作台').wait_for()
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), 'Mobile page overflows'
    assert page.locator('.sidebar').evaluate('(element) => element.inert'), 'Closed mobile navigation must not receive keyboard focus'
    page.screenshot(path=str(ROOT / '.artifacts' / 'mobile.png'), full_page=True)
    page.get_by_role('button', name='打开导航菜单').click()
    page.get_by_role('link', name='工作区设置', exact=True).click()
    page.get_by_role('heading', name='工作区设置', exact=True).wait_for()
    assert not errors, errors
    browser.close()
    print('PASS: routes, CRUD forms, secret preservation, scenario reordering, regression submit/cancel, responsive layout; no browser page errors.')
