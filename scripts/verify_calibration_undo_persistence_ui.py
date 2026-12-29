#!/usr/bin/env python3
"""批量校准撤销持久化（隔离验收）：临时工作区种 3 条骨架用例（2 条有带响应执行）+ 1 条已校准用例，
前端取自常驻服务、API 全部转发到隔离 TestClient，不触碰 8767 的真实数据。
覆盖：应用后记录落库（before/after/来源 run/操作人）、刷新页面后撤销入口仍在、明细展开、
刷新后一键撤销恢复原样、冲突跳过（校准后被改 / 用例已删）不覆盖他人改动、
只允许撤销最近一次（更早记录 409）、保留最近 20 条、深色与 390 窄屏一致性。"""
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
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/calibration-undo-persistence-ui.json')
    args = parser.parse_args()
    expect.set_options(timeout=15000)
    report = {'url': args.url, 'probes': {}, 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': []}
    with tempfile.TemporaryDirectory(prefix='radar-undo-persistence-') as directory:
        app = create_app(Config(data_dir=Path(directory), run_worker=False))
        with TestClient(app, base_url=args.url) as client:
            store = app.state.store
            system = client.post('/api/systems', json={'name': '校准·交易系统', 'code': 'undo-persistence-trade'}).json()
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
            make_case('退款·骨架', ['断言待校验'])
            make_case('登录·已校准', ['smoke'])
            _seed_run(store, 'br1', 1000.0, [_response_result(case_a['id'], case_a['title'])], hours=2)
            _seed_run(store, 'br2', 2000.0, [_response_result(case_b['id'], case_b['title'])], hours=1)
            originals = {c['id']: client.get('/api/cases/' + c['id']).json() for c in (case_a, case_b)}

            def api_case(identifier):
                return client.get('/api/cases/' + identifier).json()

            def batches():
                return client.get('/api/calibration-batches').json()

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

                def reload():
                    page.reload(wait_until='networkidle')
                    page.wait_for_timeout(250)

                def probe(name, condition=True):
                    report['probes'][name] = bool(condition)
                    assert condition, name
                    print('PASS:', name, flush=True)

                def banner():
                    return page.get_by_label('用例操作反馈')

                def apply_via_ui():
                    page.get_by_role('button', name='批量校准（3）', exact=True).click()
                    dialog = page.get_by_role('dialog')
                    expect(dialog.get_by_role('button', name='应用选中（2）', exact=True)).to_be_enabled()
                    dialog.get_by_role('button', name='应用选中（2）', exact=True).click()
                    expect(dialog).to_have_count(0)

                # 应用：记录落库，before/after 快照与来源 run 完整。
                goto('/cases?calibration=pending')
                apply_via_ui()
                expect(banner().get_by_text('已校准 2 条骨架用例', exact=False)).to_be_visible()
                records = batches()
                assert len(records) == 1 and records[0]['status'] == 'active'
                items = records[0]['items']
                assert items[0]['caseId'] == case_a['id'] and items[0]['runId'] == 'br1'
                assert items[0]['before']['tags'] == ['断言待校验', 'smoke']
                assert items[0]['after']['tags'] == ['smoke']
                assert items[1]['runId'] == 'br2'
                probe('apply_persists_record_with_snapshots')
                expect(banner().get_by_text('最近批量校准：2 条用例', exact=False)).to_be_visible()
                expect(banner().get_by_text('仅最近一次可撤销 · 保留最近 20 条记录', exact=False)).to_be_visible()
                expect(page.get_by_role('button', name='撤销本次校准', exact=True)).to_be_visible()
                probe('persisted_banner_with_boundary_hint')
                shot('calibration-undo-persistence-applied-1440-light.png')

                # 刷新页面：会话汇总消失，但落库的撤销入口仍在。
                reload()
                expect(banner().get_by_text('最近批量校准：2 条用例', exact=False)).to_be_visible()
                expect(page.get_by_role('button', name='撤销本次校准', exact=True)).to_be_visible()
                expect(banner()).not_to_contain_text('已校准 2 条骨架用例')
                probe('undo_entry_survives_reload')
                banner().get_by_text('查看本批校准明细', exact=True).click()
                expect(banner().get_by_text('创建订单·骨架 · 来源任务 br1', exact=False)).to_be_visible()
                expect(banner().get_by_text('查询订单·骨架 · 来源任务 br2', exact=False)).to_be_visible()
                probe('details_show_titles_and_source_run')
                shot('calibration-undo-persistence-reload-1440-light.png')

                # 刷新后一键撤销：断言与标签恢复原样，记录标记已撤销，入口消失。
                page.get_by_role('button', name='撤销本次校准', exact=True).click()
                expect(banner().get_by_text('已撤销本次批量校准，断言与标签恢复原样', exact=False)).to_be_visible()
                for identifier in (case_a['id'], case_b['id']):
                    restored = api_case(identifier)
                    assert restored['assertions'] == originals[identifier]['assertions']
                    assert restored['tags'] == originals[identifier]['tags']
                assert batches()[0]['status'] == 'undone'
                probe('undo_after_reload_restores_originals')
                expect(page.get_by_role('button', name='撤销本次校准', exact=True)).to_have_count(0)
                probe('undo_entry_gone_after_undo')
                shot('calibration-undo-persistence-undone-1440-light.png')

                # 冲突边界：再次应用后，一条被他人改过标签、一条被删除 → 撤销跳过不覆盖。
                apply_via_ui()
                expect(banner().get_by_text('最近批量校准：2 条用例', exact=False)).to_be_visible()
                modified = dict(api_case(case_a['id']), tags=['smoke', '他人改动'])
                modified.pop('id')
                client.put('/api/cases/' + case_a['id'], json=modified)
                assert client.delete('/api/cases/' + case_b['id']).status_code == 200
                reload()
                page.get_by_role('button', name='撤销本次校准', exact=True).click()
                expect(banner().get_by_text('撤销完成：恢复 0 条，2 条跳过（原因见下）', exact=False)).to_be_visible()
                expect(banner().get_by_text('校准后已被修改', exact=False)).to_be_visible()
                expect(banner().get_by_text('用例已删除，无法恢复', exact=False)).to_be_visible()
                probe('conflict_skips_modified_and_deleted')
                assert api_case(case_a['id'])['tags'] == ['smoke', '他人改动']
                probe('conflict_does_not_overwrite_others')
                shot('calibration-undo-persistence-conflict-1440-light.png')

                # 多人边界：他人又做了一次校准 → 只有最近一次可撤销，更早记录 409。
                current = api_case(case_a['id'])
                snapshot = {'assertions': current['assertions'], 'tags': current['tags']}
                newer = client.post('/api/calibration-batches', json={
                    'items': [{'caseId': case_a['id'], 'title': current['title'], 'runId': 'br1',
                               'before': snapshot, 'after': snapshot}], 'actor': '夜间值班'}).json()
                older_undo = client.post('/api/calibration-batches/%s/undo' % batches()[1]['id'])
                assert older_undo.status_code == 409 and '最近一次' in older_undo.json()['detail']
                probe('older_batch_undo_conflicts')
                reload()
                expect(banner().get_by_text('最近批量校准：1 条用例', exact=False)).to_be_visible()
                expect(banner().get_by_text('夜间值班', exact=False)).to_be_visible()
                expect(page.get_by_role('button', name='撤销本次校准', exact=True)).to_be_visible()
                probe('banner_shows_only_latest_batch')

                # 深色一致性：无横向溢出，落库横幅仍在。
                page.add_init_script('localStorage.setItem("radar-theme", "dark")')
                reload()
                probe('dark_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                expect(banner().get_by_text('最近批量校准：1 条用例', exact=False)).to_be_visible()
                shot('calibration-undo-persistence-1440-dark.png')

                # 390 窄屏：无溢出，撤销仍可用（after 与现状一致 → 恢复 1 条）。
                page.set_viewport_size({'width': 390, 'height': 844})
                page.add_init_script('localStorage.setItem("radar-theme", "light")')
                reload()
                probe('mobile_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                page.get_by_role('button', name='撤销本次校准', exact=True).click()
                expect(banner().get_by_text('已撤销本次批量校准，断言与标签恢复原样', exact=False)).to_be_visible()
                assert batches()[0]['id'] == newer['id'] and batches()[0]['status'] == 'undone'
                probe('mobile_undo_restores')
                shot('calibration-undo-persistence-390-light.png')

                # 保留策略：连续落库 22 条 → 只保留最近 20 条。
                for _ in range(22):
                    client.post('/api/calibration-batches', json={
                        'items': [{'caseId': case_a['id'], 'title': current['title'],
                                   'before': snapshot, 'after': snapshot}]})
                assert len(batches()) == 20
                probe('retention_keeps_latest_20')
                browser.close()
    report['ok'] = (all(report['probes'].values()) and not report['pageErrors']
                    and not report['consoleErrors'] and not report['httpErrors'])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print('CALIBRATION_UNDO_PERSISTENCE_UI', 'PASS' if report['ok'] else 'FAIL',
          f"probes={len(report['probes'])} consoleErrors={len(report['consoleErrors'])}", flush=True)
    if not report['ok']:
        print(json.dumps({k: report[k] for k in ('consoleErrors', 'pageErrors', 'httpErrors')}, ensure_ascii=False)[:800],
              flush=True)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())