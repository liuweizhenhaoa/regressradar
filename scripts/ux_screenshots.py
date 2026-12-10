"""Batched UX screenshots for the run-history readability pass."""
import json
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / 'artifacts'
BASE = 'http://127.0.0.1:8765'
FAILED_RUN = 'fe74388bb63e42158ec16f9e43c87e7e'


def shoot(page, name, path):
    page.goto(BASE + path, wait_until='networkidle')
    page.wait_for_timeout(300)
    page.screenshot(path=str(ART / f'ux-{name}.png'), animations='disabled', full_page=True)
    return name


def main():
    results = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        desktop = browser.new_context(viewport={'width': 1440, 'height': 900})
        page = desktop.new_page()
        page.goto(BASE + '/', wait_until='networkidle')
        page.evaluate("localStorage.setItem('radar-theme', 'light')")
        results.append(shoot(page, 'runs-light-desktop', '/runs'))
        results.append(shoot(page, 'run-detail-light-desktop', f'/runs/{FAILED_RUN}'))
        cases = page.evaluate("fetch('/api/bootstrap').then(r => r.json()).then(d => d.cases.find(c => c.automation === 'http' && c.assertions.length)?.id)")
        results.append(shoot(page, 'case-detail-light-desktop', f'/cases/{cases}'))
        desktop.close()
        mobile = browser.new_context(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
        mpage = mobile.new_page()
        mpage.goto(BASE + '/', wait_until='networkidle')
        mpage.evaluate("localStorage.setItem('radar-theme', 'light')")
        results.append(shoot(mpage, 'runs-light-mobile', '/runs'))
        results.append(shoot(mpage, 'run-detail-light-mobile', f'/runs/{FAILED_RUN}'))
        mobile.close()
        browser.close()
    (ART / 'ux-screenshots.json').write_text(json.dumps({'base': BASE, 'shots': results}, ensure_ascii=False, indent=2))
    print(json.dumps(results, ensure_ascii=False))


if __name__ == '__main__':
    main()