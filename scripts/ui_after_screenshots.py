"""UI overhaul after-screenshots: 1440 / 1100 / 720 widths, read-only flows.

Run from repo root:  .venv/bin/python scripts/ui_after_screenshots.py
Requires the local server on 127.0.0.1:8765 (RADAR_WORKER=0). Never saves forms.
"""

from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8765"
OUT = Path(".ui-audit/after-ui-overhaul")
OUT.mkdir(parents=True, exist_ok=True)


def ids(page):
    boot = page.evaluate("fetch('/api/bootstrap').then(r=>r.json())")
    runs = page.evaluate("fetch('/api/runs?limit=50').then(r=>r.json())")
    failed = next((r for r in runs["items"] if r["status"] in ("failed", "error")), runs["items"][0] if runs["items"] else None)
    return boot, failed


def shot(page, name, width):
    page.wait_for_timeout(700)
    path = OUT / f"{width}-{name}.png"
    page.screenshot(path=str(path), full_page="editor" not in name)
    print("saved", path)


def close_modal(page):
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    if page.locator('[role="dialog"]').count():
        # unmodified forms close directly; modified ones may ask — discard via 取消/直接关闭
        for label in ("直接关闭", "放弃修改并关闭", "取消"):
            btn = page.get_by_role("button", name=label)
            if btn.count():
                btn.first.click()
                page.wait_for_timeout(200)
                break
    page.wait_for_timeout(200)


def capture(width, boot, failed, pw):
    browser = pw.chromium.launch()
    ctx = browser.new_context(viewport={"width": width, "height": 900}, device_scale_factor=1)
    ctx.add_init_script("localStorage.setItem('radar-theme','light')")
    page = ctx.new_page()
    page.goto(BASE + "/", wait_until="networkidle")

    shot(page, "overview", width)

    page.goto(BASE + "/cases", wait_until="networkidle")
    shot(page, "cases-list", width)
    if boot["cases"]:
        page.goto(BASE + f"/cases/{boot['cases'][0]['id']}", wait_until="networkidle")
        shot(page, "case-detail", width)

    page.goto(BASE + "/scenarios", wait_until="networkidle")
    shot(page, "scenarios-list", width)
    if boot["scenarios"]:
        page.goto(BASE + f"/scenarios/{boot['scenarios'][0]['id']}", wait_until="networkidle")
        shot(page, "scenario-detail", width)

    page.goto(BASE + "/runs", wait_until="networkidle")
    shot(page, "runs-list", width)
    if failed:
        page.goto(BASE + f"/runs/{failed['id']}", wait_until="networkidle")
        page.wait_for_timeout(800)
        tab = page.locator(".result-tab:visible", has_text="请求 / 响应")
        if not tab.count():
            page.locator(".result-row > summary").first.click()
            page.wait_for_timeout(400)
            tab = page.locator(".result-tab:visible", has_text="请求 / 响应")
        if tab.count():
            tab.first.click()
            page.wait_for_timeout(300)
            shot(page, "run-detail-response", width)
        else:
            shot(page, "run-detail", width)

    page.goto(BASE + "/quick", wait_until="networkidle")
    shot(page, "quick-idle", width)
    if boot["environments"]:
        page.get_by_label("路径或完整 URL").fill(BASE + "/api/bootstrap")
        page.get_by_role("button", name="发送请求").click()
        page.wait_for_timeout(1500)
        shot(page, "quick-result", width)

    page.goto(BASE + "/environments", wait_until="networkidle")
    shot(page, "environments", width)
    page.goto(BASE + "/systems", wait_until="networkidle")
    shot(page, "systems", width)
    page.goto(BASE + "/changes", wait_until="networkidle")
    shot(page, "changes-list", width)
    if boot["changes"]:
        page.goto(BASE + f"/changes/{boot['changes'][0]['id']}", wait_until="networkidle")
        page.wait_for_timeout(800)
        shot(page, "change-detail", width)
    page.goto(BASE + "/coverage", wait_until="networkidle")
    shot(page, "coverage", width)

    # regression wizard: step0 -> step1 (pick first asset) -> step2, never submit
    page.goto(BASE + "/regression", wait_until="networkidle")
    shot(page, "regression-step0", width)
    page.get_by_role("button", name="下一步").click()
    page.wait_for_timeout(400)
    boxes = page.locator(".check-card input[type=checkbox]")
    if boxes.count():
        boxes.first.check()
    shot(page, "regression-step1", width)
    page.get_by_role("button", name="下一步").click()
    page.wait_for_timeout(400)
    shot(page, "regression-step2", width)

    # editors: open, capture folded default, expand one fold, capture, close without saving
    page.goto(BASE + "/cases", wait_until="networkidle")
    page.get_by_role("button", name="新建用例").click()
    page.wait_for_timeout(400)
    shot(page, "case-editor-new-folded", width)
    for text in ("选填：标签", "高级：请求头与超时", "变量提取（可选）"):
        s = page.locator("summary", has_text=text)
        if s.count():
            s.first.click()
    page.wait_for_timeout(300)
    shot(page, "case-editor-new-expanded", width)
    close_modal(page)

    if boot["cases"]:
        page.goto(BASE + f"/cases/{boot['cases'][0]['id']}", wait_until="networkidle")
        page.locator("summary", has_text="更多操作").first.click()
        page.wait_for_timeout(200)
        page.get_by_role("button", name="编辑用例").click()
        page.wait_for_timeout(400)
        shot(page, "case-editor-edit", width)
        close_modal(page)

    page.goto(BASE + "/scenarios", wait_until="networkidle")
    page.get_by_role("button", name="新建场景").click()
    page.wait_for_timeout(400)
    shot(page, "scenario-editor-new", width)
    close_modal(page)

    page.goto(BASE + "/environments", wait_until="networkidle")
    page.get_by_role("button", name="新建环境").click()
    page.wait_for_timeout(400)
    shot(page, "environment-editor-new", width)
    close_modal(page)

    page.goto(BASE + "/systems", wait_until="networkidle")
    page.get_by_role("button", name="新建系统").click()
    page.wait_for_timeout(400)
    shot(page, "system-editor-new", width)
    close_modal(page)

    page.goto(BASE + "/changes", wait_until="networkidle")
    page.get_by_role("button", name="登记变更").click()
    page.wait_for_timeout(400)
    shot(page, "change-editor-new", width)
    close_modal(page)

    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(BASE + "/", wait_until="networkidle")
    if errors:
        print("PAGE ERRORS", width, errors)
    ctx.close()
    browser.close()


with sync_playwright() as pw:
    probe = pw.chromium.launch()
    p = probe.new_context().new_page()
    p.goto(BASE + "/", wait_until="networkidle")
    boot, failed = ids(p)
    probe.close()
    print("cases", len(boot["cases"]), "scenarios", len(boot["scenarios"]), "failed run", failed and failed["id"])
    for width in (1440, 1100, 720):
        capture(width, boot, failed, pw)
print("done ->", OUT)