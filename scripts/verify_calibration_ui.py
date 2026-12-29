#!/usr/bin/env python3
"""校准状态一键可见可筛（隔离验收）：在临时工作区种 2 条骨架用例 + 1 条已校准用例，
前端取自常驻服务、API 全部转发到隔离 TestClient，不触碰 8767 的真实数据。
覆盖：工具栏「校准状态」下拉、一键「只看待校准」计数按钮、URL 刷新还原、右栏骨架警告
与「校准断言」直达编辑器、已校准筛选、空态指引、单主按钮、深色与 390 窄屏一致性。"""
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
    parser.add_argument('--url', default='http://127.0.0.1:8767')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/calibration-ui.json')
    args = parser.parse_args()
    expect.set_options(timeout=15000)
    report = {'url': args.url, 'probes': {}, 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': []}
    with tempfile.TemporaryDirectory(prefix='radar-calibration-') as directory:
        with TestClient(create_app(Config(data_dir=Path(directory), run_worker=False)), base_url=args.url) as client:
            system = client.post('/api/systems', json={'name': '校准·交易系统', 'code': 'calibration-trade'}).json()
            cap = client.post('/api/modules', json={'name': '下单能力', 'systemId': system['id'],
                                                    'paths': ['services/orders/create.py']}).json()

            def make_case(title, tags):
                return client.post('/api/cases', json={
                    'title': title, 'systemId': system['id'], 'moduleId': cap['id'], 'type': 'API',
                    'automation': 'http', 'tags': tags,
                    'request': {'method': 'GET', 'url': '/orders'},
                    'assertions': [{'type': 'status', 'expected': 200}]}).json()

            make_case('创建订单', ['断言待校验'])
            make_case('查询订单', ['skeleton'])
            make_case('登录', ['smoke'])

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(viewport={'width': 1440, 'height': 1000})
                page.on('pageerror', lambda e: report['pageErrors'].append(str(e)))
                page.on('console', lambda m: report['consoleErrors'].append(m.text) if m.type == 'error' else None)
                page.on('response', lambda r: report['httpErrors'].append({'url': r.url, 'status': r.status})
                        if r.status >= 400 else None)
                page.add_init_script('localStorage.setItem("radar-theme", "light")')

                def real_api(route):
                    request = route.request
                    response = client.request(request.method, request.url, content=request.post_data_buffer,
                                              headers=request.headers)
                    route.fulfill(status=response.status_code, body=response.content,
                                  headers={k: v for k, v in response.headers.items()
                                           if k not in ('content-length', 'content-encoding')})

                page.route('**/api/**', real_api)

                def shot(name):
                    path = ROOT / 'artifacts' / name
                    page.screenshot(path=str(path), full_page=True, animations='disabled')
                    report['screenshots'].append(str(path))

                def goto(path):
                    page.goto(args.url + path, wait_until='networkidle')
                    page.wait_for_timeout(250)

                def probe(name, condition=True):
                    report['probes'][name] = bool(condition)
                    assert condition, name
                    print('PASS:', name, flush=True)

                def rows():
                    return page.locator('tbody tr').count()

                def primary_count():
                    return page.evaluate(
                        "() => [...document.querySelectorAll('.btn.primary, button.primary')]"
                        ".filter(b => b.checkVisibility({checkOpacity:true, checkVisibilityCSS:true})).length")

                calibration = page.get_by_role('combobox', name='校准状态', exact=True)
                search = page.locator('input[placeholder="标题、标签或 ID"]')

                # 默认态：不自动筛校准；一键按钮带全库待校准计数；右栏概览常驻计数。
                goto('/cases')
                probe('default_no_calibration_param', 'calibration=' not in page.url and calibration.input_value() == '')
                probe('default_all_rows', rows() == 3)
                chip = page.get_by_role('button', name='只看待校准（2）', exact=True)
                expect(chip).to_be_visible()
                probe('one_click_chip_with_count')
                expect(page.locator('aside.md-side')).to_contain_text('待校准骨架')
                expect(page.locator('.panel', has_text='用例库 ·').first).to_contain_text('待校准 2')
                probe('rail_and_panel_pending_count')
                probe('default_single_primary', primary_count() == 1)
                shot('calibration-default-1440-light.png')

                # 一键只看待校准：URL 写入、列表只剩骨架、徽标说明命中数。
                chip.click()
                expect(page).to_have_url(args.url + '/cases?calibration=pending')
                probe('pending_url_and_rows', rows() == 2 and calibration.input_value() == 'pending')
                expect(page.get_by_text('只看待校准 · 命中 2 个骨架用例', exact=True)).to_be_visible()
                probe('pending_badge_and_single_primary', primary_count() == 1)
                shot('calibration-pending-1440-light.png')

                # 刷新还原筛选（筛选写 URL，replace 不产生历史条目）。
                page.reload(wait_until='networkidle')
                page.wait_for_timeout(250)
                probe('pending_refresh_restores', rows() == 2 and calibration.input_value() == 'pending')

                # 选中骨架行：右栏常驻「不计入验收」警告，一键「校准断言」直达编辑器。
                page.locator('tbody tr').first.click()
                side = page.locator('aside.md-side')
                expect(side).to_contain_text('骨架用例 · 不计入验收')
                alert = side.locator('.alert.warning').first
                expect(alert).to_contain_text('断言待校验')
                probe('skeleton_side_warning')
                alert.get_by_role('button', name='校准断言', exact=True).click()
                dialog = page.get_by_role('dialog')
                expect(dialog).to_have_attribute('aria-label', '编辑分支用例')
                probe('calibrate_action_opens_editor')
                shot('calibration-editor-1440-light.png')
                dialog.get_by_role('button', name='取消', exact=True).click()
                expect(dialog).to_have_count(0)
                page.keyboard.press('Escape')
                probe('esc_clears_selection', 'sel=' not in page.url)

                # 清除校准筛选回到全量。
                page.get_by_role('button', name='清除校准筛选', exact=True).click()
                probe('clear_chip_restores_all', 'calibration=' not in page.url and rows() == 3)

                # 下拉选「已校准（计入验收）」：只剩非骨架用例。
                calibration.select_option('ready')
                expect(page).to_have_url(args.url + '/cases?calibration=ready')
                probe('ready_filter_rows', rows() == 1)
                expect(page.locator('tbody tr').first).to_contain_text('登录')
                shot('calibration-ready-1440-light.png')

                # 已校准 + 搜索骨架标题 → 空态给专属指引与清除入口。
                search.fill('创建订单')
                expect(page.get_by_text('当前筛选内没有已校准用例', exact=False)).to_be_visible()
                probe('ready_empty_state_guidance')
                shot('calibration-empty-1440-light.png')
                page.get_by_role('button', name='清除筛选', exact=True).click()
                probe('empty_clear_restores_all', rows() == 3 and 'calibration=' not in page.url and search.input_value() == '')

                # 深色一致性：无横向溢出、一键按钮仍可见、仍只有一个主按钮。
                page.add_init_script('localStorage.setItem("radar-theme", "dark")')
                goto('/cases')
                probe('dark_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                expect(page.get_by_role('button', name='只看待校准（2）', exact=True)).to_be_visible()
                probe('dark_single_primary', primary_count() == 1)
                shot('calibration-default-1440-dark.png')

                # 390 窄屏：无溢出、下拉可用、点行开抽屉且 Esc 收起。
                page.set_viewport_size({'width': 390, 'height': 844})
                page.add_init_script('localStorage.setItem("radar-theme", "light")')
                goto('/cases?calibration=pending')
                probe('mobile_pending_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                probe('mobile_pending_rows', rows() == 2)
                shot('calibration-pending-390-light.png')
                page.locator('tbody tr').first.click()
                drawer = page.locator('aside.md-drawer')
                expect(drawer).to_be_visible()
                expect(drawer).to_contain_text('骨架用例 · 不计入验收')
                page.keyboard.press('Escape')
                expect(drawer).not_to_be_visible()
                probe('mobile_drawer_warning_and_esc', 'sel=' not in page.url)
                browser.close()
    report['ok'] = (all(report['probes'].values()) and not report['pageErrors']
                    and not report['consoleErrors'] and not report['httpErrors'])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print('CALIBRATION_UI', 'PASS' if report['ok'] else 'FAIL',
          f"probes={len(report['probes'])} consoleErrors={len(report['consoleErrors'])}", flush=True)
    if not report['ok']:
        print(json.dumps({k: report[k] for k in ('consoleErrors', 'pageErrors', 'httpErrors')}, ensure_ascii=False)[:800],
              flush=True)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())