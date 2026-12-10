#!/usr/bin/env python3
"""Verify built-in dynamic variables ({{$timestamp}}/{{$isoTimestamp}}/{{$uuid}}/{{$randomString(n)}})
in an isolated workspace: real executions against a local echo target + the 8766 demo target,
per-request consistency, per-execution freshness, Chinese errors, UI annotations/help,
and {{-triggered variable autocomplete in the case editor."""
import argparse
import asyncio
import json
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app import create_app
from backend.config import Config
from backend.worker import execute_run

UUID_RE = r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'


def echo_target():
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            self.respond()

        def do_POST(self):
            self.respond()

        def respond(self):
            parsed = urlparse(self.path)
            body = self.rfile.read(int(self.headers.get('Content-Length', 0))).decode()
            requests.append({'path': self.path, 'query': parse_qs(parsed.query),
                             'headers': dict(self.headers), 'body': body})
            data = json.dumps({'ok': True, 'body': body}).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, 'http://127.0.0.1:%s' % httpd.server_port, requests


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8765')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/dynamic-vars-ui.json')
    args = parser.parse_args()
    expect.set_options(timeout=15000)
    report = {'url': args.url, 'probes': {}, 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': []}
    httpd, echo_url, captured = echo_target()
    try:
        with tempfile.TemporaryDirectory(prefix='radar-dynamic-vars-') as directory:
            with TestClient(create_app(Config(data_dir=Path(directory), run_worker=False)), base_url=args.url) as client:
                store = client.app.state.store
                system = client.post('/api/systems', json={'name': '动态·交易系统', 'code': 'dyn-trade'}).json()
                cap = client.post('/api/modules', json={'name': '下单能力', 'systemId': system['id'],
                                                        'paths': ['services/orders/create.py']}).json()
                env = client.post('/api/environments', json={'name': '动态环境', 'baseUrl': echo_url,
                                                             'systemId': system['id'], 'secrets': {'token': 'demo-token'}}).json()

                def run_case(name, case_ids=None, scenario_ids=None):
                    payload = {'name': name, 'environmentId': env['id']}
                    if case_ids:
                        payload['caseIds'] = case_ids
                    if scenario_ids:
                        payload['scenarioIds'] = scenario_ids
                    run = client.post('/api/runs', json=payload).json()
                    asyncio.run(execute_run(store, store.claim_run('dynamic-vars')))
                    return client.get(f"/api/runs/{run['id']}").json()

                case_dynamic = client.post('/api/cases', json={
                    'title': '动态参数下单', 'systemId': system['id'], 'moduleId': cap['id'], 'type': 'API', 'automation': 'http',
                    'request': {'method': 'POST', 'url': '/echo?tag={{$uuid}}&ts={{$timestamp}}',
                                'headers': {'X-Tag': '{{$uuid}}', 'X-Time': '{{$isoTimestamp}}'},
                                'body': '{"id": "{{$uuid}}", "note": "{{$randomString(12)}}"}'},
                    'assertions': [{'type': 'status', 'expected': 200}, {'type': 'contains', 'expected': '{{$uuid}}'}]}).json()

                # A1 真实执行：四类动态变量生成 + 同一请求内 {{$uuid}} 三处同值 + 断言引用同值
                detail = run_case('动态-生成与一致性', case_ids=[case_dynamic['id']])
                assert detail['status'] == 'passed', json.dumps(detail.get('results'), ensure_ascii=False)[:600]
                sent = captured[-1]
                tag = sent['query']['tag'][0]
                assert re.fullmatch(UUID_RE, tag), tag
                assert sent['headers']['X-Tag'] == tag
                assert json.loads(sent['body'])['id'] == tag
                assert re.fullmatch(r'\d{10}', sent['query']['ts'][0])
                assert abs(int(sent['query']['ts'][0]) - time.time()) < 30
                assert re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z', sent['headers']['X-Time'])
                assert re.fullmatch(r'[A-Za-z0-9]{12}', json.loads(sent['body'])['note'])
                report['probes']['api_dynamic_generation_real_run'] = True
                print('PASS: api_dynamic_generation_real_run', flush=True)

                # A2 每次执行重新生成
                run_case('动态-第二次执行', case_ids=[case_dynamic['id']])
                assert captured[-1]['query']['tag'][0] != tag
                report['probes']['api_fresh_values_across_executions'] = True
                print('PASS: api_fresh_values_across_executions', flush=True)

                # A3 场景两步各自拿到新鲜值
                case_step = client.post('/api/cases', json={
                    'title': '动态查询', 'systemId': system['id'], 'moduleId': cap['id'], 'type': 'API', 'automation': 'http',
                    'request': {'method': 'GET', 'url': '/echo?tag={{$uuid}}'},
                    'assertions': [{'type': 'status', 'expected': 200}]}).json()
                scenario = client.post('/api/scenarios', json={'name': '动态两步链路', 'systemId': system['id'],
                                                               'steps': [{'caseId': case_step['id']}, {'caseId': case_step['id']}]}).json()
                detail = run_case('动态-场景步骤', scenario_ids=[scenario['id']])
                assert detail['status'] == 'passed', json.dumps(detail.get('results'), ensure_ascii=False)[:600]
                step_tags = [r['query']['tag'][0] for r in captured[-2:]]
                assert step_tags[0] != step_tags[1], step_tags
                report['probes']['api_scenario_step_fresh_values'] = True
                print('PASS: api_scenario_step_fresh_values', flush=True)

                # A4 未知动态变量：中文报错并列出支持项，请求不发出
                before = len(captured)
                case_bad = client.post('/api/cases', json={
                    'title': '错误动态变量', 'systemId': system['id'], 'type': 'API', 'automation': 'http',
                    'request': {'method': 'GET', 'url': '/echo?tag={{$time}}'},
                    'assertions': [{'type': 'status', 'expected': 200}]}).json()
                detail = run_case('动态-未知变量', case_ids=[case_bad['id']])
                error = detail['results'][0].get('error') or ''
                assert '不支持的动态变量' in error and '$timestamp' in error, error
                assert len(captured) == before
                report['probes']['api_unknown_dynamic_chinese_error'] = True
                print('PASS: api_unknown_dynamic_chinese_error', flush=True)

                # A5 随机串长度越界中文报错
                case_bound = client.post('/api/cases', json={
                    'title': '越界随机串', 'systemId': system['id'], 'type': 'API', 'automation': 'http',
                    'request': {'method': 'GET', 'url': '/echo?tag={{$randomString(0)}}'},
                    'assertions': [{'type': 'status', 'expected': 200}]}).json()
                detail = run_case('动态-长度越界', case_ids=[case_bound['id']])
                assert '1 到 128' in (detail['results'][0].get('error') or '')
                report['probes']['api_random_string_bounds'] = True
                print('PASS: api_random_string_bounds', flush=True)

                # A6 与 8766 演示靶 + 环境密钥共存：动态字段不影响真实下单
                case_demo = client.post('/api/cases', json={
                    'title': '演示靶动态下单', 'systemId': system['id'], 'moduleId': cap['id'], 'type': 'API', 'automation': 'http',
                    'request': {'method': 'POST', 'url': 'http://127.0.0.1:8766/orders',
                                'headers': {'Authorization': 'Bearer {{token}}'},
                                'body': '{"total": 100, "clientRequestId": "{{$uuid}}"}'},
                    'assertions': [{'type': 'status', 'expected': 201}]}).json()
                detail = run_case('动态-演示靶兼容', case_ids=[case_demo['id']])
                assert detail['status'] == 'passed', json.dumps(detail.get('results'), ensure_ascii=False)[:600]
                report['probes']['api_demo_target_compat'] = True
                print('PASS: api_demo_target_compat', flush=True)

                client.post('/api/cases', json={
                    'title': '提取单号', 'systemId': system['id'], 'type': 'API', 'automation': 'http',
                    'request': {'method': 'GET', 'url': '/echo'},
                    'extract': [{'name': 'orderId', 'path': 'id'}],
                    'assertions': [{'type': 'status', 'expected': 200}]})

                with sync_playwright() as p:
                    browser = p.chromium.launch(headless=True)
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

                    def shot(name):
                        path = ROOT / 'artifacts' / name
                        page.screenshot(path=str(path), full_page=True, animations='disabled')
                        report['screenshots'].append(str(path))

                    def goto(path):
                        page.goto(args.url + path, wait_until='networkidle')

                    def probe(name, condition):
                        report['probes'][name] = bool(condition)
                        assert condition, name
                        print('PASS:', name, flush=True)

                    # U1 用例详情：动态变量标注为「执行时动态生成」，不再指路环境配置
                    goto(f"/cases/{case_dynamic['id']}")
                    panel = page.locator('.panel', has_text='引用变量')
                    expect(panel).to_be_visible()
                    expect(panel).to_contain_text('{{$uuid}}')
                    expect(panel).to_contain_text('执行时动态生成')
                    expect(panel).not_to_contain_text('请在环境的变量/密钥中配置')
                    shot('dynamic-vars-detail.png')
                    probe('ui_case_detail_dynamic_annotation', True)

                    # U2 用例编辑器：请求体 hint + 引用变量 Alert 对动态变量的解释
                    goto('/cases')
                    page.get_by_role('button', name='新建用例').first.click()
                    dialog = page.get_by_role('dialog')
                    expect(dialog.get_by_text('内置动态变量', exact=False)).to_be_visible()
                    dialog.get_by_label('请求体', exact=False).fill('{"x": "{{$timestamp}}"}')
                    alert = dialog.locator('.alert', has_text='本用例引用变量')
                    expect(alert).to_be_visible()
                    expect(alert).to_contain_text('执行时动态生成，无需配置')
                    shot('dynamic-vars-editor.png')
                    dialog.get_by_role('button', name='取消', exact=True).click()
                    probe('ui_editor_dynamic_hint_and_alert', True)

                    # U5 输入 {{ 弹动态变量候选：过滤、键盘选择、Enter 插入且不提交表单
                    goto('/cases')
                    page.get_by_role('button', name='新建用例').first.click()
                    dialog = page.get_by_role('dialog')
                    url_input = dialog.get_by_label('请求 URL', exact=False)
                    url_input.click()
                    url_input.press_sequentially('/orders?ts={{')
                    listbox = dialog.get_by_role('listbox', name='变量补全候选')
                    expect(listbox).to_be_visible()
                    expect(listbox.get_by_role('option', name='{{$timestamp}}', exact=False)).to_be_visible()
                    url_input.press_sequentially('time')
                    expect(listbox.get_by_role('option')).to_have_count(2)
                    expect(listbox).not_to_contain_text('$uuid')
                    url_input.evaluate("el => el.scrollIntoView({block: 'center'})")
                    shot('dynamic-vars-autocomplete.png')
                    page.keyboard.press('ArrowDown')
                    page.keyboard.press('Enter')
                    expect(url_input).to_have_value('/orders?ts={{$isoTimestamp}}')
                    expect(listbox).to_have_count(0)
                    expect(dialog).to_be_visible()
                    dialog.get_by_role('button', name='取消', exact=True).click()
                    probe('ui_editor_autocomplete_dynamic', True)

                    # U6 候选含上游提取变量与环境密钥名（只引用名）；Escape 只关候选不关对话框
                    goto('/cases')
                    page.get_by_role('button', name='新建用例').first.click()
                    dialog = page.get_by_role('dialog')
                    dialog.get_by_label('所属系统', exact=False).select_option(system['id'])
                    body_input = dialog.get_by_label('请求体', exact=False)
                    body_input.click()
                    body_input.press_sequentially('{"id":"{{')
                    listbox = dialog.get_by_role('listbox', name='变量补全候选')
                    expect(listbox).to_be_visible()
                    expect(listbox.get_by_role('option', name='orderId', exact=False)).to_contain_text('由用例「提取单号」提取')
                    expect(listbox.get_by_role('option', name='token', exact=False)).to_contain_text('密钥')
                    page.keyboard.press('Escape')
                    expect(listbox).to_have_count(0)
                    expect(dialog).to_be_visible()
                    dialog.get_by_role('button', name='取消', exact=True).click()
                    # 脏表单取消会弹「关闭前处理基础草稿」确认层，需显式关闭，否则遮挡顶栏
                    cancel = page.get_by_role('dialog', name='关闭前处理基础草稿')
                    expect(cancel).to_be_visible()
                    cancel.get_by_role('button', name='清除基础草稿并关闭', exact=True).click()
                    expect(page.get_by_role('dialog')).to_have_count(0)
                    probe('ui_editor_autocomplete_sources', True)

                    # U3 新手指南：动态变量说明 + 术语表仍为 9 条
                    page.get_by_role('button', name='新手指南').click()
                    dialog = page.get_by_role('dialog')
                    expect(dialog.get_by_text('{{$timestamp}}', exact=False).first).to_be_visible()
                    expect(dialog.get_by_text('无需在环境配置', exact=False)).to_be_visible()
                    assert page.locator('.help-item').count() == 9
                    shot('dynamic-vars-help.png')
                    dialog.get_by_role('button', name='关闭对话框', exact=True).click()
                    probe('ui_help_dynamic_variables', True)

                    # U4 移动端无横向溢出
                    page.set_viewport_size({'width': 390, 'height': 844})
                    goto(f"/cases/{case_dynamic['id']}")
                    expect(page.locator('.panel', has_text='引用变量')).to_be_visible()
                    probe('mobile_case_detail_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                    shot('dynamic-vars-mobile.png')
                    browser.close()
        report['ok'] = all(report['probes'].values()) and not report['pageErrors'] and not report['consoleErrors'] and not report['httpErrors']
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
        print('DYNAMIC_VARS', 'PASS' if report['ok'] else 'FAIL', flush=True)
        return 0 if report['ok'] else 1
    finally:
        httpd.shutdown()
        httpd.server_close()


if __name__ == '__main__':
    raise SystemExit(main())