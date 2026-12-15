#!/usr/bin/env python3
"""Verify capability-directory jump, domain hierarchy, composition rail and refresh busy states."""
import argparse
import json
from pathlib import Path
import time

import httpx
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / 'artifacts'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8767')
    parser.add_argument('--output', type=Path, default=ART / 'module-jump-ui.json')
    args = parser.parse_args()
    expect.set_options(timeout=15000)
    report = {'url': args.url, 'probes': {}, 'consoleErrors': [], 'pageErrors': [], 'httpErrors': [], 'screenshots': []}
    with httpx.Client(base_url=args.url, trust_env=False, timeout=20) as client, sync_playwright() as p:
        systems = client.get('/api/systems').json()
        domains = client.get('/api/domains').json()
        modules = client.get('/api/modules').json()
        cases = client.get('/api/cases').json()
        scenarios = client.get('/api/scenarios').json()
        with_modules = next(s for s in systems if any(m['systemId'] == s['id'] for m in modules))
        without_modules = next((s for s in systems if not any(m['systemId'] == s['id'] for m in modules)), None)
        assert all(m.get('domainId') for m in modules), 'Every capability must belong to a domain after migration'
        assert all(any(d['systemId'] == s['id'] for d in domains) for s in systems), 'Every system must own at least one domain'
        report['probes']['hierarchy_migration_complete'] = True
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        page.on('pageerror', lambda e: report['pageErrors'].append(str(e)))
        page.on('console', lambda m: report['consoleErrors'].append(m.text) if m.type == 'error' else None)
        page.on('response', lambda r: report['httpErrors'].append({'url': r.url, 'status': r.status}) if r.status >= 400 else None)

        def shot(name):
            page.screenshot(path=str(ART / name), animations='disabled')
            report['screenshots'].append(str(ART / name))

        def system_row(name):
            # 系统目录已从卡片网格改为紧凑表格：按行定位，行内动作带系统名限定。
            return page.locator('.panel', has_text='系统目录').first.locator('tbody tr').filter(
                has=page.get_by_role('button', name=name, exact=True)).first

        def jump_to_capabilities(system):
            system_row(system['name']).get_by_role(
                'button', name=f'查看能力 {system["name"]}', exact=True).click()
            page.wait_for_timeout(700)

        page.goto(args.url + '/systems', wait_until='networkidle')
        domain_panel = page.locator('.panel', has_text='域目录').first
        expect(domain_panel.get_by_role('heading', name='域目录')).to_be_visible()
        # /api/systems 默认不返回已归档系统，页面的系统/域/能力目录也只展示在用系统，
        # 因此域目录的行数要和「在用系统下的域」对齐，而不是和全量 /api/domains 对齐。
        visible_domains = [d for d in domains if any(s['id'] == d['systemId'] for s in systems)]
        domain_rows = domain_panel.locator('tbody tr')
        report['probes']['domain_directory_rows_match_api'] = domain_rows.count() == len(visible_domains)
        jump_to_capabilities(with_modules)
        directory = page.locator('#capability-directory')
        box = directory.bounding_box()
        viewport = page.evaluate('({y: scrollY, h: innerHeight})')
        report['probes']['capability_directory_in_viewport'] = bool(box and box['y'] >= viewport['y'] - 80 and box['y'] < viewport['y'] + viewport['h'])
        expect(page.get_by_label('筛选所属系统')).to_have_value(with_modules['id'])
        expect(directory.get_by_role('heading', name='能力目录')).to_contain_text(with_modules['name'])
        rows = directory.locator('tbody tr')
        expect(rows.first).to_be_visible()
        system_modules = [m for m in modules if m['systemId'] == with_modules['id']]
        domain_names = {d['id']: d['name'] for d in domains}
        # 能力目录的「所属域」列自基线起就带系统前缀（系统 / 域），按实际渲染比对。
        report['probes']['capability_rows_all_of_system'] = rows.count() == len(system_modules) and all(
            rows.nth(i).locator('td').nth(1).inner_text()
            == f'{with_modules["name"]} / ' + domain_names.get(system_modules[i].get('domainId'), '未归域')
            for i in range(rows.count()))
        shot('module-jump-01-directory.png')

        if without_modules:
            jump_to_capabilities(without_modules)
            expect(directory.get_by_role('heading', name='该范围还没有能力')).to_be_visible()
            cta = directory.get_by_role('button', name=f'为「{without_modules["name"]}」新建能力')
            expect(cta).to_be_visible()
            cta.click()
            dialog = page.get_by_role('dialog', name='新建能力', exact=True)
            expect(dialog.get_by_label('所属系统 *')).to_have_value(without_modules['id'])
            own_domains = [d for d in domains if d['systemId'] == without_modules['id']]
            expect(dialog.get_by_label('所属域 *').locator('option')).to_have_count(len(own_domains) + 1)
            dialog.get_by_role('button', name='取消', exact=True).click()
            report['probes']['empty_system_cta_preselects_system'] = True
            shot('module-jump-02-empty-cta.png')
        else:
            report['probes']['empty_system_cta_preselects_system'] = None

        capability = next(m for m in system_modules if any(c.get('moduleId') == m['id'] for c in cases))
        branches = [c for c in cases if c.get('moduleId') == capability['id']]
        page.goto(args.url + '/capabilities/' + capability['id'], wait_until='networkidle')
        expect(page.get_by_role('heading', name=capability['name'], exact=True)).to_be_visible()
        expect(page.get_by_role('heading', name=f'分支用例 · {len(branches)}')).to_be_visible()
        composing = [s for s in scenarios if any(step['caseId'] in {c['id'] for c in branches} for step in s['steps'])]
        expect(page.get_by_role('heading', name=f'被组合于场景 · {len(composing)}')).to_be_visible()
        page.get_by_role('button', name='新建分支用例', exact=True).first.click()
        case_dialog = page.get_by_role('dialog', name='新建分支用例', exact=True)
        expect(case_dialog.get_by_label('所属系统 *')).to_have_value(capability['systemId'])
        expect(case_dialog.get_by_label('所属能力')).to_have_value(capability['id'])
        expect(case_dialog.get_by_label('所属域')).to_have_value(capability['domainId'])
        case_dialog.get_by_role('button', name='取消', exact=True).click()
        report['probes']['capability_detail_branch_cascade'] = True
        shot('module-jump-05-capability-detail.png')

        composed = next((s for s in scenarios if len(s['steps']) >= 2), None)
        if composed:
            page.goto(args.url + '/scenarios/' + composed['id'], wait_until='networkidle')
            rail = page.locator('.compose-rail')
            expect(rail).to_be_visible()
            report['probes']['compose_rail_nodes_match_steps'] = rail.locator('.compose-node').count() == len(composed['steps'])
            shot('module-jump-06-compose-rail.png')
        else:
            report['probes']['compose_rail_nodes_match_steps'] = None

        def delayed(route):
            time.sleep(.6)
            route.continue_()

        page.route('**/api/runs?**', delayed)
        page.goto(args.url + '/runs', wait_until='networkidle')
        refresh = page.get_by_role('button', name='刷新', exact=True)
        refresh.click()
        expect(refresh).to_have_attribute('aria-busy', 'true')
        expect(refresh).not_to_have_attribute('aria-busy', 'true')
        expect(page.locator('.runs-table tbody tr').first).to_be_visible()
        report['probes']['runs_refresh_shows_busy'] = True
        page.unroute('**/api/runs?**')

        run_id = client.get('/api/runs?limit=1').json()['items'][0]['id']
        page.goto(args.url + '/runs/' + run_id, wait_until='networkidle')
        row = page.locator('.panel-body > .stack > .result-row').first
        if row.get_attribute('open') is None:
            row.locator('summary').first.click()
        expect(row).to_have_attribute('open', '')
        page.route(f'**/api/runs/{run_id}', delayed)
        detail_refresh = page.get_by_role('button', name='刷新', exact=True)
        detail_refresh.click()
        expect(detail_refresh).to_have_attribute('aria-busy', 'true')
        expect(row).to_have_attribute('open', '')
        expect(detail_refresh).not_to_have_attribute('aria-busy', 'true')
        report['probes']['detail_refresh_keeps_open_result'] = True
        page.unroute(f'**/api/runs/{run_id}')
        shot('module-jump-03-refresh-busy.png')

        page.set_viewport_size({'width': 390, 'height': 844})
        page.goto(args.url + '/systems', wait_until='networkidle')
        jump_to_capabilities(with_modules)
        report['probes']['mobile_systems_overflow'] = page.evaluate('document.documentElement.scrollWidth > innerWidth')
        shot('module-jump-04-mobile.png')

        assert not report['pageErrors'], report['pageErrors']
        assert not report['consoleErrors'], report['consoleErrors']
        assert not report['httpErrors'], report['httpErrors']
        browser.close()
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print('PROBES:', json.dumps(report['probes'], ensure_ascii=False))
    print('DONE')


if __name__ == '__main__':
    main()