#!/usr/bin/env python3
"""第五轮迭代隔离验收：数据库断言 / 变更历史 / 断言过弱 / 需求覆盖矩阵 / 报告推送订阅。

前端取自常驻服务（8767），API 全部转发到隔离 TestClient，不触碰真实数据。"""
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
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8767')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/iteration5-ui.json')
    args = parser.parse_args()
    expect.set_options(timeout=15000)
    report = {'url': args.url, 'probes': {}, 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': []}
    with tempfile.TemporaryDirectory(prefix='radar-iteration5-') as directory:
        app = create_app(Config(data_dir=Path(directory), run_worker=False))
        with TestClient(app, base_url=args.url) as client:
            store = app.state.store
            system = client.post('/api/systems', json={'name': '迭代5·交易系统', 'code': 'iteration5-trade'}).json()
            environment = client.post('/api/environments', json={
                'name': '迭代5测试环境', 'baseUrl': args.url, 'systemId': system['id']}).json()
            case = client.post('/api/cases', json={
                'title': '迭代5 · 落库校验用例', 'systemId': system['id'], 'type': 'API', 'automation': 'http',
                'requirementKey': 'REQ-ITER5-001',
                'request': {'method': 'GET', 'url': '{{baseUrl}}/api/demo/orders/1001'},
                'assertions': [{'type': 'status', 'expected': 200}]}).json()
            suite = client.post('/api/suites', json={
                'name': '迭代5 · 通知套件', 'caseIds': [case['id']], 'environmentId': environment['id']}).json()
            # 造一条已结束的失败执行：供报告测试推送与需求覆盖矩阵统计。
            failed_run = store.create_run({
                'name': '迭代5 · 失败样本', 'suiteId': suite['id'], 'caseIds': [case['id']], 'scenarioIds': [],
                'environmentId': environment['id'], 'parallel': 1, 'retries': 0, 'failFast': False,
                'snapshot': {'cases': [dict(case)], 'scenarios': [],
                             'environment': {'variables': {}, 'secrets': {}}, 'collections': {}},
            })
            claimed = store.claim_run('iteration5-seed')
            claimed.update(status='failed', finishedAt='2027-01-01T04:00:00+00:00',
                           stats={'total': 1, 'passed': 0, 'failed': 1, 'blocked': 0, 'skipped': 0},
                           results=[{'id': 'iter5-r1', 'caseId': case['id'], 'name': case['title'], 'status': 'failed',
                                     'error': '期望 200，实际 500',
                                     'assertions': [{'name': 'status', 'passed': False, 'message': '期望 200，实际 500'}],
                                     'request': {'url': args.url + '/api/demo/orders/1001'}, 'response': {'status': 500}}])
            store.update_run(claimed)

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
                    page.wait_for_timeout(300)

                def probe(name, condition=True):
                    report['probes'][name] = bool(condition)
                    assert condition, name
                    print('PASS:', name, flush=True)

                # 1) 用例编辑器：sql 断言结构化输入 + 需求单据号，保存落库。
                goto('/cases/%s' % case['id'])
                page.locator('summary', has_text='更多操作').click()
                page.get_by_role('button', name='编辑用例').click()
                dialog = page.get_by_role('dialog')
                expect(dialog.locator('h2')).to_contain_text('迭代5 · 落库校验用例')
                dialog.get_by_label('需求 / 单据号').fill('REQ-ITER5-001')
                dialog.get_by_role('button', name='添加断言').click()
                dialog.get_by_label('断言 2 类型').select_option('sql')
                dialog.get_by_label('断言 2 连接名').fill('db.demo')
                dialog.get_by_label('断言 2 SQL').fill("SELECT status FROM demo_orders WHERE id = '1001'")
                dialog.get_by_label('断言 2 列名').fill('status')
                dialog.get_by_label('断言 2 期望值').fill('"PAID"')
                expect(dialog.get_by_text('只读数据库断言在 HTTP 请求完成后执行', exact=False)).to_be_visible()
                dialog.get_by_role('button', name='保存', exact=True).click()
                expect(page.get_by_role('dialog')).to_have_count(0)
                expect(page.get_by_text('数据库 列 status', exact=False)).to_be_visible()
                expect(page.get_by_role('link', name='REQ-ITER5-001')).to_be_visible()
                saved = client.get('/api/cases/%s' % case['id']).json()
                assert saved['assertions'][1]['type'] == 'sql' and saved['assertions'][1]['connection'] == 'db.demo'
                assert saved['requirementKey'] == 'REQ-ITER5-001'
                probe('case_editor_sql_assertion_and_requirement_key')
                shot('iteration5-case-sql.png')

                # 2) 编辑放松断言 → 详情「变更历史」出现断言放松与字段变更。
                goto('/cases/%s' % case['id'])
                page.locator('summary', has_text='更多操作').click()
                page.get_by_role('button', name='编辑用例').click()
                dialog = page.get_by_role('dialog')
                dialog.get_by_label('断言 2 类型').select_option('contains')
                dialog.get_by_label('断言 2 期望值').fill('ok')
                dialog.get_by_role('button', name='保存', exact=True).click()
                expect(page.get_by_role('dialog')).to_have_count(0)
                revisions = client.get('/api/cases/%s/revisions' % case['id']).json()
                assert revisions['relaxedCount'] >= 1 and revisions['items'][0]['assertionRelaxed'] is True
                panel = page.locator('section.panel', has_text='变更历史').last
                expect(panel.get_by_text('断言放松', exact=False).first).to_be_visible()
                panel.locator('details > summary').first.click()
                expect(panel.get_by_text('assertions', exact=False).first).to_be_visible()
                probe('case_revisions_panel_and_relaxation')
                shot('iteration5-revisions.png')

                # 3) 用例库：仅状态码断言（客户端当前包含 contains 行，先制造一条纯 status 用例）提示断言过弱。
                client.post('/api/cases', json={
                    'title': '迭代5 · 仅状态码用例', 'systemId': system['id'], 'automation': 'http',
                    'requirementKey': 'REQ-ITER5-001',
                    'request': {'method': 'GET', 'url': '{{baseUrl}}/api/x'},
                    'assertions': [{'type': 'status', 'expected': 200}]})
                goto('/cases')
                expect(page.get_by_text('断言过弱', exact=False).first).to_be_visible()
                probe('attention_weak_assertion_banner')

                # 4) 覆盖看板：需求覆盖矩阵显示单据号、失败数、筛选与用例明细。
                goto('/coverage')
                matrix = page.locator('section.panel', has_text='需求 / 单据覆盖矩阵').last
                expect(matrix.get_by_text('REQ-ITER5-001')).to_be_visible()
                expect(matrix.get_by_text('查看 2 条用例').first).to_be_visible()
                matrix.get_by_label('按单据号筛选').fill('REQ-ITER5-001')
                expect(matrix.get_by_text('REQ-ITER5-001')).to_be_visible()
                probe('coverage_requirement_matrix')
                shot('iteration5-requirement-matrix.png')

                # 5) 设置页：新建邮件订阅并测试推送，本地投递正文含失败摘要与复现命令。
                goto('/settings')
                subs = page.locator('section.panel', has_text='报告推送订阅').last
                subs.get_by_role('button', name='新建订阅').click()
                dialog = page.get_by_role('dialog')
                dialog.get_by_label('订阅名称').fill('迭代5 邮件组')
                dialog.get_by_label('推送方式').select_option('email')
                dialog.get_by_label('收件人邮箱').fill('qa@example.com')
                dialog.get_by_role('button', name='创建订阅').click()
                expect(page.get_by_role('dialog')).to_have_count(0)
                expect(subs.get_by_text('qa@example.com')).to_be_visible()
                subs.get_by_role('button', name='测试推送').click()
                expect(page.get_by_text('邮件报告已保存在本地投递记录', exact=False)).to_be_visible()
                deliveries = client.get('/api/report-subscriptions').json()['deliveries']
                assert len(deliveries) == 1 and '复现命令：bin/radarctl run' in deliveries[0]['body']
                subs.locator('summary', has_text='投递回执与报告正文').click()
                subs.locator('details details > summary').first.click()
                expect(subs.get_by_text('迭代5 · 失败样本', exact=False).first).to_be_visible()
                probe('settings_report_subscription_and_local_delivery')
                shot('iteration5-report-subscriptions.png')

                # 6) 套件编辑弹窗勾选报告推送订阅，保存后服务端绑定关系生效。
                goto('/suites')
                page.locator('tbody tr', has_text='迭代5 · 通知套件').get_by_role('button', name='编辑', exact=True).click()
                dialog = page.get_by_role('dialog')
                expect(dialog.get_by_text('迭代5 邮件组')).to_be_visible()
                dialog.get_by_label('迭代5 邮件组').check()
                dialog.get_by_role('button', name='保存套件').click()
                expect(page.get_by_role('dialog')).to_have_count(0)
                items = client.get('/api/report-subscriptions').json()['items']
                assert items[0]['suiteId'] == suite['id']
                probe('suite_editor_binding_subscription')

                assert not report['pageErrors'], report['pageErrors']
                browser.close()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('UI verification report:', args.output, flush=True)


if __name__ == '__main__':
    main()
