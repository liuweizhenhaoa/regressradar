#!/usr/bin/env python3
"""Verify the WorkBuddy novice-report fix round in an isolated workspace.
P4.1: detail-page eyebrows show readable context instead of raw UUIDs.
P1: smoke/health cases downweighted, reasons carry request summaries.
P3: duplicate same-system Postman imports are skipped with a clear message."""
import argparse
import asyncio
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
from backend.worker import execute_run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8765')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/workbuddy-fixes-ui.json')
    args = parser.parse_args()
    expect.set_options(timeout=15000)
    report = {'url': args.url, 'probes': {}, 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': []}
    with tempfile.TemporaryDirectory(prefix='radar-workbuddy-fixes-') as directory:
        with TestClient(create_app(Config(data_dir=Path(directory), run_worker=False)), base_url=args.url) as client:
            store = client.app.state.store
            system = client.post('/api/systems', json={'name': '修复·交易系统', 'code': 'workbuddy-trade'}).json()
            cap = client.post('/api/modules', json={'name': '下单能力', 'systemId': system['id'],
                                                    'paths': ['services/orders/create.py']}).json()
            env = client.post('/api/environments', json={'name': '修复环境', 'baseUrl': 'http://127.0.0.1:8766',
                                                         'systemId': system['id'], 'secrets': {'token': 'demo-token'}}).json()
            case = client.post('/api/cases', json={
                'title': '创建订单', 'systemId': system['id'], 'moduleId': cap['id'], 'type': 'API', 'automation': 'http', 'priority': 'P0',
                'request': {'method': 'POST', 'url': '/orders', 'headers': {'Authorization': 'Bearer {{token}}'},
                            'body': '{"total": 100}'},
                'assertions': [{'type': 'status', 'expected': 201}]}).json()
            scenario = client.post('/api/scenarios', json={'name': '修复主链路', 'systemId': system['id'],
                                                           'steps': [{'caseId': case['id']}]}).json()
            change = client.post('/api/changes', json={'title': '修复-下单变更', 'modules': [cap['id']],
                                                       'diff': 'diff --git a/services/orders/create.py b/services/orders/create.py\n+change'}).json()
            health = client.post('/api/cases', json={
                'title': '健康检查', 'systemId': system['id'], 'moduleId': cap['id'], 'type': 'API', 'automation': 'http', 'priority': 'P0',
                'request': {'method': 'GET', 'url': '/health'},
                'assertions': [{'type': 'status', 'expected': 200}]}).json()
            analyzed = client.post('/api/analyze', json={'changeId': change['id']}).json()
            recs = {r['caseId']: r for r in analyzed['recommendations']}
            run = client.post('/api/runs', json={'name': '修复验收任务', 'environmentId': env['id'],
                                                 'scenarioIds': [scenario['id']]}).json()
            asyncio.run(execute_run(store, store.claim_run('workbuddy-fixes')))
            detail = client.get(f"/api/runs/{run['id']}").json()
            assert detail['status'] == 'passed', json.dumps(detail.get('results'), ensure_ascii=False)[:600]

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(viewport={'width': 1440, 'height': 1000})
                page.on('pageerror', lambda e: report['pageErrors'].append(str(e)))
                page.on('console', lambda m: report['consoleErrors'].append(m.text)
                        if m.type == 'error' and not m.location.get('url', '').endswith('/api/import/postman') else None)
                page.on('response', lambda r: report['httpErrors'].append({'url': r.url, 'status': r.status})
                        if r.status >= 400 and not (r.status == 409 and r.url.endswith('/api/import/postman')) else None)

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

                def eyebrow(path, entity_id, expected_text, contains=None):
                    goto(path)
                    node = page.locator('.page-header .eyebrow')
                    expect(node).to_be_visible()
                    text = node.inner_text()
                    assert entity_id not in text, f'{path} eyebrow leaks UUID: {text}'
                    assert text == expected_text, f'{path} eyebrow {text!r} != {expected_text!r}'
                    if contains:
                        assert contains in text, f'{path} eyebrow missing {contains!r}: {text}'

                # P4.1 五个详情页 eyebrow 去 UUID，改可读上下文
                eyebrow(f"/changes/{change['id']}", change['id'], '变更')
                probe('change_detail_eyebrow_readable', True)
                eyebrow(f"/cases/{case['id']}", case['id'], '分支用例')
                probe('case_detail_eyebrow_readable', True)
                eyebrow(f"/capabilities/{cap['id']}", cap['id'], '能力')
                probe('capability_detail_eyebrow_readable', True)
                eyebrow(f"/scenarios/{scenario['id']}", scenario['id'], f"场景 / {system['name']}")
                probe('scenario_detail_eyebrow_readable', True)
                eyebrow(f"/runs/{run['id']}", run['id'], f"任务 / {env['name']}")
                probe('run_detail_eyebrow_readable', True)
                shot('workbuddy-eyebrows.png')

                # P1 评分可信度：冒烟/健康检查降权 + 推荐理由带请求摘要（不泄查询值）
                probe('api_smoke_downweighted_and_request_summary',
                      recs[case['id']]['score'] == 95 and recs[health['id']]['score'] <= 40
                      and '请求 POST /orders。' in recs[case['id']]['reason']
                      and '降权' in recs[health['id']]['reason']
                      and analyzed['recommendations'][0]['caseId'] == case['id'])
                goto(f"/changes/{change['id']}")
                page.get_by_role('button', name='运行规则分析', exact=True).click()
                expect(page.get_by_text('请求 POST /orders。', exact=False).first).to_be_visible()
                expect(page.get_by_text('降权推荐', exact=False).first).to_be_visible()
                shot('workbuddy-analysis-reason.png')
                probe('ui_analysis_reason_request_summary_and_downweight', True)

                # P3 重复导入拦截：同系统同内容指纹 → 409 跳过，不产生重复资产
                goto('/import')
                page.get_by_role('combobox', name='资产类型', exact=True).select_option(label='Postman Collection')
                page.get_by_role('button', name='载入商城示例').click()
                page.get_by_role('combobox', name='目标系统 *', exact=True).select_option(label=system['name'])
                page.get_by_role('button', name='确认映射并导入').click()
                expect(page.get_by_text('已从真实 Collection 导入', exact=False).first).to_be_visible()
                cases_after_first = len(client.get('/api/cases').json())
                page.get_by_role('button', name='收起', exact=True).click()
                page.get_by_role('button', name='确认映射并导入').click()
                expect(page.get_by_text('本次导入已跳过', exact=False).first).to_be_visible()
                probe('ui_duplicate_import_blocked_with_message',
                      len(client.get('/api/cases').json()) == cases_after_first)
                shot('workbuddy-duplicate-import.png')
                sample = json.loads((ROOT / 'examples/shop.postman_collection.json').read_text())
                third = client.post('/api/import/postman', json={'collection': sample, 'systemId': system['id']})
                probe('api_duplicate_import_skipped',
                      third.status_code == 409 and '跳过' in third.json()['detail']
                      and len(client.get('/api/cases').json()) == cases_after_first)
                browser.close()
    report['ok'] = all(report['probes'].values()) and not report['pageErrors'] and not report['consoleErrors'] and not report['httpErrors']
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print('WORKBUDDY_FIXES', 'PASS' if report['ok'] else 'FAIL', flush=True)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())