#!/usr/bin/env python3
"""Verify the affordance round: clickable elements carry a visible boundary or link cue.
Ghost buttons get a quiet filled chip, table titles use the link color, inventory links
stay underlined, check-cards respond to hover, row-more summaries show a rotating caret,
and non-clickable run summary stats no longer lift on hover."""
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

LIGHT_LINK = 'rgb(67, 80, 196)'
DARK_LINK = 'rgb(163, 173, 250)'
LIGHT_BG2 = 'rgb(241, 242, 246)'
LIGHT_LN3 = 'rgb(195, 201, 212)'
LIGHT_TX2 = 'rgb(87, 94, 109)'
TRANSPARENT = 'rgba(0, 0, 0, 0)'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8765')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/affordance-ui.json')
    args = parser.parse_args()
    expect.set_options(timeout=15000)
    report = {'url': args.url, 'probes': {}, 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': []}
    with tempfile.TemporaryDirectory(prefix='radar-affordance-') as directory:
        with TestClient(create_app(Config(data_dir=Path(directory), run_worker=False)), base_url=args.url) as client:
            store = client.app.state.store
            system = client.post('/api/systems', json={'name': 'affordance·交易系统', 'code': 'affordance-trade'}).json()
            cap = client.post('/api/modules', json={'name': '下单能力', 'systemId': system['id'],
                                                    'paths': ['services/orders/create.py']}).json()
            client.post('/api/modules', json={'name': '退款能力', 'systemId': system['id'], 'paths': ['services/orders/refund.py']})
            env = client.post('/api/environments', json={'name': 'affordance 环境', 'baseUrl': 'http://127.0.0.1:8766',
                                                         'systemId': system['id'], 'secrets': {'token': 'demo-token'}}).json()
            case = client.post('/api/cases', json={
                'title': '创建订单', 'systemId': system['id'], 'moduleId': cap['id'], 'type': 'API', 'automation': 'http', 'priority': 'P1',
                'request': {'method': 'POST', 'url': '/orders', 'headers': {'Authorization': 'Bearer {{token}}'},
                            'body': '{"total": 100}'},
                'assertions': [{'type': 'status', 'expected': 201}]}).json()
            scenario = client.post('/api/scenarios', json={'name': 'affordance 主链路', 'systemId': system['id'],
                                                           'steps': [{'caseId': case['id']}]}).json()
            client.post('/api/changes', json={'title': 'affordance-下单变更', 'modules': [cap['id']],
                                              'diff': 'diff --git a/services/orders/create.py b/services/orders/create.py\n+change'})
            run = client.post('/api/runs', json={'name': 'affordance 验收任务', 'environmentId': env['id'],
                                                 'scenarioIds': [scenario['id']]}).json()
            asyncio.run(execute_run(store, store.claim_run('affordance')))
            detail = client.get(f"/api/runs/{run['id']}").json()
            assert detail['status'] == 'passed', json.dumps(detail.get('results'), ensure_ascii=False)[:600]

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(viewport={'width': 1440, 'height': 1000})
                page.on('pageerror', lambda e: report['pageErrors'].append(str(e)))
                page.on('console', lambda m: report['consoleErrors'].append(m.text) if m.type == 'error' else None)
                page.on('response', lambda r: report['httpErrors'].append({'url': r.url, 'status': r.status})
                        if r.status >= 400 else None)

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

                def style(selector, prop, pseudo=None):
                    return page.eval_on_selector(selector, "(el, [prop, pseudo]) => getComputedStyle(el, pseudo || undefined)[prop]",
                                                 [prop, pseudo])

                goto('/cases')
                expect(page.locator('.cases-table .cell-title').first).to_be_visible()
                ghost = page.get_by_role('button', name='显示更多列')
                probe('ghost_button_has_boundary',
                      ghost.evaluate("el => getComputedStyle(el).backgroundColor") != TRANSPARENT
                      and ghost.evaluate("el => getComputedStyle(el).borderTopColor") != TRANSPARENT)
                probe('table_title_link_uses_link_color', style('.cases-table .cell-title', 'color') == LIGHT_LINK)
                probe('details_summary_reads_as_control',
                      page.locator('.cases-table details.details > summary').first.evaluate("el => getComputedStyle(el).fontWeight") == '500')
                shot('affordance-cases-light.png')

                goto('/runs')
                expect(page.locator('.runs-table .cell-title').first).to_be_visible()
                probe('runs_icon_actions_visible',
                      page.locator('.runs-table .table-actions .btn.ghost').first.evaluate("el => getComputedStyle(el).backgroundColor") == LIGHT_BG2)

                goto('/changes')
                expect(page.locator('.cell-title').first).to_be_visible()
                probe('changes_more_caret',
                      '›' in page.locator('details.row-more > summary').first.evaluate("el => getComputedStyle(el, '::after').content"))

                goto('/')
                expect(page.locator('.workspace-inventory a').first).to_be_visible()
                probe('inventory_links_underlined',
                      style('.workspace-inventory a', 'textDecorationLine') == 'underline')
                expect(page.locator('.coverage-item').first).to_be_visible()
                probe('coverage_hint_action_color', style('.coverage-item .text-sm', 'color') == LIGHT_LINK)
                shot('affordance-overview-light.png')

                goto('/regression')
                page.get_by_role('button', name='下一步').click()
                card = page.locator('.check-card').first
                expect(card).to_be_visible()
                before = card.evaluate("el => getComputedStyle(el).borderTopColor")
                card.hover()
                page.wait_for_function("expected => getComputedStyle(document.querySelector('.check-card')).borderTopColor === expected",
                                       arg=LIGHT_LN3, timeout=3000)
                probe('wizard_check_card_hover_feedback', before != LIGHT_LN3)

                goto(f"/runs/{run['id']}")
                expect(page.locator('.result-row > summary').first).to_be_visible()
                probe('run_result_chevron_readable',
                      page.locator('.result-row > summary').first.evaluate("el => getComputedStyle(el, '::before').color") == LIGHT_TX2)
                stat = page.locator('.summary-stats > div').first
                stat.hover()
                probe('run_summary_no_hover_lift', stat.evaluate("el => getComputedStyle(el).transform") == 'none')
                shot('affordance-rundetail-light.png')

                page.evaluate("localStorage.setItem('radar-theme', 'dark')")
                goto('/cases')
                expect(page.locator('.cases-table .cell-title').first).to_be_visible()
                probe('dark_title_link_color', style('.cases-table .cell-title', 'color') == DARK_LINK)
                probe('dark_ghost_has_boundary',
                      page.get_by_role('button', name='显示更多列').evaluate("el => getComputedStyle(el).backgroundColor") != TRANSPARENT)
                shot('affordance-cases-dark.png')
                page.evaluate("localStorage.setItem('radar-theme', 'light')")
                browser.close()

    probe('no_console_errors', not report['consoleErrors'])
    probe('no_page_errors', not report['pageErrors'])
    probe('no_http_errors', not report['httpErrors'])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"affordance probes: {sum(report['probes'].values())}/{len(report['probes'])} pass -> {args.output}")


if __name__ == '__main__':
    main()