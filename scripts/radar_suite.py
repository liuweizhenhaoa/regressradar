"""RegressRadar 回归分层与批次命名的共享实现。

smoke：带 ``smoke`` 标签的约 10 条核心链路；脚本会在标签缺失时按固定标题补齐，
        因此数据库重建后仍可直接运行。
full ：当前未归档系统中所有可自动执行的用例（排除 MANUAL/UNIT 与 manual）。
        场景默认不加入 full；需要时传 ``--with-scenarios``。

本模块只读写 RegressRadar 的公开 API，不直接访问数据库。
"""
from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime
from typing import Any, Iterable
from urllib import error, request

SMOKE_TAG = 'smoke'
SMOKE_TITLES = (
    '询价报价 · 正常请求',
    '创建订单 · 正常请求',
    '订单支付 · 正常请求',
    '查询主单及子单列表 · 正常请求',
    '查询子单 · 正常请求',
    '关闭订单 · 正常请求',
    '申请仅退款 · 正常请求',
    '查询退款单 · 正常请求',
    '退货退款申请 · 正常请求',
    '交易对账汇总 · 正常请求',
)
CASE_FIELDS = ('title', 'systemId', 'moduleId', 'type', 'priority', 'tags', 'steps', 'expected',
               'automation', 'request', 'assertions', 'extract', 'browserSteps', 'collectionId', 'itemId')
TERMINAL = {'passed', 'failed', 'error', 'cancelled'}


class RadarError(RuntimeError):
    pass


def api(base: str, path: str, method: str = 'GET', payload: Any = None, timeout: float = 30) -> Any:
    data = json.dumps(payload).encode('utf-8') if payload is not None else None
    req = request.Request(base.rstrip('/') + path, data=data, method=method,
                          headers={'Content-Type': 'application/json', 'Accept': 'application/json'})
    try:
        with request.urlopen(req, timeout=timeout) as response:
            body = response.read().decode('utf-8')
    except error.HTTPError as exc:
        detail = exc.read().decode('utf-8', errors='replace')
        raise RadarError(f'{method} {path} -> HTTP {exc.code}: {detail[:800]}') from exc
    except error.URLError as exc:
        raise RadarError(f'{method} {path} -> {exc.reason}') from exc
    return json.loads(body) if body else None


def active_system_ids(base: str) -> set[str]:
    systems = api(base, '/api/systems')
    return {item['id'] for item in systems or []}


def list_cases(base: str) -> list[dict[str, Any]]:
    return api(base, '/api/cases') or []


def case_input(case: dict[str, Any]) -> dict[str, Any]:
    return {field: case[field] for field in CASE_FIELDS if field in case}


