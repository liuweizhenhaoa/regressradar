#!/usr/bin/env python3
"""Verify the capability coverage dashboard in an isolated workspace: rollups, window stats, filters, import mapping."""
import argparse
import json
from datetime import datetime, timedelta, timezone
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


def _ago(days=0, hours=0):
    return (datetime.now(timezone.utc) - timedelta(days=days, hours=hours)).isoformat()


def _seed_run(store, identifier, status, finished_at, results):
    run = {'id': identifier, 'name': identifier, 'status': status, 'environmentId': 'env',
           'createdAt': finished_at, 'startedAt': finished_at, 'finishedAt': finished_at,
           'cancelRequested': False, 'stats': {'total': len(results), 'passed': 0, 'failed': 0, 'blocked': 0},
           'caseIds': [], 'scenarioIds': [], 'snapshot': {}, 'results': results, 'logs': []}
    with store.engine.begin() as conn:
        conn.execute(insert(store.jobs).values(id=identifier, status=status, payload=store._encode(run),
                                               created=1000.0, cancel=0))


def _result(case_id, status):
    return {'id': 'r-' + case_id + '-' + status, 'caseId': case_id, 'name': case_id, 'status': status, 'assertions': []}


def _collection(name, items):
    return {'info': {'name': name, 'schema': 'https://schema.getpostman.com/json/collection/v2.1.0/collection.json'}, 'item': items}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8765')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/coverage-ui.json')
    args = parser.parse_args()
    expect.set_options(timeout=15000)
    report = {'url': args.url, 'probes': {}, 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': []}
    with tempfile.TemporaryDirectory(prefix='radar-coverage-ui-') as directory:
        with TestClient(create_app(Config(data_dir=Path(directory), run_worker=False)), base_url=args.url) as client:
            store = client.app.state.store
            s1 = client.post('/api/systems', json={'name': '覆盖·交易系统', 'code': 'cov-trade'}).json()
            s2 = client.post('/api/systems', json={'name': '覆盖·风控系统', 'code': 'cov-risk'}).json()
            cap_a = client.post('/api/modules', json={'name': '下单能力', 'systemId': s1['id']}).json()
            cap_b = client.post('/api/modules', json={'name': '空壳能力', 'systemId': s1['id']}).json()
            cap_c = client.post('/api/modules', json={'name': '风控校验', 'systemId': s2['id']}).json()
            cap_d = client.post('/api/modules', json={'name': '支付能力', 'systemId': s1['id']}).json()

            def case(title, system_id, module_id=None, manual=False):
                payload = {'title': title, 'systemId': system_id, 'type': 'MANUAL' if manual else 'API',
                           'automation': 'manual' if manual else 'http',
                           'request': {'method': 'GET', 'url': '/health'}, 'assertions': [{'type': 'status', 'expected': 200}]}
                if module_id:
                    payload['moduleId'] = module_id
                return client.post('/api/cases', json=payload).json()

            case_a1 = case('下单成功', s1['id'], cap_a['id'])
            case('下单人工核对', s1['id'], cap_a['id'], manual=True)
            case_c1 = case('风控通过', s2['id'], cap_c['id'])
            case_d1 = case('支付成功', s1['id'], cap_d['id'])
            case('游离用例', s1['id'])
            client.post('/api/scenarios', json={'name': '下单风控链路', 'systemId': s1['id'],
                                                'steps': [{'caseId': case_a1['id']}, {'caseId': case_c1['id']}]})
            _seed_run(store, 'cov-old', 'passed', _ago(days=10), [_result(case_a1['id'], 'passed')])
            _seed_run(store, 'cov-1', 'passed', _ago(days=2), [_result(case_a1['id'], 'passed')])
            scenario_result = {'id': 'r-sc', 'scenarioId': 'sc', 'name': '下单风控链路', 'status': 'failed', 'assertions': [],
                               'steps': [_result(case_a1['id'], 'passed'), _result(case_c1['id'], 'failed')]}
            _seed_run(store, 'cov-2', 'failed', _ago(days=1), [scenario_result])
            _seed_run(store, 'cov-3', 'failed', _ago(hours=12), [_result(case_a1['id'], 'error')])
            _seed_run(store, 'cov-4', 'passed', _ago(hours=6), [_result(case_d1['id'], 'passed')])
            _seed_run(store, 'cov-cancel', 'cancelled', _ago(hours=1), [_result(case_a1['id'], 'passed')])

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

                goto('/coverage')
                expect(page.get_by_role('heading', name='能力覆盖看板', exact=True)).to_be_visible()
                expect(page.get_by_role('link', name='覆盖看板', exact=True)).to_be_visible()
                probe('coverage_page_and_nav_entry', True)
                expect(page.get_by_text('共有 4 个完成任务', exact=False)).to_be_visible()
                probe('window_counts_finished_runs_only', True)

                s1_card = page.locator('.grid.three .panel', has_text='覆盖·交易系统').first
                expect(s1_card.locator('.coverage-metrics div', has_text='资产覆盖')).to_contain_text('2 / 3')
                expect(s1_card.locator('.coverage-metrics div', has_text='执行覆盖')).to_contain_text('2 / 3')
                expect(s1_card.locator('.coverage-metrics div', has_text='最近通过')).to_contain_text('1 / 3')
                expect(s1_card).to_contain_text('1 个用例未挂能力')
                s2_card = page.locator('.grid.three .panel', has_text='覆盖·风控系统').first
                expect(s2_card.locator('.coverage-metrics div', has_text='最近通过')).to_contain_text('0 / 1')
                probe('system_rollup_cards', True)

                domain_details = page.locator('details.details', has_text='按域查看覆盖')
                domain_details.locator('summary').click()
                expect(domain_details.locator('tbody tr')).to_have_count(2)
                s1_domain_row = domain_details.locator('tbody tr', has_text='覆盖·交易系统').first
                expect(s1_domain_row).to_contain_text('2 / 3')
                expect(s1_domain_row).to_contain_text('4（通过 3 / 失败 1 / 阻塞 0）')
                probe('domain_rollup_table', True)

                cap_panel = page.locator('.panel', has_text='能力覆盖明细').first
                row_a = cap_panel.locator('tbody tr', has_text='下单能力').first
                expect(row_a).to_contain_text('2 / 1')
                expect(row_a).to_contain_text('通过 2 / 失败 1 / 阻塞 0')
                expect(row_a).to_contain_text('失败')
                row_b = cap_panel.locator('tbody tr', has_text='空壳能力').first
                expect(row_b).to_contain_text('0 / 0')
                expect(row_b).to_contain_text('窗口未执行')
                row_c = cap_panel.locator('tbody tr', has_text='风控校验').first
                expect(row_c).to_contain_text('通过 0 / 失败 1 / 阻塞 0')
                probe('capability_rows_assets_and_window_stats', True)
                shot('coverage-desktop.png')

                page.get_by_label('统计窗口').select_option(label='近 14 天')
                expect(page.get_by_text('共有 5 个完成任务', exact=False)).to_be_visible()
                expect(row_a).to_contain_text('通过 3 / 失败 1 / 阻塞 0')
                probe('window_switch_refetches_stats', True)
                page.get_by_label('统计窗口').select_option(label='近 7 天')
                expect(page.get_by_text('共有 4 个完成任务', exact=False)).to_be_visible()

                page.get_by_label('所属系统').select_option(label='覆盖·风控系统')
                expect(cap_panel.locator('tbody tr')).to_have_count(1)
                expect(cap_panel.locator('tbody tr').first).to_contain_text('风控校验')
                expect(domain_details.locator('tbody tr')).to_have_count(1)
                probe('system_filter_scopes_tables', True)
                page.get_by_label('所属系统').select_option(label='全部系统')
                expect(cap_panel.locator('tbody tr')).to_have_count(3)

                gaps_toggle = page.get_by_label('只看缺口', exact=False)
                expect(gaps_toggle).to_be_checked()
                gaps_toggle.uncheck()
                expect(cap_panel.locator('tbody tr')).to_have_count(4)
                expect(cap_panel.locator('tbody tr', has_text='支付能力').first).to_contain_text('通过')
                gaps_toggle.check()
                expect(cap_panel.locator('tbody tr')).to_have_count(3)
                expect(cap_panel.locator('tbody tr', has_text='支付能力')).to_have_count(0)
                expect(cap_panel.locator('tbody tr', has_text='空壳能力')).to_have_count(1)
                shot('coverage-gaps.png')
                probe('gaps_only_filter', True)

                foldered = _collection('覆盖导入集合', [
                    {'name': '购物车', 'item': [{'name': '加购', 'request': {'method': 'GET', 'url': 'https://example.test/cart'}}]},
                    {'name': '结算', 'item': [{'name': '下单', 'request': {'method': 'POST', 'url': 'https://example.test/order'}}]},
                ])
                first = client.post('/api/import/postman', json={'collection': foldered, 'systemId': s1['id']}).json()
                modules_after = client.get('/api/modules').json()
                imported_caps = [m for m in modules_after if m['name'] in ('购物车', '结算')]
                probe('import_creates_folder_capabilities', len(imported_caps) == 2 and all(m['systemId'] == s1['id'] for m in imported_caps))
                probe('import_cases_assigned', all(c.get('moduleId') in {m['id'] for m in imported_caps} for c in first['cases']))
                second = client.post('/api/import/postman', json={'collection': foldered, 'systemId': s1['id']})
                probe('reimport_same_system_skipped', second.status_code == 409)
                probe('reimport_reuses_capabilities', len(client.get('/api/modules').json()) == len(modules_after))
                goto('/coverage')
                expect(cap_panel.locator('tbody tr', has_text='购物车').first).to_contain_text('1 / 1')
                expect(cap_panel.locator('tbody tr', has_text='购物车').first).to_contain_text('窗口未执行')
                probe('imported_capabilities_visible_on_dashboard', True)

                page.set_viewport_size({'width': 390, 'height': 844})
                goto('/coverage')
                expect(page.get_by_role('heading', name='能力覆盖看板', exact=True)).to_be_visible()
                probe('mobile_no_horizontal_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                shot('coverage-mobile.png')
                browser.close()
    report['ok'] = all(report['probes'].values()) and not report['pageErrors'] and not report['consoleErrors'] and not report['httpErrors']
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print('COVERAGE_UI', 'PASS' if report['ok'] else 'FAIL', flush=True)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())