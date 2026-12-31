#!/usr/bin/env python3
"""骨架用例批量校准闭环（隔离验收）：临时工作区种 3 条骨架用例（2 条有带响应执行、1 条没有）+ 1 条已校准用例，
前端取自常驻服务、API 全部转发到隔离 TestClient，不触碰 8767 的真实数据。
覆盖：校准筛选入口的「批量校准（N）」按钮、弹窗逐条建议与行态（ready/empty）、默认勾选与单项取消、
一键应用后断言带 run 来源标记且只摘骨架标签、常驻汇总与一键撤销恢复原样、Esc 取消不写、深色与 390 窄屏一致性。"""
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


def _ago(hours):
    return (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()


def _seed_run(store, identifier, created, results, hours):
    stamp = _ago(hours)
    run = {'id': identifier, 'name': '任务 ' + identifier, 'status': 'passed', 'environmentId': 'env',
           'createdAt': stamp, 'startedAt': stamp, 'finishedAt': stamp, 'cancelRequested': False,
           'stats': {'total': len(results), 'passed': len(results), 'failed': 0, 'blocked': 0},
           'caseIds': [], 'scenarioIds': [], 'snapshot': {}, 'results': results, 'logs': []}
    with store.engine.begin() as conn:
        conn.execute(insert(store.jobs).values(id=identifier, status='passed', payload=store._encode(run),
                                               created=created, cancel=0))


def _response_result(case_id, title):
    return {'id': 'r-' + case_id, 'caseId': case_id, 'name': title, 'status': 'passed', 'durationMs': 8,
            'assertions': [], 'logs': [],
            'response': {'status': 200, 'body': '{"code":0,"data":{"id":"o1"}}'}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8767')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/batch-calibration-ui.json')
    args = parser.parse_args()
    expect.set_options(timeout=15000)
    report = {'url': args.url, 'probes': {}, 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': []}
    with tempfile.TemporaryDirectory(prefix='radar-batch-calibration-') as directory:
        app = create_app(Config(data_dir=Path(directory), run_worker=False))
        with TestClient(app, base_url=args.url) as client:
            store = app.state.store
            system = client.post('/api/systems', json={'name': '校准·交易系统', 'code': 'batch-calibration-trade'}).json()
            cap = client.post('/api/modules', json={'name': '下单能力', 'systemId': system['id'],
                                                    'paths': ['services/orders/create.py']}).json()

            def make_case(title, tags):
                return client.post('/api/cases', json={
                    'title': title, 'systemId': system['id'], 'moduleId': cap['id'], 'type': 'API',
                    'automation': 'http', 'tags': tags,
                    'request': {'method': 'GET', 'url': '/orders'},
                    'assertions': [{'type': 'status', 'expected': 200}]}).json()

            case_a = make_case('创建订单·骨架', ['断言待校验', 'smoke'])
            case_b = make_case('查询订单·骨架', ['skeleton'])
            case_c = make_case('退款·骨架', ['断言待校验'])
            make_case('登录·已校准', ['smoke'])
            _seed_run(store, 'br1', 1000.0, [_response_result(case_a['id'], case_a['title'])], hours=2)
            _seed_run(store, 'br2', 2000.0, [_response_result(case_b['id'], case_b['title'])], hours=1)
            originals = {c['id']: client.get('/api/cases/' + c['id']).json() for c in (case_a, case_b, case_c)}

            def api_case(identifier):
                return client.get('/api/cases/' + identifier).json()

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(viewport={'width': 1440, 'height': 1000})
                page.on('pageerror', lambda e: report['pageErrors'].append(str(e)))
                # 无带响应执行的用例取建议必然 404（弹窗据此给「先跑一轮」行态），不计为控制台错误。
                page.on('console', lambda m: report['consoleErrors'].append(m.text)
                        if m.type == 'error' and 'assertion-suggestions' not in (m.location.get('url') or '') else None)
                page.on('response', lambda r: report['httpErrors'].append({'url': r.url, 'status': r.status})
                        if r.status >= 400 and '/assertion-suggestions' not in r.url else None)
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

                def rows():
                    return page.locator('tbody tr').count()

                def primary_count():
                    return page.evaluate(
                        "() => [...document.querySelectorAll('.btn.primary, button.primary')]"
                        ".filter(b => b.checkVisibility({checkOpacity:true, checkVisibilityCSS:true})).length")

                # 入口：默认视图与待校准筛选都给「批量校准（N）」，且不改唯一主按钮。
                goto('/cases')
                expect(page.get_by_role('button', name='只看待校准（3）', exact=True)).to_be_visible()
                batch = page.get_by_role('button', name='批量校准（3）', exact=True)
                expect(batch).to_be_visible()
                probe('entry_button_default_view', primary_count() == 1)
                page.get_by_role('button', name='只看待校准（3）', exact=True).click()
                expect(page).to_have_url(args.url + '/cases?calibration=pending')
                probe('entry_button_pending_filter', rows() == 3 and primary_count() == 1)
                shot('batch-calibration-entry-1440-light.png')

                # 弹窗：逐条建议与行态；有建议默认勾选，无执行记录禁用并给指引。
                page.get_by_role('button', name='批量校准（3）', exact=True).click()
                dialog = page.get_by_role('dialog')
                expect(dialog.locator('h2')).to_have_text('批量校准骨架用例')
                expect(dialog).to_contain_text('当前行为而非确认契约')
                expect(dialog.get_by_text('暂无带响应的执行 · 先跑一轮再来校准', exact=True)).to_be_visible()
                expect(dialog.get_by_text('状态码 200 · 业务码 0 · 4 条断言 · 必填字段 1 / 字段类型 1 · 来自「任务 br1」', exact=True)).to_be_visible()
                expect(dialog.get_by_text('json code = 0', exact=True).first).to_be_visible()
                expect(dialog.get_by_text('json data.id 存在', exact=True).first).to_be_visible()
                expect(dialog.get_by_text('json data.id 类型 string', exact=True).first).to_be_visible()
                check_a = dialog.get_by_role('checkbox', name='选择校准 创建订单·骨架')
                check_b = dialog.get_by_role('checkbox', name='选择校准 查询订单·骨架')
                check_c = dialog.get_by_role('checkbox', name='选择校准 退款·骨架')
                expect(check_a).to_be_checked()
                expect(check_b).to_be_checked()
                expect(check_c).to_be_disabled()
                probe('modal_rows_ready_empty_and_default_checks')
                expect(dialog.get_by_role('button', name='应用选中（2）', exact=True)).to_be_enabled()
                modal_primaries = page.evaluate(
                    "() => [...document.querySelectorAll('dialog .btn.primary, dialog button.primary')]"
                    ".filter(b => b.checkVisibility({checkOpacity:true, checkVisibilityCSS:true})).length")
                probe('modal_single_primary', modal_primaries == 1)
                shot('batch-calibration-modal-1440-light.png')

                # 单项确认：取消勾选即从应用范围移除，计数跟随。
                check_b.uncheck()
                expect(dialog.get_by_role('button', name='应用选中（1）', exact=True)).to_be_enabled()
                check_b.check()
                probe('per_item_confirm_updates_count')

                # Esc 取消：不写任何数据。
                page.keyboard.press('Escape')
                expect(dialog).to_have_count(0)
                probe('esc_cancels_without_write',
                      api_case(case_a['id'])['tags'] == originals[case_a['id']]['tags'])

                # 一键应用：断言替换为带来源标记的建议，只摘骨架标签，其余标签保留。
                page.get_by_role('button', name='批量校准（3）', exact=True).click()
                dialog = page.get_by_role('dialog')
                expect(dialog.get_by_role('button', name='应用选中（2）', exact=True)).to_be_enabled()
                dialog.get_by_role('button', name='应用选中（2）', exact=True).click()
                expect(dialog).to_have_count(0)
                expect(page.get_by_label('用例操作反馈').get_by_text('已校准 2 条骨架用例', exact=False)).to_be_visible()
                expect(page.get_by_role('button', name='撤销本次校准', exact=True)).to_be_visible()
                probe('apply_summary_and_undo_entry')
                saved_a, saved_b = api_case(case_a['id']), api_case(case_b['id'])
                assert saved_a['tags'] == ['smoke'] and saved_b['tags'] == []
                assert len(saved_a['assertions']) == 4
                assert all(a.get('source', '').startswith('run:') for a in saved_a['assertions'])
                assert all(a.get('source', '').startswith('run:') for a in saved_b['assertions'])
                assert api_case(case_c['id'])['tags'] == originals[case_c['id']]['tags']
                probe('apply_writes_suggestions_and_strips_only_markers')
                expect(page.get_by_text('只看待校准 · 命中 1 个骨架用例', exact=True)).to_be_visible()
                probe('pending_count_drops', rows() == 1)
                shot('batch-calibration-applied-1440-light.png')

                # 一键撤销：断言与标签恢复原样，待校准计数回升。
                page.get_by_role('button', name='撤销本次校准', exact=True).click()
                expect(page.get_by_text('只看待校准 · 命中 3 个骨架用例', exact=True)).to_be_visible()
                for identifier in (case_a['id'], case_b['id']):
                    restored = api_case(identifier)
                    assert restored['assertions'] == originals[identifier]['assertions']
                    assert restored['tags'] == originals[identifier]['tags']
                probe('undo_restores_assertions_and_tags', rows() == 3)
                shot('batch-calibration-undo-1440-light.png')

                # 深色一致性：无横向溢出，入口仍在，仍只有一个主按钮。
                page.add_init_script('localStorage.setItem("radar-theme", "dark")')
                goto('/cases?calibration=pending')
                probe('dark_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                expect(page.get_by_role('button', name='批量校准（3）', exact=True)).to_be_visible()
                probe('dark_single_primary', primary_count() == 1)
                shot('batch-calibration-entry-1440-dark.png')

                # 390 窄屏：弹窗可用、无溢出，取消不写。
                page.set_viewport_size({'width': 390, 'height': 844})
                page.add_init_script('localStorage.setItem("radar-theme", "light")')
                goto('/cases?calibration=pending')
                probe('mobile_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                page.get_by_role('button', name='批量校准（3）', exact=True).click()
                dialog = page.get_by_role('dialog')
                expect(dialog.locator('h2')).to_have_text('批量校准骨架用例')
                expect(dialog.get_by_text('暂无带响应的执行 · 先跑一轮再来校准', exact=True)).to_be_visible()
                shot('batch-calibration-modal-390-light.png')
                dialog.get_by_role('button', name='取消', exact=True).click()
                expect(dialog).to_have_count(0)
                probe('mobile_cancel_without_write',
                      api_case(case_a['id'])['assertions'] == originals[case_a['id']]['assertions'])
                browser.close()
    report['ok'] = (all(report['probes'].values()) and not report['pageErrors']
                    and not report['consoleErrors'] and not report['httpErrors'])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print('BATCH_CALIBRATION_UI', 'PASS' if report['ok'] else 'FAIL',
          f"probes={len(report['probes'])} consoleErrors={len(report['consoleErrors'])}", flush=True)
    if not report['ok']:
        print(json.dumps({k: report[k] for k in ('consoleErrors', 'pageErrors', 'httpErrors')}, ensure_ascii=False)[:800],
              flush=True)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())