def ensure_smoke_tags(base: str, cases: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """保证固定 smoke 用例带标签；返回最新用例列表。"""
    cases = list(cases)
    by_title = {case.get('title'): case for case in cases}
    missing = [title for title in SMOKE_TITLES
               if title in by_title and SMOKE_TAG not in (by_title[title].get('tags') or [])]
    if not missing:
        return cases
    for title in missing:
        case = by_title[title]
        payload = case_input(case)
        payload['tags'] = list(case.get('tags') or []) + [SMOKE_TAG]
        api(base, '/api/cases/' + case['id'], method='PUT', payload=payload)
    return list_cases(base)


def select_cases(base: str, suite: str, with_scenarios: bool = False,
                 ensure_tags: bool = True) -> tuple[list[str], list[str]]:
    active = active_system_ids(base)
    cases = list_cases(base)
    eligible = [case for case in cases
                if case.get('systemId') in active
                and str(case.get('type') or '').upper() not in ('MANUAL', 'UNIT')
                and case.get('automation') in ('http', 'postman', 'browser')]
    if suite == 'smoke':
        if ensure_tags:
            cases = ensure_smoke_tags(base, cases)
            selected = [case['id'] for case in cases
                        if case.get('systemId') in active and SMOKE_TAG in (case.get('tags') or [])]
        else:
            selected = [case['id'] for case in cases
                        if case.get('systemId') in active and SMOKE_TAG in (case.get('tags') or [])]
            if not selected:
                # 预览模式不写标签：按固定标题给出将要标记并执行的用例。
                selected = [case['id'] for case in cases
                            if case.get('systemId') in active and case.get('title') in SMOKE_TITLES]
        if not selected:
            raise RadarError('没有找到 smoke 标签用例，且固定核心用例也不存在；请先导入 TradeAgent 用例。')
        return selected, []
    if suite != 'full':
        raise RadarError('未知套件：' + suite)
    if not eligible:
        raise RadarError('当前没有可自动执行的用例。')
    case_ids = [case['id'] for case in eligible]
    scenario_ids: list[str] = []
    if with_scenarios:
        scenarios = api(base, '/api/scenarios') or []
        scenario_ids = [item['id'] for item in scenarios
                        if item.get('systemId') in active
                        and all(step.get('caseId') in case_ids for step in item.get('steps') or [])]
    return case_ids, scenario_ids


def choose_environment(base: str, case_ids: list[str], scenario_ids: list[str] | None = None,
                       explicit: str | None = None) -> str:
    if explicit:
        return explicit
    cases = {case['id']: case for case in list_cases(base)}
    systems = {cases[cid].get('systemId') for cid in case_ids if cid in cases}
    scenarios = {item['id']: item for item in (api(base, '/api/scenarios') or [])}
    for sid in scenario_ids or []:
        if sid in scenarios:
            systems.add(scenarios[sid].get('systemId'))
    systems.discard(None)
    environments = api(base, '/api/environments') or []
    candidates = [env for env in environments if env.get('systemId') in systems]
    preferred = next((env for env in candidates
                      if ':18080' in (env.get('baseUrl') or '')
                      or 'TradeAgent' in (env.get('name') or '')), None)
    chosen = preferred or (candidates[0] if candidates else None)
    if not chosen:
        raise RadarError('找不到与所选用例系统匹配的环境，请用 --env 指定。')
    return chosen['id']


def make_batch(env: str = 'local', now: datetime | None = None, seq: str | None = None) -> str:
    """生成 E2E-{env}-{yyyyMMdd}-{seq} 逻辑批次号。"""
    stamp = (now or datetime.now()).strftime('%Y%m%d')
    sequence = seq or (now or datetime.now()).strftime('%H%M%S')
    safe_env = re.sub(r'[^0-9A-Za-z._-]+', '-', env or 'local').strip('-') or 'local'
    safe_seq = re.sub(r'[^0-9A-Za-z._-]+', '-', sequence).strip('-') or '001'
    return f'E2E-{safe_env}-{stamp}-{safe_seq}'


def create_run(base: str, *, name: str, environment_id: str, case_ids: list[str],
               scenario_ids: list[str] | None = None, batch_no: str | None = None,
               parallel: int = 1, retries: int = 0, fail_fast: bool = False) -> dict[str, Any]:
    payload = {
        'name': name,
        'environmentId': environment_id,
        'caseIds': case_ids,
        'scenarioIds': scenario_ids or [],
        'parallel': parallel,
        'retries': retries,
        'failFast': fail_fast,
    }
    if batch_no:
        payload['batchNo'] = batch_no
    try:
        return api(base, '/api/runs', method='POST', payload=payload)
    except RadarError as exc:
        # 兼容尚未升级的后端：旧版 RunInput 没有 batchNo。批次仍保留在运行名称里，
        # 并在本地提示；升级后端后会自动使用结构化字段。
        if 'batchNo' in str(exc) and 'extra_forbidden' in str(exc):
            print('WARN: 当前 Radar 后端不识别 batchNo，批次仅保留在运行名称中；请重建 api 镜像。',
                  file=sys.stderr)
            payload.pop('batchNo', None)
            return api(base, '/api/runs', method='POST', payload=payload)
        raise


def wait_run(base: str, run_id: str, timeout: float = 300, interval: float = 1.5) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        run = api(base, '/api/runs/' + run_id, timeout=30)
        if run.get('status') in TERMINAL:
            return run
        time.sleep(interval)
    raise RadarError(f'运行 {run_id} 在 {timeout:.0f}s 内未结束。')


def summarize(run: dict[str, Any]) -> str:
    stats = run.get('stats') or {}
    batch = run.get('batchNo') or '未指定'
    return (f"run={run.get('id')} batch={batch} status={run.get('status')} "
            f"total={stats.get('total', 0)} passed={stats.get('passed', 0)} "
            f"failed={stats.get('failed', 0)} blocked={stats.get('blocked', 0)}")
