"""Persona round 5: operator backup, retention cleanup and standalone deployment checks."""
import json
import subprocess
import sys
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / 'artifacts'
BASE = 'http://127.0.0.1:8765'
STANDALONE = 'http://127.0.0.1:8767'
client = httpx.Client(base_url=BASE, trust_env=False, timeout=60)
state = client.get('/api/bootstrap').json()
findings = {'journey': [], 'friction': []}
backup_path = ART / 'persona-r5-backup.db'
result = subprocess.run([sys.executable, 'scripts/backup.py', '--data-dir', str(ROOT / '.data'), '--output', str(backup_path)],
                        capture_output=True, text=True, cwd=str(ROOT))
if result.returncode != 0:
    findings['friction'].append({'area': 'backup', 'observation': '备份脚本执行失败：' + result.stderr[:200]})
else:
    summary = json.loads(result.stdout)
    findings['journey'].append({'step': 'backup', 'summary': summary})
    if summary['counts'].get('cases') != len(state['cases']) or summary['counts'].get('runs') != state['runCounts']['total']:
        findings['friction'].append({'area': 'backup', 'observation': '备份计数与在线工作区不一致'})
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page(viewport={'width': 1440, 'height': 1000})
    page.goto(BASE + '/settings', wait_until='networkidle')
    body = page.locator('main').inner_text()
    if '备份与恢复' not in body or 'scripts/backup.py' not in body:
        findings['friction'].append({'area': 'settings', 'observation': '设置页缺少备份与恢复指引'})
    page.get_by_role('button', name='清理历史执行').click()
    page.get_by_role('heading', name='清理历史执行').wait_for(timeout=5000)
    page.get_by_role('button', name='确认清理').click()
    page.get_by_text('已清理', exact=False).wait_for(timeout=10000)
    findings['journey'].append({'step': 'prune', 'text': page.locator('.text-success').inner_text()})
    page.screenshot(path=str(ART / 'persona-r5-settings.png'), full_page=True, animations='disabled')
    browser.close()
try:
    standalone = httpx.Client(base_url=STANDALONE, trust_env=False, timeout=30)
    health = standalone.get('/api/health').json()
    boot = standalone.get('/api/bootstrap').json()
    prune = standalone.post('/api/runs/prune', json={'olderThanDays': 3650})
    if boot['mode'] != 'standalone':
        findings['friction'].append({'area': 'standalone', 'observation': '8767 模式不是 standalone'})
    if prune.status_code != 200:
        findings['friction'].append({'area': 'standalone', 'observation': '独立部署镜像缺少清理端点（版本陈旧）'})
    findings['journey'].append({'step': 'standalone', 'health': health, 'prune': prune.json()})
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        page.goto(STANDALONE + '/', wait_until='networkidle')
        page.get_by_role('heading', name='回归工作台').wait_for(timeout=15000)
        page.screenshot(path=str(ART / 'persona-r5-standalone.png'), full_page=True, animations='disabled')
        browser.close()
except httpx.HTTPError as error:
    findings['friction'].append({'area': 'standalone', 'observation': '独立部署不可达：' + str(error)[:120]})
(ART / 'persona-r5-journey.json').write_text(json.dumps(findings, ensure_ascii=False, indent=2), encoding='utf-8')
print('FRICTION COUNT', len(findings['friction']), flush=True)
for item in findings['friction']:
    print('FRICTION', json.dumps(item, ensure_ascii=False), flush=True)