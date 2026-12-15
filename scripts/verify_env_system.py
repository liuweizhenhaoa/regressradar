#!/usr/bin/env python3
"""Verify environment-per-system binding: grouping, owner filter, wizard/quick-run candidate filtering and run badge."""
import argparse
import json
from pathlib import Path
import re
import sys
import tempfile

from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app import create_app
from backend.config import Config


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:8767')
    parser.add_argument('--output', type=Path, default=ROOT / 'artifacts/env-system-ui.json')
    args = parser.parse_args()
    report = {'probes': {}, 'pageErrors': [], 'consoleErrors': [], 'httpErrors': [], 'screenshots': []}
    with tempfile.TemporaryDirectory(prefix='radar-env-system-') as directory:
        with TestClient(create_app(Config(data_dir=Path(directory), run_worker=False)), base_url=args.url) as client:
            systems = [client.post('/api/systems', json={'name': name, 'code': code}).json()
                       for name, code in (('甲系统', 'env-a'), ('乙系统', 'env-b'))]
            a, b = systems
            cases = [client.post('/api/cases', json={'title': title, 'systemId': system['id'], 'type': 'API',
                                                   'automation': 'http', 'request': {'method': 'GET', 'url': '/health'},
                                                   'assertions': [{'type': 'status', 'expected': 200}]}).json()
                     for title, system in (('甲健康检查', a), ('乙健康检查', b))]
            case_a, case_b = cases
            envs = [client.post('/api/environments', json=payload).json() for payload in (
                {'name': '共享 staging'}, {'name': '甲专用', 'systemId': a['id']}, {'name': '乙专用', 'systemId': b['id']})]
            shared, env_a, env_b = envs
            scenario_b = client.post('/api/scenarios', json={'name': '乙链路', 'steps': [{'caseId': case_b['id']}]}).json()
            run_a = client.post('/api/runs', json={'name': '甲回归', 'environmentId': env_a['id'], 'caseIds': [case_a['id']]}).json()
            mismatch = client.post('/api/runs', json={'name': '误选', 'environmentId': env_b['id'], 'caseIds': [case_a['id']]})
            report['probes']['backend_rejects_foreign_env'] = mismatch.status_code == 400 and '乙系统' in mismatch.json()['detail']

            with sync_playwright() as p:
                browser = p.chromium.launch(executable_path=p.chromium.executable_path)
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

                def screenshot(name):
                    path = ROOT / 'artifacts' / name
                    page.screenshot(path=str(path), full_page=True, animations='disabled')
                    report['screenshots'].append(str(path))

                def goto(path):
                    page.goto(args.url + path, wait_until='networkidle')

                def set_editor_title(dialog, label, value):
                    """编辑器标题即入口：点查看态按钮进入输入，填写后 Enter 提交。"""
                    dialog.get_by_role('button', name=re.compile('^' + re.escape(label) + '：')).click()
                    field = dialog.get_by_label(label, exact=True)
                    field.fill(value)
                    field.press('Enter')

                goto('/environments')
                heads = page.locator('section > .inline > strong').all_text_contents()
                report['probes']['groups_shared_first_then_systems'] = heads[0] == '共享环境' and set(heads[1:]) == {'甲系统', '乙系统'}
                for env, group in ((shared, '共享环境'), (env_a, '甲系统'), (env_b, '乙系统')):
                    section = page.locator('section').filter(has=page.get_by_text(group, exact=True))
                    report['probes'][f'card_{env["name"]}_in_{group}'] = section.get_by_text(env['name'], exact=True).count() == 1
                report['probes']['shared_card_badge'] = page.locator('section').filter(has=page.get_by_text('共享环境', exact=True)).get_by_text('共享', exact=True).count() >= 1
                screenshot('env-01-groups.png')

                page.get_by_label('筛选所属系统').select_option(label='甲系统')
                expect(page.get_by_text('甲专用', exact=True)).to_be_visible()
                expect(page.get_by_text('乙专用', exact=True)).to_have_count(0)
                expect(page.get_by_text('共享 staging', exact=True)).to_have_count(0)
                page.get_by_label('筛选所属系统').select_option(label='共享环境')
                expect(page.get_by_text('共享 staging', exact=True)).to_be_visible()
                expect(page.get_by_text('甲专用', exact=True)).to_have_count(0)
                page.get_by_label('筛选所属系统').select_option(value='')
                report['probes']['owner_filter_isolates_groups'] = True

                page.get_by_role('button', name='新建环境', exact=True).click()
                dialog = page.get_by_role('dialog')
                expect(dialog.get_by_label('所属系统')).to_be_visible()
                set_editor_title(dialog, '环境名称', '乙新增')
                dialog.get_by_label('所属系统').select_option(label='乙系统')
                dialog.get_by_role('button', name='保存', exact=True).click()
                expect(page.get_by_role('dialog')).not_to_be_visible()
                section_b = page.locator('section').filter(has=page.get_by_text('乙系统', exact=True))
                expect(section_b.get_by_text('乙新增', exact=True)).to_be_visible()
                report['probes']['editor_binds_new_env_to_system'] = True

                goto(f'/regression?case={case_a["id"]}')
                page.get_by_role('button', name='下一步', exact=True).click()
                env_select = page.get_by_label('执行环境')
                report['probes']['wizard_options_scope_a'] = sorted(t for t in env_select.locator('option').all_text_contents() if t != '请选择') == sorted(['共享 staging', '甲专用'])
                expect(page.get_by_text('已按回归范围过滤：甲系统 的环境 + 共享环境。', exact=True)).to_be_visible()
                env_select.select_option(label='甲专用')
                screenshot('env-02-wizard-filter.png')
                page.get_by_role('button', name='选择回归范围').click()
                page.get_by_role('checkbox', name='甲健康检查').uncheck()
                page.get_by_role('checkbox', name='乙健康检查').check()
                page.get_by_role('button', name='下一步', exact=True).click()
                report['probes']['wizard_clears_out_of_scope_env'] = page.get_by_label('执行环境').input_value() == ''
                report['probes']['wizard_options_scope_b'] = sorted(t for t in page.get_by_label('执行环境').locator('option').all_text_contents() if t != '请选择') == sorted(['共享 staging', '乙专用', '乙新增'])

                goto(f'/scenarios/{scenario_b["id"]}')
                page.get_by_role('button', name='快速执行', exact=True).click()
                dialog = page.get_by_role('dialog')
                report['probes']['quickrun_options_scope_b'] = sorted(t for t in dialog.get_by_label('执行环境').locator('option').all_text_contents() if t != '请选择') == sorted(['共享 staging', '乙专用', '乙新增'])
                expect(dialog.get_by_text('已按本次范围过滤：乙系统 的环境 + 共享环境。', exact=True)).to_be_visible()
                screenshot('env-03-quickrun.png')
                page.keyboard.press('Escape')

                goto(f'/runs/{run_a["id"]}')
                report['probes']['run_detail_shows_env_system_badge'] = page.locator('.meta-row').get_by_text('甲系统', exact=True).count() == 1

                page.set_viewport_size({'width': 390, 'height': 844})
                goto('/environments')
                report['probes']['mobile_no_overflow'] = page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.get_by_role('button', name='切换到深色模式', exact=True).click()
                report['probes']['dark_no_overflow'] = page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                screenshot('env-04-dark-mobile.png')

                report['probes']['no_page_errors'] = not report['pageErrors']
                report['probes']['no_console_errors'] = not report['consoleErrors']
                report['probes']['no_http_errors'] = not report['httpErrors']
                browser.close()
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    failed = [k for k, v in report['probes'].items() if v is not True]
    print(json.dumps(report['probes'], ensure_ascii=False, indent=2))
    if failed:
        raise SystemExit(f'FAILED PROBES: {failed}')
    print('PASS:', len(report['probes']), 'probes')


if __name__ == '__main__':
    main()