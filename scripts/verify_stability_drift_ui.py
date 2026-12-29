#!/usr/bin/env python3
"""flaky 判定契约漂移降权（隔离验收）：临时工作区种 2 条用例 × 5 次已完成执行——
「契约漂移」用例的失败全带 contractHint（翻转应降权、不判 flaky），「业务横跳」用例失败不带诊断（仍判 flaky）。
前端取自常驻服务、API 全部转发到隔离 TestClient，不触碰 8767 的真实数据。
覆盖：稳定性 API 降权口径（limit/days 双模式）、列表 flaky 徽标只挂业务横跳、右栏摘要降权说明、
统计窗口切换后说明保留、深色与 390 窄屏抽屉一致性。"""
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

DRIFT_HINT = '目标服务返回「链路追踪未启用」的降级契约（HTTP 503 / code 50301）：此失败是环境契约问题而非业务回归。'


def _ago(hours):
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()


def _result(case_id, title, status, drift=False):
    result = {'id': 'r-%s-%s' % (case_id, status), 'caseId': case_id, 'name': title,
              'status': status, 'durationMs': 12, 'assertions': [], 'logs': []}
    if drift:
        result['contractHint'] = DRIFT_HINT
    return result


def _seed_run(store, identifier, created, results, hours):
    stamp = _ago(hours)
    status = 'failed' if any(r['status'] != 'passed' for r in results) else 'passed'
    run = {'id': identifier, 'name': '任务 ' + identifier, 'status': status, 'environmentId': 'env',
           'createdAt': stamp, 'startedAt': stamp, 'finishedAt': stamp, 'cancelRequested': False,
           'stats': {'total': len(results), 'passed': 0, 'failed': 0, 'blocked': 0},
           'caseIds': [], 'scenarioIds': [], 'snapshot': {}, 'results': results, 'logs': []}
    with store.engine.begin() as conn:
        conn.execute(insert(store.jobs).values(id=identifier, status=status, payload=store._encode(run),
                                               created=created, cancel=0))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8767')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/stability-drift-ui.json')
    args = parser.parse_args()
    expect.set_options(timeout=15000)
    report = {'url': args.url, 'probes': {}, 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': []}
    with tempfile.TemporaryDirectory(prefix='radar-stability-') as directory:
        app = create_app(Config(data_dir=Path(directory), run_worker=False))
        with TestClient(app, base_url=args.url) as client:
            store = app.state.store
            system = client.post('/api/systems', json={'name': '稳定性·交易系统', 'code': 'stability-trade'}).json()
            cap = client.post('/api/modules', json={'name': '链路能力', 'systemId': system['id'],
                                                    'paths': ['services/tracing/query.py']}).json()

            def make_case(title):
                return client.post('/api/cases', json={
                    'title': title, 'systemId': system['id'], 'moduleId': cap['id'], 'type': 'API',
                    'automation': 'http', 'tags': ['smoke'],
                    'request': {'method': 'GET', 'url': '/tracing'},
                    'assertions': [{'type': 'status', 'expected': 200}]}).json()

            drift_case = make_case('查询链路·契约漂移')
            business_case = make_case('库存扣减·业务横跳')
            # 时间从旧到新：漂移用例 p→f(漂移)→p→f(漂移)→p；业务用例 p→f→p→f→p。
            sequence = [('passed', False), ('failed', True), ('passed', False), ('failed', True), ('passed', False)]
            for index, (status, drift) in enumerate(sequence):
                business_status = 'failed' if status == 'failed' else 'passed'
                _seed_run(store, 'sr%d' % index, 1000.0 + index,
                          [_result(drift_case['id'], drift_case['title'], status, drift=drift),
                           _result(business_case['id'], business_case['title'], business_status)],
                          hours=5 - index)

            # API 口径：降权只影响 flips/flaky，原始统计与 recent 不变；无降权不下发 contractFlips。
            payload = client.get('/api/cases/stability').json()
            drift_item = payload['items'][drift_case['id']]
            business_item = payload['items'][business_case['id']]
            assert payload['runsConsidered'] == 5
            assert drift_item['flips'] == 0 and drift_item['flaky'] is False and drift_item['contractFlips'] == 4
            assert drift_item['executions'] == 5 and drift_item['passed'] == 3 and drift_item['passRate'] == 0.6
            assert drift_item['recent'] == ['passed', 'failed', 'passed', 'failed', 'passed']
            assert business_item['flips'] == 4 and business_item['flaky'] is True
            assert 'contractFlips' not in business_item
            window = client.get('/api/cases/stability?days=30').json()
            assert window['windowDays'] == 30 and window['runsConsidered'] == 5
            assert window['items'][drift_case['id']]['contractFlips'] == 4
            assert window['items'][drift_case['id']]['flips'] == 0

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

                probe('api_drift_downweighted_not_flaky')
                probe('api_business_flaky_without_contract_key')
                probe('api_days_window_downweights')

                goto('/cases')
                drift_row = page.locator('tbody tr', has_text='查询链路·契约漂移')
                business_row = page.locator('tbody tr', has_text='库存扣减·业务横跳')
                expect(drift_row).to_have_count(1)
                expect(business_row).to_have_count(1)
                probe('list_drift_row_no_flaky_tag',
                      drift_row.get_by_text('不稳定 · 失败先复跑', exact=True).count() == 0)
                expect(business_row.get_by_text('不稳定 · 失败先复跑', exact=True)).to_be_visible()
                probe('list_business_row_flaky_tag')

                # 选中漂移用例：右栏摘要说明降权，且不再误报 flaky。
                drift_row.click()
                side = page.locator('aside.md-side')
                expect(side).to_contain_text('执行稳定性')
                expect(side).to_contain_text('通过/失败切换 0 次')
                expect(side).to_contain_text('另有 4 次通过/失败切换由环境契约切换解释')
                expect(side).to_contain_text('已降权不计入切换次数与 flaky 判定')
                probe('side_drift_downweight_note', '疑似不稳定' not in side.inner_text())
                shot('stability-drift-side-1440-light.png')

                # 切到近 30 天时间窗：降权口径一致，说明保留。
                window_select = page.get_by_role('combobox', name='统计窗口', exact=True)
                window_select.select_option('30d')
                expect(side).to_contain_text('已降权不计入切换次数与 flaky 判定')
                probe('window_30d_keeps_downweight_note')
                shot('stability-drift-30d-1440-light.png')
                window_select.select_option('recent')

                # 业务横跳用例：仍判 flaky，摘要给复跑指引，无降权说明。
                business_row.click()
                expect(side).to_contain_text('通过/失败切换 4 次')
                expect(side).to_contain_text('疑似不稳定（flaky）用例')
                probe('side_business_flaky_guidance', '已降权' not in side.inner_text())
                shot('stability-drift-business-1440-light.png')
                page.keyboard.press('Escape')
                probe('esc_clears_selection', 'sel=' not in page.url)

                # 深色一致性：无横向溢出，降权说明仍可见。
                page.add_init_script('localStorage.setItem("radar-theme", "dark")')
                goto('/cases')
                page.locator('tbody tr', has_text='查询链路·契约漂移').click()
                probe('dark_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                expect(page.locator('aside.md-side')).to_contain_text('已降权不计入切换次数与 flaky 判定')
                probe('dark_downweight_note_visible')
                shot('stability-drift-side-1440-dark.png')

                # 390 窄屏：抽屉里同样给降权说明，Esc 收起。
                page.set_viewport_size({'width': 390, 'height': 844})
                page.add_init_script('localStorage.setItem("radar-theme", "light")')
                goto('/cases')
                probe('mobile_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                page.locator('tbody tr', has_text='查询链路·契约漂移').click()
                drawer = page.locator('aside.md-drawer')
                expect(drawer).to_be_visible()
                expect(drawer).to_contain_text('已降权不计入切换次数与 flaky 判定')
                shot('stability-drift-390-light.png')
                page.keyboard.press('Escape')
                expect(drawer).not_to_be_visible()
                probe('mobile_drawer_note_and_esc', 'sel=' not in page.url)
                browser.close()
    report['ok'] = (all(report['probes'].values()) and not report['pageErrors']
                    and not report['consoleErrors'] and not report['httpErrors'])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print('STABILITY_DRIFT_UI', 'PASS' if report['ok'] else 'FAIL',
          f"probes={len(report['probes'])} consoleErrors={len(report['consoleErrors'])}", flush=True)
    if not report['ok']:
        print(json.dumps({k: report[k] for k in ('consoleErrors', 'pageErrors', 'httpErrors')}, ensure_ascii=False)[:800],
              flush=True)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())