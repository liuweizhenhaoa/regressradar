#!/usr/bin/env python3
"""Verify dogfood-round flow fixes in an isolated workspace: import result persistence,
inline env creation in QuickRun, wizard cached-analysis adoption, cross-asset search
palette, case sorting, and mobile/dark rendering."""
import argparse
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8765')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/flow-fixes.json')
    args = parser.parse_args()
    report = {'checks': [], 'pageErrors': [], 'consoleErrors': [], 'httpErrors': [], 'screenshots': [], 'probes': {}}
    with tempfile.TemporaryDirectory(prefix='radar-flow-fixes-') as directory:
        with TestClient(create_app(Config(data_dir=Path(directory), run_worker=False)), base_url=args.url) as client:
            system = client.post('/api/systems', json={'name': '流程验证系统', 'code': 'flowfix', 'owner': 'qa', 'description': '', 'dependencies': []}).json()
            module = client.post('/api/modules', json={'name': '订单模块', 'systemId': system['id'], 'paths': ['orders'], 'dependencies': []}).json()

            def case(title, priority):
                return client.post('/api/cases', json={'title': title, 'systemId': system['id'], 'moduleId': module['id'],
                                                       'type': 'API', 'priority': priority, 'automation': 'http', 'tags': ['订单'],
                                                       'steps': '', 'expected': '',
                                                       'request': {'method': 'GET', 'url': '/health', 'headers': {}, 'body': '', 'timeout': 10},
                                                       'assertions': [{'type': 'status', 'expected': 200}], 'extract': [], 'browserSteps': []}).json()

            case('订单排序样例 · 甲', 'P2')
            case('订单排序样例 · 乙', 'P0')
            case('订单排序样例 · 丙', 'P1')
            cases = client.get('/api/cases').json()
            by_title = {c['title']: c for c in cases}
            scenario = client.post('/api/scenarios', json={'name': '订单主链路 · 流程验证', 'description': '排序与搜索用场景',
                                                           'systemId': system['id'], 'priority': 'P0',
                                                           'steps': [{'caseId': by_title['订单排序样例 · 乙']['id'], 'variables': {}, 'extract': []},
                                                                     {'caseId': by_title['订单排序样例 · 丙']['id'], 'variables': {}, 'extract': []}]}).json()
            change = client.post('/api/changes', json={'title': '订单优惠券字段 · 流程验证', 'description': '验证分析复用',
                                                       'diff': 'diff --git a/orders/coupon.py b/orders/coupon.py\n+coupon = True',
                                                       'modules': [module['id']]}).json()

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
                    page.screenshot(path=str(path), full_page=False, animations='disabled')
                    report['screenshots'].append(str(path))

                def goto(path):
                    page.goto(args.url + path, wait_until='networkidle')

                # G1 导入结果：短视口自动滚入视野 + 跨页保留 + 收起清除
                page.set_viewport_size({'width': 1440, 'height': 360})
                goto('/import')
                page.get_by_label('资产类型').select_option(label='Postman Collection')
                page.get_by_role('button', name='载入商城示例').click()
                page.get_by_label('目标系统 *').select_option(index=1)
                with page.expect_response(lambda r: r.url.endswith('/api/import/postman') and r.request.method == 'POST'):
                    page.get_by_role('button', name='确认映射并导入').click()
                heading = page.get_by_role('heading', name='导入完成')
                expect(heading).to_be_in_viewport()
                box = page.locator('.panel').filter(has=heading).bounding_box()
                report['probes']['import_result_box_short_viewport'] = box
                assert box['y'] < 360 and (box['y'] + box['height'] <= 362 or box['y'] <= 2), '导入结果必须滚入短视口'
                goto('/environments')
                goto('/import')
                expect(heading).to_be_visible()
                expect(page.get_by_role('link', name='查看用例库')).to_be_visible()
                report['probes']['import_result_restored_after_navigation'] = True
                screenshot('flowfix-import-restored.png')
                page.get_by_role('button', name='收起', exact=True).click()
                expect(heading).to_have_count(0)
                goto('/cases')
                goto('/import')
                expect(heading).to_have_count(0)
                assert page.evaluate('sessionStorage.getItem("radar-last-import")') is None
                passed('G1 导入结果：短视口自动滚入、跨页保留入口、收起后清除存储')
                page.set_viewport_size({'width': 1440, 'height': 1000})

                # G2 快速执行内联建环境：不离开弹窗，新环境自动选中
                goto('/cases')
                page.get_by_role('button', name='快速执行 订单排序样例 · 乙', exact=True).click()
                quick = page.locator('dialog').filter(has=page.get_by_role('heading', name='快速执行 · 一步发起'))
                expect(quick).to_be_visible()
                expect(quick.get_by_text('还没有环境')).to_be_visible()
                quick.get_by_role('button', name='创建执行环境', exact=True).click()
                env_dialog = page.get_by_role('dialog', name='新建环境', exact=True)
                expect(env_dialog).to_be_visible()
                env_dialog.get_by_label('环境名称 *').fill('流程验证环境')
                env_dialog.get_by_label('基础 URL').fill('http://127.0.0.1:9')
                screenshot('flowfix-quickrun-env.png')
                env_dialog.get_by_role('button', name='保存', exact=True).click()
                expect(env_dialog).to_have_count(0)
                env = client.get('/api/environments').json()[0]
                assert page.get_by_label('执行环境 *').input_value() == env['id'], '新建环境必须自动选中'
                expect(quick.get_by_role('button', name='开始执行')).to_be_enabled()
                report['probes']['quickrun_env_autoselected'] = True
                quick.get_by_role('button', name='取消', exact=True).click()
                passed('G2 快速执行：弹窗内创建环境并自动选中，执行范围不丢失')

                # G3 向导复用未过期分析：免重复点击；过期分析不采纳
                analysis = client.post('/api/analyze', json={'changeId': change['id']}).json()
                assert analysis['recommendations'], '规则分析应推荐关联模块用例'
                goto(f"/regression?change={change['id']}")
                expect(page.get_by_role('heading', name='影响分析结果')).to_be_visible(timeout=6000)
                report['probes']['wizard_adopts_cached_analysis'] = True
                screenshot('flowfix-wizard-adopted.png')
                page.get_by_role('button', name='下一步', exact=True).click()
                assert page.locator('.check-card input:checked').count() > 0, '推荐范围应自动预选'
                page.get_by_role('button', name='下一步', exact=True).click()
                assert page.get_by_label('任务名称 *').input_value(), '应可直接进入执行配置'
                client.put(f"/api/changes/{change['id']}", json={**change, 'title': change['title'] + ' · 已更新'})
                goto(f"/regression?change={change['id']}")
                page.wait_for_timeout(900)
                expect(page.get_by_role('heading', name='影响分析结果')).to_have_count(0)
                page.get_by_role('button', name='下一步', exact=True).click()
                expect(page.get_by_role('alert').filter(has_text='请先分析所选变更')).to_be_visible()
                page.get_by_role('button', name='运行规则分析', exact=True).click()
                expect(page.get_by_role('heading', name='影响分析结果')).to_be_visible(timeout=8000)
                passed('G3 回归向导：自动复用未过期分析并预选范围；过期分析拦截并要求重析')

                # G4 顶栏跨资产搜索：分组建议、点击直达、回车兜底、Escape 关闭
                run = client.post('/api/runs', json={'name': '订单回归 · 流程验证', 'environmentId': env['id'],
                                                     'caseIds': [by_title['订单排序样例 · 乙']['id']], 'scenarioIds': [],
                                                     'parallel': 1, 'retries': 0, 'failFast': False}).json()
                goto('/')
                search = page.get_by_label('搜索能力、用例、场景、历史任务、变更')
                search.fill('订单')
                pop = page.locator('.search-pop')
                expect(pop).to_be_visible()
                expect(pop.locator('.search-group-label', has_text='执行记录')).to_be_visible()
                labels = pop.locator('.search-group-label').all_text_contents()
                assert set(labels) == {'能力 · 按系统与域查找', '用例', '场景', '执行记录', '变更'}, labels
                report['probes']['search_groups'] = labels
                screenshot('flowfix-palette.png')
                pop.locator('.search-hit', has_text='订单主链路 · 流程验证').click()
                expect(page).to_have_url(args.url + f"/scenarios/{scenario['id']}")
                expect(pop).to_have_count(0)
                assert search.input_value() == ''
                search.fill('订单')
                search.press('Enter')
                expect(page).to_have_url(args.url + f"/capabilities/{module['id']}")
                search.fill('zzz-无匹配')
                expect(page.locator('.search-empty')).to_be_visible()
                search.press('Escape')
                expect(pop).to_have_count(0)
                passed('G4 顶栏搜索：用例/场景/执行记录/变更分组建议，点击直达，回车与 Escape 兜底')

                # G5 用例排序：优先级与标题
                goto('/cases')
                page.get_by_label('搜索用例', exact=True).fill('排序样例')
                page.locator('.toolbar .field', has_text='排序').locator('select').select_option('priority')
                expect(page).to_have_url(re.compile(r'sort=priority'))
                priorities = page.locator('.cases-table tbody tr td:nth-child(5)').all_text_contents()
                assert priorities == ['P0', 'P1', 'P2'], priorities
                page.locator('.toolbar .field', has_text='排序').locator('select').select_option('title')
                titles = page.locator('.cases-table .cell-title').all_text_contents()
                sorted_ok = page.evaluate('() => { const ts = Array.from(document.querySelectorAll(".cases-table .cell-title")).map(e => e.textContent); return ts.join("|") === [...ts].sort((a, b) => a.localeCompare(b, "zh")).join("|"); }')
                assert sorted_ok, titles
                report['probes']['sort_priority_order'] = priorities
                passed('G5 用例库：优先级 P0 在前与标题中文排序，筛选组合生效')

                # G6 移动端与深色：搜索浮层无溢出
                page.set_viewport_size({'width': 390, 'height': 844})
                goto('/')
                search.fill('订单')
                expect(pop).to_be_visible()
                pop_box = pop.bounding_box()
                assert pop_box['x'] >= 0 and pop_box['x'] + pop_box['width'] <= 391, pop_box
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                screenshot('flowfix-palette-mobile.png')
                search.press('Escape')
                for path in ('/cases', '/import'):
                    goto(path)
                    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), path
                page.set_viewport_size({'width': 1440, 'height': 1000})
                goto('/')
                page.get_by_role('button', name='切换到深色模式', exact=True).click()
                search.fill('订单')
                expect(pop).to_be_visible()
                screenshot('flowfix-palette-dark.png')
                passed('G6 移动端与深色主题：搜索浮层与导入/用例页无横向溢出')

                assert not report['pageErrors'], report['pageErrors']
                assert not report['consoleErrors'], report['consoleErrors']
                assert not report['httpErrors'], report['httpErrors']
                passed('全程无页面异常、控制台错误和失败HTTP响应')
                report['probes']['runId'] = run['id']
                browser.close()
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print('DONE:', len(report['checks']), 'groups')


if __name__ == '__main__':
    main()