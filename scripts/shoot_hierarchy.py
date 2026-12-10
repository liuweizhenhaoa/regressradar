#!/usr/bin/env python3
"""Capture hierarchy-round screenshots: systems tree, capability detail, compose rail, editor cascades."""
import json
from pathlib import Path

import httpx
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / 'artifacts'
URL = 'http://127.0.0.1:8765'


def main():
    expect.set_options(timeout=15000)
    shots = []
    with httpx.Client(base_url=URL, trust_env=False, timeout=20) as client, sync_playwright() as p:
        modules = client.get('/api/modules').json()
        cases = client.get('/api/cases').json()
        scenarios = client.get('/api/scenarios').json()
        capability = next(m for m in modules if any(c.get('moduleId') == m['id'] for c in cases))
        scenario = next(s for s in scenarios if len(s['steps']) >= 2)
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))

        def shot(name, full=True):
            page.screenshot(path=str(ART / name), full_page=full, animations='disabled')
            shots.append(str(ART / name))

        page.goto(URL + '/systems', wait_until='networkidle')
        shot('hierarchy-01-systems.png')
        page.goto(URL + '/capabilities/' + capability['id'], wait_until='networkidle')
        shot('hierarchy-02-capability.png')
        page.get_by_role('button', name='新建分支用例', exact=True).first.click()
        dialog = page.get_by_role('dialog', name='新建分支用例', exact=True)
        expect(dialog.get_by_label('所属能力')).to_have_value(capability['id'])
        shot('hierarchy-03-case-cascade.png', full=False)
        dialog.get_by_role('button', name='取消', exact=True).click()
        page.goto(URL + '/scenarios/' + scenario['id'], wait_until='networkidle')
        shot('hierarchy-04-compose-rail.png')
        page.get_by_role('button', name='编辑与排序', exact=True).click()
        editor = page.get_by_role('dialog', name='编辑回归场景', exact=True)
        expect(editor.get_by_label('步骤 1 能力')).to_be_visible()
        expect(editor.get_by_label('步骤 1 分支用例 *')).to_be_visible()
        shot('hierarchy-05-scenario-editor.png', full=False)
        editor.get_by_role('button', name='取消', exact=True).click()
        page.get_by_role('button', name='切换到深色模式', exact=True).click()
        page.goto(URL + '/systems', wait_until='networkidle')
        shot('hierarchy-06-dark.png')
        assert not errors, errors
        browser.close()
    print(json.dumps({'screenshots': shots, 'pageErrors': errors}, ensure_ascii=False))


if __name__ == '__main__':
    main()