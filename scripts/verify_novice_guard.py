#!/usr/bin/env python3
"""Verify the novice-guard round in an isolated workspace: URL-path rejection (API + UI),
missing-variable Chinese guidance from a real execution, masked-value explanations,
concept hints, variable-dependency annotations, and non-blocking system-code warnings."""
import argparse
import asyncio
import json
from pathlib import Path
import re
import sys
import tempfile

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app import create_app
from backend.config import Config
from backend.worker import execute_run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8767')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/novice-guard-ui.json')
    args = parser.parse_args()
    expect.set_options(timeout=15000)
    report = {'url': args.url, 'probes': {}, 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': []}
    with tempfile.TemporaryDirectory(prefix='radar-novice-guard-') as directory:
        with TestClient(create_app(Config(data_dir=Path(directory), run_worker=False)), base_url=args.url) as client:
            store = client.app.state.store
            system = client.post('/api/systems', json={'name': '新手·交易系统', 'code': 'novice-trade'}).json()
            cap = client.post('/api/modules', json={'name': '下单能力', 'systemId': system['id'],
                                                    'paths': ['services/orders/create.py']}).json()
            env = client.post('/api/environments', json={'name': '新手环境', 'baseUrl': 'http://127.0.0.1:8766',
                                                         'systemId': system['id'], 'variables': {'token': 'demo-token'}}).json()
            assert env['variables']['token'] == '[REDACTED]', env['variables']
            case_create = client.post('/api/cases', json={
                'title': '创建订单', 'systemId': system['id'], 'moduleId': cap['id'], 'type': 'API', 'automation': 'http',
                'request': {'method': 'POST', 'url': '/orders', 'headers': {'Authorization': 'Bearer {{token}}'},
                            'body': '{"total": 100}'},
                'assertions': [{'type': 'status', 'expected': 201}],
                'extract': [{'name': 'orderId', 'path': 'id'}]}).json()
            case_query = client.post('/api/cases', json={
                'title': '查询订单状态', 'systemId': system['id'], 'moduleId': cap['id'], 'type': 'API', 'automation': 'http',
                'request': {'method': 'GET', 'url': '/orders/{{orderId}}', 'headers': {'Authorization': 'Bearer {{token}}'}},
                'assertions': [{'type': 'status', 'expected': 200}]}).json()

            # API 防线 1：能力代码路径拒绝 URL（422 + 中文指引）
            bad = client.post('/api/modules', json={'name': '新手-错误路径', 'systemId': system['id'],
                                                    'paths': ['https://example.com/orders']})
            assert bad.status_code == 422, bad.text
            assert '代码路径' in bad.text
            report['probes']['api_url_path_rejected_422'] = True
            print('PASS: api_url_path_rejected_422', flush=True)

            # API 防线 2：真实执行单用例，缺失变量翻译为中文并指路来源
            run = client.post('/api/runs', json={'name': '新手-单独执行查询', 'environmentId': env['id'],
                                                 'caseIds': [case_query['id']]}).json()
            asyncio.run(execute_run(store, store.claim_run('novice')))
            saved = client.get(f"/api/runs/{run['id']}").json()
            error = saved['results'][0].get('error') or ''
            assert '变量「orderId」未定义' in error, error
            assert '创建订单' in error and '场景' in error and '环境' in error, error
            assert 'Missing variable' not in error, error
            report['probes']['real_run_missing_variable_chinese_guidance'] = True
            print('PASS: real_run_missing_variable_chinese_guidance', flush=True)

            # API 防线 3：AI 连接失败分类为中文（不可达端口，真实网络栈）
            client.put('/api/settings', json={'ai': {'enabled': True, 'baseUrl': 'http://127.0.0.1:9',
                                                     'model': 'novice-model', 'apiKey': 'novice-key'}})
            change = client.post('/api/changes', json={'title': '新手-变更', 'modules': [cap['id']],
                                                       'diff': 'diff --git a/services/orders/create.py b/services/orders/create.py\n+change'}).json()
            analyzed = client.post('/api/analyze', json={'changeId': change['id']})
            assert analyzed.status_code == 502, analyzed.text
            assert '无法连接 AI 服务' in analyzed.json()['detail'], analyzed.text
            report['probes']['ai_connect_error_classified_chinese'] = True
            print('PASS: ai_connect_error_classified_chinese', flush=True)

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(viewport={'width': 1440, 'height': 1000})
                page.on('pageerror', lambda e: report['pageErrors'].append(str(e)))

                def on_console(m):
                    if m.type != 'error':
                        return
                    if '422' in m.text and '/api/modules' in (m.location or {}).get('url', ''):
                        return  # expected: URL path rejected by backend
                    report['consoleErrors'].append(m.text)

                page.on('console', on_console)

                def on_response(r):
                    if r.status < 400:
                        return
                    if r.status == 422 and r.request.method == 'POST' and '/api/modules' in r.url:
                        return  # expected: URL path rejected by backend
                    report['httpErrors'].append({'url': r.url, 'status': r.status})

                page.on('response', on_response)

                def real_api(route):
                    request = route.request
                    response = client.request(request.method, request.url, content=request.post_data_buffer,
                                              headers=request.headers)
                    route.fulfill(status=response.status_code, body=response.content,
                                  headers={k: v for k, v in response.headers.items() if k not in ('content-length', 'content-encoding')})

                page.route('**/api/**', real_api)

                def shot(name):
                    path = ROOT / 'artifacts' / name
                    page.screenshot(path=str(path), full_page=True, animations='disabled')
                    report['screenshots'].append(str(path))

                def goto(path):
                    page.goto(args.url + path, wait_until='networkidle')

                def set_title(dialog, label, value):
                    # 编辑器标题即入口：点查看态按钮进入输入，填写后 Enter 提交。
                    dialog.get_by_role('button', name=re.compile('^' + re.escape(label) + '：')).click()
                    field = dialog.get_by_label(label, exact=True)
                    field.fill(value)
                    field.press('Enter')

                def probe(name, condition):
                    report['probes'][name] = bool(condition)
                    assert condition, name
                    print('PASS:', name, flush=True)

                # U1 能力编辑器：URL 路径即时警告 + 保存被 422 拦截 + 改正后可保存
                goto('/systems')
                page.get_by_role('button', name='新建能力').click()
                dialog = page.get_by_role('dialog')
                set_title(dialog, '能力名称', '新手-退款能力')
                dialog.get_by_label('所属系统').select_option(label='新手·交易系统')
                dialog.get_by_label('所属域').select_option(label='新手·交易系统 / 核心域')
                paths = dialog.get_by_label('代码路径')
                expect(dialog.get_by_text('不要填 URL', exact=False)).to_be_visible()
                paths.fill('https://example.com/refund.py')
                expect(dialog.get_by_text('代码路径里出现了 URL', exact=False)).to_be_visible()
                shot('novice-guard-path-url.png')
                dialog.get_by_role('button', name='保存', exact=True).click()
                expect(dialog.get_by_text('代码路径不能是 URL', exact=False)).to_be_visible()
                paths.fill('services/refunds/')
                dialog.get_by_role('button', name='保存', exact=True).click()
                expect(dialog).to_have_count(0)
                probe('capability_url_warning_and_backend_block', True)

                # U2 系统标识：中文标识非阻断警告 + 默认域说明，仍可保存
                page.get_by_role('button', name='新建系统').click()
                dialog = page.get_by_role('dialog')
                set_title(dialog, '系统名称', '新手-中文系统')
                dialog.get_by_label('系统标识').fill('商城')
                expect(dialog.get_by_text('包含中文、空格或特殊字符', exact=False)).to_be_visible()
                expect(dialog.get_by_text('默认域「核心域」', exact=False)).to_be_visible()
                shot('novice-guard-system-code.png')
                dialog.get_by_role('button', name='保存', exact=True).click()
                expect(dialog).to_have_count(0)
                expect(page.get_by_text('新手-中文系统').first).to_be_visible()
                probe('system_code_warning_non_blocking', True)

                # U3 用例编辑器：概念 hint 覆盖关键下拉
                goto('/cases')
                page.get_by_role('button', name='新建用例').first.click()
                dialog = page.get_by_role('dialog')
                text = dialog.inner_text()
                for needle in ('要测试哪个系统', '业务分组', '一个用例验证能力的一种业务情形',
                               'API=接口测试', 'P0=核心必测', 'HTTP 直接发请求', 'GET 查询'):
                    assert needle in text, needle
                shot('novice-guard-case-hints.png')
                dialog.get_by_role('button', name='取消', exact=True).click()
                probe('case_editor_concept_hints', True)

                # U4 用例详情 + 编辑器：变量依赖标注（来源指路 / 环境配置指路）
                goto(f"/cases/{case_query['id']}")
                panel = page.locator('.panel', has_text='引用变量')
                expect(panel).to_be_visible()
                expect(panel).to_contain_text('由用例「创建订单」')
                expect(panel).to_contain_text('请在环境的变量/密钥中配置')
                shot('novice-guard-case-detail.png')
                page.locator('summary', has_text='更多操作').click()
                page.get_by_role('button', name='编辑用例').click()
                dialog = page.get_by_role('dialog')
                expect(dialog.get_by_text('本用例引用变量', exact=False)).to_be_visible()
                expect(dialog).to_contain_text('由用例「创建订单」')
                dialog.get_by_role('button', name='取消', exact=True).click()
                probe('variable_dependency_annotation_detail_and_editor', True)

                # U5 环境：脱敏值解释（卡片 + 编辑器）
                goto('/environments')
                expect(page.get_by_text('真实值已隐藏', exact=False).first).to_be_visible()
                # 环境列表改为紧凑单行 + 右栏详情：脱敏说明在列表层，编辑器入口需先点行。
                page.get_by_role('button', name='新手环境', exact=True).click()
                page.get_by_role('button', name='编辑环境', exact=True).click()
                dialog = page.get_by_role('dialog')
                expect(dialog.get_by_text('[REDACTED] 是后端识别出的敏感值', exact=False)).to_be_visible()
                expect(dialog.get_by_text('原样保留 [REDACTED] 即保留原值', exact=False)).to_be_visible()
                shot('novice-guard-env-mask.png')
                dialog.get_by_role('button', name='取消', exact=True).click()
                probe('masked_value_explained', True)

                # U6 执行详情：缺失变量错误为中文指路，无英文残留
                goto(f"/runs/{run['id']}")
                row = page.locator('.result-row').first
                # 失败结果行会被自动展开；仅在未展开时点 summary，避免误关。
                alert = row.locator('.result-body .alert')
                if not alert.is_visible():
                    row.locator(':scope > summary').click()
                expect(alert).to_be_visible()
                expect(row.locator('.result-body .alert')).to_contain_text('变量「orderId」未定义')
                expect(row.locator('.result-body .alert')).to_contain_text('创建订单')
                expect(page.get_by_text('Missing variable', exact=False)).to_have_count(0)
                shot('novice-guard-run-error.png')
                probe('run_detail_chinese_variable_guidance', True)

                # 移动端无横向溢出
                page.set_viewport_size({'width': 390, 'height': 844})
                goto(f"/cases/{case_query['id']}")
                expect(page.locator('.panel', has_text='引用变量')).to_be_visible()
                probe('mobile_case_detail_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                goto('/environments')
                expect(page.get_by_text('真实值已隐藏', exact=False).first).to_be_visible()
                probe('mobile_environments_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                shot('novice-guard-mobile.png')
                browser.close()
    report['ok'] = all(report['probes'].values()) and not report['pageErrors'] and not report['consoleErrors'] and not report['httpErrors']
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print('NOVICE_GUARD', 'PASS' if report['ok'] else 'FAIL', flush=True)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())