#!/usr/bin/env python3
"""执行失败项契约漂移分流（隔离验收）：临时工作区种 3 个任务——混合失败任务（漂移/业务/异常/通过）、
场景步骤任务（漂移在叶子步骤）、全通过任务；前端取自常驻服务、API 全部转发到隔离 TestClient，
不触碰 8767 的真实数据。覆盖：失败分流面板计数与三组默认收起、漂移组「不是业务回归」指引、
「复跑漂移项」只圈选漂移用例（取消不写）、逐项定位结果（含场景步骤）、业务组定位、异常组看日志、
全通过任务不出现面板、深色与 390 窄屏一致性。"""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import insert

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app import create_app
from backend.config import Config

DRIFT_HINT = ('断言仍期望「链路追踪未启用」的降级契约（503/50301），实际响应为 HTTP 200：'
              '追踪似乎已开启，这是环境契约切换而非业务回归。')


def _ago(hours):
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()


def _seed_run(store, identifier, created, results, env_id, hours, status='failed', case_ids=None):
    stamp = _ago(hours)
    passed = sum(1 for r in results if r['status'] == 'passed')
    run = {'id': identifier, 'name': '任务 ' + identifier, 'status': status, 'environmentId': env_id,
           'createdAt': stamp, 'startedAt': stamp, 'finishedAt': stamp, 'cancelRequested': False,
           'stats': {'total': len(results), 'passed': passed, 'failed': len(results) - passed, 'blocked': 0},
           'caseIds': case_ids or [], 'scenarioIds': [], 'snapshot': {}, 'results': results,
           'logs': ['执行开始', '执行结束']}
    with store.engine.begin() as conn:
        conn.execute(insert(store.jobs).values(id=identifier, status=status, payload=store._encode(run),
                                               created=created, cancel=0))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8767')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/failure-triage-ui.json')
    args = parser.parse_args()
    expect.set_options(timeout=15000)
    report = {'url': args.url, 'probes': {}, 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': []}
    with tempfile.TemporaryDirectory(prefix='radar-failure-triage-') as directory:
        app = create_app(Config(data_dir=Path(directory), run_worker=False))
        with TestClient(app, base_url=args.url) as client:
            store = app.state.store
            system = client.post('/api/systems', json={'name': '分流·交易系统', 'code': 'failure-triage-trade'}).json()
            cap = client.post('/api/modules', json={'name': '下单能力', 'systemId': system['id'],
                                                    'paths': ['services/orders/create.py']}).json()
            # 环境无基础地址：快速执行跳过连通性预检，隔离验收不依赖外部服务。
            env = client.post('/api/environments', json={'name': '演示环境', 'baseUrl': ''}).json()

            def make_case(title):
                return client.post('/api/cases', json={
                    'title': title, 'systemId': system['id'], 'moduleId': cap['id'], 'type': 'API',
                    'automation': 'http', 'tags': ['smoke'],
                    'request': {'method': 'GET', 'url': 'http://example.test/orders'},
                    'assertions': [{'type': 'status', 'expected': 200}]}).json()

            drift_case = make_case('链路追踪查询')
            biz_case = make_case('创建订单')
            err_case = make_case('支付回调')
            ok_case = make_case('登录')
            mixed = [
                {'id': 'r-drift', 'caseId': drift_case['id'], 'name': drift_case['title'], 'status': 'failed',
                 'durationMs': 8, 'contractHint': DRIFT_HINT, 'logs': [],
                 'assertions': [{'name': 'status', 'passed': False, 'error': '期望 503，实际 200'}],
                 'response': {'status': 200, 'body': '{"code":0}'}},
                {'id': 'r-biz', 'caseId': biz_case['id'], 'name': biz_case['title'], 'status': 'failed',
                 'durationMs': 8, 'logs': [],
                 'assertions': [{'name': 'status', 'passed': False, 'error': '期望 200，实际 500'}]},
                {'id': 'r-err', 'caseId': err_case['id'], 'name': err_case['title'], 'status': 'error',
                 'durationMs': 8, 'error': '连接被拒绝', 'assertions': [], 'logs': []},
                {'id': 'r-ok', 'caseId': ok_case['id'], 'name': ok_case['title'], 'status': 'passed',
                 'durationMs': 8, 'assertions': [{'name': 'status', 'passed': True}], 'logs': []},
            ]
            _seed_run(store, 'tr1', 3000.0, mixed, env['id'], hours=1,
                      case_ids=[c['id'] for c in (drift_case, biz_case, err_case, ok_case)])
            scenario_results = [
                {'id': 'sc1', 'scenarioId': 's1', 'name': '下单场景', 'status': 'failed', 'durationMs': 16,
                 'assertions': [], 'logs': [], 'steps': [
                    {'id': 'st-drift', 'caseId': drift_case['id'], 'name': '步骤一·追踪查询', 'status': 'failed',
                     'durationMs': 8, 'contractHint': DRIFT_HINT, 'logs': [],
                     'assertions': [{'name': 'status', 'passed': False, 'error': '期望 503，实际 200'}]},
                    {'id': 'st-ok', 'caseId': ok_case['id'], 'name': '步骤二·登录', 'status': 'passed',
                     'durationMs': 8, 'assertions': [], 'logs': []}]},
            ]
            _seed_run(store, 'tr2', 2000.0, scenario_results, env['id'], hours=2)
            _seed_run(store, 'tr0', 1000.0, [dict(mixed[3], id='r-pass')], env['id'], hours=3,
                      status='passed', case_ids=[ok_case['id']])

            def runs_total():
                return client.get('/api/runs?limit=1').json()['total']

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

                def primary_count():
                    return page.evaluate(
                        "() => [...document.querySelectorAll('.btn.primary, button.primary')]"
                        ".filter(b => b.checkVisibility({checkOpacity:true, checkVisibilityCSS:true})).length")

                def result_row(name):
                    return page.locator('details.result-row').filter(has_text=name)

                # 面板计数与摘要：漂移/业务/异常分开，页面仍只有一个主按钮（分流全是次级动作）。
                goto('/runs/tr1')
                expect(page.get_by_role('heading', name='失败分流 · 3')).to_be_visible()
                expect(page.get_by_text('契约漂移（疑似上游变更）1 · 业务断言失败 1 · 执行异常 1', exact=True)).to_be_visible()
                probe('panel_counts_and_single_primary', primary_count() == 1)

                # 三组默认收起，内容不自动展开。
                for group in ('triage-drift', 'triage-business', 'triage-execution'):
                    expect(page.locator('#' + group)).to_be_visible()
                    assert page.locator('#' + group).get_attribute('open') is None
                expect(page.get_by_text('大概率是环境契约变了而不是代码回归', exact=False)).to_be_hidden()
                probe('groups_default_collapsed')
                shot('failure-triage-collapsed-1440-light.png')

                # 漂移组：不是业务回归的指引 + 复跑/校准建议动作。
                page.locator('#triage-drift > summary').click()
                expect(page.locator('#triage-drift')).to_have_attribute('open', '')
                expect(page.get_by_text('大概率是环境契约变了而不是代码回归', exact=False)).to_be_visible()
                expect(page.locator('#triage-drift').get_by_role('link', name='去用例库校准 →')).to_be_visible()
                expect(page.locator('#triage-drift').get_by_role('button', name='复跑漂移项')).to_be_enabled()
                probe('drift_group_guidance_and_actions')
                shot('failure-triage-drift-1440-light.png')

                # 复跑漂移项：快速执行只圈选漂移用例，任务名带「漂移复跑」，环境沿用原任务。
                page.locator('#triage-drift').get_by_role('button', name='复跑漂移项').click()
                dialog = page.get_by_role('dialog')
                expect(dialog.locator('h2')).to_have_text('快速执行 · 一步发起')
                expect(dialog.get_by_text('1 个独立用例', exact=True)).to_be_visible()
                expect(dialog.get_by_text('0 个场景', exact=True)).to_be_visible()
                expect(dialog.locator('.quick-scope').get_by_text('链路追踪查询', exact=True)).to_be_visible()
                expect(dialog.get_by_label('任务名称', exact=False)).to_have_value('任务 tr1 · 漂移复跑')
                expect(dialog.get_by_role('button', name='开始执行')).to_be_enabled()
                probe('drift_rerun_scopes_only_drift_case')
                shot('failure-triage-rerun-modal-1440-light.png')

                # Esc 取消：不创建任何执行。
                page.keyboard.press('Escape')
                expect(dialog).to_have_count(0)
                probe('esc_cancels_without_write', runs_total() == 3)

                # 漂移项定位结果：展开对应结果行并展示契约漂移 Alert。
                page.locator('#triage-drift').get_by_role('button', name='定位结果').click()
                expect(result_row('链路追踪查询')).to_have_attribute('open', '')
                expect(result_row('链路追踪查询').locator('.details-content').get_by_text('环境契约切换而非业务回归', exact=False)).to_be_visible()
                probe('drift_locate_opens_result')

                # 业务组：按真实回归排查的指引，定位到业务失败结果。
                page.locator('#triage-business > summary').click()
                expect(page.locator('#triage-business').get_by_text('没有契约漂移诊断的失败按真实回归处理', exact=False)).to_be_visible()
                page.locator('#triage-business').get_by_role('button', name='定位结果').click()
                expect(result_row('创建订单')).to_have_attribute('open', '')
                expect(result_row('创建订单').locator('.details-content').get_by_text('期望 200，实际 500', exact=False).first).to_be_visible()
                probe('business_group_locate')

                # 异常组：引导查环境与日志，一键展开运行日志。
                page.locator('#triage-execution > summary').click()
                expect(page.locator('#triage-execution').get_by_role('link', name='核对执行环境 →')).to_be_visible()
                page.locator('#triage-execution').get_by_role('button', name='查看运行日志').click()
                expect(page.locator('#run-log')).to_have_attribute('open', '')
                probe('execution_group_logs')
                shot('failure-triage-execution-1440-light.png')

                # 场景任务：按叶子步骤分流，定位同时展开父行与步骤。
                goto('/runs/tr2')
                expect(page.get_by_role('heading', name='失败分流 · 1')).to_be_visible()
                page.locator('#triage-drift > summary').click()
                expect(page.locator('#triage-drift').get_by_text('步骤一·追踪查询', exact=True)).to_be_visible()
                page.locator('#triage-drift').get_by_role('button', name='定位结果').click()
                expect(result_row('下单场景')).to_have_attribute('open', '')
                expect(page.locator('details.result-row details.result-row').filter(has_text='步骤一·追踪查询')).to_have_attribute('open', '')
                probe('scenario_leaf_triage_and_locate')

                # 全通过任务：不出现失败分流面板。
                goto('/runs/tr0')
                expect(page.get_by_role('heading', name='执行结果 · 1')).to_be_visible()
                probe('passed_run_has_no_panel', page.get_by_text('失败分流', exact=False).count() == 0)

                # 深色一致性：无横向溢出，面板仍在，仍只有一个主按钮。
                page.add_init_script('localStorage.setItem("radar-theme", "dark")')
                goto('/runs/tr1')
                probe('dark_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                expect(page.get_by_role('heading', name='失败分流 · 3')).to_be_visible()
                probe('dark_panel_and_single_primary', primary_count() == 1)
                shot('failure-triage-collapsed-1440-dark.png')

                # 390 窄屏：无溢出，漂移组可展开，复跑弹窗取消不写。
                page.set_viewport_size({'width': 390, 'height': 844})
                page.add_init_script('localStorage.setItem("radar-theme", "light")')
                goto('/runs/tr1')
                probe('mobile_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                page.locator('#triage-drift > summary').click()
                expect(page.locator('#triage-drift').get_by_role('button', name='复跑漂移项')).to_be_visible()
                shot('failure-triage-drift-390-light.png')
                page.locator('#triage-drift').get_by_role('button', name='复跑漂移项').click()
                dialog = page.get_by_role('dialog')
                expect(dialog.locator('h2')).to_have_text('快速执行 · 一步发起')
                dialog.get_by_role('button', name='取消', exact=True).click()
                expect(dialog).to_have_count(0)
                probe('mobile_rerun_cancel_without_write', runs_total() == 3)
                browser.close()
    report['ok'] = (all(report['probes'].values()) and not report['pageErrors']
                    and not report['consoleErrors'] and not report['httpErrors'])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print('FAILURE_TRIAGE_UI', 'PASS' if report['ok'] else 'FAIL',
          f"probes={len(report['probes'])} consoleErrors={len(report['consoleErrors'])}", flush=True)
    if not report['ok']:
        print(json.dumps({k: report[k] for k in ('consoleErrors', 'pageErrors', 'httpErrors')}, ensure_ascii=False)[:800],
              flush=True)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())