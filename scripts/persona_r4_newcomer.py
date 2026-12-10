"""Persona round 4: newcomer importing the sample Postman collection end to end."""
import json
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / 'artifacts'
BASE = 'http://127.0.0.1:8765'
client = httpx.Client(base_url=BASE, trust_env=False, timeout=60)
state = client.get('/api/bootstrap').json()
system = state['systems'][0]
before_cases = {c['id'] for c in state['cases']}
before_scenarios = {s['id'] for s in state['scenarios']}
example = client.get('/examples/shop.postman_collection.json').json()
findings = {'journey': [], 'friction': []}
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page(viewport={'width': 1440, 'height': 1000})
    page.goto(BASE + '/import', wait_until='networkidle')
    page.get_by_role('button', name='载入商城示例').click()
    page.get_by_text('4 个请求').wait_for(timeout=10000)
    page.get_by_role('combobox', name='目标系统 *', exact=True).select_option(label=system['name'])
    page.get_by_role('button', name='确认映射并导入').click()
    page.get_by_role('heading', name='导入完成').wait_for(timeout=15000)
    panel = page.locator('section, div').filter(has=page.get_by_role('heading', name='导入完成')).last
    body = page.locator('main').inner_text()
    if '未提供' in body:
        findings['friction'].append({'area': 'import', 'observation': '示例自带 collection 变量，不应误报变量缺口'})
    if not page.get_by_role('link', name='配置执行环境').count():
        findings['friction'].append({'area': 'import', 'observation': '导入完成面板缺少配置执行环境引导'})
    page.screenshot(path=str(ART / 'persona-r4-import.png'), full_page=True, animations='disabled')
    page.get_by_role('link', name='查看生成的场景').click()
    page.wait_for_url('**/scenarios/**', timeout=10000)
    page.get_by_text('登录获取令牌').first.wait_for(timeout=10000)
    findings['journey'].append({'step': 'scenario', 'url': page.url})
    browser.close()
duplicate_response = client.post('/api/import/postman', json={'collection': example, 'systemId': system['id']})
duplicate = duplicate_response.json()
if duplicate_response.status_code != 409 and not any('重复' in w for w in duplicate.get('warnings', [])):
    findings['friction'].append({'area': 'import', 'observation': '重复导入相同 Collection 没有告警或拦截'})
findings['journey'].append({'step': 'duplicate-warnings', 'status': duplicate_response.status_code,
                            'warnings': duplicate.get('warnings', []), 'detail': duplicate.get('detail')})
stripped = json.loads(json.dumps(example))
stripped.pop('variable', None)
gap = client.post('/api/import/postman', json={'collection': stripped, 'systemId': system['id']}).json()
if not any('baseUrl' in w and '未提供' in w for w in gap.get('warnings', [])):
    findings['friction'].append({'area': 'import', 'observation': '去掉 collection 变量后未提示 baseUrl 缺口'})
findings['journey'].append({'step': 'variable-gap-warnings', 'warnings': gap.get('warnings', [])})
after = client.get('/api/bootstrap').json()
new_scenarios = [s['id'] for s in after['scenarios'] if s['id'] not in before_scenarios]
new_cases = [c['id'] for c in after['cases'] if c['id'] not in before_cases]
for identifier in new_scenarios:
    client.delete('/api/scenarios/' + identifier)
for identifier in new_cases:
    client.delete('/api/cases/' + identifier)
remaining = client.get('/api/bootstrap').json()
findings['cleanup'] = {'cases': len(remaining['cases']) == len(before_cases), 'scenarios': len(remaining['scenarios']) == len(before_scenarios)}
(ART / 'persona-r4-journey.json').write_text(json.dumps(findings, ensure_ascii=False, indent=2), encoding='utf-8')
print('CLEANUP', json.dumps(findings['cleanup']), flush=True)
print('FRICTION COUNT', len(findings['friction']), flush=True)