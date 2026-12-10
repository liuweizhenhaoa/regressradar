import json
import socket
import threading
import time
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright

from backend.app import create_app
from backend.config import Config


def test_browser_imports_csv_json_and_rejects_invalid_batch(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    base = 'http://127.0.0.1:%s' % sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level='error'))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    try:
        while not server.started and time.monotonic() < deadline:
            time.sleep(.02)
        assert server.started
        with sync_playwright() as p:
            options = {'headless': True}
            if Path(p.chromium.executable_path).exists():
                options['executable_path'] = p.chromium.executable_path
            else:
                options['channel'] = 'chrome'
            browser = p.chromium.launch(**options)
            page = browser.new_page()
            system = page.request.post(base + '/api/systems', data={'name': '导入验收系统', 'code': 'IMPORT'}).json()
            page.goto(base + '/import')
            page.get_by_label('资产类型').select_option('csv')
            section = page.get_by_role('region', name='CSV 用例导入', exact=True)
            expect(section).to_be_visible(timeout=3000)
            section.get_by_label('导入目标系统').select_option(system['id'])
            section.get_by_label('CSV 文件').set_input_files({'name': 'cases.csv', 'mimeType': 'text/csv', 'buffer': '标题,模块,类型,优先级\nCSV验收,,API,P0'.encode()})
            section.get_by_role('button', name='导入用例').click()
            expect(section.get_by_text('已导入 1 条用例。', exact=True)).to_be_visible()
            page.get_by_label('资产类型').select_option('json')
            section = page.get_by_role('region', name='JSON 用例导入', exact=True)
            section.get_by_label('导入目标系统').select_option(system['id'])
            section.get_by_label('用例 JSON 内容').fill(json.dumps([{'title': 'JSON验收', 'request': {'url': '/health'}}]))
            section.get_by_role('button', name='导入用例').click()
            expect(section.get_by_text('已导入 1 条用例。', exact=True)).to_be_visible()
            cases = page.request.get(base + '/api/cases').json()
            assert len(cases) == 2
            assert {c['automation'] for c in cases} == {'http', 'manual'}
            section.get_by_label('用例 JSON 内容').fill('[{}]')
            section.get_by_role('button', name='导入用例').click()
            expect(section.get_by_role('alert')).to_contain_text('导入失败')
            assert len(page.request.get(base + '/api/cases').json()) == 2
            page.goto(base + '/cases')
            page.locator('header').get_by_role('button', name='新建用例', exact=True).click()
            dialog = page.get_by_role('dialog')
            dialog.get_by_role('button', name='用例标题：未命名用例，点击编辑', exact=True).click()
            dialog.get_by_role('textbox', name='用例标题', exact=True).fill('安全浏览器输入')
            dialog.get_by_role('combobox', name='所属系统 *', exact=False).select_option(system['id'])
            dialog.get_by_role('combobox', name='执行方式 *', exact=False).select_option('browser')
            expect(dialog.get_by_text('密码请存入环境密钥', exact=False)).to_be_visible()
            steps = [{'action': 'fill', 'selector': '#password', 'value': 'must-not-leak'}]
            dialog.get_by_role('textbox', name='浏览器步骤 · JSON 数组', exact=False).fill(json.dumps(steps))
            dialog.get_by_role('button', name='保存', exact=True).click()
            expect(dialog.get_by_role('alert')).to_contain_text('{{secret}} reference')
            steps[0]['value'] = '{{password}}'
            dialog.get_by_role('textbox', name='浏览器步骤 · JSON 数组', exact=False).fill(json.dumps(steps))
            dialog.get_by_role('button', name='保存', exact=True).click()
            expect(dialog).not_to_be_visible()
            cases = page.request.get(base + '/api/cases').json()
            assert len(cases) == 3 and 'must-not-leak' not in json.dumps(cases)
            assert next(c for c in cases if c['title'] == '安全浏览器输入')['browserSteps'][0]['value'] == '{{password}}'
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()
