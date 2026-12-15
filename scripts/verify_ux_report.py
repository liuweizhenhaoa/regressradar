#!/usr/bin/env python3
"""Verify the UX-report fix round in an isolated workspace: stale-analysis hints, runs list efficiency,
cases last-run/bulk actions, badge icons, Impact action entry, and search keyboard navigation."""
import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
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


def _seed_run(store, identifier, status, finished_at, results, env_id='env'):
    run = {'id': identifier, 'name': identifier, 'status': status, 'environmentId': env_id,
           'createdAt': finished_at or _ago(), 'startedAt': finished_at or _ago(), 'finishedAt': finished_at,
           'cancelRequested': False, 'stats': {'total': len(results), 'passed': 0, 'failed': 0, 'blocked': 0},
           'caseIds': [], 'scenarioIds': [], 'snapshot': {}, 'results': results, 'logs': []}
    with store.engine.begin() as conn:
        conn.execute(insert(store.jobs).values(id=identifier, status=status, payload=store._encode(run),
                                               created=1000.0, cancel=0))


def _result(case_id, status):
    return {'id': 'r-' + case_id + '-' + status, 'caseId': case_id, 'name': case_id, 'status': status, 'assertions': []}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8767')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/ux-report-ui.json')
    args = parser.parse_args()
    expect.set_options(timeout=15000)
    report = {'url': args.url, 'probes': {}, 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': []}
    with tempfile.TemporaryDirectory(prefix='radar-ux-report-') as directory:
        with TestClient(create_app(Config(data_dir=Path(directory), run_worker=False)), base_url=args.url) as client:
            store = client.app.state.store
            system = client.post('/api/systems', json={'name': '体验·交易系统', 'code': 'ux-trade'}).json()
            cap = client.post('/api/modules', json={'name': '下单能力', 'systemId': system['id']}).json()
            env = client.post('/api/environments', json={'name': 'ux-环境', 'baseUrl': 'http://127.0.0.1:8766',
                                                         'systemId': system['id']}).json()

            def case(title, module_id=None):
                payload = {'title': title, 'systemId': system['id'], 'type': 'API', 'automation': 'http',
                           'request': {'method': 'GET', 'url': '/health'}, 'assertions': [{'type': 'status', 'expected': 200}]}
                if module_id:
                    payload['moduleId'] = module_id
                return client.post('/api/cases', json=payload).json()

            case_a = case('ux-下单成功', cap['id'])
            case_b = case('ux-下单失败', cap['id'])
            case_free = case('ux-游离用例')
            client.post('/api/scenarios', json={'name': 'ux-主链路', 'systemId': system['id'],
                                                'steps': [{'caseId': case_b['id']}]})
            _seed_run(store, 'ux-通过任务', 'passed', _ago(days=2), [_result(case_a['id'], 'passed')], env['id'])
            _seed_run(store, 'ux-失败任务', 'failed', _ago(days=1),
                      [_result(case_a['id'], 'failed'), _result(case_b['id'], 'failed')], env['id'])
            _seed_run(store, 'ux-最新异常', 'failed', _ago(hours=3), [_result(case_a['id'], 'error')], env['id'])
            _seed_run(store, 'ux-已取消', 'cancelled', _ago(hours=1), [_result(case_a['id'], 'passed')], env['id'])
            _seed_run(store, 'ux-进行中', 'running', None, [], env['id'])
            for i in range(25):
                _seed_run(store, f'ux-历史-{i:02d}', 'passed', _ago(days=3, hours=i),
                          [_result(case_a['id'], 'passed')], env['id'])

            change_stale = client.post('/api/changes', json={'title': 'ux-过期变更', 'diff': 'diff --git a/order.py b/order.py',
                                                             'modules': [cap['id']]}).json()
            client.post('/api/analyze', json={'changeId': change_stale['id']})
            client.put(f"/api/changes/{change_stale['id']}", json={'title': 'ux-过期变更', 'diff': 'diff --git a/order.py b/order.py\n+new line',
                                                                   'modules': [cap['id']]})
            assert client.get(f"/api/changes/{change_stale['id']}/analysis").json()['stale'] is True
            change_fresh = client.post('/api/changes', json={'title': 'ux-新鲜变更', 'diff': 'diff --git a/order.py b/order.py',
                                                             'modules': [cap['id']]}).json()
            client.post('/api/analyze', json={'changeId': change_fresh['id']})
            assert client.get(f"/api/changes/{change_fresh['id']}/analysis").json()['stale'] is False

            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(viewport={'width': 1440, 'height': 1000})
                page.on('pageerror', lambda e: report['pageErrors'].append(str(e)))
                def on_console(m):
                    if m.type != 'error':
                        return
                    if '409' in m.text and '/api/cases/' in (m.location or {}).get('url', ''):
                        return  # expected: referenced case survives bulk delete
                    report['consoleErrors'].append(m.text)

                page.on('console', on_console)

                def on_response(r):
                    if r.status < 400:
                        return
                    if r.status == 409 and r.request.method == 'DELETE' and '/api/cases/' in r.url:
                        return  # expected: referenced case survives bulk delete
                    report['httpErrors'].append({'url': r.url, 'status': r.status})

                page.on('response', on_response)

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

                # A1 过期分析：变更详情 CTA 降级 + 向导提示，不自动选入
                goto(f"/changes/{change_stale['id']}")
                cta = page.locator('main').get_by_role('link', name='发起回归')
                expect(cta).to_be_visible()
                probe('stale_cta_demoted_with_title', 'primary' not in (cta.get_attribute('class') or '')
                      and '分析已过期' in (cta.get_attribute('title') or ''))
                goto(f"/regression?change={change_stale['id']}")
                expect(page.get_by_text('该变更已有历史分析', exact=False)).to_be_visible()
                shot('ux-report-wizard-stale.png')
                page.get_by_role('button', name='下一步').click()
                expect(page.get_by_text('请先分析所选变更', exact=False)).to_be_visible()
                probe('stale_cache_not_auto_adopted', True)

                # A2 新鲜分析仍自动采纳
                goto(f"/regression?change={change_fresh['id']}")
                expect(page.get_by_text('该变更已有历史分析', exact=False)).to_have_count(0)
                page.get_by_role('button', name='下一步').click()
                expect(page.locator('.check-card', has_text='ux-下单成功').first.locator('input[type=checkbox]')).to_be_checked()
                probe('fresh_analysis_still_adopts', True)

                # B1 执行记录：状态快捷筛选
                goto('/runs')
                chips = page.get_by_role('group', name='状态快捷筛选')
                chips.get_by_role('button', name='仅看失败').click()
                expect(page).to_have_url(re.compile(r'status=failed'))
                expect(page.locator('.runs-table tbody tr')).to_have_count(2)
                chips.get_by_role('button', name='仅看失败').click()
                expect(page).to_have_url(re.compile(r'^((?!status=).)*$'))
                chips.get_by_role('button', name='进行中').click()
                expect(page.locator('.runs-table tbody tr')).to_have_count(1)
                expect(page.locator('.runs-table tbody tr').first).to_contain_text('ux-进行中')
                probe('runs_quick_status_chips', True)
                chips.get_by_role('button', name='进行中').click()

                # B2 失败行底色 + 徽标图标
                bad_row = page.locator('.runs-table tbody tr', has_text='ux-失败任务').first
                expect(bad_row).to_have_class(re.compile(r'row-bad'))
                ok_row = page.locator('.runs-table tbody tr', has_text='ux-通过任务').first
                probe('failed_rows_tinted_passed_not', 'row-bad' not in (ok_row.get_attribute('class') or ''))
                probe('status_badges_have_icons', page.locator('.runs-table .badge svg').count() >= 5)

                # B3 行内操作：重跑弹层 + 报告/取消可用性
                bad_row.get_by_role('button', name='按最新配置重跑 ux-失败任务').click()
                dialog = page.get_by_role('dialog')
                expect(dialog).to_contain_text('快速执行 · 一步发起')
                expect(dialog.get_by_label('任务名称')).to_have_value('ux-失败任务 · 重跑')
                expect(dialog.get_by_label('执行环境')).to_have_value(env['id'])
                probe('inline_rerun_opens_prefilled_quickrun', True)
                # A3 快速执行配置透明
                expect(dialog.get_by_text('沿用上次执行配置：并行', exact=False)).to_be_visible()
                probe('quickrun_prefs_transparent', '重试' in dialog.inner_text())
                dialog.get_by_role('button', name='取消', exact=True).click()
                expect(dialog).to_have_count(0)
                active_row = page.locator('.runs-table tbody tr', has_text='ux-进行中').first
                expect(active_row.get_by_role('button', name='下载报告 ux-进行中')).to_be_disabled()
                expect(active_row.get_by_role('button', name='取消 ux-进行中')).to_be_visible()
                expect(bad_row.get_by_role('button', name='下载报告 ux-失败任务')).to_be_enabled()
                probe('report_and_cancel_availability', True)
                shot('ux-report-runs.png')

                # B4 分页：每页条数 + 跳至页
                expect(page.locator('.runs-table tbody tr')).to_have_count(20)
                page.get_by_label('每页条数').select_option(label='50 条 / 页')
                expect(page).to_have_url(re.compile(r'size=50'))
                expect(page.locator('.runs-table tbody tr')).to_have_count(30)
                page.get_by_label('每页条数').select_option(label='20 条 / 页')
                expect(page.locator('.runs-table tbody tr')).to_have_count(20)
                page.get_by_label('跳至页').select_option(label='第 2 页')
                expect(page).to_have_url(re.compile(r'page=2'))
                expect(page.locator('.runs-table tbody tr')).to_have_count(10)
                probe('runs_page_size_and_jump', True)

                # B5 默认不自动展开；失败定位入口只出现在有失败的详情
                goto('/runs/ux-通过任务')
                expect(page.get_by_role('button', name='定位首个失败', exact=True)).to_have_count(0)
                expect(page.locator('.result-row[open]')).to_have_count(0)
                goto('/runs/ux-失败任务')
                expect(page.locator('.result-row[open]')).to_have_count(0)
                expect(page.get_by_text('失败项已自动展开', exact=False)).to_have_count(0)
                page.get_by_role('button', name='定位首个失败', exact=True).click()
                expect(page.locator('.result-row[open]').first).to_be_visible()
                probe('failure_locator_only_with_failures', True)

                # C1 用例库：最近执行列（次要列默认收起，先展开）
                # 列表里的最近执行已改为「执行记录 + 右栏选中」深链，不再跳整页详情。
                goto('/cases')
                page.get_by_role('button', name='显示更多列', exact=True).click()
                row_a = page.locator('.cases-table tbody tr', has_text='ux-下单成功').first
                last_link = row_a.locator('a[href$="/runs?sel=ux-最新异常"]')
                expect(last_link).to_be_visible()
                expect(last_link).to_contain_text('错误')
                row_b = page.locator('.cases-table tbody tr', has_text='ux-下单失败').first
                expect(row_b.locator('a[href$="/runs?sel=ux-失败任务"]')).to_contain_text('失败')
                row_free = page.locator('.cases-table tbody tr', has_text='ux-游离用例').first
                expect(row_free).to_contain_text('未执行')
                probe('cases_last_run_column', True)

                # C2 批量选择 + 批量执行弹层
                page.get_by_label('全选筛选结果').check()
                expect(page.get_by_text('3 个已选', exact=False)).to_be_visible()
                page.get_by_role('button', name='批量执行').click()
                bulk_dialog = page.get_by_role('dialog')
                expect(bulk_dialog.get_by_label('任务名称')).to_have_value('批量执行 · 3 个用例')
                bulk_dialog.get_by_role('button', name='取消', exact=True).click()
                probe('bulk_select_and_quickrun', True)
                page.get_by_role('button', name='清除选择').click()

                # C3 批量删除：被引用用例保留
                page.get_by_label('选择用例 ux-下单失败').check()
                page.get_by_label('选择用例 ux-游离用例').check()
                page.get_by_role('button', name='批量删除').click()
                delete_dialog = page.get_by_role('dialog')
                expect(delete_dialog).to_contain_text('将永久删除所选 2 个用例')
                delete_dialog.get_by_role('button', name='确认删除').click()
                expect(page.get_by_text('已删除 1 个用例，1 个因被引用保留', exact=False)).to_be_visible()
                expect(page.locator('.cases-table tbody tr', has_text='ux-游离用例')).to_have_count(0)
                expect(page.locator('.cases-table tbody tr', has_text='ux-下单失败')).to_have_count(1)
                probe('bulk_delete_keeps_referenced_cases', True)
                shot('ux-report-cases.png')

                # D1 影响关系：带用例发起回归深链
                goto(f"/impact?module={cap['id']}")
                impact_cta = page.get_by_role('link', name='带这些用例发起回归')
                expect(impact_cta).to_be_visible()
                shot('ux-report-impact.png')
                impact_cta.click()
                expect(page).to_have_url(args.url + '/regression')
                expect(page.locator('.check-card', has_text='ux-下单成功').first.locator('input[type=checkbox]')).to_be_checked()
                expect(page.locator('.check-card', has_text='ux-下单失败').first.locator('input[type=checkbox]')).to_be_checked()
                probe('impact_cta_preselects_capability_cases', True)

                # D2 顶栏搜索键盘导航
                goto('/')
                page.keyboard.press('Meta+k')
                search = page.get_by_label('搜索能力、用例、场景、历史任务、变更')
                expect(search).to_be_focused()
                search.fill('ux-下单')
                pop = page.locator('.search-pop')
                expect(pop).to_be_visible()
                page.keyboard.press('ArrowDown')
                expect(pop.locator('.search-hit.active')).to_have_count(1)
                first_title = pop.locator('.search-hit.active .search-hit-title').inner_text()
                assert first_title in ('ux-下单成功', 'ux-下单失败'), first_title
                page.keyboard.press('ArrowUp')
                last_title = pop.locator('.search-hit.active .search-hit-title').inner_text()
                assert last_title in ('ux-下单成功', 'ux-下单失败') and last_title != first_title, last_title
                page.keyboard.press('ArrowDown')
                expect(pop.locator('.search-hit.active .search-hit-title')).to_have_text(first_title)
                shot('ux-report-search.png')
                page.keyboard.press('Enter')
                first_id = case_a['id'] if first_title == 'ux-下单成功' else case_b['id']
                expect(page).to_have_url(re.compile(r'/cases/' + first_id))
                probe('search_arrow_enter_navigation', True)

                # 移动端无横向溢出
                page.set_viewport_size({'width': 390, 'height': 844})
                goto('/runs')
                expect(page.locator('.runs-table tbody tr').first).to_be_visible()
                probe('mobile_runs_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                goto('/cases')
                expect(page.locator('.cases-table tbody tr').first).to_be_visible()
                probe('mobile_cases_no_overflow', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
                shot('ux-report-mobile.png')
                browser.close()
    report['ok'] = all(report['probes'].values()) and not report['pageErrors'] and not report['consoleErrors'] and not report['httpErrors']
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print('UX_REPORT', 'PASS' if report['ok'] else 'FAIL', flush=True)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())