#!/usr/bin/env python3
"""第四轮迭代隔离验收：轮询断言 / 契约断言编辑器、前置造数 / 后置清理、失败归因面板与事件级重跑。

前端取自常驻服务（8767），API 全部转发到隔离 TestClient，不触碰真实数据。"""
import json
from pathlib import Path
import re
import sys
import tempfile

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import insert as _insert

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app import create_app
from backend.config import Config


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8767')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/iteration4-ui.json')
    args = parser.parse_args()
    expect.set_options(timeout=15000)
    report = {'url': args.url, 'probes': {}, 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': []}
    with tempfile.TemporaryDirectory(prefix='radar-iteration4-') as directory:
        app = create_app(Config(data_dir=Path(directory), run_worker=False))
        with TestClient(app, base_url=args.url) as client:
            store = app.state.store
            system = client.post('/api/systems', json={'name': '迭代4·交易系统', 'code': 'iteration4-trade'}).json()
            environment = client.post('/api/environments', json={
                'name': '迭代4测试环境', 'baseUrl': args.url, 'systemId': system['id']}).json()
            case = client.post('/api/cases', json={
                'title': '创建订单（迭代4）', 'systemId': system['id'], 'type': 'API', 'automation': 'http',
                'request': {'method': 'GET', 'url': '{{baseUrl}}/api/orders'},
                'assertions': [{'type': 'status', 'expected': 200}]}).json()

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

                # 1) 用例编辑器：轮询断言与契约断言进入类型下拉，结构化输入与保存落库。
                goto('/cases/%s' % case['id'])
                page.locator('summary', has_text='更多操作').click()
                page.get_by_role('button', name='编辑用例').click()
                dialog = page.get_by_role('dialog')
                expect(dialog.locator('h2')).to_contain_text('创建订单（迭代4）')
                type_select = dialog.get_by_label('断言 1 类型')
                type_select.select_option('eventually')
                expect(dialog.get_by_role('spinbutton', name='断言 1 最长等待（秒）')).to_have_value('30')
                expect(dialog.get_by_role('spinbutton', name='断言 1 轮询间隔（秒）')).to_have_value('2')
                expect(dialog.get_by_text('子断言请在下方「断言 JSON」里编辑', exact=False)).to_be_visible()
                type_select.select_option('schema')
                expect(dialog.get_by_text('契约断言把整个响应体按 JSON Schema 校验', exact=False)).to_be_visible()
                probe('case_editor_eventually_and_schema_options')
                # 通过 JSON 编辑器写入合法的轮询 + 契约断言组合并保存。
                dialog.locator('summary', has_text='高级：断言 JSON').click()
                json_area = dialog.get_by_label('断言 · JSON 数组')
                assertions_json = json.dumps([
                    {'type': 'status', 'expected': 200},
                    {'type': 'eventually', 'poll': {'maxSeconds': 20, 'intervalSeconds': 3},
                     'assertions': [{'type': 'json', 'path': 'data.status', 'op': 'eq', 'expected': 'SUCCESS'}]},
                    {'type': 'schema', 'schema': {'type': 'object', 'required': ['code'],
                                                  'properties': {'code': {'type': 'integer'}}}},
                ], ensure_ascii=False)
                json_area.fill(assertions_json)
                dialog.get_by_role('button', name='保存', exact=True).click()
                expect(dialog).to_have_count(0)
                saved = client.get('/api/cases/%s' % case['id']).json()
                assert [a['type'] for a in saved['assertions']] == ['status', 'eventually', 'schema'], saved['assertions']
                assert saved['assertions'][1]['poll'] == {'maxSeconds': 20, 'intervalSeconds': 3}
                assert saved['assertions'][1]['assertions'][0]['path'] == 'data.status'
                assert saved['assertions'][2]['schema']['required'] == ['code']
                probe('case_editor_saves_eventually_and_schema')
                shot('iteration4-case-assertions-1440-light.png')

                # 2) 前置造数 / 后置清理编辑器：非法 JSON 提示、修正后保存落库。
                page.get_by_role('button', name='编辑用例').click()
                dialog = page.get_by_role('dialog')
                setup_summary = dialog.locator('summary', has_text='前置造数 / 后置清理')
                expect(setup_summary).to_be_visible()
                setup_summary.click()
                setup_area = dialog.get_by_label('前置造数 · JSON 数组')
                setup_area.fill('[{"request": ')
                expect(dialog.get_by_text('前置造数：', exact=False)).to_be_visible()
                setup_area.fill(json.dumps([
                    {'request': {'method': 'POST', 'url': '{{baseUrl}}/api/orders',
                                 'headers': {'Content-Type': 'application/json'}, 'body': '{"sku": "A"}'},
                     'extract': [{'name': 'orderId', 'path': '$.data.id'}]},
                ], ensure_ascii=False))
                expect(dialog.get_by_text('前置造数：', exact=False)).to_have_count(0)
                teardown_area = dialog.get_by_label('后置清理 · JSON 数组')
                teardown_area.fill(json.dumps([
                    {'request': {'method': 'DELETE', 'url': '{{baseUrl}}/api/orders/{{orderId}}'}},
                ], ensure_ascii=False))
                shot('iteration4-setup-teardown-editor-1440-light.png')
                dialog.get_by_role('button', name='保存', exact=True).click()
                expect(dialog).to_have_count(0)
                saved = client.get('/api/cases/%s' % case['id']).json()
                assert len(saved['setup']) == 1 and saved['setup'][0]['extract'][0]['name'] == 'orderId'
                assert saved['teardown'][0]['request']['method'] == 'DELETE'
                probe('case_editor_saves_setup_and_teardown')

                # 3) 失败归因面板：失败按事件聚类展示，环境类带「疑似环境」标记，事件级重跑创建新任务。
                now_stamp = '2027-01-01T00:00:00+00:00'

                def fabricate_run(name, seq, results, status='failed'):
                    run_id = 'it4-%s' % seq
                    run = {'id': run_id, 'name': name, 'status': status,
                           'environmentId': environment['id'], 'createdAt': now_stamp, 'startedAt': now_stamp,
                           'finishedAt': now_stamp, 'cancelRequested': False,
                           'stats': {'total': len(results), 'passed': sum(r['status'] == 'passed' for r in results),
                                     'failed': sum(r['status'] in ('failed', 'error') for r in results),
                                     'blocked': 0, 'skipped': 0},
                           'caseIds': [r.get('caseId') for r in results if r.get('caseId')], 'scenarioIds': [],
                           'snapshot': {'cases': [dict(case)], 'scenarios': [],
                                        'environment': {'variables': {}, 'secrets': {}}, 'collections': {}},
                           'logs': [], 'results': results}
                    with store.engine.begin() as conn:
                        conn.execute(_insert(store.jobs).values(id=run_id, status=status,
                                                                payload=store._encode(run), created=seq, cancel=0))
                    return run_id

                timeout_run_id = fabricate_run('迭代4 · 环境抖动执行', 1, [
                    {'id': 'r1', 'caseId': case['id'], 'name': case['title'], 'status': 'error',
                     'error': '请求超时 timed out after 30s',
                     'request': {'url': '{{baseUrl}}/api/orders'}, 'assertions': []},
                    {'id': 'r2', 'caseId': case['id'], 'name': case['title'], 'status': 'error',
                     'error': 'DNS lookup failed: getaddrinfo failed',
                     'request': {'url': '{{baseUrl}}/api/orders/1'}, 'assertions': []},
                ])
                business_run_id = fabricate_run('迭代4 · 业务失败执行', 2, [
                    {'id': 'r3', 'caseId': case['id'], 'name': case['title'], 'status': 'failed',
                     'assertions': [{'name': 'json: data.status', 'passed': False,
                                     'message': '期望 "PAID"，实际 "PROCESSING"'}],
                     'request': {'url': '{{baseUrl}}/api/orders'}, 'response': {'status': 200}},
                ])
                goto('/runs')
                row = page.locator('tbody tr', has_text='迭代4 · 业务失败执行')
                row.get_by_role('button', name='迭代4 · 业务失败执行', exact=True).click()
                attribution = page.locator('.panel', has_text='失败归因')
                expect(attribution.get_by_text('1 条失败收敛为 1 个事件', exact=False)).to_be_visible()
                expect(attribution.get_by_text('未发现环境类失败特征', exact=False)).to_be_visible()
                expect(attribution.get_by_text('业务失败', exact=True)).to_be_visible()
                shot('iteration4-attribution-business-1440-light.png')
                runs_before = client.get('/api/runs?size=100').json()['total']
                attribution.get_by_role('button', name=re.compile('重跑该事件')).click()
                expect(page.get_by_text('已按事件创建重跑任务', exact=False)).to_be_visible()
                runs_after = client.get('/api/runs?size=100').json()['total']
                assert runs_after == runs_before + 1, (runs_before, runs_after)
                rerun_id = next(item['id'] for item in client.get('/api/runs?size=100').json()['items']
                                if item['name'].endswith('(retry)'))
                rerun = client.get('/api/runs/%s' % rerun_id).json()
                assert rerun['caseIds'] == [case['id']] and rerun['name'].endswith('(retry)')
                probe('attribution_panel_event_rerun')

                # 4) 环境类失败：疑似环境标记 + 特征说明；失败概览与归因事件一致。
                page.locator('tbody tr', has_text='迭代4 · 环境抖动执行').get_by_role('button',
                                                                                   name='迭代4 · 环境抖动执行', exact=True).click()
                attribution = page.locator('.panel', has_text='失败归因')
                # 同为环境类失败但接口不同：按「接口 + 消息前缀」拆成 2 个事件，均标记疑似环境。
                expect(attribution.get_by_text('2 条失败收敛为 2 个事件', exact=False)).to_be_visible()
                expect(attribution.get_by_text('疑似环境', exact=True)).to_have_count(2)
                expect(attribution.get_by_text('特征：', exact=False).first).to_be_visible()
                shot('iteration4-attribution-environment-1440-light.png')
                probe('attribution_environment_event_marked')

                # 5) 轮询断言结果展示：轮询摘要 + 尝试次数 + 子断言明细。
                poll_run_id = fabricate_run('迭代4 · 轮询通过执行', 3, [
                    {'id': 'r4', 'caseId': case['id'], 'name': case['title'], 'status': 'passed',
                     'poll': {'attempts': 4, 'maxSeconds': 10, 'intervalSeconds': 1},
                     'assertions': [
                         {'name': 'status', 'passed': True, 'expected': 200, 'actual': 200},
                         {'name': 'eventually: 轮询断言（最长 10 秒 · 间隔 1 秒）', 'passed': True,
                          'attempts': 4, 'actual': '第 4 次尝试通过', 'expected': '时间窗内全部子断言通过',
                          'sub': [{'name': 'json: data.status', 'passed': True, 'expected': '"SUCCESS"',
                                   'actual': '"SUCCESS"'}]},
                     ]},
                ], status='passed')
                goto('/runs/%s' % poll_run_id)
                # passed 结果默认收起：展开该结果 details 里的断言 tabpanel。
                page.locator('details', has_text='创建订单（迭代4）').last.locator('summary').click()
                detail = page.get_by_role('tabpanel').first
                expect(detail.get_by_text('轮询执行：时间窗 10 秒 · 间隔 1 秒 · 共发起 4 次请求', exact=False)).to_be_visible()
                expect(detail.get_by_text('共发起 4 次请求（时间窗内轮询）', exact=False)).to_be_visible()
                expect(detail.get_by_text('第 4 次尝试通过', exact=False)).to_be_visible()
                shot('iteration4-eventually-result-1440-light.png')
                probe('eventually_result_summary_displayed')

                browser.close()

    report['probes']['no_page_errors'] = not report['pageErrors']
    assert not report['pageErrors'], report['pageErrors']
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('ALL PASS:', json.dumps(report['probes'], ensure_ascii=False))


if __name__ == '__main__':
    main()
