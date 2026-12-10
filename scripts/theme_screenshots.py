"""Batched theme screenshots: light/dark x desktop/mobile against the live local app."""
import json
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / 'artifacts'
BASE = 'http://127.0.0.1:8765'


def shoot(page, name, path='/', theme='light'):
    page.evaluate("t => localStorage.setItem('radar-theme', t)", theme)
    page.goto(BASE + path, wait_until='networkidle')
    page.evaluate("t => { document.documentElement.dataset.theme = t; }", theme)
    page.wait_for_timeout(300)
    page.screenshot(path=str(ART / f'theme-{name}.png'), animations='disabled', full_page=True)
    return name


def main():
    results = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        desktop = browser.new_context(viewport={'width': 1440, 'height': 900})
        page = desktop.new_page()
        page.goto(BASE + '/', wait_until='networkidle')
        results.append(shoot(page, 'overview-light-desktop', '/', 'light'))
        results.append(shoot(page, 'overview-dark-desktop', '/', 'dark'))
        results.append(shoot(page, 'runs-light-desktop', '/runs', 'light'))
        results.append(shoot(page, 'regression-light-desktop', '/regression', 'light'))
        results.append(shoot(page, 'cases-dark-desktop', '/cases', 'dark'))
        desktop.close()
        mobile = browser.new_context(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
        mpage = mobile.new_page()
        mpage.goto(BASE + '/', wait_until='networkidle')
        results.append(shoot(mpage, 'overview-light-mobile', '/', 'light'))
        results.append(shoot(mpage, 'overview-dark-mobile', '/', 'dark'))
        mobile.close()
        browser.close()
    (ART / 'theme-screenshots.json').write_text(json.dumps({'base': BASE, 'shots': results}, ensure_ascii=False, indent=2))
    print(json.dumps(results, ensure_ascii=False))


if __name__ == '__main__':
    main()