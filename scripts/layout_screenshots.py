"""Batched layout-review screenshots (desktop + mobile) for the layout round."""
import json
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'artifacts' / 'layout-review'
BASE = 'http://127.0.0.1:8765'


def shoot(page, name, path):
    page.goto(BASE + path, wait_until='networkidle')
    page.wait_for_timeout(300)
    page.screenshot(path=str(OUT / f'{name}.png'), animations='disabled', full_page=True)
    return name


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    results = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        desktop = browser.new_context(viewport={'width': 1440, 'height': 900})
        page = desktop.new_page()
        page.goto(BASE + '/', wait_until='networkidle')
        page.evaluate("localStorage.setItem('radar-theme', 'light')")
        ids = page.evaluate("""fetch('/api/runs?status=failed&limit=1').then(r => r.json()).then(p => ({
            run: (p.items[0] || {}).id,
        })).then(async ids => {
            const d = await fetch('/api/bootstrap').then(r => r.json());
            ids.change = (d.changes.find(c => c.diff) || d.changes[0] || {}).id;
            if (!ids.run) ids.run = (d.runs[0] || {}).id;
            return ids;
        })""")
        for name, path in [('overview', '/'), ('cases', '/cases'), ('runs', '/runs'),
                           ('regression', '/regression'), ('scenarios', '/scenarios'), ('systems', '/systems')]:
            results.append(shoot(page, name, path))
        if ids.get('run'):
            results.append(shoot(page, 'run-detail', f"/runs/{ids['run']}"))
        if ids.get('change'):
            results.append(shoot(page, 'change-detail', f"/changes/{ids['change']}"))
        desktop.close()
        mobile = browser.new_context(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
        mpage = mobile.new_page()
        mpage.goto(BASE + '/', wait_until='networkidle')
        mpage.evaluate("localStorage.setItem('radar-theme', 'light')")
        results.append(shoot(mpage, 'm-overview', '/'))
        results.append(shoot(mpage, 'm-cases', '/cases'))
        if ids.get('run'):
            results.append(shoot(mpage, 'm-run-detail', f"/runs/{ids['run']}"))
        mobile.close()
        browser.close()
    (OUT / 'index.json').write_text(json.dumps({'base': BASE, 'shots': results}, ensure_ascii=False, indent=2))
    print(json.dumps(results, ensure_ascii=False))


if __name__ == '__main__':
    main()