#!/usr/bin/env python3
"""本轮迭代隔离验收：过期未校准提醒 / 校准记录回看 / 失败摘要人话化 + 一键复现命令 / 存为用例草稿 /
覆盖看板质量趋势与不稳定用例榜。前端取自常驻服务（8767），API 全部转发到隔离 TestClient，不触碰真实数据。"""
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


def _ago(**delta):
    return (datetime.now(timezone.utc) - timedelta(**delta)).isoformat()


def _seed_run(store, identifier, finished_at, results, created=1000.0):
    run = {'id': identifier, 'name': '任务 ' + identifier, 'status': 'failed', 'environmentId': 'env-1',
           'batchNo': None, 'changeId': None, 'createdAt': finished_at, 'startedAt': finished_at,
           'finishedAt': finished_at, 'cancelRequested': False,
           'stats': {'total': len(results), 'passed': sum(1 for r in results if r['status'] == 'passed'),
                     'failed': sum(1 for r in results if r['status'] != 'passed'), 'blocked': 0, 'skipped': 0},
           'caseIds': [r['caseId'] for r in results], 'scenarioIds': [], 'snapshot': {}, 'results': results, 'logs': []}
    with store.engine.begin() as conn:
        conn.execute(insert(store.jobs).values(id=identifier, status='failed', payload=store._encode(run),
                                               created=created, cancel=0))
    return run


