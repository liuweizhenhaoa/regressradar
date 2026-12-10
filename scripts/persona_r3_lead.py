"""Persona round 3: test lead reading coverage and quality trend on the overview."""
import json
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / 'artifacts'
import httpx
client = httpx.Client(base_url='http://127.0.0.1:8765', trust_env=False, timeout=30)
state = client.get('/api/bootstrap').json()
covered = {c.get('moduleId') for c in state['cases']}
uncovered = [m for m in state['modules'] if m['id'] not in covered]
referenced = {step['caseId'] for s in state['scenarios'] for step in s['steps']}
p0_out = [c for c in state['cases'] if c['priority'] == 'P0' and c['id'] not in referenced]
finished = [r for r in client.get('/api/runs?limit=50').json()['items'] if r['status'] in ('passed', 'failed') and r['stats']['total'] > 0]
findings = {'journey': [], 'friction': [], 'expected': {'uncovered': [m['name'] for m in uncovered], 'p0Outside': [c['title'] for c in p0_out], 'trendPoints': min(10, len(finished))}}
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page(viewport={'width': 1440, 'height': 1000})
    page.goto('http://127.0.0.1:8765/', wait_until='networkidle')
    panel = page.get_by_role('heading', name='覆盖与质量')
    if not panel.count():
        findings['friction'].append({'area': 'overview', 'observation': '负责人看不到覆盖缺口与质量趋势：无覆盖与质量面板'})
    else:
        body = page.locator('main').inner_text()
        for name in [m['name'] for m in uncovered][:3]:
            if name not in body:
                findings['friction'].append({'area': 'overview', 'observation': f'未覆盖模块 {name} 未列出'})
        if not uncovered and '模块都已关联用例' not in body:
            findings['friction'].append({'area': 'overview', 'observation': '覆盖完整时缺少明确的成功说明'})
        if not p0_out and 'P0 用例都已编入回归场景' not in body:
            findings['friction'].append({'area': 'overview', 'observation': 'P0 全部进场景时缺少明确的成功说明'})
        bars = page.locator('.trend-bar').count()
        if bars != findings['expected']['trendPoints']:
            findings['friction'].append({'area': 'overview', 'observation': f'趋势条数量 {bars} 与期望 {findings["expected"]["trendPoints"]} 不符'})
        page.screenshot(path=str(ART / 'persona-r3-overview.png'), full_page=True, animations='disabled')
    browser.close()
(ART / 'persona-r3-journey.json').write_text(json.dumps(findings, ensure_ascii=False, indent=2), encoding='utf-8')
print('EXPECTED', json.dumps(findings['expected'], ensure_ascii=False), flush=True)
print('FRICTION COUNT', len(findings['friction']), flush=True)