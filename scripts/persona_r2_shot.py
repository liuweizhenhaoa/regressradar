"""Capture the developer change-detail view with file-level matches."""
import json
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / 'artifacts'
journey = json.loads((ART / 'persona-r2-journey.json').read_text(encoding='utf-8'))
change_id = journey['journey'][0]['detail']['id']
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page(viewport={'width': 1440, 'height': 1000})
    page.goto(f'http://127.0.0.1:8765/changes/{change_id}', wait_until='networkidle')
    page.get_by_role('heading', name='影响分析结果').wait_for(timeout=10000)
    page.screenshot(path=str(ART / 'persona-r2-change-detail.png'), full_page=True, animations='disabled')
    browser.close()
print('SHOT OK', flush=True)