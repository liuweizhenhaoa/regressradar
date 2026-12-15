#!/usr/bin/env python3
"""Verify P1-3 capability-aggregated reports in an isolated workspace: run-detail capabilitySummary,
scenario-step expansion with source labels, unassigned bucket, MD/HTML/JSON report sections,
redaction, and the RunDetail capability panel with jump-to-result."""
import argparse
import asyncio
import json
from pathlib import Path
import sys
import tempfile
from urllib.parse import quote

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app import create_app
from backend.config import Config
from backend.worker import execute_run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8767')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/report-capability-ui.json')
    args = parser.parse_args()
    expect.set_options(timeout=15000)
    report = {'url': args.url, 'probes': {}, 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': []}
    with tempfile.TemporaryDirectory(prefix='radar-report-capability-') as directory:
        with TestClient(create_app(Config(data_dir=Path(directory), run_worker=False)), base_url=args.url) as client:
            store = client.app.state.store
            system = client.post('/api/systems', json={'name': '报告·交易系统', 'code': 'report-trade'}).json()
            cap_order = client.post('/api/modules', json={'name': '下单能力', 'systemId': system['id'],
                                                          'paths': ['services/orders/create.py']}).json()
            cap_refund = client.post('/api/modules', json={'name': '退款能力', 'systemId': system['id'],
                                                           'paths': ['services/refunds/']}).json()
            env = client.post('/api/environments', json={'name': '报告环境', 'baseUrl': 'http://127.0.0.1:8766',
                                                         'systemId': system['id'], 'secrets': {'token': 'demo-token'}}).json()

            def case(title, module_id, url, expected):
                payload = {'title': title, 'systemId': system['id'], 'type': 'API', 'automation': 'http',
                           'request': {'method': 'GET', 'url': url, 'headers': {'Authorization': 'Bearer {{token}}'}},
                           'assertions': [{'type': 'status', 'expected': expected}]}
                if module_id:
                    payload['moduleId'] = module_id
                return client.post('/api/cases', json=payload).json()

            case_create = client.post('/api/cases', json={
                'title': '创建订单', 'systemId': system['id'], 'moduleId': cap_order['id'], 'type': 'API', 'automation': 'http',
                'request': {'method': 'POST', 'url': '/orders', 'headers': {'Authorization': 'Bearer {{token}}'},
                            'body': '{"total": 100}'},
                'assertions': [{'type': 'status', 'expected': 201}],
                'extract': [{'name': 'orderId', 'path': 'id'}]}).json()
            case_query = case('查询订单', cap_order['id'], '/orders/{{orderId}}', 200)
            case_refund = case('退款校验-预期失败', cap_refund['id'], '/orders/{{orderId}}', 503)
            case_loose = case('游离用例', None, '/orders/{{orderId}}', 200)
            scenario = client.post('/api/scenarios', json={'name': '报告主链路', 'systemId': system['id'],
                                                           'steps': [{'caseId': c['id']} for c in
                                                                     (case_create, case_query, case_refund, case_loose)]}).json()
            run = client.post('/api/runs', json={'name': '能力聚合验收任务', 'environmentId': env['id'],
                                                 'scenarioIds': [scenario['id']]}).json()
            asyncio.run(execute_run(store, store.claim_run('report-capability')))
            detail = client.get(f"/api/runs/{run['id']}").json()
            assert detail['status'] == 'failed', json.dumps(detail.get('results'), ensure_ascii=False)[:600]
            summary = detail['capabilitySummary']
            scenario_result = detail['results'][0]

            def probe(name, condition):
                report['probes'][name] = bool(condition)
                assert condition, name
                print('PASS:', name, flush=True)

            # A1 分组/判定/排序：失败在前，未关联能力兜底
            probe('api_run_detail_capability_summary',
                  [g['capability'] for g in summary] == ['退款能力', '未关联能力', '下单能力']
                  and [g['status'] for g in summary] == ['failed', 'blocked', 'passed']
                  and summary[0]['system'] == '报告·交易系统'
                  and (summary[2]['total'], summary[2]['passed']) == (2, 2))

            # A2 场景步骤展开到能力：来源标注 + resultId 回跳
            order_items = summary[2]['items']
            probe('api_scenario_steps_expanded_to_capabilities',
                  [i['name'] for i in order_items] == ['创建订单', '查询订单']
                  and order_items[0]['source'] == '场景「报告主链路」· 步骤 1'
                  and order_items[1]['source'] == '场景「报告主链路」· 步骤 2'
                  and all(i['resultId'] == scenario_result['id'] for i in order_items)
                  and summary[1]['items'][0]['status'] == 'blocked'
                  and summary[1]['items'][0]['source'] == '场景「报告主链路」· 步骤 4')

            # A3 MD 报告：能力汇总分节置顶，结果行数量不变（场景+4步骤）
            md = client.get(f"/api/runs/{run['id']}/report", params={'format': 'md'}).text
            probe('api_report_md_capability_section',
                  '## 能力汇总' in md and '能力「下单能力」' in md and '判定 失败' in md
                  and '场景「报告主链路」· 步骤 1' in md and '未关联能力' in md
                  and md.count('结果：') == 5
                  and md.index('## 能力汇总') < md.index('## 失败与阻塞'))

            # A4 HTML 报告：能力汇总结构化分节
            html_text = client.get(f"/api/runs/{run['id']}/report", params={'format': 'html'}).text
            probe('api_report_html_capability_section',
                  '<h2>能力汇总</h2>' in html_text and '能力「退款能力」' in html_text and '<main>' in html_text)

            # A5 JSON 报告：capabilitySummary 与原始 results 并存
            data = json.loads(client.get(f"/api/runs/{run['id']}/report", params={'format': 'json'}).text)
            probe('api_report_json_capability_summary',
                  data['capabilitySummary'][0]['capability'] == '退款能力'
                  and len(data['results'][0]['steps']) == 4)

            # A6 汇总与三种格式均不泄密
            probe('api_redaction_in_capability_reports',
                  'demo-token' not in md and 'demo-token' not in html_text
                  and 'demo-token' not in json.dumps(data, ensure_ascii=False)
                  and 'demo-token' not in json.dumps(summary, ensure_ascii=False))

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

                # U1 能力汇总面板：判定徽标 + 系统徽标 + 计数；默认收起，点击组标题才展开
                goto(f"/runs/{run['id']}")
                panel = page.locator('.panel', has_text='能力汇总 · 3')
                expect(panel).to_be_visible()
                refund_row = panel.locator('.capability-row', has_text='退款能力')
                expect(refund_row.locator('summary .badge.failed')).to_be_visible()
                expect(refund_row.locator('summary')).to_contain_text('报告·交易系统')
                expect(refund_row.locator('summary')).to_contain_text('0/1 通过')
                expect(panel.locator('.capability-row[open]')).to_have_count(0)
                refund_row.locator('summary').click()
                expect(refund_row).to_have_attribute('open', '')
                expect(refund_row.locator('.capability-item', has_text='退款校验-预期失败')).to_be_visible()
                shot('report-capability-desktop.png')
                probe('ui_capability_panel_verdicts_and_counts', True)

                # U2 点击成员回跳：展开对应结果行并滚动定位
                # Anchor id mirrors Runs.tsx resultElementId: result- + encodeURIComponent(JSON.stringify([resultId, null]))
                anchor = 'result-' + quote(json.dumps([scenario_result['id'], None], separators=(',', ':')), safe="!'()*-._~")
                target = page.locator(f'[id="{anchor}"]')
                if target.get_attribute('open') is not None:
                    target.locator(':scope > summary').click()
                    expect(target).not_to_have_attribute('open', '')
                order_row = panel.locator('.capability-row', has_text='下单能力')
                order_row.locator('summary').click()
                expect(order_row).to_have_attribute('open', '')
                order_row.locator('.capability-item', has_text='创建订单').click()
                expect(target).to_have_attribute('open', '')
                expect(target.locator('.step-jump')).to_be_visible()
                shot('report-capability-jump.png')
                probe('ui_capability_item_jumps_to_result', True)

                # U3 未关联能力兜底分组可见
                loose_row = panel.locator('.capability-row', has_text='未关联能力')
                expect(loose_row.locator('summary .badge.blocked')).to_be_visible()
                loose_row.locator('summary').click()
                expect(loose_row.locator('.capability-item', has_text='游离用例')).to_contain_text('步骤 4')
                probe('ui_unassigned_capability_group', True)

                # U4 移动端无横向溢出
                page.set_viewport_size({'width': 390, 'height': 844})
                goto(f"/runs/{run['id']}")
                expect(page.locator('.panel', has_text='能力汇总 · 3')).to_be_visible()
                probe('mobile_run_detail_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                shot('report-capability-mobile.png')
                browser.close()
    report['ok'] = all(report['probes'].values()) and not report['pageErrors'] and not report['consoleErrors'] and not report['httpErrors']
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print('REPORT_CAPABILITY', 'PASS' if report['ok'] else 'FAIL', flush=True)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())