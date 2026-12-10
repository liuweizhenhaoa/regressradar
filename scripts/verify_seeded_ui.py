#!/usr/bin/env python3
"""Exercise the persistent demo workspace in a real browser without replacing API responses."""
import argparse
import json
import re
from pathlib import Path
import time

import httpx
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / 'artifacts'
ROUTES = [('/', '回归工作台'), ('/systems', '系统 · 域 · 能力'), ('/coverage', '能力覆盖看板'), ('/cases', '测试用例'),
          ('/scenarios', '回归场景'), ('/environments', '环境管理'), ('/changes', '变更管理'),
          ('/impact', '影响关系'), ('/runs', '执行记录'), ('/settings', '工作区设置'),
          ('/import', '导入测试资产'), ('/regression', '发起回归测试')]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8765')
    parser.add_argument('--output', type=Path, default=ARTIFACTS / 'seeded-ui.json')
    args = parser.parse_args()
    report = {'url': args.url, 'checks': [], 'routes': [], 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': []}
    with httpx.Client(base_url=args.url, trust_env=False, timeout=20) as client, sync_playwright() as p:
        state_response = client.get('/api/bootstrap')
        state_response.raise_for_status()
        state = state_response.json()
        report['bootstrap'] = {'bytes': len(state_response.content), 'elapsedMs': round(state_response.elapsed.total_seconds() * 1000, 1)}
        scene = next(s for s in state['scenarios'] if s['name'] == '验收 · HTTP 跨系统交易主链路')
        environment = next(e for e in state['environments'] if e['name'] == '验收 · 交易联调环境')
        system = next(s for s in state['systems'] if s['name'] == '验收 · 身份服务')
        change = next(c for c in state['changes'] if c['title'] == '验收 · 登录令牌字段调整')
        health = next(c for c in state['cases'] if c['title'] == '验收 · HTTP 服务健康检查')
        browser = p.chromium.launch(headless=True, executable_path=p.chromium.executable_path)
        context = browser.new_context(viewport={'width': 1440, 'height': 1000}, device_scale_factor=1, accept_downloads=True)
        page = context.new_page()
        page.on('pageerror', lambda error: report['pageErrors'].append(str(error)))
        page.on('console', lambda message: report['consoleErrors'].append(message.text) if message.type == 'error' else None)
        page.on('response', lambda response: report['httpErrors'].append({'url': response.url, 'status': response.status}) if response.status >= 400 else None)

        def goto(path, heading=None):
            page.goto(args.url + path, wait_until='networkidle')
            if heading:
                expect(page.get_by_role('heading', name=heading, exact=True)).to_be_visible()

        def passed(name):
            report['checks'].append(name)
            print('PASS:', name, flush=True)

        def screenshot(name):
            path = ARTIFACTS / name
            page.screenshot(path=str(path), full_page=True, animations='disabled')
            report['screenshots'].append(str(path))

        goto('/cases', '测试用例')
        page.get_by_role('textbox', name='搜索用例', exact=True).fill('不存在的验收标题')
        expect(page.get_by_role('heading', name='用例库 · 0')).to_be_visible()
        page.get_by_role('textbox', name='搜索用例', exact=True).fill('')
        page.get_by_label('所属系统').select_option(system['id'])
        count = sum(c['systemId'] == system['id'] for c in state['cases'])
        expect(page.get_by_role('heading', name=f'用例库 · {count}')).to_be_visible()
        page.get_by_label('所属系统').select_option('')
        page.get_by_label('优先级').select_option('P0')
        p0_count = sum(c['priority'] == 'P0' for c in state['cases'])
        expect(page.get_by_role('heading', name=f'用例库 · {p0_count}')).to_be_visible()
        page.get_by_label('优先级').select_option('')
        passed('用例搜索、无结果、系统与优先级筛选')

        health_row = page.locator('table tbody tr').filter(has=page.get_by_role('link', name=health['title'], exact=True))
        health_row.locator('summary', has_text='更多操作').click()
        health_row.get_by_role('button', name='编辑用例 ' + health['title'], exact=True).click()
        dialog = page.get_by_role('dialog')
        expect(dialog).to_be_visible()
        page.keyboard.press('Tab')
        assert dialog.evaluate('el => el.contains(document.activeElement)')
        page.keyboard.press('Escape')
        expect(dialog).not_to_be_visible()
        passed('编辑弹窗键盘焦点与取消，不修改原资产')

        goto('/regression?change=' + change['id'], '发起回归测试')
        with page.expect_response(lambda r: r.url.endswith('/api/analyze') and r.request.method == 'POST') as analysis_response:
            page.get_by_role('button', name=re.compile('^(运行规则分析|重新分析)$')).click()
        analysis = analysis_response.value.json()
        seeded_capabilities = {'验收 · 登录令牌', '验收 · 会话校验', '验收 · 订单创建', '验收 · 订单支付', '验收 · 订单查询'}
        seeded_ids = {m['id'] for m in state['modules'] if m['name'] in seeded_capabilities}
        assert analysis['provider'] == 'rules' and seeded_ids <= set(analysis['impactedModuleIds']), analysis['impactedModuleIds']
        page.get_by_role('button', name='下一步', exact=True).click()
        covered = {step['caseId'] for s in state['scenarios'] if s['id'] in analysis['scenarioIds'] for step in s['steps']}
        expected_count = len(analysis['scenarioIds']) + sum(r['caseId'] not in covered for r in analysis['recommendations'])
        expect(page.locator('main input[type=checkbox]:checked')).to_have_count(expected_count)
        passed('变更规则分析、跨系统传播与推荐范围去重')

        goto('/regression?scenario=' + scene['id'], '发起回归测试')
        expect(page.locator('main input[type=checkbox]:checked')).to_have_count(1)
        page.get_by_role('button', name='下一步', exact=True).click()
        name = '验收 · UI 实操四步交易 ' + time.strftime('%H:%M:%S')
        page.get_by_label('任务名称').fill(name)
        expect(page.get_by_role('button', name='创建并开始执行', exact=True)).to_be_disabled()
        page.get_by_label('执行环境').select_option(environment['id'])
        with page.expect_response(lambda r: r.url.endswith('/api/runs') and r.request.method == 'POST') as created:
            page.get_by_role('button', name='创建并开始执行', exact=True).click()
        run_id = created.value.json()['id']
        expect(page).to_have_url(args.url + '/runs/' + run_id)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            run = client.get('/api/runs/' + run_id).json()
            if run['status'] not in ('running', 'queued'):
                break
            page.wait_for_timeout(200)
        assert run['status'] == 'passed', run.get('results')
        assert len(run['results'][0]['steps']) == 4
        expect(page.get_by_role('button', name='HTML 报告', exact=True)).to_be_enabled()
        report['uiRunId'] = run_id
        passed('界面发起回归、环境必填、四步真实交易与详情刷新')
        for kind in ('HTML', 'JSON', 'MD'):
            with page.expect_download() as downloaded:
                page.get_by_role('button', name=kind + ' 报告', exact=True).click()
            download = downloaded.value
            path = Path(download.path())
            text = path.read_text()
            assert 'demo-token' not in text and 'regression-newman-scopes/v1' not in text
            assert name in text
        passed('浏览器实际下载HTML/JSON/MD报告并验证脱敏')
        screenshot('seeded-run-desktop.png')

        for width in (1440, 390):
            page.set_viewport_size({'width': width, 'height': 1000 if width == 1440 else 844})
            for path, heading in ROUTES:
                goto(path, heading)
                measurement = page.evaluate('({viewport: innerWidth, scroll: document.documentElement.scrollWidth})')
                assert measurement['scroll'] <= measurement['viewport'], (width, path, measurement)
                report['routes'].append({'width': width, 'path': path, 'overflow': False})
            for path in ['/cases/' + health['id'], '/scenarios/' + scene['id'], '/changes/' + change['id'], '/runs/' + run_id]:
                goto(path)
                assert page.locator('h1').count() == 1
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                report['routes'].append({'width': width, 'path': path, 'overflow': False})
            if width == 390:
                page.get_by_role('button', name='打开导航菜单', exact=True).click()
                page.locator('aside').get_by_role('link', name='工作台概览', exact=True).click()
                expect(page.get_by_role('heading', name='回归工作台')).to_be_visible()
                assert page.locator('aside').evaluate('el => el.inert')
                screenshot('seeded-overview-mobile.png')
                goto('/runs/' + run_id)
                screenshot('seeded-run-mobile.png')
            else:
                goto('/')
                screenshot('seeded-overview-desktop.png')
                goto('/impact')
                screenshot('seeded-impact-desktop.png')
        passed('16个页面×桌面与移动端，无页面横向溢出；移动导航可操作')
        assert not report['pageErrors'], report['pageErrors']
        assert not report['consoleErrors'], report['consoleErrors']
        assert not report['httpErrors'], report['httpErrors']
        passed('无页面异常、控制台错误和失败HTTP响应')
        context.close()
        browser.close()
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print('PASS:', len(report['checks']), 'groups;', len(report['routes']), 'page/viewport checks')


if __name__ == '__main__':
    main()
