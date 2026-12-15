#!/usr/bin/env python3
"""Live UI acceptance, with no API interception, mocks, or seeded application data.

Run from any directory: /absolute/path/to/.venv/bin/python scripts/verify_ui.py
Requires the existing web/dist build, root Newman dependencies, and system Chrome.
Only its temporary API/database, demo server, and Playwright browser are cleaned up.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener
import uuid

from playwright.sync_api import expect, sync_playwright
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from demo_target import create_server  # noqa: E402

ARTIFACTS = ROOT / "artifacts"
TERMINAL = {"passed", "failed", "error", "cancelled"}
ROUTES = [
    ("/", "回归工作台"), ("/systems", "系统 · 域 · 能力"),
    ("/cases", "测试用例"), ("/scenarios", "回归场景"),
    ("/environments", "环境管理"), ("/changes", "变更管理"),
    ("/impact", "影响关系"), ("/runs", "执行记录"),
    ("/settings", "工作区设置"), ("/import", "导入测试资产"),
    ("/regression", "发起回归测试"),
]


def check(condition, message):
    if not condition:
        raise AssertionError(message)


class Acceptance:
    def __init__(self, page, base, target, traffic, secret, scratch):
        self.page, self.base, self.target = page, base, target
        self.traffic, self.secret, self.scratch = traffic, secret, scratch
        self.opener = build_opener(ProxyHandler({}))
        self.failures, self.passes = [], []
        self.console, self.page_errors, self.http_errors = [], [], []
        self.mutations, self.failed_requests = [], []
        self.expected_http_errors = set()
        self.system = self.module = self.environment = None
        self.shop = self.golden = None
        page.on("console", lambda msg: self.console.append({
            "type": msg.type, "text": msg.text, "url": msg.location.get("url", "")
        }))
        page.on("pageerror", lambda error: self.page_errors.append(str(error)))
        page.on("response", self.response)
        page.on("request", self.request)
        page.on("requestfailed", lambda req: self.failed_requests.append((req.url, req.failure)))

    def response(self, response):
        if response.status >= 400:
            self.http_errors.append((response.url, response.status))

    def request(self, request):
        if request.url.startswith(self.base + "/api/") and request.method not in {"GET", "HEAD", "OPTIONS"}:
            self.mutations.append((request.method, request.url))

    def read(self, path):
        # Truth inspection only: every application mutation is a visible UI action.
        with self.opener.open(self.base + "/api" + path, timeout=5) as response:
            return json.load(response)

    def safe(self, value):
        return str(value).replace(self.secret, "[REDACTED]").replace("demo-token", "[REDACTED]")

    def section(self, name, action):
        print("CHECK:", name, flush=True)
        try:
            action()
        except Exception as error:
            detail = self.safe(f"{type(error).__name__}: {error}")
            self.failures.append((name, detail))
            print("FAIL:", name, detail, flush=True)
            # Keep independent checks running so a golden-path bug does not hide
            # responsive, retry, cancel, or browser diagnostics.
            for dialog in self.page.get_by_role("dialog").all():
                if dialog.is_visible():
                    self.page.keyboard.press("Escape")
        else:
            self.passes.append(name)
            print("PASS:", name, flush=True)

    def goto(self, path, heading=None):
        self.page.goto(self.base + path, wait_until="domcontentloaded")
        if heading:
            expect(self.page.get_by_role("heading", name=heading, exact=True)).to_be_visible()

    def save(self):
        dialog = self.page.get_by_role("dialog")
        dialog.get_by_role("button", name="保存", exact=True).click()
        expect(dialog).not_to_be_visible()

    def set_title(self, dialog, label, value):
        # 编辑器标题即入口：先点查看态按钮进入输入，再填写并 Enter 提交。
        dialog.get_by_role("button", name=re.compile("^" + re.escape(label) + "：")).click()
        field = dialog.get_by_label(label, exact=True)
        field.fill(value)
        field.press("Enter")

    def no_secret(self, value):
        text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
        check(self.secret not in text, "Environment secret value leaked")
        check("demo-token" not in text, "Runtime login token leaked")

    def empty_workspace(self):
        health = self.read("/health")
        check(health == {"status": "ok", "mode": "local", "worker": True}, f"Unexpected health: {health}")
        state = self.read("/bootstrap")
        for entity in ("systems", "domains", "modules", "environments", "cases", "scenarios", "changes", "runs"):
            check(state[entity] == [], f"Workspace was not seed-free: {entity}")
        check(not state["settings"]["ai"]["enabled"], "Rules test must not call an AI provider")
        self.goto("/", "回归工作台")
        expect(self.page.get_by_role("heading", name="等待第一次真实执行")).to_be_visible()

    def create_assets(self):
        page = self.page
        self.goto("/systems", "系统 · 域 · 能力")
        page.get_by_role("button", name="新建系统", exact=True).first.click()
        dialog = page.get_by_role("dialog")
        # Required HTML validation must prevent a request, not merely show a toast.
        before = len(self.mutations)
        dialog.get_by_role("button", name="保存", exact=True).click()
        check(not dialog.locator("form").evaluate("form => form.checkValidity()"), "Empty system form accepted")
        check(len(self.mutations) == before and self.read("/systems") == [], "Invalid form mutated the server")
        self.set_title(dialog, "系统名称", "Live 验收商城")
        dialog.get_by_label("系统标识").fill("live-acceptance-shop")
        self.save()
        self.system = self.read("/systems")[0]
        page.get_by_role("button", name="新建能力", exact=True).click()
        self.set_title(dialog, "能力名称", "订单与支付")
        dialog.get_by_label("所属系统").select_option(self.system["id"])
        domains = self.read("/domains")
        check(len(domains) == 1 and domains[0]["systemId"] == self.system["id"], "System creation did not seed a default domain")
        dialog.get_by_label("所属域").select_option(domains[0]["id"])
        dialog.get_by_label("代码路径").fill("src/orders/")
        self.save()
        self.module = self.read("/modules")[0]
        check(self.module["systemId"] == self.system["id"], "Capability mapping not persisted")
        check(self.module["domainId"] == domains[0]["id"], "Capability not linked to its domain")
        self.goto("/environments", "环境管理")
        page.get_by_role("button", name="新建环境", exact=True).click()
        self.set_title(dialog, "环境名称", "Live 独立动态端口环境")
        dialog.get_by_label("基础 URL").fill("not-an-http-url")
        before = len(self.mutations)
        dialog.get_by_role("button", name="保存", exact=True).click()
        expect(dialog.get_by_role("alert")).to_contain_text("基础 URL 必须")
        check(len(self.mutations) == before and self.read("/environments") == [], "Invalid URL persisted")
        dialog.get_by_label("基础 URL").fill(self.target)
        dialog.locator("summary", has_text="密钥：新增 / 替换 / 删除").click()
        dialog.get_by_label("新增 / 替换密钥").fill(json.dumps({"acceptanceSecret": self.secret}))
        self.save()
        self.environment = self.read("/environments")[0]
        self.no_secret(self.environment)
        self.no_secret(page.inner_text("body"))
        check(self.environment["secretKeys"] == ["acceptanceSecret"], "Secret key metadata missing")
        # 环境列表已改为紧凑单行 + 右栏详情：先点行选中，再从右栏进入编辑器。
        page.get_by_role("button", name=self.environment["name"], exact=True).click()
        page.get_by_role("button", name="编辑环境", exact=True).click()
        check(dialog.get_by_label("新增 / 替换密钥").input_value() == "{}", "Secret echoed in edit form")
        self.save()
        check(self.read("/environments")[0]["secretKeys"] == ["acceptanceSecret"], "Unchanged edit erased secret")
        print("  Persisted system/module/environment; invalid forms blocked; secret hidden and preserved.", flush=True)

    def import_collection(self, source):
        check(self.system and self.module, "System/module creation prerequisite failed")
        self.goto("/import", "导入测试资产")
        self.page.get_by_label("资产类型").select_option(label="Postman Collection")
        self.page.get_by_label("Collection JSON 文件", exact=True).set_input_files(source)
        self.page.get_by_label(re.compile(r"^目标系统")).select_option(self.system["id"])
        self.page.get_by_label("目标能力").select_option(self.module["id"])
        with self.page.expect_response(lambda r: r.url == self.base + "/api/import/postman" and r.request.method == "POST") as response:
            self.page.get_by_role("button", name="确认映射并导入", exact=True).click()
        check(response.value.ok, f"Postman import HTTP {response.value.status}: {response.value.text()}")
        expect(self.page.get_by_role("heading", name="导入完成", exact=True)).to_be_visible()
        result = response.value.json()
        self.no_secret(result)
        return result

    def malformed_import(self):
        self.goto("/import", "导入测试资产")
        self.page.get_by_label("资产类型").select_option(label="Postman Collection")
        before = len(self.mutations)
        self.page.get_by_label("Collection JSON 文件", exact=True).set_input_files({
            "name": "broken.postman_collection.json", "mimeType": "application/json", "buffer": b'{"info":'
        })
        expect(self.page.get_by_role("alert")).to_be_visible()
        self.page.get_by_label(re.compile(r"^目标系统")).select_option(self.system["id"])
        expect(self.page.get_by_role("button", name="确认映射并导入", exact=True)).to_be_disabled()
        check(len(self.mutations) == before, "Malformed JSON was submitted")
        check(self.read("/cases") == [] and self.read("/scenarios") == [], "Malformed import left partial assets")

    def import_shop(self):
        self.shop = self.import_collection(str(ROOT / "examples" / "shop.postman_collection.json"))
        check(self.shop["count"] == 4, f"Expected 4 imported requests: {self.shop['count']}")
        cases = self.read("/cases")
        check(len(cases) == 4 and all(c["automation"] == "postman" and c["moduleId"] == self.module["id"] for c in cases), "Imported case mappings incorrect")
        scenario = self.read("/scenarios/" + self.shop["scenarioId"])
        check([s["caseId"] for s in scenario["steps"]] == [c["id"] for c in self.shop["cases"]], "Imported request order changed")
        self.page.get_by_role("link", name="查看生成的场景", exact=True).click()
        expect(self.page.get_by_role("heading", name=scenario["name"], exact=True)).to_be_visible()
        expect(self.page.get_by_text("4 步", exact=False).first).to_be_visible()
        self.shop["name"] = scenario["name"]

    def submit_run(self, name):
        page = self.page
        page.get_by_role("button", name="下一步", exact=True).click()
        page.get_by_label("任务名称").fill(name)
        page.get_by_label("执行环境").select_option(self.environment["id"])
        expect(page.get_by_text("目标：" + self.target, exact=True)).to_be_visible()
        with page.expect_response(lambda r: r.url == self.base + "/api/runs" and r.request.method == "POST") as response:
            page.get_by_role("button", name="创建并开始执行", exact=True).click()
        check(response.value.ok, f"Create run HTTP {response.value.status}: {response.value.text()}")
        run = response.value.json()
        page.wait_for_url(self.base + "/runs/" + run["id"])
        expect(page.get_by_role("heading", name="执行摘要", exact=False)).to_be_visible()
        return run

    def wait_run(self, identifier, timeout=90):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            run = self.read("/runs/" + identifier)
            if run["status"] in TERMINAL and run.get("finishedAt"):
                expect(self.page.locator(f".panel-title .badge.{run['status']}")).to_be_visible(timeout=10000)
                expect(self.page.get_by_role("button", name="HTML", exact=True)).to_be_enabled()
                self.no_secret(run)
                return run
            self.page.wait_for_timeout(150)  # Bounded state polling, also dispatches browser events.
        raise AssertionError(f"Run {identifier} did not terminate within {timeout}s; last state: {self.safe(run)}")

    def golden_path(self):
        check(self.shop is not None, "Shop import prerequisite failed")
        page = self.page
        self.goto("/changes", "变更管理")
        page.get_by_role("button", name="登记变更", exact=True).first.click()
        dialog = page.get_by_role("dialog")
        self.set_title(dialog, "变更标题", "Live 修改订单支付状态")
        dialog.get_by_label("粘贴代码 Diff").fill(
            "diff --git a/src/orders/pay.py b/src/orders/pay.py\n--- a/src/orders/pay.py\n+++ b/src/orders/pay.py\n@@ -1 +1 @@\n-status = 'created'\n+status = 'paid'"
        )
        self.save()
        change = self.read("/changes")[0]
        # 列表选中即右栏详情：分析影响改为选中按钮，分析在右栏一键触发。
        page.get_by_role("main").get_by_role("button", name="分析影响", exact=True).click()
        with page.expect_response(lambda r: r.url == self.base + "/api/analyze") as response:
            page.get_by_role("button", name="立即分析", exact=True).click()
        check(response.value.ok, f"Rules analysis HTTP {response.value.status}")
        analysis = response.value.json()
        check(analysis["provider"] == "rules", "Analysis did not use real rules")
        check(self.module["id"] in analysis["impactedModuleIds"], "Diff did not match module path")
        check({c["id"] for c in self.shop["cases"]} <= {r["caseId"] for r in analysis["recommendations"]}, "Rules failed to recommend imported cases")
        check(self.shop["scenarioId"] in analysis["scenarioIds"], "Rules failed to recommend the shop scenario")
        page.get_by_role("link", name="发起回归验证", exact=True).click()
        expect(page.get_by_text("规则分析（未启用模型）", exact=True).first).to_be_visible()
        page.get_by_role("button", name="下一步", exact=True).click()
        expect(page.get_by_role("checkbox", name=re.compile(re.escape(self.shop["name"])))).to_be_checked()
        check(page.get_by_role("checkbox").evaluate_all("items => items.filter(item => item.checked).length") == 1,
              "Recommended scenario also selected its dependent cases for standalone execution")
        run = self.submit_run("Live 商城四步真实回归")
        self.golden = self.wait_run(run["id"])
        run = self.golden
        check(run["status"] == "passed", f"Golden run did not pass: {self.safe(run)}")
        check(run["caseIds"] == [] and run["scenarioIds"] == [self.shop["scenarioId"]], "Wrong execution selection")
        check(run["changeId"] == change["id"] and run["analysis"]["provider"] == "rules", "Change analysis not persisted in run")
        check(run["environmentId"] == self.environment["id"], "Wrong selected environment")
        check(run["stats"] == {"total": 1, "passed": 1, "failed": 0, "blocked": 0, "skipped": 0},
              f"Scenario summary incorrect: {self.safe(run['stats'])}")
        steps = run["results"][0]["steps"]
        check(len(steps) == 4, f"Expected four real results: {len(steps)}")
        expected_names = [c["title"] for c in self.shop["cases"]]
        check([s["name"] for s in steps] == expected_names, "Step execution order changed")
        for step, status in zip(steps, (200, 201, 200, 200)):
            check(step["status"] == "passed" and step["response"]["status"] == status, f"Step failed: {self.safe(step)}")
            check(step["assertions"] and all(a["passed"] for a in step["assertions"]), f"Missing/pending real assertion: {step['name']}")
        order = json.loads(steps[-1]["response"]["body"])
        check(order["status"] == "paid" and order["total"] == 99, "Demo target order state incorrect")
        actual = [(x["method"], x["path"], x["status"]) for x in self.traffic]
        check(actual == [("POST", "/login", 200), ("POST", "/orders", 201),
                         ("POST", f"/orders/{order['id']}/pay", 200), ("GET", f"/orders/{order['id']}", 200)],
              f"Unexpected independent demo traffic: {actual}")
        check(all(x["authenticated"] for x in self.traffic[1:]), "Login token did not reach downstream requests")
        # Expand real visible result rows, not just the API's persisted truth.
        page.locator("details.result-row > summary").first.click()
        expect(page.locator(".result-steps details.result-row")).to_have_count(4)
        for result in page.locator(".result-steps details.result-row").all():
            expect(result.locator("summary .badge.passed")).to_be_visible()
            result.locator(":scope > summary").click()
            expect(result.get_by_role("heading", name=re.compile("断言结果"))).to_be_visible()
        self.no_secret(page.inner_text("body"))
        print(f"  run={run['id']} scenario=passed; steps=4/4; HTTP=200,201,200,200; paid order={order['id']}", flush=True)

    def reports(self):
        check(self.golden and self.golden["status"] == "passed", "Passing golden run required for report checks")
        self.goto("/runs/" + self.golden["id"], self.golden["name"])
        for format in ("html", "json", "md"):
            with self.page.expect_download() as download:
                self.page.get_by_role("button", name=format.upper(), exact=True).click()
            item = download.value
            check(item.failure() is None, f"Download failed: {format}")
            check(item.suggested_filename == f"regress-radar-{self.golden['id']}.{format}", f"Wrong report filename: {item.suggested_filename}")
            destination = self.scratch / ("report." + format)
            item.save_as(str(destination))
            text = destination.read_text()
            self.no_secret(text)
            check(self.golden["name"] in text, "Report missing real run name")
            for step in self.golden["results"][0]["steps"]:
                check(step["name"] in text, f"Report missing step {step['name']}")
                for assertion in step["assertions"]:
                    check(assertion["name"] in text, "Report missing actual Newman assertion")
            if format == "json":
                report = json.loads(text)
                check(report["id"] == self.golden["id"] and report["status"] == "passed", "JSON report is not the selected passed run")
                check(len(report["results"][0]["steps"]) == 4 and all(s["status"] == "passed" for s in report["results"][0]["steps"]), "JSON report step outcomes incorrect")
            else:
                if format == "md":
                    check(text.count("结果：通过") == 5, "Report missing passed scenario/four step outcomes")
                else:
                    check(len(re.findall(r'<h[34]>[^<]*<span class="badge b-passed">', text)) == 5,
                          "Report missing passed scenario/four step outcomes")
            if format == "html":
                check("<html" in text.lower() and "<h1>" in text.lower() and "<main>" in text.lower(), "HTML report is not structured HTML")
            print(f"  Downloaded {format.upper()} report: {len(text.encode())} bytes; all four steps; no secret/token.", flush=True)

    def dependency_deletion(self):
        check(self.shop is not None, "Imported assets required for dependency protection")
        for route, kind, entity in [
            ("/systems", "systems", self.system),
            ("/systems", "modules", self.module),
            ("/cases", "cases", self.shop["cases"][0]),
        ]:
            self.goto(route)
            name = entity.get("name", entity.get("title"))
            if kind == "cases":
                row = self.page.locator("table tbody tr").filter(has=self.page.get_by_role("button", name=name, exact=True))
                row.locator("summary", has_text="更多操作").click()
            label = self.system["name"] + " / " + name if kind == "modules" else name
            self.page.get_by_role("button", name="删除 " + label, exact=True).click()
            url = self.base + f"/api/{kind}/{entity['id']}"
            self.expected_http_errors.add((url, 409))
            with self.page.expect_response(lambda r: r.url == url and r.request.method == "DELETE") as response:
                self.page.get_by_role("dialog").get_by_role("button", name="确认删除", exact=True).click()
            check(response.value.status == 409, f"Dependent {kind} deletion was not rejected")
            expect(self.page.get_by_role("dialog").get_by_role("alert")).to_contain_text(
                re.compile(r"referenced|仍被其他记录引用")
            )
            check(self.read(f"/{kind}/{entity['id']}")["id"] == entity["id"], "Rejected deletion removed entity")
            self.page.get_by_role("dialog").get_by_role("button", name="保留", exact=True).click()

    def auxiliary_collection(self, slow=False):
        name = "Live 慢脚本取消" if slow else "Live 故意失败后重试"
        script = ["pm.test('live health response', () => pm.response.to.have.status(200));", "setTimeout(function () {}, 20000);"] if slow else ["pm.test('intentional expected 418', () => pm.response.to.have.status(418));"]
        collection = {
            "info": {"name": name, "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json"},
            "item": [{"name": name, "request": {"method": "GET", "url": "{{baseUrl}}/health",
                      "header": [{"key": "X-Acceptance-Secret", "value": "{{acceptanceSecret}}"}]},
                      "event": [{"listen": "test", "script": {"exec": script}}]}],
        }
        imported = self.import_collection({"name": "live-control.postman_collection.json", "mimeType": "application/json", "buffer": json.dumps(collection).encode()})
        self.page.get_by_role("link", name="查看生成的场景", exact=True).click()
        self.page.get_by_role("link", name="执行场景", exact=True).click()
        scenario_panel = self.page.locator("section.panel").filter(has=self.page.get_by_role("heading", name=re.compile(r"^回归场景 ·")))
        expect(scenario_panel.get_by_role("checkbox", name=re.compile(re.escape(name)))).to_be_checked()
        return imported, self.submit_run(name)

    def retry_failure(self):
        before = len(self.traffic)
        _, initial = self.auxiliary_collection()
        failed = self.wait_run(initial["id"])
        check(failed["status"] == "failed", f"Intentional assertion should fail: {self.safe(failed)}")
        step = failed["results"][0]["steps"][0]
        check(step["response"]["status"] == 200 and any(not a["passed"] for a in step["assertions"]), "Not a real assertion failure")
        expect(self.page.locator(".panel-title .badge.failed")).to_be_visible()
        with self.page.expect_response(lambda r: r.url == self.base + f"/api/runs/{failed['id']}/retry") as response:
            self.page.get_by_role("button", name="按原快照重试失败项", exact=True).click()
            self.page.get_by_role("dialog").get_by_role("button", name="按原快照重试失败项", exact=True).click()
        check(response.value.ok, f"Retry HTTP {response.value.status}")
        retry = response.value.json()
        check(retry["id"] != failed["id"], "Retry reused original run ID")
        self.page.wait_for_url(self.base + "/runs/" + retry["id"])
        retry = self.wait_run(retry["id"])
        check(retry["status"] == "failed" and retry["scenarioIds"] == failed["scenarioIds"], "Retry did not retain failing scope")
        check(self.read("/runs/" + failed["id"])["status"] == "failed", "Retry modified original result")
        calls = self.traffic[before:]
        check(len(calls) == 2 and all(c["path"] == "/health" and c["secret_received"] for c in calls), "Retry did not make two real calls with preserved environment secret")
        print(f"  Real assertion failure {failed['id']} -> retry {retry['id']}; both failed as expected; secret reached target twice.", flush=True)

    def cancel_slow(self):
        before = len(self.traffic)
        _, initial = self.auxiliary_collection(slow=True)
        deadline = time.monotonic() + 15
        while len(self.traffic) == before and time.monotonic() < deadline:
            self.page.wait_for_timeout(100)
        check(len(self.traffic) == before + 1, "Slow Newman request never reached the demo target")
        check(self.read("/runs/" + initial["id"])["status"] == "running", "Slow run not actively executing")
        started = time.monotonic()
        self.page.get_by_role("button", name="取消执行", exact=True).click()
        run = self.wait_run(initial["id"], timeout=12)
        check(run["status"] == "cancelled", f"Cancel not persisted: {self.safe(run)}")
        check(run["results"][0]["steps"][0]["status"] == "cancelled", "Active Newman step was not cancelled")
        check(time.monotonic() - started < 12, "Cancellation waited for the full 20-second script")
        expect(self.page.locator(".panel-title .badge.cancelled")).to_be_visible()
        print(f"  Cancelled active Newman run {run['id']} after real /health response in {time.monotonic() - started:.2f}s.", flush=True)

    def responsive(self):
        page = self.page
        overflows = []

        def wait_inert(expected, message):
            # inert 由路由提交后的 passive effect 翻转，可能晚于标题可见一帧；轮询等待而非一次性读取。
            try:
                page.wait_for_function("expected => document.querySelector('.sidebar').inert === expected",
                                       arg=expected, timeout=5000)
                ok = True
            except PlaywrightTimeoutError:
                ok = False
            check(ok, message)

        for width, height, filename in [(1440, 1000, "live-desktop.png"), (390, 844, "live-mobile.png")]:
            page.set_viewport_size({"width": width, "height": height})
            for route, heading in ROUTES:
                self.goto(route, heading)
                size = page.evaluate("({width: innerWidth, scroll: document.documentElement.scrollWidth})")
                if size["scroll"] > size["width"]:
                    overflows.append(f"{width}px {route}: scrollWidth={size['scroll']}")
            self.goto("/", "回归工作台")
            if width == 390:
                wait_inert(True, "Closed mobile navigation is focusable")
            # artifacts/ is deliberately pre-existing; never create it implicitly.
            check(ARTIFACTS.is_dir(), f"Missing artifact directory: {ARTIFACTS}")
            page.screenshot(path=str(ARTIFACTS / filename), full_page=True)
            if width == 390:
                page.get_by_role("button", name="打开导航菜单", exact=True).click()
                wait_inert(False, "Open mobile navigation remains inert")
            page.get_by_role("link", name="工作区设置", exact=True).click()
            expect(page.get_by_role("heading", name="工作区设置", exact=True)).to_be_visible()
            if width == 390:
                wait_inert(True, "Navigation did not close after mobile route selection")
                page.get_by_role("button", name="打开导航菜单", exact=True).click()
                page.keyboard.press("Escape")
                wait_inert(True, "Escape did not close mobile menu")
        check(not overflows, "Horizontal page overflow: " + "; ".join(overflows))
        print("  11 routes at 1440/390: no overflow; desktop/mobile navigation; screenshots captured.", flush=True)

    def browser_diagnostics(self):
        unexpected_http = [entry for entry in self.http_errors if entry not in self.expected_http_errors]
        unexpected_console = []
        expected_console = []
        for message in self.console:
            if message["type"] not in {"error", "warning"}:
                continue
            # Chrome emits a resource error for intentionally rejected DELETEs.
            # Allow only the exact URL + status that the test explicitly asserted.
            expected = any(message["url"] == url and re.search(rf"\b{status}\b", message["text"])
                           and message["text"].startswith("Failed to load resource:")
                           for url, status in self.expected_http_errors)
            (expected_console if expected else unexpected_console).append(message)
        unexpected_requests = [entry for entry in self.failed_requests if entry[1] != "net::ERR_ABORTED"]
        self.no_secret(self.console)
        self.no_secret(self.page_errors)
        check(not self.page_errors, f"Browser pageerrors: {self.page_errors}")
        check(not unexpected_console, f"Unexpected console warnings/errors: {unexpected_console}")
        check(not unexpected_http, f"Unexpected browser HTTP failures: {unexpected_http}")
        check(not unexpected_requests, f"Browser network failures: {unexpected_requests}")
        print(f"  pageerrors=0, unexpected console/HTTP/network errors=0; expected dependency 409 console entries={len(expected_console)}.", flush=True)

    def run(self):
        for name, action in [
            ("seed-free local API + worker", self.empty_workspace),
            ("UI assets, invalid forms, secret preservation", self.create_assets),
            ("malformed Postman upload is atomic", self.malformed_import),
            ("real shop upload and ordered mapping", self.import_shop),
            ("change -> rules -> selected scenario -> four real Newman steps", self.golden_path),
            ("real HTML/JSON/Markdown report downloads and redaction", self.reports),
            ("dependency-protected UI deletions", self.dependency_deletion),
            ("retry a real failing Newman assertion", self.retry_failure),
            ("cancel an active slow Newman script", self.cancel_slow),
            ("responsive routes and navigation + screenshots", self.responsive),
            ("browser console, pageerrors, and network", self.browser_diagnostics),
        ]:
            self.section(name, action)
        print(f"RESULT: {len(self.passes)} passed, {len(self.failures)} failed; UI mutations={len(self.mutations)}; independent target requests={len(self.traffic)}", flush=True)
        for name, detail in self.failures:
            print(f"BLOCKER [{name}]: {detail}", flush=True)
        return not self.failures


def stop_api(process):
    if process is None:
        return
    if process.poll() is None:
        process.terminate()  # Give the worker time to cancel/drain its own children.
        try:
            process.wait(timeout=12)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=5)
    # Its private session may contain a child after an abnormal API exit.
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass


def main():
    check(ARTIFACTS.is_dir(), f"Expected existing artifacts directory: {ARTIFACTS}")
    check((ROOT / "web/dist/index.html").is_file(), "Build frontend before running this script")
    check((ROOT / "node_modules/newman/package.json").is_file(), "Install root Newman dependencies first")
    python = ROOT / ".venv/bin/python"
    check(python.is_file(), f"Missing Python environment: {python}")
    secret = "live-secret-" + uuid.uuid4().hex
    traffic = []
    server = create_server("127.0.0.1", 0)
    original = server.RequestHandlerClass

    class ObservedDemoHandler(original):
        def log_request(self, code="-", size="-"):
            # Observe actual target responses; never replace a route or response.
            traffic.append({"method": self.command, "path": self.path, "status": int(code),
                            "authenticated": self.headers.get("Authorization") == "Bearer demo-token",
                            "secret_received": self.headers.get("X-Acceptance-Secret") == secret})

    server.RequestHandlerClass = ObservedDemoHandler
    target_thread = threading.Thread(target=server.serve_forever, daemon=True)
    target_thread.start()
    process = None
    try:
        with tempfile.TemporaryDirectory(prefix="radar-live-ui-") as directory:
            scratch = Path(directory)
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener, (scratch / "api.log").open("w+") as log:
                listener.bind(("127.0.0.1", 0))
                listener.listen(128)
                port = listener.getsockname()[1]
                base = f"http://127.0.0.1:{port}"
                target = f"http://127.0.0.1:{server.server_port}"
                env = dict(os.environ, RADAR_MODE="local", RADAR_WORKER="1", RADAR_HOST="127.0.0.1",
                           RADAR_PORT=str(port), RADAR_DATA_DIR=directory, PYTHONUNBUFFERED="1", DATABASE_URL="")
                print(f"Isolated API={base}; independent demo={target}; temporary data={directory}", flush=True)
                process = subprocess.Popen(
                    [str(python), "-m", "uvicorn", "backend.app:app", "--fd", str(listener.fileno()), "--log-level", "warning"],
                    cwd=str(ROOT), env=env, pass_fds=(listener.fileno(),), start_new_session=True,
                    stdout=log, stderr=subprocess.STDOUT,
                )
                opener = build_opener(ProxyHandler({}))
                deadline = time.monotonic() + 20
                try:
                    while True:
                        check(process.poll() is None, "Own API exited during startup")
                        try:
                            with opener.open(base + "/api/health", timeout=1) as response:
                                if response.status == 200:
                                    break
                        except (URLError, TimeoutError, socket.timeout, ConnectionError):
                            check(time.monotonic() < deadline, "Own API did not become healthy")
                            time.sleep(0.1)
                    listener.close()  # Uvicorn owns the inherited socket from now on.
                    with sync_playwright() as playwright:
                        browser = playwright.chromium.launch(channel="chrome", headless=True)
                        try:
                            context = browser.new_context(viewport={"width": 1440, "height": 1000}, device_scale_factor=1, accept_downloads=True)
                            page = context.new_page()
                            page.set_default_timeout(12000)
                            suite = Acceptance(page, base, target, traffic, secret, scratch)
                            success = suite.run()
                        finally:
                            browser.close()
                    return 0 if success else 1
                finally:
                    stop_api(process)
                    process = None
                    log.flush()
                    log.seek(0)
                    logs = log.read()
                    if logs.strip():
                        print("Own API diagnostics:\n" + logs[-12000:].replace(secret, "[REDACTED]").replace("demo-token", "[REDACTED]"), flush=True)
    finally:
        stop_api(process)
        server.shutdown()
        server.server_close()
        target_thread.join(timeout=3)
        print("Cleanup: own API/worker, demo target, browser, and temporary data closed; shared services untouched.", flush=True)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
