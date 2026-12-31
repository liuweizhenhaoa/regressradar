#!/usr/bin/env python3
"""第二轮迭代隔离验收：接口覆盖缺口 / 失败一键建缺陷单（本地 + 推送回执）/ 缺陷单推送通道设置。
前端取自常驻服务（8767），API 全部转发到隔离 TestClient，不触碰真实数据。"""
import argparse
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright
from sqlalchemy import insert

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app import create_app
from backend.config import Config


def _ago(**delta):
    return (datetime.now(timezone.utc) - timedelta(**delta)).isoformat()


class _Receiver:
    """本地 Webhook 接收端：模拟 Jira 回执（201 + key）。"""

    def __init__(self):
        self.requests = []
        receiver = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get('Content-Length') or 0)
                raw = self.rfile.read(length)
                receiver.requests.append({
                    'headers': {key.lower(): value for key, value in self.headers.items()},
                    'body': json.loads(raw.decode('utf-8')) if raw else None,
                })
                payload = json.dumps({'key': 'TRADE-9001'}).encode('utf-8')
                self.send_response(201)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                return

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = 'http://127.0.0.1:%d/webhook' % self.server.server_address[1]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _seed_run(store, identifier, finished_at, results, created=1000.0, status='failed'):
    run = {'id': identifier, 'name': '任务 ' + identifier, 'status': status, 'environmentId': 'env-1',
           'batchNo': 'B-ITER2', 'changeId': None, 'createdAt': finished_at, 'startedAt': finished_at,
           'finishedAt': finished_at, 'cancelRequested': False,
           'stats': {'total': len(results), 'passed': sum(1 for r in results if r['status'] == 'passed'),
                     'failed': sum(1 for r in results if r['status'] != 'passed'), 'blocked': 0, 'skipped': 0},
           'caseIds': [r['caseId'] for r in results], 'scenarioIds': [], 'snapshot': {}, 'results': results, 'logs': []}
    with store.engine.begin() as conn:
        conn.execute(insert(store.jobs).values(id=identifier, status=status, payload=store._encode(run),
                                               created=created, cancel=0))
    return run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8767')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/iteration2-ui.json')
    args = parser.parse_args()
    expect.set_options(timeout=15000)
    report = {'url': args.url, 'probes': {}, 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': []}
    receiver = _Receiver()
    with tempfile.TemporaryDirectory(prefix='radar-iteration2-') as directory:
        app = create_app(Config(data_dir=Path(directory), run_worker=False))
        with TestClient(app, base_url=args.url) as client:
            store = app.state.store
            system = client.post('/api/systems', json={'name': '迭代2·交易系统', 'code': 'iteration2-trade'}).json()
            orders_cap = client.post('/api/modules', json={'name': '订单能力', 'systemId': system['id'],
                                                           'paths': ['services/orders/create.py']}).json()
            client.post('/api/modules', json={'name': '空能力', 'systemId': system['id'], 'paths': []})

            def make_case(title, **overrides):
                payload = {'title': title, 'systemId': system['id'], 'moduleId': orders_cap['id'], 'type': 'API',
                           'automation': 'http', 'request': {'method': 'GET', 'url': '{{baseUrl}}/api/orders'},
                           'assertions': [{'type': 'status', 'expected': 200}]}
                payload.update(overrides)
                response = client.post('/api/cases', json=payload)
                assert response.status_code == 200, response.text
                return response.json()

            covered = make_case('查询订单列表')
            pending = make_case('支付订单', tags=['断言待校验'],
                                request={'method': 'POST', 'url': '{{baseUrl}}/api/orders/abc/pay'})
            failing = make_case('查询订单详情',
                                request={'method': 'GET', 'url': '{{baseUrl}}/api/orders/abc'})
            manual = make_case('导出订单（手工）', type='MANUAL', automation='manual',
                               request={'method': 'GET', 'url': '{{baseUrl}}/api/export'})
            make_case('健康检查', request={'method': 'GET', 'url': '{{baseUrl}}/api/health'})
            store.put('openapiDocs', {
                'id': 'doc-iter2', 'name': '交易 API 文档', 'fingerprint': 'iter2', 'specType': 'openapi3',
                'source': 'file', 'sourceTag': 'swagger:交易 API', 'operationCount': 5, 'schemas': [],
                'operations': [
                    {'method': 'GET', 'path': '/api/orders', 'summary': '订单列表', 'capability': '订单能力'},
                    {'method': 'POST', 'path': '/api/orders/{orderId}/pay', 'summary': '支付订单', 'capability': '订单能力'},
                    {'method': 'GET', 'path': '/api/orders/{orderId}', 'summary': '订单详情', 'capability': '订单能力'},
                    {'method': 'GET', 'path': '/api/export', 'summary': '导出订单', 'capability': '订单能力'},
                    {'method': 'DELETE', 'path': '/api/orders/{orderId}', 'summary': '取消订单', 'capability': '订单能力'},
                ],
                'systemIds': [system['id']],
            })
            _seed_run(store, 'iter2-pass', _ago(hours=2), [
                {'id': 'r-covered', 'caseId': covered['id'], 'name': covered['title'], 'status': 'passed',
                 'durationMs': 8, 'assertions': [{'name': 'status', 'passed': True, 'expected': 200, 'actual': 200}]},
            ], created=1000.0, status='passed')
            _seed_run(store, 'iter2-fail', _ago(hours=1), [
                {'id': 'r-failing', 'caseId': failing['id'], 'name': failing['title'], 'status': 'failed',
                 'durationMs': 11,
                 'assertions': [{'name': 'status', 'passed': False, 'expected': 200, 'actual': 500,
                                 'error': '期望 200，实际 500'}],
                 'error': '期望 200，实际 500',
                 'response': {'status': 500, 'body': '{"code":500,"message":"boom"}'},
                 'request': {'method': 'GET', 'url': 'http://target/api/orders/abc', 'headers': {}, 'body': ''}},
            ], created=2000.0)
            expected_ops = {'covered': covered['id'], 'pending': pending['id'], 'failing': failing['id'],
                            'manual': manual['id']}
            gaps = client.get('/api/coverage/gaps').json()
            assert gaps['summary']['total'] == 6, gaps['summary']
            assert gaps['summary']['covered'] == 1 and gaps['summary']['skeletonOnly'] == 1
            assert gaps['summary']['notExecuted'] == 1 and gaps['summary']['failing'] == 1
            assert gaps['summary']['noCase'] == 1 and gaps['summary']['notExecutable'] == 1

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

                # 1) 覆盖看板：接口覆盖缺口（六类分级 + 能力缺口）。
                goto('/coverage')
                panel = page.locator('.panel', has_text='接口覆盖缺口')
                expect(panel.get_by_text(
                    '接口 6 个 · 已覆盖 1 · 至今无用例 1 · 仅手工/不可执行用例 1 · 仅骨架待校准 1 · 从未执行 1 · 最近未通过 1',
                    exact=True)).to_be_visible()
                del_row = panel.locator('tr', has_text='DELETE /api/orders/{orderId}')
                expect(del_row).to_contain_text('至今无用例')
                expect(del_row).to_contain_text('0 / 0')
                pay_row = panel.locator('tr', has_text='POST /api/orders/{orderId}/pay')
                expect(pay_row).to_contain_text('仅骨架待校准')
                expect(pay_row).to_contain_text('1 / 1')
                detail_row = panel.locator('tr', has_text='GET /api/orders/{orderId}')
                expect(detail_row).to_contain_text('最近未通过')
                expect(detail_row.locator('.badge.failed')).to_have_count(2)
                export_row = panel.locator('tr', has_text='GET /api/export')
                expect(export_row).to_contain_text('仅手工/不可执行用例')
                health_row = panel.locator('tr', has_text='GET /api/health')
                expect(health_row).to_contain_text('从未执行')
                expect(health_row).to_contain_text('按用例路径归类')
                expect(panel.locator('table').first.locator('tbody tr')).to_have_count(5)
                expect(panel.get_by_role('link', name='查看用例').first).to_be_visible()
                probe('coverage_gap_panel_lists_six_categories')
                capability = panel.locator('details', has_text='能力缺口 · 1 个')
                expect(capability.locator('summary')).to_be_visible()
                capability.locator('summary').click()
                expect(capability.get_by_text('空能力')).to_be_visible()
                expect(capability.get_by_text('至今无用例')).to_be_visible()
                probe('coverage_capability_gap_collapsed_by_default')
                shot('iteration2-coverage-gaps-1440-light.png')

                # 2) 运行详情：未配置通道时建本地缺陷单（预填人话摘要与复现命令）。
                goto('/runs/iter2-fail')
                expect(page.get_by_role('heading', name='失败分流 · 1')).to_be_visible()
                page.locator('#triage-business summary').click()
                business = page.locator('#triage-business')
                expect(business.get_by_role('button', name='建缺陷单', exact=True)).to_have_count(1)
                business.get_by_role('button', name='建缺陷单', exact=True).click()
                dialog = page.get_by_role('dialog')
                expect(dialog.locator('h2')).to_have_text('建缺陷单')
                expect(dialog.get_by_text('未配置或未启用推送通道', exact=False)).to_be_visible()
                expect(dialog.get_by_label('标题')).to_have_value('【执行失败】查询订单详情')
                description = dialog.locator('textarea')
                assert '失败原因：' in description.input_value() and '复现命令：bin/radarctl run' in description.input_value()
                shot('iteration2-defect-dialog-1440-light.png')
                dialog.get_by_role('button', name='取消', exact=True).click()
                expect(dialog).to_have_count(0)
                business.get_by_role('button', name='建缺陷单', exact=True).click()
                dialog = page.get_by_role('dialog')
                dialog.get_by_role('button', name='创建缺陷单', exact=True).click()
                expect(dialog).to_have_count(0)
                expect(page.get_by_text('缺陷单已保存到本地', exact=False).first).to_be_visible()
                expect(business.get_by_text('缺陷单：已保存（本地）', exact=False)).to_be_visible()
                local_defects = client.get('/api/defects?runId=iter2-fail').json()
                assert local_defects['total'] == 1
                local_defect = local_defects['items'][0]
                assert local_defect['status'] == 'open' and local_defect['receipt'] is None
                assert local_defect['caseId'] == failing['id']
                assert '复现命令：bin/radarctl run' in local_defect['description']
                probe('defect_local_create_prefilled_and_listed')

                # 3) 配置推送通道后建单：回执外部单号与 HTTP 状态，接收端收到 Jira 兼容载荷。
                configured = client.put('/api/defects/channel', json={
                    'provider': 'jira', 'name': '交易团队 Jira', 'webhookUrl': receiver.url,
                    'projectKey': 'TRADE', 'issueType': 'Bug', 'token': 'iter2-secret', 'enabled': True})
                assert configured.status_code == 200, configured.text
                goto('/runs/iter2-fail')
                page.locator('#triage-business summary').click()
                business = page.locator('#triage-business')
                business.get_by_role('button', name='建缺陷单', exact=True).click()
                dialog = page.get_by_role('dialog')
                expect(dialog.get_by_text('将推送到 交易团队 Jira（项目 TRADE）', exact=False)).to_be_visible()
                dialog.get_by_role('button', name='创建缺陷单', exact=True).click()
                expect(dialog).to_have_count(0)
                expect(page.get_by_text('已建缺陷单 TRADE-9001（回执 HTTP 201）', exact=False).first).to_be_visible()
                expect(business.get_by_text('缺陷单：TRADE-9001', exact=False)).to_be_visible()
                expect(business.get_by_text('已推送并收到回执，外部单号 TRADE-9001', exact=False)).to_be_visible()
                assert len(receiver.requests) == 1
                received = receiver.requests[0]
                assert received['headers']['authorization'] == 'Bearer iter2-secret'
                assert received['body']['fields']['project'] == {'key': 'TRADE'}
                assert received['body']['fields']['summary'] == '【执行失败】查询订单详情'
                assert received['body']['radar']['runId'] == 'iter2-fail'
                pushed = client.get('/api/defects?runId=iter2-fail').json()
                assert pushed['total'] == 2 and pushed['items'][0]['status'] == 'pushed'
                assert pushed['items'][0]['externalKey'] == 'TRADE-9001'
                assert 'iter2-secret' not in json.dumps(pushed)
                probe('defect_push_receipt_and_external_key')
                shot('iteration2-run-defect-pushed-1440-light.png')

                # 4) 工作区设置：缺陷单推送通道表单（已启用 → 关闭只本地保存）。
                goto('/settings')
                channel_panel = page.locator('.panel', has_text='缺陷单推送通道')
                expect(channel_panel.get_by_text('已启用推送', exact=True)).to_be_visible()
                expect(channel_panel.get_by_label('推送地址')).to_have_value(receiver.url)
                expect(channel_panel.get_by_text('令牌：已配置', exact=True)).to_be_visible()
                channel_panel.get_by_role('button', name='保存推送通道', exact=True).click()
                expect(channel_panel.get_by_text('已保存，推送目标：交易团队 Jira（项目 TRADE）', exact=False)).to_be_visible()
                expect(channel_panel.get_by_text('令牌：已配置', exact=True)).to_be_visible()
                channel_panel.get_by_label('启用推送（关闭时缺陷单只保存在本地，可稍后在运行详情重推）').uncheck()
                channel_panel.get_by_role('button', name='保存推送通道', exact=True).click()
                expect(channel_panel.get_by_text('已保存（未启用推送：缺陷单只保存在本地）', exact=False)).to_be_visible()
                expect(channel_panel.get_by_text('仅本地保存', exact=True)).to_be_visible()
                saved_channel = client.get('/api/defects/channel').json()
                assert saved_channel['enabled'] is False and saved_channel['hasToken'] is True
                probe('settings_defect_channel_editable_and_token_kept')
                shot('iteration2-settings-defect-channel-1440-light.png')
                # 还原启用，供后续窄屏检查使用。
                client.put('/api/defects/channel', json={
                    'provider': 'jira', 'name': '交易团队 Jira', 'webhookUrl': receiver.url,
                    'projectKey': 'TRADE', 'issueType': 'Bug', 'enabled': True})

                # 5) 390 窄屏：覆盖缺口面板与建缺陷单弹窗可用、无横向溢出。
                page.set_viewport_size({'width': 390, 'height': 844})
                goto('/coverage')
                expect(panel.get_by_text('接口 6 个', exact=False).first).to_be_visible()
                probe('mobile_coverage_gaps_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                shot('iteration2-coverage-gaps-390-light.png')
                goto('/runs/iter2-fail')
                page.locator('#triage-business summary').click()
                page.locator('#triage-business').get_by_role('button', name='建缺陷单', exact=True).click()
                dialog = page.get_by_role('dialog')
                expect(dialog.locator('h2')).to_have_text('建缺陷单')
                expect(dialog.get_by_role('button', name='创建缺陷单', exact=True)).to_be_visible()
                probe('mobile_defect_dialog_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                shot('iteration2-defect-dialog-390-light.png')
                dialog.get_by_role('button', name='取消', exact=True).click()
                browser.close()
    receiver.close()
    report['ok'] = (all(report['probes'].values()) and not report['pageErrors']
                    and not report['consoleErrors'] and not report['httpErrors'])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print('ITERATION2_UI', 'PASS' if report['ok'] else 'FAIL',
          f"probes={len(report['probes'])} consoleErrors={len(report['consoleErrors'])}", flush=True)
    if not report['ok']:
        print(json.dumps({k: report[k] for k in ('consoleErrors', 'pageErrors', 'httpErrors')}, ensure_ascii=False)[:1500],
              flush=True)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
