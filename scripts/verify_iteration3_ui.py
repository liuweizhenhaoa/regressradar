#!/usr/bin/env python3
"""第三轮迭代隔离验收：测试套件（新建/校验/一键执行/定时巡检状态/编辑保留巡检痕迹/删除）。

前端取自常驻服务（8767），API 全部转发到隔离 TestClient，不触碰真实数据。"""
import argparse
from datetime import datetime, timedelta, timezone
import json
import re
from pathlib import Path
import sys
import tempfile

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app import build_suite_run, create_app
from backend.config import Config
from backend.suites import trigger_due


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8767')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/iteration3-ui.json')
    args = parser.parse_args()
    expect.set_options(timeout=15000)
    report = {'url': args.url, 'probes': {}, 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': []}
    with tempfile.TemporaryDirectory(prefix='radar-iteration3-') as directory:
        app = create_app(Config(data_dir=Path(directory), run_worker=False))
        with TestClient(app, base_url=args.url) as client:
            store = app.state.store
            system = client.post('/api/systems', json={'name': '迭代3·订单系统', 'code': 'iteration3-trade'}).json()
            environment = client.post('/api/environments', json={
                'name': '迭代3测试环境', 'baseUrl': 'http://127.0.0.1:9', 'systemId': system['id']}).json()
            cases = []
            for title in ('查询订单列表', '创建订单', '取消订单'):
                response = client.post('/api/cases', json={
                    'title': title, 'systemId': system['id'], 'type': 'API', 'automation': 'http',
                    'request': {'method': 'GET', 'url': '{{baseUrl}}/api/orders'},
                    'assertions': [{'type': 'status', 'expected': 200}]})
                assert response.status_code == 200, response.text
                cases.append(response.json())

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

                # 1) 空态 + 新建套件弹窗（选择用例、并行度、定时巡检）。
                goto('/suites')
                expect(page.get_by_role('heading', name='测试套件', exact=True)).to_be_visible()
                expect(page.get_by_text('还没有测试套件')).to_be_visible()
                page.get_by_role('button', name='新建套件').first.click()
                dialog = page.get_by_role('dialog')
                expect(dialog.locator('h2')).to_have_text('新建套件')
                dialog.locator('input').first.fill('下单冒烟')
                dialog.get_by_label('用途').select_option('smoke')
                dialog.get_by_label('归属系统').select_option(system['id'])
                dialog.get_by_label('执行环境').select_option(environment['id'])
                dialog.get_by_label('说明').fill('合并前必跑的下单主链路')
                for title in ('查询订单列表', '创建订单'):
                    dialog.locator('label.check', has_text=title).get_by_role('checkbox').check()
                dialog.get_by_label('并行度').fill('3')
                dialog.get_by_label('开启定时巡检').check()
                dialog.get_by_role('spinbutton', name=re.compile('巡检间隔（分钟）')).fill('15')
                shot('iteration3-suite-editor-1440-light.png')
                dialog.get_by_role('button', name='创建套件', exact=True).click()
                expect(dialog).to_have_count(0)
                row = page.locator('tbody tr', has_text='下单冒烟')
                expect(row).to_be_visible()
                expect(row).to_contain_text('冒烟集')
                expect(row).to_contain_text('用例 2')
                expect(row).to_contain_text('迭代3测试环境')
                expect(row).to_contain_text('并行 3 · 重试 0')
                expect(row).to_contain_text('待首次巡检 · 每 15 分钟')
                expect(row).to_contain_text('未执行')
                suites = client.get('/api/suites').json()
                assert len(suites) == 1, suites
                created = suites[0]
                assert created['name'] == '下单冒烟' and created['purpose'] == 'smoke'
                assert sorted(created['caseIds']) == sorted([cases[0]['id'], cases[1]['id']])
                assert created['parallel'] == 3 and created['environmentId'] == environment['id']
                assert created['schedule'] == {'enabled': True, 'intervalMinutes': 15}
                nav_link = page.locator('.nav-link', has_text='测试套件')
                expect(nav_link.locator('.nav-count')).to_have_text('1')
                probe('suite_create_via_modal_and_listed')
                shot('iteration3-suites-list-1440-light.png')

                # 2) 校验：缺名称、未选用例都给出中文提示且不落库。
                page.get_by_role('button', name='新建套件').first.click()
                dialog = page.get_by_role('dialog')
                dialog.get_by_role('button', name='创建套件', exact=True).click()
                expect(dialog.get_by_text('请填写套件名称。', exact=True)).to_be_visible()
                dialog.locator('input').first.fill('空套件')
                dialog.get_by_role('button', name='创建套件', exact=True).click()
                expect(dialog.get_by_text('套件至少需要选择一条用例或一个回归场景。', exact=True)).to_be_visible()
                dialog.get_by_role('button', name='取消', exact=True).click()
                expect(dialog).to_have_count(0)
                assert len(client.get('/api/suites').json()) == 1
                probe('suite_editor_validates_name_and_cases')

                # 3) 立即执行：创建带套件快照的执行并跳转运行详情。
                page.locator('tbody tr', has_text='下单冒烟').get_by_role('button', name='立即执行').click()
                page.wait_for_url('**/runs/**')
                run_id = page.url.rsplit('/', 1)[-1]
                expect(page.get_by_text('冒烟集 · 下单冒烟', exact=False).first).to_be_visible()
                run = client.get('/api/runs/%s' % run_id).json()
                assert run['suiteId'] == created['id'] and run['parallel'] == 3, run
                assert run['environmentId'] == environment['id'] and run['status'] == 'queued'
                assert sorted(run['caseIds']) == sorted(created['caseIds'])
                probe('suite_run_now_creates_run_and_navigates')
                shot('iteration3-suite-run-1440-light.png')

                # 4) 定时巡检：调度扫描为到期套件自动建执行并写巡检痕迹；列表展示剩余时间，编辑保存保留痕迹。
                patrol = client.post('/api/suites', json={
                    'name': '每小时巡检', 'purpose': 'patrol', 'systemId': system['id'],
                    'environmentId': environment['id'], 'caseIds': [cases[2]['id']],
                    'schedule': {'enabled': True, 'intervalMinutes': 30}}).json()
                triggered = trigger_due(store, create=lambda suite: build_suite_run(store, suite))
                triggered_ids = {item['suiteId'] for item in triggered}
                assert {created['id'], patrol['id']} <= triggered_ids, triggered
                patrol_run_id = next(item['runId'] for item in triggered if item['suiteId'] == patrol['id'])
                patrol_run = client.get('/api/runs/%s' % patrol_run_id).json()
                assert patrol_run['suiteId'] == patrol['id'] and patrol_run['name'] == '定时巡检 · 每小时巡检'
                last = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
                store.put('suites', {**store.get('suites', patrol['id']),
                                     'patrol': {'lastTriggeredAt': last, 'lastRunId': patrol_run_id}})
                goto('/suites')
                patrol_row = page.locator('tbody tr', has_text='每小时巡检')
                expect(patrol_row).to_contain_text('定时巡检')
                expect(patrol_row).to_contain_text('分钟后巡检')
                expect(patrol_row).to_contain_text('每 30 分钟')
                expect(patrol_row.locator('a')).to_have_attribute('href', '/runs/%s' % patrol_run_id)
                patrol_row.get_by_role('button', name='编辑').click()
                dialog = page.get_by_role('dialog')
                expect(dialog.get_by_text('当前巡检状态：约', exact=False)).to_be_visible()
                expect(dialog.get_by_label('开启定时巡检')).to_be_checked()
                expect(dialog.get_by_role('spinbutton', name=re.compile('巡检间隔（分钟）'))).to_have_value('30')
                dialog.get_by_label('套件名称').fill('每小时巡检（核心）')
                dialog.get_by_role('button', name='保存套件', exact=True).click()
                expect(dialog).to_have_count(0)
                expect(page.locator('tbody tr', has_text='每小时巡检（核心）')).to_be_visible()
                saved = client.get('/api/suites/%s' % patrol['id']).json()
                assert saved['name'] == '每小时巡检（核心）'
                assert saved['patrol']['lastRunId'] == patrol_run_id and saved['patrol']['lastTriggeredAt'] == last
                assert saved['schedule'] == {'enabled': True, 'intervalMinutes': 30}
                probe('suite_patrol_status_and_edit_keeps_history')

                # 5) 删除套件：二次确认后从列表与后端移除，用例仍保留。
                page.locator('tbody tr', has_text='每小时巡检（核心）').get_by_role('button', name='删除').click()
                dialog = page.get_by_role('dialog')
                expect(dialog.locator('h2')).to_have_text('确认删除')
                expect(dialog.get_by_text('每小时巡检（核心）', exact=False)).to_be_visible()
                dialog.get_by_role('button', name='确认删除', exact=True).click()
                expect(dialog).to_have_count(0)
                expect(page.locator('tbody tr', has_text='每小时巡检（核心）')).to_have_count(0)
                assert [item['id'] for item in client.get('/api/suites').json()] == [created['id']]
                assert len(client.get('/api/cases').json()) == 3
                probe('suite_delete_requires_confirm')

                # 6) 用例编辑器：数据驱动入参表（校验提示 + 保存后按组落库）。
                goto('/cases/%s' % cases[0]['id'])
                page.locator('summary', has_text='更多操作').click()
                page.get_by_role('button', name='编辑用例').click()
                dialog = page.get_by_role('dialog')
                expect(dialog.locator('h2')).to_contain_text('查询订单列表')
                dialog.locator('summary', has_text='数据驱动 · 多组入参').click()
                table = dialog.get_by_label('入参表（每行一组）')
                table.fill('正常单 |')
                expect(dialog.get_by_text('数据集：第 1 行缺少入参', exact=False)).to_be_visible()
                table.fill('正常单 | orderId=1001; amount=99\norderId=1002; amount=199.5')
                expect(dialog.get_by_text('数据集：第', exact=False)).to_have_count(0)
                shot('iteration3-case-dataset-editor-1440-light.png')
                dialog.get_by_role('button', name='保存', exact=True).click()
                expect(dialog).to_have_count(0)
                saved_case = client.get('/api/cases/%s' % cases[0]['id']).json()
                assert saved_case['datasets'] == [
                    {'label': '正常单', 'values': {'orderId': '1001', 'amount': '99'}},
                    {'label': '', 'values': {'orderId': '1002', 'amount': '199.5'}},
                ], saved_case['datasets']
                # 重新打开：入参表按行回填，摘要显示已配置组数（「更多操作」面板保存后仍展开）。
                page.get_by_role('button', name='编辑用例').click()
                dialog = page.get_by_role('dialog')
                expect(dialog.locator('summary', has_text='已配置 2 组')).to_be_visible()
                dialog.locator('summary', has_text='数据驱动 · 多组入参').click()
                assert dialog.get_by_label('入参表（每行一组）').input_value() == '正常单 | orderId=1001; amount=99\norderId=1002; amount=199.5'
                probe('case_dataset_editor_validates_and_saves')
                # 不保存关闭：先清空修改，避免触发未保存确认。
                dialog.get_by_label('入参表（每行一组）').fill('正常单 | orderId=1001; amount=99\norderId=1002; amount=199.5')
                dialog.get_by_role('button', name='取消', exact=True).click()

                # 7) 390 窄屏：列表与编辑弹窗可用、无横向溢出。
                page.set_viewport_size({'width': 390, 'height': 844})
                goto('/suites')
                expect(page.locator('tbody tr', has_text='下单冒烟')).to_be_visible()
                probe('mobile_suites_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                shot('iteration3-suites-390-light.png')
                page.locator('tbody tr', has_text='下单冒烟').get_by_role('button', name='编辑').click()
                dialog = page.get_by_role('dialog')
                expect(dialog.locator('h2')).to_have_text('编辑套件 · 下单冒烟')
                expect(dialog.get_by_role('button', name='保存套件', exact=True)).to_be_visible()
                probe('mobile_suite_editor_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                shot('iteration3-suite-editor-390-light.png')
                dialog.get_by_role('button', name='取消', exact=True).click()

                # 8) 示例项目一键配置：设置页载入、重复载入提示、套件列表出现示例冒烟集；概览引导面板有入口。
                page.set_viewport_size({'width': 1440, 'height': 1000})
                goto('/settings')
                demo_panel = page.locator('.panel', has_text='示例项目')
                expect(demo_panel.get_by_role('button', name='一键载入示例项目')).to_be_visible()
                demo_panel.get_by_role('button', name='一键载入示例项目').click()
                expect(demo_panel.get_by_text('示例项目「商城订单」已载入', exact=False)).to_be_visible()
                expect(demo_panel.get_by_text('已载入', exact=True)).to_be_visible()
                expect(demo_panel.get_by_text('http://127.0.0.1:8765', exact=False)).to_be_visible()
                shot('iteration3-demo-project-settings-1440-light.png')
                # 重复载入被拒绝（409），不会产生第二套示例资产。
                duplicate = client.post('/api/examples/demo')
                assert duplicate.status_code == 409 and '已存在' in duplicate.json()['detail']
                assert len([s for s in client.get('/api/bootstrap').json()['suites'] if s['name'] == '示例 · 下单冒烟']) == 1
                goto('/suites')
                demo_row = page.locator('tbody tr', has_text='示例 · 下单冒烟')
                expect(demo_row).to_be_visible()
                expect(demo_row).to_contain_text('冒烟集')
                expect(demo_row).to_contain_text('用例 3')
                goto('/systems')
                expect(page.get_by_text('示例 · 商城订单', exact=False).first).to_be_visible()
                probe('demo_project_one_click_from_settings')

                # 9) 导入测试资产：mock 录制流量生成骨架用例草稿（同接口合并 + 坏条目跳过回报）。
                goto('/import')
                page.get_by_label('资产类型').select_option('traffic')
                traffic_section = page.locator('section[aria-label="录制流量生成用例草稿"]')
                traffic_section.get_by_label('目标系统 *').select_option(system['id'])
                traffic = json.dumps([
                    {'name': '查询订单', 'method': 'GET', 'path': '/api/orders/1',
                     'headers': {'Authorization': 'Bearer secret-traffic-token', 'Accept': 'application/json'},
                     'response': {'status': 200, 'body': {'code': 0, 'data': {'id': '1', 'status': 'PAID'}}}},
                    {'request': {'method': 'POST', 'url': 'https://mock.local/api/orders',
                                 'headers': [{'name': 'Content-Type', 'value': 'application/json'}],
                                 'body': {'sku': 'A1'}},
                     'response': {'status': 201, 'body': {'code': 0, 'data': {'id': 'D100', 'status': 'CREATED'}}}},
                    {'request': {'method': 'GET', 'url': ''}, 'response': {'status': 200}},
                ], ensure_ascii=False)
                traffic_section.get_by_label('或粘贴录制内容 JSON *').fill(traffic)
                traffic_section.get_by_role('button', name='生成骨架用例草稿').click()
                expect(traffic_section.get_by_text('已从 2 条录制生成 2 条骨架用例草稿', exact=False)).to_be_visible()
                expect(traffic_section.get_by_text('已跳过 1 条无法识别的录制', exact=False)).to_be_visible()
                expect(traffic_section.locator('tbody tr')).to_have_count(2)
                expect(traffic_section.get_by_text('POST {{baseUrl}}/api/orders', exact=True)).to_be_visible()
                shot('iteration3-traffic-import-1440-light.png')
                all_cases = client.get('/api/cases').json()
                # 3 条迭代3用例 + 4 条示例项目用例 + 2 条录制草稿
                assert len(all_cases) == 12, len(all_cases)
                drafts = [item for item in all_cases if '录制流量' in item['tags']]
                assert len(drafts) == 2 and all('断言待校验' in item['tags'] for item in drafts)
                assert 'secret-traffic-token' not in json.dumps(all_cases, ensure_ascii=False)
                assert any(item['title'] == '查询订单 · 录制草稿' for item in drafts)
                probe('traffic_import_creates_skeleton_drafts')

                # 10) 空工作区：概览「准备工作」面板直接提供一键载入，载入后自动进入测试套件页。
                with tempfile.TemporaryDirectory(prefix='radar-iteration3-empty-') as empty_dir:
                    empty_app = create_app(Config(data_dir=Path(empty_dir), run_worker=False))
                    with TestClient(empty_app, base_url=args.url) as empty_client:
                        fresh = browser.new_page(viewport={'width': 1440, 'height': 1000})
                        fresh.on('pageerror', lambda e: report['pageErrors'].append(str(e)))
                        fresh.on('console', lambda m: report['consoleErrors'].append(m.text) if m.type == 'error' else None)
                        fresh.on('response', lambda r: report['httpErrors'].append({'url': r.url, 'status': r.status})
                                 if r.status >= 400 else None)
                        fresh.add_init_script('localStorage.setItem("radar-theme", "light")')

                        def fresh_api(route):
                            request = route.request
                            response = empty_client.request(request.method, request.url,
                                                            content=request.post_data_buffer, headers=request.headers)
                            route.fulfill(status=response.status_code, body=response.content,
                                          headers={k: v for k, v in response.headers.items()
                                                   if k not in ('content-length', 'content-encoding')})

                        fresh.route('**/api/**', fresh_api)
                        fresh.goto(args.url + '/', wait_until='networkidle')
                        onboarding = fresh.locator('.panel', has_text='准备工作')
                        expect(onboarding).to_be_visible()
                        onboarding.get_by_role('button', name='一键载入示例项目').click()
                        fresh.wait_for_url('**/suites')
                        expect(fresh.locator('tbody tr', has_text='示例 · 下单冒烟')).to_be_visible()
                        expect(fresh.locator('tbody tr', has_text='示例 · 下单冒烟')).to_contain_text('用例 3')
                        fresh.screenshot(path=str(ROOT / 'artifacts' / 'iteration3-demo-project-overview-1440-light.png'),
                                         full_page=True, animations='disabled')
                        report['screenshots'].append(str(ROOT / 'artifacts' / 'iteration3-demo-project-overview-1440-light.png'))
                        fresh.close()
                probe('overview_onboarding_loads_demo_and_opens_suites')

                # 11) flaky 隔离：覆盖看板不稳定榜出现翻转用例，隔离后带标记且门禁排除，解除后恢复。
                from sqlalchemy import insert as _insert
                now_stamp = datetime.now(timezone.utc).isoformat()
                flip_target = cases[0]
                flip_other = cases[1]
                for seq, (status_a, status_b, run_status) in enumerate(
                        [('passed', 'passed', 'passed'), ('failed', 'passed', 'failed'),
                         ('passed', 'passed', 'passed'), ('passed', 'failed', 'failed'),
                         ('failed', 'passed', 'failed'), ('passed', 'passed', 'passed')], start=1):
                    run_id = 'flip-%d' % seq
                    results = [
                        {'id': run_id + '-a', 'caseId': flip_target['id'], 'name': flip_target['title'],
                         'status': status_a, 'assertions': []},
                        {'id': run_id + '-b', 'caseId': flip_other['id'], 'name': flip_other['title'],
                         'status': status_b, 'assertions': []},
                    ]
                    run = {'id': run_id, 'name': '翻转历史 %d' % seq, 'status': run_status,
                           'environmentId': environment['id'], 'createdAt': now_stamp, 'startedAt': now_stamp,
                           'finishedAt': now_stamp, 'cancelRequested': False,
                           'stats': {'total': 2, 'passed': sum(r['status'] == 'passed' for r in results),
                                     'failed': sum(r['status'] == 'failed' for r in results),
                                     'blocked': 0, 'skipped': 0},
                           'caseIds': [flip_target['id'], flip_other['id']], 'scenarioIds': [],
                           'snapshot': {}, 'logs': [], 'results': results}
                    with store.engine.begin() as conn:
                        conn.execute(_insert(store.jobs).values(id=run_id, status=run_status,
                                                                payload=store._encode(run), created=seq, cancel=0))
                goto('/coverage')
                flaky_panel = page.locator('.panel', has_text='不稳定用例榜')
                flip_row = flaky_panel.locator('tbody tr', has_text='查询订单列表')
                expect(flip_row).to_be_visible()
                expect(flip_row).to_contain_text('不稳定 · 失败先复跑')
                flip_row.get_by_role('button', name='隔离', exact=True).click()
                expect(flip_row).to_contain_text('已隔离')
                expect(flip_row.get_by_role('button', name='解除隔离', exact=True)).to_be_visible()
                quarantined_case = next(c for c in client.get('/api/cases').json() if c['id'] == flip_target['id'])
                assert quarantined_case['quarantined'] is True and quarantined_case['quarantinedAt']
                shot('iteration3-flaky-quarantine-1440-light.png')
                flip_row.get_by_role('button', name='解除隔离', exact=True).click()
                expect(flip_row.get_by_role('button', name='隔离', exact=True)).to_be_visible()
                expect(flip_row.locator('.tag', has_text='已隔离')).to_have_count(0)
                cleared_case = next(c for c in client.get('/api/cases').json() if c['id'] == flip_target['id'])
                assert cleared_case['quarantined'] is False
                probe('flaky_quarantine_toggle_from_coverage_board')

                # 12) 自监控面板：设置页显示队列与巡检摘要，套件到期与未启用执行器给出中文告警。
                goto('/settings')
                selfcheck = page.locator('.panel', has_text='自监控')
                expect(selfcheck).to_be_visible()
                expect(selfcheck).to_contain_text('服务正常')
                expect(selfcheck).to_contain_text('执行队列')
                expect(selfcheck).to_contain_text('定时巡检')
                expect(selfcheck.get_by_role('button', name='刷新')).to_be_visible()
                expect(selfcheck.get_by_text('检查时间：', exact=False)).to_be_visible()
                shot('iteration3-selfcheck-settings-1440-light.png')
                probe('selfcheck_panel_visible_in_settings')
                browser.close()
    report['ok'] = (all(report['probes'].values()) and not report['pageErrors']
                    and not report['consoleErrors'] and not report['httpErrors'])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print('ITERATION3_UI', 'PASS' if report['ok'] else 'FAIL',
          f"probes={len(report['probes'])} consoleErrors={len(report['consoleErrors'])}", flush=True)
    if not report['ok']:
        print(json.dumps({k: report[k] for k in ('consoleErrors', 'pageErrors', 'httpErrors')}, ensure_ascii=False)[:1500],
              flush=True)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
