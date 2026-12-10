#!/usr/bin/env python3
"""Verify the newcomer guide, help dialog and plain-language navigation in an isolated empty workspace."""
import argparse
import json
from pathlib import Path
import sys
import tempfile

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app import create_app
from backend.config import Config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8765')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/onboarding-ui.json')
    args = parser.parse_args()
    report = {'checks': [], 'pageErrors': [], 'consoleErrors': [], 'httpErrors': [], 'screenshots': []}
    with tempfile.TemporaryDirectory(prefix='radar-onboarding-ui-') as directory:
        with TestClient(create_app(Config(data_dir=Path(directory), run_worker=False)), base_url=args.url) as client:
            store = client.app.state.store
            with sync_playwright() as p:
                browser = p.chromium.launch(executable_path=p.chromium.executable_path)
                page = browser.new_page(viewport={'width': 1440, 'height': 1000})
                page.on('pageerror', lambda e: report['pageErrors'].append(str(e)))
                page.on('console', lambda m: report['consoleErrors'].append(m.text) if m.type == 'error' else None)
                page.on('response', lambda r: report['httpErrors'].append({'url': r.url, 'status': r.status}) if r.status >= 400 else None)

                def real_api(route):
                    request = route.request
                    response = client.request(request.method, request.url, content=request.post_data_buffer,
                                              headers=request.headers)
                    route.fulfill(status=response.status_code, body=response.content,
                                  headers={k: v for k, v in response.headers.items() if k not in ('content-length', 'content-encoding')})

                page.route('**/api/**', real_api)

                def passed(name):
                    report['checks'].append(name)
                    print('PASS:', name, flush=True)

                def screenshot(name):
                    path = ROOT / 'artifacts' / name
                    page.screenshot(path=str(path), full_page=True, animations='disabled')
                    report['screenshots'].append(str(path))

                def goto(path):
                    page.goto(args.url + path, wait_until='networkidle')

                goto('/')
                expect(page.get_by_role('heading', name='回归工作台', exact=True)).to_be_visible()
                guide = page.locator('.panel').filter(has=page.get_by_role('heading', name='准备工作 · 0/4'))
                expect(guide).to_be_visible()
                recent = page.locator('.panel').filter(has=page.get_by_role('heading', name='最近执行', exact=True))
                assert guide.bounding_box()['y'] < recent.bounding_box()['y'], '引导卡必须位于最近执行之前'
                expect(page.locator('.setup-checklist li')).to_have_count(4)
                first = page.locator('.setup-checklist li').first
                expect(first).to_contain_text('建立系统边界')
                expect(first.get_by_role('link')).to_have_attribute('href', '/systems')
                expect(page.locator('.hero .btn.primary')).to_have_attribute('href', '/systems')
                expect(page.get_by_role('link', name='前往系统 · 域 · 能力')).to_be_visible()
                expect(page.get_by_role('heading', name='等待第一次真实执行')).to_be_visible()
                screenshot('onboarding-overview-empty.png')
                passed('空工作区：引导卡前置、0/4 进度、下一步高亮指向系统登记')

                expect(page.locator('.nav-label').first).to_have_text('验证工作')
                expect(page.locator('.nav-label').nth(1)).to_have_text('测试资产')
                expect(page.get_by_text('WORKSPACE', exact=True)).to_have_count(0)
                expect(page.get_by_role('heading', name='测试用例', exact=True)).to_have_count(0)
                goto('/cases')
                expect(page.get_by_text('一个分支用例验证能力的一种业务情形', exact=False)).to_be_visible()
                passed('导航分组中文化与口语化页面说明')

                goto('/')
                page.get_by_role('button', name='打开新手指南', exact=True).click()
                dialog = page.get_by_role('dialog')
                expect(dialog).to_be_visible()
                expect(dialog.get_by_role('heading', name='新手指南 · 3 分钟了解 RegressRadar')).to_be_visible()
                expect(dialog.locator('.help-item')).to_have_count(9)
                expect(dialog.get_by_text('核心概念速查')).to_be_visible()
                expect(dialog.get_by_text('变量与密钥怎么写')).to_be_visible()
                screenshot('onboarding-help.png')
                dialog.get_by_role('link', name='测试用例', exact=True).click()
                expect(dialog).not_to_be_visible()
                expect(page).to_have_url(args.url + '/cases')
                goto('/')
                page.get_by_role('button', name='打开新手指南', exact=True).click()
                page.keyboard.press('Escape')
                expect(page.get_by_role('dialog')).not_to_be_visible()
                assert page.evaluate('document.activeElement.getAttribute("aria-label")') == '打开新手指南'
                passed('新手指南：术语跳转关闭弹窗、Escape 关闭并还原焦点')

                system = client.post('/api/systems', json={'name': '新人验证系统', 'code': 'onboarding'}).json()
                goto('/')
                expect(page.get_by_role('heading', name='准备工作 · 1/4')).to_be_visible()
                expect(page.locator('.setup-checklist li').nth(1)).to_contain_text('准备测试资产')
                expect(page.locator('.hero .btn.primary')).to_have_attribute('href', '/cases')
                store.put('cases', {'id': 'onb-case', 'title': '新人验证用例', 'systemId': system['id'],
                                    'type': 'API', 'priority': 'P1', 'automation': 'http', 'tags': [],
                                    'steps': '', 'expected': '',
                                    'request': {'method': 'GET', 'url': '/health', 'headers': {}, 'body': '', 'timeout': 30},
                                    'assertions': [{'type': 'status', 'expected': 200}], 'extract': [], 'browserSteps': []})
                client.post('/api/environments', json={'name': '新人验证环境'})
                goto('/')
                expect(page.get_by_role('heading', name='准备工作 · 3/4')).to_be_visible()
                expect(page.locator('.hero .btn.primary')).to_have_attribute('href', '/regression')
                expect(page.locator('.setup-checklist li', has_text='已准备')).to_have_count(3)
                passed('引导进度随真实资产推进：1/4 → 3/4，下一步始终指向当前缺口')

                page.set_viewport_size({'width': 390, 'height': 844})
                goto('/')
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                expect(page.get_by_role('button', name='打开新手指南', exact=True)).to_be_visible()
                page.get_by_role('button', name='打开新手指南', exact=True).click()
                expect(page.get_by_role('dialog')).to_be_visible()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                screenshot('onboarding-overview-mobile.png')
                page.keyboard.press('Escape')
                page.get_by_role('button', name='切换到深色模式', exact=True).click()
                assert page.evaluate('document.documentElement.dataset.theme') == 'dark'
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                screenshot('onboarding-overview-dark-mobile.png')
                page.set_viewport_size({'width': 1440, 'height': 1000})
                goto('/')
                screenshot('onboarding-overview-dark.png')
                passed('移动端与深色主题：引导与帮助弹窗无横向溢出')

                assert not report['pageErrors'], report['pageErrors']
                assert not report['consoleErrors'], report['consoleErrors']
                assert not report['httpErrors'], report['httpErrors']
                passed('无页面异常、控制台错误和失败HTTP响应')
                browser.close()
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print('PASS:', len(report['checks']), 'groups')


if __name__ == '__main__':
    main()