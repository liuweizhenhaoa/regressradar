#!/usr/bin/env python3
"""Verify UI concurrency, paginated runs, and type correctness with real API responses."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
from threading import Thread
import time
import traceback
from urllib.parse import parse_qs, urlsplit
import uuid

from fastapi.testclient import TestClient
from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.app import create_app
from backend.config import Config

BASE = "http://127.0.0.1:8765"
OUT = ROOT / "artifacts/edge-ui.json"
ACTIVE = {"queued", "running"}
REPORT = {"startedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "base": BASE,
          "scope": "Analysis provenance, serialized polling/mutations, paginated counts, and type/automation correctness", "checks": {}}


def digest(body):
    return hashlib.sha256(body).hexdigest()


def save():
    OUT.write_text(json.dumps(REPORT, ensure_ascii=False, indent=2), encoding="utf-8")


def require(value, message):
    if not value:
        raise AssertionError(message)


def live_counts(state):
    counts = state["runCounts"]
    require(isinstance(counts["total"], int) and isinstance(counts["active"], int)
            and 0 <= counts["active"] <= counts["total"], "Invalid bootstrap runCounts")
    require(len(state["runs"]) == min(5, counts["total"]), "Bootstrap must contain only the latest five runs")
    return {**{kind: len(state[kind]) for kind in ("systems", "modules", "cases", "scenarios", "changes", "environments")},
            "runs": counts["total"], "active_runs": counts["active"]}


def is_runs_list_url(url):
    # A glob ending in /runs misses pagination; /runs** also catches detail/cancel.
    return urlsplit(url).path == "/api/runs"


@contextmanager
def http_control():
    """Own a real loopback target with a nonce, independent of any deployed service."""
    marker = uuid.uuid4().hex
    path = "/edge-" + marker
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append({"method": "GET", "path": self.path})
            body = json.dumps({"probe": marker}).encode()
            self.send_response(200 if self.path == path else 404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield {"baseUrl": f"http://127.0.0.1:{server.server_port}", "path": path, "marker": marker, "hits": hits}
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


async def get(api, path):
    response = await api.get(BASE + "/api" + path)
    require(response.ok, f"GET {path}: {response.status}")
    return await response.json()


async def post(api, path, data=None):
    response = await api.post(BASE + "/api" + path, data=data)
    require(response.ok, f"POST {path}: {response.status}: {await response.text()}")
    return await response.json()


async def cancel_own_run(api, run_id):
    current = await get(api, "/runs/" + run_id)
    if current["status"] in ACTIVE:
        await post(api, "/runs/" + run_id + "/cancel")
        deadline = time.monotonic() + 10
        while current["status"] in ACTIVE:
            require(time.monotonic() < deadline, "Own test run did not finish cancellation")
            await asyncio.sleep(.1)
            current = await get(api, "/runs/" + run_id)
    return current["status"]


def selection(analysis, state):
    scenario_ids = analysis["scenarioIds"]
    covered = {step["caseId"] for scenario in state["scenarios"]
               if scenario["id"] in scenario_ids for step in scenario["steps"]}
    return {"caseIds": [r["caseId"] for r in analysis["recommendations"] if r["caseId"] not in covered],
            "scenarioIds": scenario_ids}


async def checked_ids(page, state):
    titles = await page.locator(".check-card").evaluate_all("""cards => cards
      .filter(c => c.querySelector('input[type=checkbox]').checked)
      .map(c => c.querySelector('.check-card-title').textContent)""")
    return {"titles": titles,
            "caseIds": [c["id"] for c in state["cases"] if c["title"] in titles],
            "scenarioIds": [s["id"] for s in state["scenarios"] if s["name"] in titles]}


async def race(browser, api, state):
    result = REPORT["checks"]["analysis_race"] = {
        "conditioning": "Hold real analyze or post-analysis bootstrap responses; forward bodies unchanged. Failure cases abort the transport, never synthesize API results.",
        "status": "in_progress", "variants": {}}
    a = next(c for c in state["changes"] if c["title"] == "验收 · 订单金额校验调整")
    b = next(c for c in state["changes"] if "未映射路径" in c["title"])
    result.update(A=a["id"], B=b["id"])
    failures = []
    for variant in ("A_B", "A_B_A", "unlink", "stale_failure", "current_failure", "unmount", "bootstrap_wait", "clear_completed"):
        entry = result["variants"][variant] = {}
        context = await browser.new_context()
        page = await context.new_page()
        page.set_default_timeout(6000)
        release, fetched, delivered = asyncio.Event(), asyncio.Event(), asyncio.Event()
        try:
            await page.goto(BASE + "/regression")
            dropdown = page.get_by_label("关联变更", exact=False)
            next_button = page.get_by_role("button", name="下一步", exact=True)
            await dropdown.select_option(a["id"])

            async def hold(route):
                response = await route.fetch()
                body = await response.body()
                entry.update(request=route.request.post_data_json if route.request.method == "POST" else None,
                             upstream_status=response.status, body_sha256=digest(body))
                if variant != "bootstrap_wait":
                    entry["analysis"] = json.loads(body)
                fetched.set()
                await release.wait()
                if variant in ("stale_failure", "current_failure"):
                    await route.abort("failed")
                    entry["transport_aborted"] = True
                else:
                    await route.fulfill(response=response, body=body)
                    entry["fulfilled_sha256"] = digest(body)
                delivered.set()

            if variant == "clear_completed":
                async with page.expect_response(lambda r: r.url.endswith("/api/analyze")) as pending:
                    await page.get_by_role("button", name="运行规则分析", exact=True).click()
                entry["analysis"] = await (await pending.value).json()
                await expect(next_button).to_be_enabled()
                await next_button.click()
                await expect(page.get_by_label("搜索回归资产", exact=True)).to_be_visible()
                entry["before_switch"] = await checked_ids(page, state)
                require(entry["before_switch"]["titles"], "A must recommend a nonempty scope")
                await page.get_by_role("button", name="上一步", exact=True).click()
                await dropdown.select_option("")
            else:
                await page.route("**/api/bootstrap" if variant == "bootstrap_wait" else "**/api/analyze", hold)
                if variant == "unmount":
                    # Let the cached fresh analysis adopt deterministically before the held
                    # POST, so the persisted draft carries that scope into the unmount.
                    await expect(page.get_by_text("影响分析结果", exact=True)).to_be_visible()
                    await page.get_by_role("button", name="重新分析", exact=True).click()
                else:
                    await page.get_by_role("button", name="运行规则分析", exact=True).click()
                await asyncio.wait_for(fetched.wait(), 10)
                if variant == "unmount":
                    await page.locator(".sidebar").get_by_role("link", name="变更管理", exact=True).click()
                elif variant != "current_failure":
                    await dropdown.select_option("" if variant == "unlink" else b["id"])
                    if variant == "A_B_A":
                        await dropdown.select_option(a["id"])
                        # Re-selecting A adopts its cached fresh analysis even while a stale
                        # POST is in flight; once delivered, the discarded response must not
                        # alter the adopted scope or raise an error.
                        await expect(page.get_by_text("影响分析结果", exact=True)).to_be_visible()
                        release.set()
                        await asyncio.wait_for(delivered.wait(), 10)
                        await page.wait_for_timeout(400)
                        require(await page.locator("main [role=alert]").count() == 0,
                                "Interrupted analyze response must not error the adopted selection")
                        await expect(page.get_by_text("影响分析结果", exact=True)).to_be_visible()
                        await expect(next_button).to_be_enabled()
                        await next_button.click()
                        await expect(page.get_by_label("搜索回归资产", exact=True)).to_be_visible()
                        adopted = await checked_ids(page, state)
                        require(adopted["titles"], "Re-selected A must adopt its cached recommended scope")
                        entry["adopted_scope"] = adopted
                        await page.get_by_role("button", name="上一步", exact=True).click()
                        await dropdown.select_option("")
                        await next_button.click()
                        await expect(page.get_by_label("搜索回归资产", exact=True)).to_be_visible()
                        entry["after_switch"] = await checked_ids(page, state)
                        require(not entry["after_switch"]["titles"], "Unlinked source retained adopted selections")
                        entry["status"] = "passed"
                        continue
                if variant == "unmount":
                    # Observe mutate's bootstrap completion, not an enabled button before it starts.
                    async with page.expect_response(lambda r: r.url.endswith("/api/bootstrap")) as refreshed:
                        release.set()
                    bootstrap_response = await refreshed.value
                    entry["post_unmount_bootstrap_sha256"] = digest(await bootstrap_response.body())
                else:
                    release.set()
                await asyncio.wait_for(delivered.wait(), 10)
                if variant == "unmount":
                    await expect(page.get_by_role("button", name="刷新工作区数据", exact=True)).to_be_enabled()
                    await page.locator(".sidebar").get_by_role("link", name="发起回归", exact=True).click()
                    # Draft restore revalidates the linked change's analysis asynchronously.
                    await expect(page.get_by_text("影响分析结果", exact=True)).to_be_visible()
                await expect(next_button).to_be_enabled()
                if variant == "current_failure":
                    await expect(page.locator("main [role=alert]")).to_be_visible()
                    await next_button.click()
                    await expect(dropdown).to_be_visible()
                    entry["status"] = "passed"
                    continue
                require(await page.locator("main [role=alert]").count() == 0,
                        "Stale failure must not set the current selection's error")

            if variant != "unmount":
                require(await page.get_by_text("影响分析结果", exact=True).count() == 0,
                        "Stale analysis must not be rendered for a different selection generation")
            await next_button.click()
            if variant not in ("unlink", "unmount", "clear_completed"):
                await expect(page.get_by_text("请先分析所选变更，或选择不关联变更。", exact=True)).to_be_visible()
                await expect(dropdown).to_be_visible()
                # Unlink after the rejected advance: there must be no inherited scope.
                await dropdown.select_option("")
                await next_button.click()
            await expect(page.get_by_label("搜索回归资产", exact=True)).to_be_visible()
            entry["after_switch"] = await checked_ids(page, state)
            if variant == "unmount":
                # Draft persistence intentionally restores the same change's scope; it must
                # match that change's fresh analysis provenance, never a stale generation.
                expected = selection(entry["analysis"], state)
                restored = entry["after_switch"]
                require(set(restored["caseIds"]) == set(expected["caseIds"]) and set(restored["scenarioIds"]) == set(expected["scenarioIds"]),
                        "Restored draft scope must match the same change's fresh analysis")
            else:
                require(not entry["after_switch"]["titles"], "Changed/unlinked source retained old recommended selections")
            entry["status"] = "passed"
        except Exception as error:
            entry.update(status="failed", error=str(error))
            failures.append(variant + ": " + str(error))
        finally:
            release.set()
            await context.close()
            save()

    # Positive control: only fresh analysis may seed and submit an associated scope.
    context = await browser.new_context()
    page = await context.new_page()
    try:
        await page.goto(BASE + "/regression")
        await page.get_by_label("关联变更", exact=False).select_option(a["id"])
        async with page.expect_response(lambda r: r.url.endswith("/api/analyze")) as pending:
            await page.get_by_role("button", name="运行规则分析", exact=True).click()
        analysis = await (await pending.value).json()
        await expect(page.get_by_role("button", name="下一步", exact=True)).to_be_enabled()
        await page.get_by_role("button", name="下一步", exact=True).click()
        await expect(page.get_by_label("搜索回归资产", exact=True)).to_be_visible()
        expected = selection(analysis, state)
        actual = await checked_ids(page, state)
        require(set(actual["caseIds"]) == set(expected["caseIds"]) and set(actual["scenarioIds"]) == set(expected["scenarioIds"]), "Fresh analysis did not select its own scope")
        await page.get_by_role("button", name="下一步", exact=True).click()
        environment = next(e for e in state["environments"] if e["name"] == "验收 · 交易联调环境")
        await page.get_by_label("执行环境 *", exact=False).select_option(environment["id"])
        captured = asyncio.Event()
        async def capture_only(route):
            result["fresh_submit_request"] = route.request.post_data_json
            await route.abort("aborted")
            captured.set()
        await page.route("**/api/runs", capture_only)
        await page.get_by_role("button", name="创建并开始执行", exact=True).click()
        await asyncio.wait_for(captured.wait(), 10)
        payload = result["fresh_submit_request"]
        require(payload["changeId"] == a["id"] and set(payload["caseIds"]) == set(expected["caseIds"]) and set(payload["scenarioIds"]) == set(expected["scenarioIds"]), "Submitted scope has wrong provenance")
        result["submit_note"] = "Captured browser-generated request, aborted before persistence"
    finally:
        await context.close()
        save()
    require(not failures, "\n".join(failures))
    result.update(status="passed", outcome="Old success/failure cannot affect a new selection generation; unlink clears scope; unmount restores a draft whose scope matches the same change's fresh analysis; fresh analysis alone can advance and submit")


async def polling(browser, api, state):
    result = REPORT["checks"]["polling_starvation"] = {"conditioning": "Initial bootstrap unchanged and fast; all subsequent actual bootstrap bodies delayed 1600ms via route.fetch/fulfill", "status": "in_progress", "responses": []}
    context = await browser.new_context()
    page = await context.new_page()
    page.set_default_timeout(10000)
    run_id = None
    delivered_cancelled = asyncio.Event()
    first_fetch = asyncio.Event()
    request_index = 0
    in_flight = 0
    max_in_flight = 0
    start = time.monotonic()
    try:
        scene = next(s for s in state["scenarios"] if s["name"] == "验收 · 取消与超时验证（含25秒等待）")
        environment = next(e for e in state["environments"] if e["name"] == "验收 · 交易联调环境")
        run_input = {"name": "验收 · 竞态诊断 " + uuid.uuid4().hex[:10], "environmentId": environment["id"],
                     "caseIds": [], "scenarioIds": [scene["id"]], "parallel": 1, "retries": 0, "failFast": False}
        created = await post(api, "/runs", run_input)
        run_id = created["id"]
        result.update(runId=run_id, created=created, request=run_input)
        save()
        deadline = time.monotonic() + 8
        while True:
            current = await get(api, "/runs/" + run_id)
            if current["status"] == "running":
                break
            require(current["status"] in ACTIVE and time.monotonic() < deadline, "Own slow run did not start")
            await asyncio.sleep(0.1)
        result["running_server_state"] = {k: current[k] for k in ("id", "status", "stats")}

        async def condition(route):
            nonlocal request_index, in_flight, max_in_flight
            request_index += 1
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
            index = request_index
            entry = {"index": index, "started_ms": round((time.monotonic() - start) * 1000)}
            result["responses"].append(entry)
            response = await route.fetch()
            body = await response.body()
            data = json.loads(body)
            own = next(r for r in data["runs"] if r["id"] == run_id)
            entry.update(status=response.status, server_run_status=own["status"], sha256=digest(body),
                         run_counts=data["runCounts"], run_rows=len(data["runs"]),
                         upstream_ms=round((time.monotonic() - start) * 1000))
            delay = 1.6 if index > 1 else 0
            entry["added_delay_ms"] = round(delay * 1000)
            if index > 1:
                first_fetch.set()
            if delay:
                await asyncio.sleep(delay)
            await route.fulfill(response=response, body=body)
            in_flight -= 1
            entry.update(delivered_ms=round((time.monotonic() - start) * 1000), delivered_sha256=digest(body))
            if own["status"] == "cancelled":
                delivered_cancelled.set()

        await page.route("**/api/bootstrap", condition)
        await page.goto(BASE + "/")
        row = page.locator("tr").filter(has=page.get_by_role("link", name=run_input["name"], exact=True))
        await expect(row).to_be_visible()
        result["initial_row"] = await row.inner_text()
        result["initial_stat"] = await page.locator(".workspace-inventory").inner_text()
        initial_counts = result["responses"][0]["run_counts"]
        await expect(page.locator('.workspace-inventory a[href="/runs"] strong')).to_have_text(str(initial_counts["total"]))
        await expect(page.locator(".hero")).to_contain_text(f"{initial_counts['active']} 个任务进行中")
        await asyncio.wait_for(first_fetch.wait(), 5)
        cancellation = await post(api, "/runs/" + run_id + "/cancel")
        result["own_cancel_response"] = {k: cancellation[k] for k in ("id", "status", "stats")}
        await asyncio.wait_for(delivered_cancelled.wait(), 12)
        current = await get(api, "/runs/" + run_id)
        result["server_after_cancelled_delivery"] = {k: current[k] for k in ("id", "status", "stats")}
        result["max_in_flight"] = max_in_flight
        require(current["status"] == "cancelled", "Own run not cancelled server side")
        await expect(row).to_contain_text("已取消", timeout=6000)
        refresh_button = page.get_by_role("button", name="刷新工作区数据", exact=True)
        await expect(refresh_button).to_be_enabled(timeout=6000)
        require(max_in_flight == 1, f"Bootstrap polling overlapped: {max_in_flight} concurrent requests")
        result["updated_row"] = await row.inner_text()
        result["updated_stat"] = await page.locator(".workspace-inventory").inner_text()
        # Manual refresh stays usable after polling finishes, including a transport failure and retry.
        await page.unroute("**/api/bootstrap", condition)
        async def fail_once(route):
            await route.abort("failed")
        await page.route("**/api/bootstrap", fail_once, times=1)
        await refresh_button.click()
        await expect(page.get_by_role("button", name="重试同步", exact=True)).to_be_visible()
        async with page.expect_response(lambda r: r.url.endswith("/api/bootstrap")):
            await page.get_by_role("button", name="重试同步", exact=True).click()
        await expect(page.get_by_role("button", name="重试同步", exact=True)).not_to_be_visible()
        await expect(refresh_button).to_be_enabled()
        result.update(status="passed", outcome="Cancelled state renders with 1600ms responses and no overlapping bootstrap; manual refresh and failure retry recover")
    finally:
        if run_id:
            result["cleanup_own_run_status"] = await cancel_own_run(api, run_id)
        await context.close()
        save()


async def mutation_refresh(browser, api, state):
    result = REPORT["checks"]["mutation_refresh"] = {"status": "in_progress", "responses": []}
    context = await browser.new_context()
    page = await context.new_page()
    run_id = None
    fetched, release, release_detail = asyncio.Event(), asyncio.Event(), asyncio.Event()
    in_flight = 0
    max_in_flight = 0
    detail_requests = 0
    try:
        scene = next(s for s in state["scenarios"] if s["name"] == "验收 · 取消与超时验证（含25秒等待）")
        environment = next(e for e in state["environments"] if e["name"] == "验收 · 交易联调环境")
        created = await post(api, "/runs", {"name": "验收 · mutation refresh " + uuid.uuid4().hex[:10],
            "environmentId": environment["id"], "caseIds": [], "scenarioIds": [scene["id"]], "parallel": 1})
        run_id = created["id"]
        result["runId"] = run_id
        async def condition(route):
            nonlocal in_flight, max_in_flight
            in_flight += 1
            max_in_flight = max(max_in_flight, in_flight)
            entry = {"index": len(result["responses"]) + 1, "started": time.monotonic()}
            result["responses"].append(entry)
            response = await route.fetch()
            body = await response.body()
            own = next(r for r in json.loads(body)["runs"] if r["id"] == run_id)
            entry.update(server_run_status=own["status"], cancel_requested=own.get("cancelRequested"), sha256=digest(body))
            if entry["index"] == 2:
                fetched.set()
                await release.wait()
            await route.fulfill(response=response, body=body)
            in_flight -= 1
            entry.update(delivered=time.monotonic(), delivered_sha256=digest(body))
        async def hold_detail_poll(route):
            nonlocal detail_requests
            detail_requests += 1
            response = await route.fetch()
            body = await response.body()
            if detail_requests > 1:
                # A terminal detail poll must not rescue a mutation that joined the old bootstrap.
                await release_detail.wait()
            await route.fulfill(response=response, body=body)
        await page.route("**/api/runs/" + run_id, hold_detail_poll)
        await page.route("**/api/bootstrap", condition)
        await page.goto(BASE + "/runs/" + run_id)
        cancel_button = page.get_by_role("button", name="取消执行", exact=True)
        await expect(cancel_button).to_be_visible()
        await page.get_by_role("button", name="刷新工作区数据", exact=True).click()
        await asyncio.wait_for(fetched.wait(), 5)
        async def observe_cancel(route):
            response = await route.fetch()
            body = await response.body()
            result.update(mutation_completed=time.monotonic(), cancel_sha256=digest(body))
            await route.fulfill(response=response, body=body)
        await page.route("**/api/runs/" + run_id + "/cancel", observe_cancel)
        async with page.expect_response(lambda r: r.url.endswith("/cancel")) as pending:
            await cancel_button.click()
        cancellation = await (await pending.value).json()
        require(cancellation.get("cancelRequested"), "Cancellation request was not persisted")
        release.set()
        await expect(page.locator('main button[aria-busy="true"]')).to_have_count(0)
        await expect(page.get_by_role("button", name="刷新工作区数据", exact=True)).to_be_enabled()
        result["max_in_flight"] = max_in_flight
        fresh = [r for r in result["responses"] if r["started"] >= result["mutation_completed"]]
        require(fresh and fresh[0]["cancel_requested"], "Mutation joined a pre-mutation bootstrap instead of starting a fresh snapshot")
        require(max_in_flight == 1, "Mutation refresh overlapped the old bootstrap")
        require(fresh[0]["started"] >= result["responses"][1]["delivered"], "Fresh bootstrap started before the old request settled")
        result["fresh_before_detail_poll_released"] = True
        release_detail.set()
        await expect(cancel_button).not_to_be_visible()
        await page.locator(".sidebar").get_by_role("link", name="工作台概览", exact=True).click()
        row = page.locator("tr").filter(has=page.get_by_role("link", name=created["name"], exact=True))
        await expect(row).to_contain_text("已取消", timeout=5000)
        result.update(status="passed", outcome="Successful mutation invalidates the old snapshot and waits for a new serialized bootstrap before resolving, independent of detail polling")
    finally:
        release.set()
        release_detail.set()
        if run_id:
            result["cleanup_own_run_status"] = await cancel_own_run(api, run_id)
        await context.close()
        save()


async def runs_polling(browser, api, state):
    result = REPORT["checks"]["runs_polling"] = {"status": "in_progress", "pages": {}}
    for detail in (False, True):
        name = "detail" if detail else "list"
        entry = result["pages"][name] = {"responses": []}
        context = await browser.new_context()
        page = await context.new_page()
        run_id = None
        fetched, release = asyncio.Event(), asyncio.Event()
        in_flight = 0
        max_in_flight = 0
        try:
            scene = next(s for s in state["scenarios"] if s["name"] == "验收 · 取消与超时验证（含25秒等待）")
            environment = next(e for e in state["environments"] if e["name"] == "验收 · 交易联调环境")
            created = await post(api, "/runs", {"name": "验收 · polling " + name + " " + uuid.uuid4().hex[:10],
                "environmentId": environment["id"], "caseIds": [], "scenarioIds": [scene["id"]], "parallel": 1})
            run_id = created["id"]
            entry["runId"] = run_id
            endpoint = "/runs/" + run_id if detail else "/runs"
            async def condition(route):
                nonlocal in_flight, max_in_flight
                in_flight += 1
                max_in_flight = max(max_in_flight, in_flight)
                item = {"started": time.monotonic(), "url": route.request.url}
                entry["responses"].append(item)
                response = await route.fetch()
                body = await response.body()
                item["sha256"] = digest(body)
                require(route.request.method == "GET" and response.ok, "Polling must fetch a successful real GET")
                if not detail:
                    data = json.loads(body)
                    params = parse_qs(urlsplit(route.request.url).query)
                    require(isinstance(data, dict) and isinstance(data.get("items"), list), "Run list must return a page envelope")
                    require(data["limit"] == int(params.get("limit", ["20"])[0])
                            and data["offset"] == int(params.get("offset", ["0"])[0]), "Run page does not match requested pagination")
                    require(len(data["items"]) <= data["limit"] and data["total"] >= len(data["items"])
                            and data["activeTotal"] >= 0, "Invalid run page counts")
                    item.update({key: data[key] for key in ("total", "limit", "offset", "activeTotal")})
                    item["page_size"] = len(data["items"])
                if len(entry["responses"]) == 2:
                    fetched.set()
                    await release.wait()
                await asyncio.sleep(1.6)
                await route.fulfill(response=response, body=body)
                item.update(delivered=time.monotonic(), delivered_sha256=digest(body))
                in_flight -= 1
            await page.route("**/api" + endpoint if detail else is_runs_list_url, condition)
            await page.goto(BASE + endpoint)
            await expect(page.get_by_role("heading", name=created["name"] if detail else "执行记录", exact=True)).to_be_visible()
            await asyncio.wait_for(fetched.wait(), 8)
            await post(api, "/runs/" + run_id + "/cancel")
            release.set()
            target = page.locator(".panel").filter(has=page.get_by_text("执行摘要", exact=False)).first if detail else page.locator("tr").filter(has=page.get_by_role("link", name=created["name"], exact=True))
            await expect(target).to_contain_text("已取消", timeout=10000)
            require(max_in_flight == 1, f"{name} requests overlap")
            require(all(current["started"] - previous["delivered"] >= .9 for previous, current in zip(entry["responses"], entry["responses"][1:])), "Poll scheduled before prior response finished")
            # Manual reload remains usable and the aborted in-flight request cannot keep polling after unmount.
            await page.get_by_role("button", name="刷新", exact=True).click()
            await page.locator(".sidebar").get_by_role("link", name="变更管理", exact=True).click()
            requests_at_unmount = len(entry["responses"])
            await asyncio.sleep(2.8)
            require(len(entry["responses"]) == requests_at_unmount, "Polling continued after page unmount")
            entry.update(status="passed", max_in_flight=max_in_flight)
        finally:
            release.set()
            if run_id:
                entry["cleanup_own_run_status"] = await cancel_own_run(api, run_id)
            await context.close()
            save()
    result.update(status="passed", outcome="List/detail poll after completion, render cancellation under slow responses, and stop on unmount")


async def mismatch(browser):
    result = REPORT["checks"]["type_automation_mismatch"] = {
        "status": "in_progress",
        "transport": "Deployed frontend; all this context's API requests use real isolated FastAPI TestClient responses unchanged. Disposable SQLite DB and real worker; API/http hits an owned ephemeral loopback target, never a deployed backend.",
        "api_log": []}
    token = uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix="radar-edge-types-") as temp, http_control() as target:
        config = Config(data_dir=Path(temp), run_worker=True)
        app = create_app(config)
        with TestClient(app, base_url=BASE) as client:
            def create(kind, payload):
                response = client.post("/api/" + kind, json=payload)
                require(response.status_code == 200, response.text)
                return response.json()

            def read(path):
                response = client.get("/api/" + path)
                require(response.status_code == 200, response.text)
                return response.json()

            system = create("systems", {"name": "Temporary types " + token, "code": "edge-types-" + token})
            environment = create("environments", {"name": "Temporary target " + token, "baseUrl": target["baseUrl"]})
            result["http_target"] = target
            context = await browser.new_context()
            page = await context.new_page()
            page.set_default_timeout(10000)
            run_id = None

            async def real_asgi(route):
                request = route.request
                response = await asyncio.to_thread(client.request, request.method, request.url,
                    headers=request.headers, content=request.post_data_buffer)
                headers = {k: v for k, v in response.headers.items() if k.lower() not in {"content-encoding", "transfer-encoding", "content-length"}}
                entry = {"method": request.method, "url": request.url, "status": response.status_code,
                         "asgi_body_sha256": digest(response.content)}
                if request.method == "POST" and request.url.endswith("/api/cases"):
                    entry.update(request=request.post_data_json, response=response.json())
                result["api_log"].append(entry)
                await route.fulfill(status=response.status_code, headers=headers, body=response.content)
                entry["fulfilled_body_sha256"] = digest(response.content)

            async def manual_only(dialog):
                automation = dialog.get_by_label("执行方式 *", exact=False)
                await expect(automation).to_have_value("manual")
                choices = await automation.locator("option").evaluate_all("items => items.map(o => o.value).filter(Boolean)")
                require(choices == ["manual"], "UNIT/MANUAL editor offers automatic execution")
                await expect(dialog.get_by_label("请求 URL *", exact=False)).to_have_count(0)
                return choices

            await page.route("**/api/**", real_asgi)
            try:
                await page.goto(BASE + "/cases")
                for kind in ("UNIT", "MANUAL", "API"):
                    await page.get_by_role("button", name="新建用例", exact=True).first.click()
                    dialog = page.get_by_role("dialog")
                    await dialog.get_by_label("用例标题 *", exact=True).fill("Temporary " + token + " " + kind)
                    await dialog.get_by_label("所属系统 *", exact=False).select_option(system["id"])
                    await dialog.get_by_label("用例类型 *", exact=False).select_option(kind)
                    form = result[kind + "_form"] = {}
                    if kind in ("UNIT", "MANUAL"):
                        form["automation_options"] = await manual_only(dialog)
                    else:
                        await dialog.get_by_label("执行方式 *", exact=False).select_option("http")
                        await dialog.get_by_label("请求 URL *", exact=False).fill(target["path"])
                        advanced = dialog.locator("details.details", has=page.get_by_text("高级：断言 JSON", exact=True))
                        if await advanced.get_attribute("open") is None:
                            await advanced.locator("summary").click()
                        await dialog.get_by_label("断言 · JSON 数组", exact=False).fill(json.dumps([
                            {"type": "status", "expected": 200},
                            {"type": "json", "path": "probe", "expected": target["marker"]}]))
                    form.update(automation=await dialog.get_by_label("执行方式 *", exact=False).input_value(),
                                type=await dialog.get_by_label("用例类型 *", exact=False).input_value(),
                                alerts=await dialog.locator("[role=alert]").all_inner_texts())
                    await dialog.get_by_role("button", name="保存", exact=True).click()
                    await expect(dialog).not_to_be_visible()
                saved_cases = read("cases")
                result["saved_cases"] = saved_cases
                require(len(saved_cases) == 3 and {c["type"] for c in saved_cases} == {"UNIT", "MANUAL", "API"},
                        "Not all three cases saved by browser")
                require(all(c["automation"] == ("http" if c["type"] == "API" else "manual") for c in saved_cases),
                        "Browser saved an unsupported type/automation combination")
                await page.goto(BASE + "/")
                await expect(page.locator('.workspace-inventory a[href="/cases"]')).to_contain_text("1 可执行")
                result["overview_stat"] = await page.locator('.workspace-inventory a[href="/cases"]').inner_text()

                control = next(c for c in saved_cases if c["type"] == "API")
                legacy_cases = []
                result["invalid_create_responses"] = []
                for kind in ("UNIT", "MANUAL"):
                    payload = {key: value for key, value in control.items() if key not in {"id", "createdAt", "updatedAt"}}
                    payload.update(type=kind, title="Temporary legacy " + token + " " + kind + " + http")
                    rejected = client.post("/api/cases", json=payload)
                    result["invalid_create_responses"].append({"type": kind, "status": rejected.status_code, "body": rejected.json()})
                    require(rejected.status_code == 422, "API accepted new unsupported " + kind + "+http")
                    # Reproduce old persisted records only in this owned disposable DB,
                    # not via a forged API response or an edit to any real user asset.
                    legacy_cases.append(app.state.store.put("cases", dict(payload, id=uuid.uuid4().hex)))
                result["legacy_cases"] = legacy_cases
                require(len(read("cases")) == 5, "Rejected API creates must not persist records")
                for case in legacy_cases:
                    await page.goto(BASE + "/cases/" + case["id"])
                    await page.locator("summary", has_text="更多操作").click()
                    await page.get_by_role("button", name="编辑用例", exact=True).click()
                    dialog = page.get_by_role("dialog")
                    await manual_only(dialog)
                    await dialog.get_by_role("button", name="取消", exact=True).click()
                    await expect(dialog).not_to_be_visible()
                    require(read("cases/" + case["id"]) == case, "Opening/cancelling the editor mutated a legacy record")
                await page.goto(BASE + "/")
                await expect(page.locator('.workspace-inventory a[href="/cases"] strong')).to_have_text("5")
                await expect(page.locator('.workspace-inventory a[href="/cases"]')).to_contain_text("1 可执行")
                result["overview_with_legacy"] = await page.locator('.workspace-inventory a[href="/cases"]').inner_text()

                all_cases = saved_cases + legacy_cases
                run = create("runs", {"name": "Temporary type correctness " + token, "environmentId": environment["id"],
                                      "caseIds": [c["id"] for c in all_cases], "scenarioIds": [],
                                      "parallel": 1, "retries": 0, "failFast": False})
                run_id = run["id"]
                deadline = time.monotonic() + 10
                while True:
                    actual = read("runs/" + run_id)
                    if actual["status"] not in ACTIVE:
                        break
                    require(time.monotonic() < deadline, "Temporary run did not finish")
                    await asyncio.sleep(0.1)
                result["actual_run"] = actual
                by_id = {r["caseId"]: r for r in actual["results"]}
                require(len(actual["results"]) == 5 and set(by_id) == {c["id"] for c in all_cases}, "Run omitted selected cases")
                for case in all_cases:
                    expected = "passed" if case["id"] == control["id"] else "blocked"
                    require(by_id[case["id"]]["status"] == expected, case["title"] + " must be " + expected)
                http_result = by_id[control["id"]]
                require(http_result["response"]["status"] == 200
                        and json.loads(http_result["response"]["body"])["probe"] == target["marker"],
                        "API control did not receive the real target response")
                require(len(http_result["assertions"]) == 2 and all(a["passed"] for a in http_result["assertions"]),
                        "API control did not execute both real assertions")
                require(target["hits"] == [{"method": "GET", "path": target["path"]}],
                        "Expected exactly one real HTTP request; blocked cases must not execute")
                require(actual["status"] == "failed" and actual["stats"] == {"total": 5, "passed": 1, "failed": 0, "blocked": 4},
                        "A run containing unsupported cases must not report success")
                await page.goto(BASE + "/runs/" + run_id)
                await expect(page.get_by_role("heading", name=run["name"], exact=True)).to_be_visible()
                await expect(page.locator(".result-row")).to_have_count(5)
                result["run_detail_dom"] = await page.locator("main").inner_text()
                result.update(status="passed", outcome="UNIT/MANUAL editors offer only manual; overview excludes new and legacy unsupported cases; real worker blocks all four while API/http executes and passes real HTTP assertions")
            finally:
                try:
                    if run_id:
                        own = read("runs/" + run_id)
                        if own["status"] in ACTIVE:
                            create("runs/" + run_id + "/cancel", None)
                        result["cleanup_own_run_status"] = read("runs/" + run_id)["status"]
                finally:
                    await context.close()
    result["temporary_database_removed"] = not Path(temp).exists()
    require(result["temporary_database_removed"], "Disposable type database was not removed")
    save()


async def main():
    global OUT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="append", choices=("analysis_race", "polling_starvation", "mutation_refresh", "runs_polling", "type_automation_mismatch"), help="Run only selected checks (repeatable)")
    parser.add_argument("--output", type=Path, default=OUT, help="Evidence JSON path")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    OUT = args.output.resolve()
    if args.resume:
        REPORT.clear()
        REPORT.update(json.loads(OUT.read_text(encoding="utf-8")))
        REPORT["resumeStartedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    REPORT["selected_checks"] = args.check or "all"
    REPORT["dist_assets_sha256"] = {str(path): digest(path.read_bytes()) for path in (ROOT / "web/dist/assets").glob("*") if path.is_file()}
    REPORT["source_sha256"] = {str(ROOT / name): digest((ROOT / name).read_bytes()) for name in (
        "scripts/verify_edge_ui.py", "web/src/Regression.tsx", "web/src/Overview.tsx", "web/src/store.tsx", "web/src/Runs.tsx", "web/src/CaseEditor.tsx",
        "web/src/domain.ts", "backend/schemas.py", "backend/runner.py")}
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(executable_path=playwright.chromium.executable_path, headless=True)
        api = await playwright.request.new_context()
        REPORT["browser"] = {"version": browser.version, "executable": playwright.chromium.executable_path,
                             "ownership": "new dedicated process; no browser-use pages/CDP shared state"}
        try:
            state = await get(api, "/bootstrap")
            REPORT["initial_live_counts"] = live_counts(state)
            REPORT["initial_bootstrap_run_rows"] = len(state["runs"])
            for name, action in (("analysis_race", lambda: race(browser, api, state)),
                                 ("polling_starvation", lambda: polling(browser, api, state)),
                                 ("mutation_refresh", lambda: mutation_refresh(browser, api, state)),
                                 ("runs_polling", lambda: runs_polling(browser, api, state)),
                                 ("type_automation_mismatch", lambda: mismatch(browser))):
                if args.check and name not in args.check:
                    continue
                previous = REPORT["checks"].get(name)
                if previous and previous.get("status") == "passed":
                    print("KEEP PASS", name, flush=True)
                    continue
                print("START", name, flush=True)
                try:
                    await action()
                    require(REPORT["checks"][name].get("status") == "passed", "Check did not establish correctness")
                except Exception as error:
                    REPORT["checks"].setdefault(name, {}).update(status="failed", error=str(error), traceback=traceback.format_exc())
                    print("FAIL", name, str(error), flush=True)
                else:
                    print("PASS", name, flush=True)
                save()
            final = await get(api, "/bootstrap")
            REPORT["final_live_counts"] = live_counts(final)
            REPORT["final_bootstrap_run_rows"] = len(final["runs"])
            REPORT["existing_asset_comparison"] = {}
            for kind in ("systems", "modules", "cases", "scenarios", "changes", "environments"):
                by_id = {x["id"]: x for x in final[kind]}
                REPORT["existing_asset_comparison"][kind] = {"existing_before": len(state[kind]),
                    "all_existing_unchanged": all(by_id.get(x["id"]) == x for x in state[kind]),
                    "new_ids": [x["id"] for x in final[kind] if x["id"] not in {old["id"] for old in state[kind]}]}
        finally:
            await browser.close()
            await api.dispose()
            REPORT["completedAt"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            save()
    print("EVIDENCE", OUT, flush=True)
    require(all(check.get('status') == 'passed' for name, check in REPORT['checks'].items()
                if not args.check or name in args.check),
            'At least one selected check failed; inspect the evidence report')


if __name__ == "__main__":
    asyncio.run(main())
