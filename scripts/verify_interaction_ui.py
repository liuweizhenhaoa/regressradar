"""Product-interaction journey: toast feedback, URL list state, smart back, scroll restore, chips, stepper, quick execute."""
import argparse
import json
import re
import pathlib
import time
import urllib.parse
import urllib.request

from playwright.sync_api import expect, sync_playwright

ROOT = pathlib.Path(__file__).resolve().parents[1]


def ensure_failed_fixture(base):
    """共享工作区的历史失败运行可能被清理；缺失时自造一条「验收」失败运行供筛选旅程使用。"""
    def api(method, path, payload=None):
        request = urllib.request.Request(base + path, method=method,
                                         data=json.dumps(payload).encode() if payload is not None else None,
                                         headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode())

    existing = api('GET', '/api/runs?status=failed&q=' + urllib.parse.quote('验收') + '&limit=5&offset=0')
    for item in existing['items']:
        detail = api('GET', '/api/runs/' + item['id'])
        if any(r['status'] == 'failed' for r in detail.get('results', [])):
            return
    state = api('GET', '/api/bootstrap')
    system = state['systems'][0]
    environment = next((e for e in state['environments'] if not e.get('systemId') or e['systemId'] == system['id']),
                       state['environments'][0])
    case = api('POST', '/api/cases', {
        'title': '验收 · 交互筛选夹具故意失败', 'systemId': system['id'], 'type': 'API', 'automation': 'http',
        'request': {'method': 'GET', 'url': 'http://127.0.0.1:8766/health'},
        'assertions': [{'type': 'status', 'expected': 503}]})
    run = api('POST', '/api/runs', {'name': '验收 · 交互筛选夹具 ' + time.strftime('%H:%M:%S'),
                                    'environmentId': environment['id'], 'caseIds': [case['id']]})
    for _ in range(60):
        if api('GET', '/api/runs/' + run['id'])['status'] in ('passed', 'failed', 'error', 'cancelled', 'blocked'):
            return
        time.sleep(1)
    raise AssertionError('交互筛选夹具运行未在 60 秒内结束')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://127.0.0.1:8765')
    parser.add_argument('--output', default='artifacts/interaction-ui.json')
    args = parser.parse_args()
    ensure_failed_fixture(args.url)
    friction = []
    journey = []

    def check(name, ok, detail=''):
        journey.append({'step': name, 'ok': bool(ok), 'detail': detail})
        if not ok:
            friction.append(name + ('：' + detail if detail else ''))

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={'width': 1440, 'height': 900})
        page.on('console', lambda m: friction.append('console error: ' + m.text) if m.type == 'error' else None)
        page.on('response', lambda r: friction.append(f'HTTP {r.status} {r.url}') if r.status >= 400 else None)

        page.goto(args.url + '/cases')
        page.get_by_role('button', name='新建用例').click()
        dialog = page.get_by_role('dialog')
        dialog.get_by_role('textbox', name='用例标题 *').fill('交互验收临时用例')
        dialog.get_by_role('combobox', name='所属系统 *').select_option(index=1)
        dialog.get_by_role('combobox', name='用例类型 *').select_option('MANUAL')
        dialog.get_by_role('button', name='保存', exact=True).click()
        try:
            page.locator('.toast', has_text='用例已保存').first.wait_for(state='visible', timeout=4000)
            check('保存用例后即时 toast 反馈', True)
            page.screenshot(path=str(ROOT / 'artifacts/interaction-toast.png'), full_page=False, animations='disabled')
        except Exception:
            check('保存用例后即时 toast 反馈', False, '未出现 toast')
        temp_row = page.locator('table tbody tr').filter(has=page.get_by_role('link', name='交互验收临时用例', exact=True)).first
        temp_row.locator('summary', has_text='更多操作').click()
        temp_row.get_by_role('button', name='删除 交互验收临时用例', exact=True).click()
        page.get_by_role('dialog').get_by_role('button', name='确认删除').click()
        try:
            page.locator('.toast', has_text='用例已删除').first.wait_for(state='visible', timeout=4000)
            check('删除用例后即时 toast 反馈', True)
        except Exception:
            check('删除用例后即时 toast 反馈', False, '未出现 toast')
        page.locator('.toast').first.wait_for(state='detached', timeout=6000)
        first_row = page.locator('table tbody tr').first
        first_row.locator('summary', has_text='更多操作').click()
        first_row.get_by_role('button', name=re.compile('^编辑用例')).click()
        page.get_by_role('dialog').get_by_role('button', name='保存', exact=True).click()
        try:
            page.locator('.toast', has_text='用例已保存').first.wait_for(state='visible', timeout=4000)
            check('编辑保存后即时 toast 反馈', True)
        except Exception:
            check('编辑保存后即时 toast 反馈', False, '未出现 toast')

        page.goto(args.url + '/runs')
        page.get_by_role('combobox', name='执行状态', exact=True).select_option('failed')
        page.wait_for_url(re.compile(r'status=failed'))
        page.get_by_role('textbox', name='搜索任务').fill('验收')
        page.wait_for_url(lambda u: 'q=' in u, timeout=4000)
        filtered_url = page.url
        check('执行列表筛选写入 URL', 'status=failed' in filtered_url and 'q=' in filtered_url, filtered_url)
        page.screenshot(path=str(ROOT / 'artifacts/interaction-runs-filter.png'), full_page=True, animations='disabled')
        first_href = page.locator('table .cell-title').first.get_attribute('href')
        list_idx = page.evaluate('window.history.state.idx')
        page.locator('table .cell-title').first.click()
        page.wait_for_url(re.compile(r'/runs/'))
        check('行点击仅产生一条历史记录', page.evaluate('window.history.state.idx') == list_idx + 1)
        page.get_by_role('button', name='返回执行记录', exact=True).click()
        page.wait_for_url(re.compile(r'/runs\?'))
        check('详情返回保留列表筛选', 'status=failed' in page.url and 'q=' in page.url, page.url)
        check('返回后搜索框回填', page.get_by_role('textbox', name='搜索任务').input_value() == '验收')

        page.get_by_role('combobox', name='执行状态', exact=True).select_option('')
        with page.expect_response(lambda r: re.search(r'/api/runs\?limit=20&offset=0$', r.url)) as refreshed:
            page.get_by_role('textbox', name='搜索任务').fill('')
        refreshed.value
        page.wait_for_timeout(200)
        page.evaluate('window.scrollTo(0, document.body.scrollHeight)')
        page.wait_for_timeout(250)
        before = page.evaluate('window.scrollY')
        page.locator('table .cell-title').last.click()
        page.wait_for_url(re.compile(r'/runs/'))
        page.get_by_role('button', name='返回执行记录', exact=True).click()
        page.wait_for_timeout(500)
        after = page.evaluate('window.scrollY')
        check('返回列表恢复滚动位置', before > 100 and after >= before - 80, f'before={before} after={after}')

        page.goto(args.url + first_href)
        group = page.get_by_role('group', name='结果筛选')
        failed_chip = group.get_by_role('button', name=re.compile('^失败'))
        check('结果状态胶囊带计数', failed_chip.locator('.chip-count').inner_text().isdigit())
        failed_chip.click()
        check('胶囊筛选生效且可取消', failed_chip.get_attribute('aria-pressed') == 'true')
        first_badge = page.locator('.panel-body .stack > .result-row').first.locator('summary .badge').first.inner_text()
        check('筛选后仅显示该状态结果', first_badge == '失败', first_badge)
        page.screenshot(path=str(ROOT / 'artifacts/interaction-chips.png'), full_page=True, animations='disabled')
        failed_chip.click()
        check('再次点击胶囊取消筛选', failed_chip.get_attribute('aria-pressed') == 'false')

        page.goto(args.url + '/regression')
        page.get_by_role('button', name='下一步', exact=True).click()
        page.locator('.check-card input').first.check()
        page.get_by_role('button', name='下一步', exact=True).click()
        page.get_by_role('textbox', name='任务名称 *').wait_for(state='visible')
        page.locator('.stepper').get_by_role('button', name=re.compile('变更分析')).click()
        check('向导已完成步骤可点击回退', page.get_by_role('combobox', name='关联变更', exact=True).is_visible())

        page.goto(args.url + '/cases')
        quick_row = page.locator('table tbody tr').first
        quick_row.locator('summary', has_text='更多操作').click()
        quick_row.locator('a[aria-label^="执行用例"]').click()
        page.wait_for_url(re.compile(r'/regression'))
        expect(page.get_by_text('1 个独立用例', exact=True)).to_be_visible()
        expect(page.locator('.check-card input:checked')).to_have_count(1)
        check('用例列表一键执行入口', True, page.url)

        browser.close()
    out = ROOT / args.output
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({'journey': journey, 'friction': friction}, ensure_ascii=False, indent=2))
    print('FRICTION COUNT', len(friction))
    for f in friction:
        print(' -', f)


if __name__ == '__main__':
    main()