def _result(case, status, assertions=None, response=None, request=None):
    result = {'id': 'r-' + case['id'], 'caseId': case['id'], 'name': case['title'], 'status': status,
              'durationMs': 12, 'assertions': assertions or [], 'logs': []}
    if response:
        result['response'] = response
    if request:
        result['request'] = request
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8767')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/iteration-ui.json')
    args = parser.parse_args()
    expect.set_options(timeout=15000)
    report = {'url': args.url, 'probes': {}, 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': []}
    with tempfile.TemporaryDirectory(prefix='radar-iteration-') as directory:
        app = create_app(Config(data_dir=Path(directory), run_worker=False))
        with TestClient(app, base_url=args.url) as client:
            store = app.state.store
            system = client.post('/api/systems', json={'name': '迭代·交易系统', 'code': 'iteration-trade'}).json()
            cap = client.post('/api/modules', json={'name': '下单能力', 'systemId': system['id'],
                                                    'paths': ['services/orders/create.py']}).json()

            def make_case(title, **overrides):
                payload = {'title': title, 'systemId': system['id'], 'moduleId': cap['id'], 'type': 'API',
                           'automation': 'http', 'request': {'method': 'GET', 'url': '/orders'},
                           'assertions': [{'type': 'status', 'expected': 200}]}
                payload.update(overrides)
                response = client.post('/api/cases', json=payload)
                assert response.status_code == 200, response.text
                return response.json()

            old_skeleton = make_case('历史骨架用例', tags=['断言待校验'], owner='张三')
            store.put('cases', {**old_skeleton, 'createdAt': _ago(days=30)})
            failing = make_case('创建订单', assertions=[
                {'type': 'status', 'expected': 200},
                {'type': 'json', 'path': 'data.amount', 'op': 'type', 'expected': 'integer'},
            ])
            passing = make_case('查询订单')
            flaky = make_case('退款')

            _seed_run(store, 'iter-r1', _ago(days=2), [
                _result(passing, 'passed', [{'name': 'status', 'passed': True, 'expected': 200, 'actual': 200}]),
                _result(failing, 'failed',
                        [{'name': 'status', 'passed': True, 'expected': 200, 'actual': 200},
                         {'name': 'json类型: data.amount', 'passed': False, 'expected': 'integer', 'actual': '12',
                          'error': "期望字段 data.amount 类型为 integer（整数），实际为 string（'12'）"}],
                        response={'status': 200, 'body': '{"code":0,"data":{"amount":"12"}}'},
                        request={'method': 'POST', 'url': 'http://target/orders', 'headers': {}, 'body': '{}'}),
                _result(flaky, 'failed', [{'name': 'status', 'passed': False, 'expected': 200, 'actual': 500,
                                           'error': '期望 200，实际 500'}]),
            ])
            _seed_run(store, 'iter-r2', _ago(days=1), [
                _result(passing, 'passed', [{'name': 'status', 'passed': True, 'expected': 200, 'actual': 200}]),
                _result(flaky, 'passed', [{'name': 'status', 'passed': True, 'expected': 200, 'actual': 200}]),
            ], created=2000.0)
            _seed_run(store, 'iter-r3', _ago(hours=1), [
                _result(passing, 'passed', [{'name': 'status', 'passed': True, 'expected': 200, 'actual': 200}]),
                _result(flaky, 'failed', [{'name': 'status', 'passed': False, 'expected': 200, 'actual': 500,
                                           'error': '期望 200，实际 500'}]),
            ], created=3000.0)
            batch = client.post('/api/calibration-batches', json={'actor': '本机用户', 'items': [{
                'caseId': old_skeleton['id'], 'title': old_skeleton['title'], 'runId': 'iter-r1',
                'before': {'assertions': [{'type': 'status', 'expected': 200},
                                          {'type': 'contains', 'expected': 'id'}], 'tags': ['断言待校验']},
                'after': {'assertions': [{'type': 'status', 'expected': 200, 'op': 'eq', 'source': 'run:iter-r1'},
                                         {'type': 'json', 'path': 'code', 'expected': 0, 'op': 'eq', 'source': 'run:iter-r1'}],
                          'tags': []}}]}).json()
            assert batch['status'] == 'active'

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

                # 1) 用例页：过期未校准提醒、责任人、校准记录回看。
                goto('/cases')
                expect(page.get_by_text('有 1 条骨架用例超过 14 天未校准（最久 30 天）', exact=False)).to_be_visible()
                expect(page.get_by_text('历史骨架用例（张三 · 30 天）', exact=False)).to_be_visible()
                probe('cases_overdue_reminder_with_owner')
                page.get_by_role('button', name='筛选待校准用例', exact=True).click()
                expect(page).to_have_url(args.url + '/cases?calibration=pending')
                expect(page.get_by_text('只看待校准 · 命中 1 个骨架用例', exact=True)).to_be_visible()
                probe('overdue_reminder_filters_pending')
                page.get_by_role('button', name='校准记录（1）', exact=True).click()
                dialog = page.get_by_role('dialog')
                expect(dialog.locator('h2')).to_have_text('校准记录')
                expect(dialog.get_by_text('已生效', exact=True)).to_be_visible()
                expect(dialog.get_by_text('1 条用例 · 本机用户', exact=False)).to_be_visible()
                expect(dialog.get_by_text('断言：新增 1 条 · 移除 1 条 · 保留 1 条', exact=False)).to_be_visible()
                expect(dialog.get_by_text('+ json code = 0', exact=True)).to_be_visible()
                expect(dialog.get_by_text('- contains = "id"', exact=True)).to_be_visible()
                expect(dialog.get_by_text('摘除标签 断言待校验', exact=False)).to_be_visible()
                probe('calibration_history_modal_shows_before_after')
                shot('iteration-calibration-history-1440-light.png')
                dialog.get_by_role('button', name='关闭', exact=True).click()
                expect(dialog).to_have_count(0)

                # 2) 覆盖看板：质量趋势（通过率 + 校准进度）与不稳定用例榜。
                goto('/coverage')
                expect(page.get_by_text('通过率（按执行项）：', exact=False).first).to_be_visible()
                expect(page.get_by_text('57%', exact=True).first).to_be_visible()
                expect(page.get_by_text('通过 4 / 执行项 7', exact=False)).to_be_visible()
                expect(page.get_by_text('已校准 3 / 4 条用例（75%），待校准 1 条', exact=False)).to_be_visible()
                expect(page.get_by_text('窗口内批量校准累计 1 条', exact=False)).to_be_visible()
                probe('coverage_trend_pass_rate_and_calibration')
                board = page.locator('.panel', has_text='不稳定用例榜')
                expect(board.get_by_role('link', name='退款')).to_be_visible()
                expect(board.get_by_text('不稳定 · 失败先复跑', exact=True)).to_be_visible()
                expect(board.get_by_text('2 次', exact=True)).to_be_visible()
                probe('coverage_flaky_leaderboard')
                shot('iteration-coverage-trends-1440-light.png')

                # 3) 运行详情：人话失败摘要、复现命令、按失败样本存为用例草稿。
                goto('/runs/iter-r1')
                expect(page.get_by_role('heading', name='失败分流 · 2')).to_be_visible()
                page.locator('#triage-business summary').click()
                expect(page.get_by_text('字段 data.amount 类型不符：期望整数，实际字符串（12）', exact=True).first).to_be_visible()
                expect(page.get_by_role('button', name='复制复现命令', exact=True)).to_have_count(2)
                expect(page.get_by_role('button', name='存为用例草稿', exact=True)).to_have_count(2)
                probe('run_detail_plain_summary_and_repro_command')
                shot('iteration-run-triage-plain-1440-light.png')
                row = page.locator('details.result-row', has_text='创建订单').first
                row.locator('summary').click()
                expect(row.get_by_text('失败摘要：', exact=False).first).to_be_visible()
                expect(row.get_by_text('字段 data.amount 类型不符', exact=False).first).to_be_visible()
                probe('result_row_plain_failure_summary')
                before = len(client.get('/api/cases').json())
                page.locator('#triage-business').get_by_role('button', name='存为用例草稿', exact=True).first.click()
                page.wait_for_timeout(800)
                cases = client.get('/api/cases').json()
                drafts = [c for c in cases if c.get('title') == '创建订单 · 失败样本草稿']
                assert len(cases) == before + 1 and len(drafts) == 1
                draft = drafts[0]
                assert '历史失败样本' in draft['tags'] and '断言待校验' in draft['tags']
                ops = {(a.get('op'), a.get('path')) for a in draft['assertions']}
                assert ('exists', 'data.amount') in ops and ('type', 'data.amount') in ops
                assert all(a.get('source') == 'run:iter-r1' for a in draft['assertions'])
                probe('draft_case_from_failure_created_and_tagged_skeleton')
                expect(page.get_by_text('已生成用例草稿「创建订单 · 失败样本草稿」', exact=False).first).to_be_visible()

                # 4) 390 窄屏：用例页提醒与校准记录弹窗可用、无溢出。
                page.set_viewport_size({'width': 390, 'height': 844})
                goto('/cases')
                probe('mobile_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                expect(page.get_by_text('有 1 条骨架用例超过 14 天未校准', exact=False)).to_be_visible()
                page.get_by_role('button', name='校准记录（1）', exact=True).click()
                dialog = page.get_by_role('dialog')
                expect(dialog.locator('h2')).to_have_text('校准记录')
                shot('iteration-calibration-history-390-light.png')
                dialog.get_by_role('button', name='关闭', exact=True).click()
                probe('mobile_calibration_history_usable')
                browser.close()
    report['ok'] = (all(report['probes'].values()) and not report['pageErrors']
                    and not report['consoleErrors'] and not report['httpErrors'])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print('ITERATION_UI', 'PASS' if report['ok'] else 'FAIL',
          f"probes={len(report['probes'])} consoleErrors={len(report['consoleErrors'])}", flush=True)
    if not report['ok']:
        print(json.dumps({k: report[k] for k in ('consoleErrors', 'pageErrors', 'httpErrors')}, ensure_ascii=False)[:1200],
              flush=True)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
