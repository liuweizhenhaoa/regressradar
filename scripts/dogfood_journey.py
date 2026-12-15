#!/usr/bin/env python3
"""Dogfood: use RegressRadar as a tester to test the demo shop system end to end, recording friction probes and screenshots."""
import argparse
import json
from pathlib import Path
import re
import time

import httpx
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / 'artifacts'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8767')
    parser.add_argument('--output', type=Path, default=ARTIFACTS / 'dogfood-journey.json')
    args = parser.parse_args()
    expect.set_options(timeout=15000)
    report = {'url': args.url, 'steps': [], 'probes': {}, 'runIds': [], 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': []}
    with httpx.Client(base_url=args.url, trust_env=False, timeout=20) as client, sync_playwright() as p:
        for env in client.get('/api/environments').json():
            if env['name'].startswith('Dogfood ·'):
                client.delete('/api/environments/' + env['id'])
        for change in client.get('/api/changes').json():
            if change['title'].startswith('Dogfood ·'):
                client.delete('/api/changes/' + change['id'])
        referenced_scenarios = set()
        referenced_cases = set()
        offset = 0
        while True:
            page_runs = client.get(f'/api/runs?limit=100&offset={offset}').json()
            for item in page_runs['items']:
                detail = client.get('/api/runs/' + item['id']).json()
                referenced_scenarios.update(detail.get('scenarioIds') or [])
                referenced_cases.update(detail.get('caseIds') or [])
            offset += len(page_runs['items'])
            if not page_runs['items'] or offset >= page_runs['total']:
                break
        for scenario in client.get('/api/scenarios').json():
            if scenario['name'] == '交易主链路 · 真实执行示例':
                referenced_cases.update(s['caseId'] for s in scenario['steps'])
        for scenario in client.get('/api/scenarios').json():
            if scenario['name'] == '交易主链路 · 真实执行示例' and scenario['id'] not in referenced_scenarios:
                client.delete('/api/scenarios/' + scenario['id'])
        for case in client.get('/api/cases').json():
            if re.match(r'^\d+\.\s', case['title']) and case['id'] not in referenced_cases:
                client.delete('/api/cases/' + case['id'])
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        page.on('pageerror', lambda e: report['pageErrors'].append(str(e)))
        page.on('console', lambda m: report['consoleErrors'].append(m.text) if m.type == 'error' else None)
        page.on('response', lambda r: report['httpErrors'].append({'url': r.url, 'status': r.status}) if r.status >= 400 else None)

        def step(name, **extra):
            report['steps'].append({'name': name, **extra})
            print('STEP:', name, flush=True)

        def shot(name):
            path = ARTIFACTS / name
            page.screenshot(path=str(path), animations='disabled')
            report['screenshots'].append(str(path))

        def wait_done(run_id):
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                run = client.get('/api/runs/' + run_id).json()
                if run['status'] not in ('running', 'queued'):
                    return run
                page.wait_for_timeout(250)
            raise AssertionError('run did not finish: ' + run_id)

        page.goto(args.url + '/', wait_until='networkidle')
        shot('dogfood-01-overview.png')
        step('总览首屏：确认下一步引导可见')

        shop_system = next(s for s in client.get('/api/systems').json() if s['name'] == '交易示例系统')
        existing_scenarios = [s for s in client.get('/api/scenarios').json()
                              if s['name'] == '交易主链路 · 真实执行示例' and s.get('systemId') == shop_system['id']]
        if existing_scenarios:
            scenario_id = existing_scenarios[0]['id']
            report['probes']['import_reused_existing'] = True
            report['probes']['import_result_visible_without_scroll'] = None
            report['probes']['import_result_box'] = None
            report['probes']['scroll_after_import'] = None
            step('复用已导入的商城场景（历史执行引用，避免重复资产）', scenarioId=scenario_id)
        else:
            report['probes']['import_reused_existing'] = False
            page.goto(args.url + '/import', wait_until='networkidle')
            page.get_by_role('button', name='载入商城示例').click()
            page.get_by_label('目标系统 *').select_option(label='交易示例系统')
            with page.expect_response(lambda r: r.url.endswith('/api/import/postman') and r.request.method == 'POST') as imported:
                page.get_by_role('button', name='确认映射并导入').click()
            result = imported.value.json()
            scenario_id = result['scenarioId']
            panel = page.get_by_role('heading', name='导入完成')
            expect(panel).to_be_visible()
            box = panel.bounding_box()
            scroll = page.evaluate('({y: scrollY, h: innerHeight})')
            report['probes']['import_result_visible_without_scroll'] = bool(box and box['y'] >= scroll['y'] and box['y'] < scroll['y'] + scroll['h'])
            report['probes']['import_result_box'] = box
            report['probes']['scroll_after_import'] = scroll
            shot('dogfood-02-import-result.png')
            step('导入商城示例 Collection', count=result['count'], scenarioId=scenario_id)

        if report['probes']['import_reused_existing']:
            page.goto(args.url + '/environments', wait_until='networkidle')
        else:
            page.get_by_role('link', name='配置执行环境').click()
        expect(page.get_by_role('heading', name='环境管理')).to_be_visible()
        report['probes']['import_cta_lost_after_navigation'] = False
        existing = [e for e in client.get('/api/environments').json() if e['name'] == 'Dogfood · 商城演示环境']
        if existing:
            step('环境已存在（被执行记录引用不可删），复用')
        else:
            page.get_by_role('button', name='新建环境').click()
            dialog = page.get_by_role('dialog')
            # 编辑器标题即入口：点查看态按钮进入输入，填写后 Enter 提交。
            dialog.get_by_role('button', name=re.compile('^环境名称：')).click()
            title_field = dialog.get_by_label('环境名称', exact=True)
            title_field.fill('Dogfood · 商城演示环境')
            title_field.press('Enter')
            dialog.get_by_label('基础 URL').fill('http://127.0.0.1:8766')
            dialog.get_by_role('button', name='保存', exact=True).click()
            expect(page.get_by_role('dialog')).not_to_be_visible()
        expect(page.get_by_text('Dogfood · 商城演示环境').first).to_be_visible()
        shot('dogfood-03-environment.png')
        step('创建指向演示被测系统的环境')

        if not report['probes']['import_reused_existing']:
            page.goto(args.url + '/import', wait_until='networkidle')
            report['probes']['import_cta_persisted_after_navigation'] = page.get_by_role('heading', name='导入完成').is_visible()
        else:
            report['probes']['import_cta_persisted_after_navigation'] = None
        page.goto(args.url + '/scenarios', wait_until='networkidle')
        scenario_name = client.get('/api/scenarios/' + scenario_id).json()['name']
        page.get_by_label('搜索场景').fill(scenario_name)
        # 场景库已改为紧凑单行 + 右栏详情：先点行选中，再从右栏进入完整详情页。
        page.get_by_role('button', name=scenario_name, exact=True).click()
        page.locator('aside.md-side').get_by_role('link', name=re.compile('完整详情')).click()
        page.wait_for_url(re.compile(r'/scenarios/' + scenario_id))
        expect(page.get_by_role('button', name='返回场景库', exact=True)).to_be_visible()
        expect(page.get_by_role('button', name='快速执行', exact=True)).to_be_visible()
        page.get_by_role('button', name='快速执行', exact=True).click()
        dialog = page.get_by_role('dialog')
        expect(dialog.get_by_role('button', name='开始执行', exact=True)).to_be_disabled()
        report['probes']['quickrun_env_prefilled_after_env_created'] = dialog.get_by_label('执行环境').input_value() != ''
        dialog.get_by_label('执行环境').select_option(label='Dogfood · 商城演示环境')
        with page.expect_response(lambda r: r.url.endswith('/api/runs') and r.request.method == 'POST') as created:
            dialog.get_by_role('button', name='开始执行', exact=True).click()
        run_id = created.value.json()['id']
        report['runIds'].append(run_id)
        run = wait_done(run_id)
        assert run['status'] == 'passed', json.dumps(run.get('results'), ensure_ascii=False)[:800]
        shot('dogfood-04-run-passed.png')
        step('场景快速执行真实通过', runId=run_id, passed=run['stats']['passed'])

        with page.expect_download() as download:
            page.get_by_role('button', name='HTML 报告').click()
        download.value.save_as(str(ARTIFACTS / 'dogfood-report.html'))
        page.locator('.result-row summary').first.click()
        expect(page.get_by_role('heading', name='场景内部步骤')).to_be_visible()
        page.locator('.result-steps .result-row summary').first.click()
        expect(page.get_by_role('link', name='查看源用例 →')).to_be_visible()
        shot('dogfood-05-result-open.png')
        step('下载 HTML 报告并展开首条结果')

        page.get_by_role('button', name='重跑', exact=True).click()
        dialog = page.get_by_role('dialog')
        expect(dialog.get_by_label('执行环境')).to_have_value(run['environmentId'])
        with page.expect_response(lambda r: r.url.endswith('/api/runs') and r.request.method == 'POST') as recreated:
            dialog.get_by_role('button', name='开始执行', exact=True).click()
        rerun_id = recreated.value.json()['id']
        report['runIds'].append(rerun_id)
        assert wait_done(rerun_id)['status'] == 'passed'
        step('一键重跑通过', runId=rerun_id)

        page.goto(args.url + '/changes', wait_until='networkidle')
        if not [c for c in client.get('/api/changes').json() if c['title'] == 'Dogfood · 订单增加优惠券字段']:
            page.get_by_role('button', name='登记变更').click()
            dialog = page.get_by_role('dialog')
            dialog.get_by_label('变更标题').fill('Dogfood · 订单增加优惠券字段')
            dialog.get_by_label('变更说明').fill('订单创建接口新增 couponId 字段，影响下单与订单查询链路。')
            dialog.locator('.check-list input').first.check()
            dialog.get_by_role('button', name='保存', exact=True).click()
            expect(page.get_by_role('dialog')).not_to_be_visible()
        page.get_by_role('link', name='Dogfood · 订单增加优惠券字段').first.click()
        page.get_by_role('button', name=re.compile('分析')).first.click()
        expect(page.get_by_role('heading', name='影响分析结果')).to_be_visible()
        shot('dogfood-06-analysis.png')
        step('登记变更并触发影响分析')

        page.locator('main').get_by_role('link', name='发起回归').click()
        page.wait_for_timeout(800)
        report['probes']['wizard_auto_adopts_cached_analysis'] = page.get_by_role('heading', name='影响分析结果').is_visible()
        if not report['probes']['wizard_auto_adopts_cached_analysis']:
            page.get_by_role('button', name=re.compile('分析变更影响|运行规则分析|重新分析')).click()
            expect(page.get_by_role('heading', name='影响分析结果')).to_be_visible()
        page.get_by_role('button', name='下一步', exact=True).click()
        page.get_by_role('button', name='下一步', exact=True).click()
        change = next(x for x in client.get('/api/changes').json() if x['title'] == 'Dogfood · 订单增加优惠券字段')
        mods = {m['id']: m for m in client.get('/api/modules').json()}
        scope = sorted({mods[i]['systemId'] for i in change.get('modules', []) if i in mods and mods[i].get('systemId')})
        compatible = [e for e in client.get('/api/environments').json()
                      if e['baseUrl'] == 'http://127.0.0.1:8766' and (not e.get('systemId') or e['systemId'] in scope)]
        assert compatible, 'no demo-target environment compatible with wizard scope'
        compatible.sort(key=lambda e: e['name'])
        page.get_by_label('执行环境').select_option(label=compatible[0]['name'])
        expect(page.get_by_role('button', name='创建并开始执行', exact=True)).to_be_enabled()
        with page.expect_response(lambda r: r.url.endswith('/api/runs') and r.request.method == 'POST') as wizard_run:
            page.get_by_role('button', name='创建并开始执行', exact=True).click()
        wizard_id = wizard_run.value.json()['id']
        report['runIds'].append(wizard_id)
        wizard = wait_done(wizard_id)
        assert wizard['status'] in ('passed', 'failed'), wizard['status']
        shot('dogfood-07-wizard-run.png')
        step('变更推荐范围走向导执行', runId=wizard_id, status=wizard['status'])

        search = page.get_by_label('搜索用例、场景、任务、变更')
        search.fill('订单')
        expect(page.locator('.search-pop')).to_be_visible()
        report['probes']['topbar_search_groups'] = page.locator('.search-pop .search-group').count()
        shot('dogfood-08-topbar-search.png')
        search.press('Enter')
        expect(page).to_have_url(re.compile(r'/cases\?q='))
        step('顶栏跨资产搜索建议与回车兜底')

        page.goto(args.url + '/runs', wait_until='networkidle')
        page.get_by_label('执行状态').select_option('passed')
        expect(page.locator('.runs-table tbody tr').first).to_be_visible()
        shot('dogfood-09-runs-filter.png')
        step('执行记录按状态筛选')

        page.set_viewport_size({'width': 390, 'height': 844})
        page.goto(args.url + '/runs/' + run_id, wait_until='networkidle')
        report['probes']['mobile_run_overflow'] = page.evaluate('document.documentElement.scrollWidth > innerWidth')
        shot('dogfood-10-mobile-run.png')
        page.goto(args.url + '/import', wait_until='networkidle')
        report['probes']['mobile_import_overflow'] = page.evaluate('document.documentElement.scrollWidth > innerWidth')
        shot('dogfood-11-mobile-import.png')
        step('移动端执行详情与导入页溢出检查')

        assert not report['pageErrors'], report['pageErrors']
        assert not report['consoleErrors'], report['consoleErrors']
        assert not report['httpErrors'], report['httpErrors']
        step('全程无页面异常 / 控制台错误 / 失败响应')
        browser.close()
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print('PROBES:', json.dumps(report['probes'], ensure_ascii=False))
    print('DONE:', len(report['steps']), 'steps')


if __name__ == '__main__':
    main()