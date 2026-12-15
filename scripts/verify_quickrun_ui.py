#!/usr/bin/env python3
"""Verify one-step quick execute, one-click rerun and remembered run config against the live seeded workspace."""
import argparse
import json
from pathlib import Path
import time

import httpx
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / 'artifacts'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8767')
    parser.add_argument('--output', type=Path, default=ARTIFACTS / 'quickrun-ui.json')
    args = parser.parse_args()
    report = {'url': args.url, 'checks': [], 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': [], 'runIds': []}
    with httpx.Client(base_url=args.url, trust_env=False, timeout=20) as client, sync_playwright() as p:
        state = client.get('/api/bootstrap').json()
        health = next(c for c in state['cases'] if c['title'] == '验收 · HTTP 服务健康检查')
        scene = next(s for s in state['scenarios'] if s['name'] == '验收 · HTTP 跨系统交易主链路')
        environment = next(e for e in state['environments'] if e['name'] == '验收 · 交易联调环境')
        browser = p.chromium.launch(headless=True, executable_path=p.chromium.executable_path)
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        page.on('pageerror', lambda e: report['pageErrors'].append(str(e)))
        page.on('console', lambda m: report['consoleErrors'].append(m.text) if m.type == 'error' else None)
        page.on('response', lambda r: report['httpErrors'].append({'url': r.url, 'status': r.status}) if r.status >= 400 else None)

        def passed(name):
            report['checks'].append(name)
            print('PASS:', name, flush=True)

        def screenshot(name):
            path = ARTIFACTS / name
            page.screenshot(path=str(path), full_page=True, animations='disabled')
            report['screenshots'].append(str(path))

        def wait_done(run_id):
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                run = client.get('/api/runs/' + run_id).json()
                if run['status'] not in ('running', 'queued'):
                    return run
                page.wait_for_timeout(200)
            raise AssertionError('run did not finish: ' + run_id)

        page.goto(args.url + '/cases', wait_until='networkidle')
        page.get_by_role('button', name='快速执行 ' + health['title'], exact=True).click()
        dialog = page.get_by_role('dialog')
        expect(dialog.get_by_role('heading', name='快速执行 · 一步发起')).to_be_visible()
        expect(dialog.get_by_label('任务名称')).to_have_value(health['title'] + ' · 快速执行')
        expect(dialog.locator('.quick-scope')).to_contain_text(health['title'])
        expect(dialog.get_by_role('button', name='开始执行', exact=True)).to_be_disabled()
        dialog.get_by_label('执行环境').select_option(environment['id'])
        expect(dialog.get_by_role('button', name='开始执行', exact=True)).to_be_enabled()
        screenshot('quickrun-modal.png')
        with page.expect_response(lambda r: r.url.endswith('/api/runs') and r.request.method == 'POST') as created:
            dialog.get_by_role('button', name='开始执行', exact=True).click()
        run_id = created.value.json()['id']
        report['runIds'].append(run_id)
        expect(page).to_have_url(args.url + '/runs/' + run_id)
        run = wait_done(run_id)
        assert run['status'] == 'passed', run.get('results')
        assert run['caseIds'] == [health['id']] and run['scenarioIds'] == []
        passed('用例列表一步快速执行：预填名称与范围、环境必填、真实执行通过')

        page.get_by_role('button', name='按最新配置重跑', exact=True).click()
        rerun_dialog = page.get_by_role('dialog')
        expect(rerun_dialog.get_by_label('执行环境')).to_have_value(environment['id'])
        expect(rerun_dialog.get_by_label('任务名称')).to_have_value(run['name'] + ' · 重跑')
        expect(rerun_dialog.get_by_role('button', name='开始执行', exact=True)).to_be_enabled()
        screenshot('quickrun-rerun.png')
        with page.expect_response(lambda r: r.url.endswith('/api/runs') and r.request.method == 'POST') as recreated:
            rerun_dialog.get_by_role('button', name='开始执行', exact=True).click()
        rerun_id = recreated.value.json()['id']
        report['runIds'].append(rerun_id)
        assert wait_done(rerun_id)['status'] == 'passed'
        passed('执行详情一键重跑：沿用原范围与环境，无需重新选择')

        page.goto(args.url + '/regression?scenario=' + scene['id'], wait_until='networkidle')
        page.get_by_role('button', name='下一步', exact=True).click()
        expect(page.get_by_label('执行环境')).to_have_value(environment['id'])
        expect(page.get_by_role('button', name='创建并开始执行', exact=True)).to_be_enabled()
        passed('向导记住上次执行配置：环境自动预填，可直接创建')

        page.goto(args.url + '/scenarios', wait_until='networkidle')
        # 场景列表已改为紧凑单行 + 右栏详情：行内快速执行按场景名限定。
        page.get_by_role('button', name='快速执行 ' + scene['name'], exact=True).click()
        expect(page.get_by_role('dialog')).to_be_visible()
        expect(page.get_by_role('dialog').locator('.quick-scope')).to_contain_text(scene['name'])
        page.keyboard.press('Escape')
        expect(page.get_by_role('dialog')).not_to_be_visible()
        passed('场景行快速执行入口与 Escape 取消')

        page.set_viewport_size({'width': 390, 'height': 844})
        page.goto(args.url + '/cases', wait_until='networkidle')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.get_by_role('button', name='快速执行 ' + health['title'], exact=True).click()
        expect(page.get_by_role('dialog')).to_be_visible()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        screenshot('quickrun-mobile.png')
        page.keyboard.press('Escape')
        passed('移动端快速执行弹窗与列表无横向溢出')

        assert not report['pageErrors'], report['pageErrors']
        assert not report['consoleErrors'], report['consoleErrors']
        assert not report['httpErrors'], report['httpErrors']
        passed('无页面异常、控制台错误和失败HTTP响应')
        browser.close()
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print('PASS:', len(report['checks']), 'groups')


if __name__ == '__main__':
    main()