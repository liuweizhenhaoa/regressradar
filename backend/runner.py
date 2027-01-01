"""Real regression execution. Postman collections must be authorized and trusted.

Newman's script sandbox is not a security boundary for malicious collections.
"""

import asyncio
import contextlib
from contextvars import ContextVar
import copy
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import shutil
import string
import tempfile
import time
from typing import Optional
from urllib.parse import urljoin, urlparse
import uuid

from .jsonschema_lite import summarize as summarize_violations, validate_schema

MAX_BODY = 65536
MAX_LOGS = 100
MAX_LOG_LENGTH = 2048
MAX_TIMEOUT = 60.0
_PLACEHOLDER = re.compile(r'{{\s*([^{}]+?)\s*}}')


class Blocked(Exception):
    pass


class ExecutionCancelled(Exception):
    pass


def _log(result, message):
    if len(result['logs']) < MAX_LOGS:
        result['logs'].append(str(message)[:MAX_LOG_LENGTH])


BATCH_HEADER = 'X-Trade-Batch'
# 只读数据库断言的执行上下文（环境密钥、数据目录），用 ContextVar 避免污染
# 模板变量作用域，且在并发任务之间隔离。
_SQL_CONTEXT = ContextVar('radar_sql_context', default=None)


def _scope(environment, variables, run_batch_no=None):
    if 'baseUrl' in (environment.get('secrets') or {}):
        raise Blocked('baseUrl is reserved and cannot be an environment secret')
    scope = dict(environment.get('variables') or {})
    if environment.get('baseUrl'):
        scope['baseUrl'] = environment['baseUrl']
    scope.update(environment.get('secrets') or {})
    scope.update(variables or {})
    if run_batch_no:
        # Reserved namespace: case authors can reference the run batch without
        # declaring it on every environment.
        scope['run.batchNo'] = run_batch_no
    return scope


def _batch_headers(headers, run_batch_no):
    """Apply the run batch to the actual request headers, overriding case values."""
    if not run_batch_no:
        return headers
    applied = {key: value for key, value in headers.items() if key.lower() != BATCH_HEADER.lower()}
    applied[BATCH_HEADER] = run_batch_no
    return applied


_DYNAMIC_HELP = ('支持 {{$timestamp}}（当前 Unix 秒）、{{$isoTimestamp}}（当前 UTC 时间）、'
                 '{{$uuid}}（随机 UUID）、{{$randomString}} 或 {{$randomString(16)}}（随机字母数字，默认 8 位，长度 1 到 128）、'
                 '{{$sha256(变量名)}}（对变量解析后的值做 SHA-256，输出小写十六进制；变量值可再引用动态变量，'
                 '同一请求内共享取值，适合回调签名）')


def _dynamic(name, scope):
    if name == '$timestamp':
        value = str(int(time.time()))
    elif name == '$isoTimestamp':
        value = datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    elif name == '$uuid':
        value = str(uuid.uuid4())
    else:
        match = re.fullmatch(r'\$randomString(?:\((\d+)\))?', name)
        if match:
            length = int(match.group(1)) if match.group(1) else 8
            if not 1 <= length <= 128:
                raise ValueError('{{$randomString(n)}} 的长度必须在 1 到 128 之间')
            value = ''.join(random.choices(string.ascii_letters + string.digits, k=length))
        else:
            digest = re.fullmatch(r'\$sha256\(([^()]+)\)', name)
            if not digest:
                raise ValueError('不支持的动态变量「%s」。%s' % (name, _DYNAMIC_HELP))
            ref = digest.group(1).strip()
            if ref not in scope:
                raise ValueError('{{$sha256(%s)}} 引用的变量未定义；请先在环境变量/密钥或上游提取中定义它。' % ref)
            resolved = _resolve(scope[ref], scope)
            if not isinstance(resolved, str):
                raise ValueError('{{$sha256(%s)}} 只能对字符串变量求值，请先拼成签名原文字符串。' % ref)
            value = hashlib.sha256(resolved.encode('utf-8')).hexdigest()
    # Cache in the per-request scope so one placeholder keeps one value across url/headers/body/assertions.
    scope[name] = value
    return value


def _resolve(value, scope, depth=0):
    if depth > 20:
        raise ValueError('变量引用循环或嵌套过深')
    if isinstance(value, dict):
        return {key: _resolve(item, scope, depth) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve(item, scope, depth) for item in value]
    if not isinstance(value, str):
        return value

    def lookup(match):
        name = match.group(1).strip()
        if name not in scope:
            if name.startswith('$'):
                return _dynamic(name, scope)
            raise ValueError('Missing variable: ' + name)
        return _resolve(scope[name], scope, depth + 1)

    match = _PLACEHOLDER.fullmatch(value)
    if match:
        return lookup(match)
    return _PLACEHOLDER.sub(lambda item: str(lookup(item)), value)


def _url(value, scope):
    value = str(value)
    if value.startswith('/') and scope.get('baseUrl'):
        value = urljoin(str(_resolve(scope['baseUrl'], scope)).rstrip('/') + '/', value)
    parsed = urlparse(value)
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise ValueError('请求 URL 必须是完整的 http(s) 地址，或以 / 开头并配置环境基础 URL')
    if _PLACEHOLDER.search(value):
        raise ValueError('URL 中仍有未解析的 {{变量}} 引用')
    return value


def _json_path(data, path):
    """Support $.object.key, array[0], quoted bracket keys, and JSON pointers."""
    if not path or path == '$':
        return data
    path = str(path)
    if path.startswith('/'):
        parts = [part.replace('~1', '/').replace('~0', '~') for part in path[1:].split('/')]
    else:
        path = path[1:] if path.startswith('$') else path
        parts = []
        token = re.compile(r'(?:\.?([^.[\]]+)|\[(\d+|"[^"]*"|\'[^\']*\')\])')
        position = 0
        while position < len(path):
            match = token.match(path, position)
            if not match:
                raise ValueError('不支持的 JSON 路径：' + path)
            part = match.group(1) if match.group(1) is not None else match.group(2)
            if part.startswith(('"', "'")):
                part = part[1:-1]
            parts.append(part)
            position = match.end()
    for part in parts:
        data = data[int(part)] if isinstance(data, list) else data[part]
    return data


def _contract_drift_hint(result):
    """识别「链路追踪开关」双契约漂移：失败是环境契约切换而非业务回归时给出中文诊断。

    方向一：实际响应是降级签名（HTTP 503 + code 50301），但断言仍按业务契约期望；
    方向二：断言仍按降级契约期望 503/50301，实际响应已切回业务契约（200/404）。
    只在用例已失败时提示，不改变断言语义与执行结果。
    """
    response = result.get('response') or {}
    status = response.get('status')
    failed = [entry for entry in result.get('assertions') or [] if not entry.get('passed')]
    if not failed:
        return None
    code = None
    body = response.get('body')
    if isinstance(body, str):
        try:
            data = json.loads(body)
            if isinstance(data, dict):
                code = data.get('code')
        except (TypeError, ValueError):
            pass

    def expected_of(entry):
        # 模板解析后的期望可能是字符串（如 '{{wantStatus}}' → '503'），统一按文本比较。
        return str(entry.get('expected'))

    def is_code_entry(entry):
        name = entry.get('name') or ''
        return name.startswith('json: ') and name.split(': ', 1)[1] in ('code', '$.code')

    degraded_expected = [entry for entry in failed
                         if (entry.get('name') == 'status' and expected_of(entry) == '503')
                         or (is_code_entry(entry) and expected_of(entry) == '50301')]
    if degraded_expected and status in (200, 404):
        return ('断言仍期望「链路追踪未启用」的降级契约（503/50301），实际响应为 HTTP {}：'
                '追踪似乎已开启，这是环境契约切换而非业务回归。可在用例编辑器用「按最近执行建议断言」'
                '一键按当前响应生成业务断言（带 run 来源），人工核对后保存。'.format(status))
    if status == 503 and str(code) == '50301':
        mismatch = [entry for entry in failed
                    if (entry.get('name') == 'status' and expected_of(entry) != '503')
                    or (is_code_entry(entry) and expected_of(entry) != '50301')
                    or entry.get('name') == '默认断言：HTTP 状态码为 2xx']
        if mismatch:
            return ('目标服务返回「链路追踪未启用」的降级契约（HTTP 503 / code 50301）：'
                    'TradeAgent 容器未开启 TRADE_AGENT_TRACING_ENABLED=true（开启需重建容器，'
                    'docker restart 不会重读环境变量）。此失败是环境契约问题而非业务回归：'
                    '请按降级契约把断言改为 503/50301，或开启追踪后重新执行。')
    return None


OP_SYMBOLS = {'ne': '≠', 'exists': '存在', 'type': '类型', 'in': '∈', 'gte': '≥', 'lte': '≤', 'matches': '匹配'}
TYPE_LABELS = {'string': '字符串', 'integer': '整数', 'number': '数字', 'boolean': '布尔', 'array': '数组', 'object': '对象', 'null': 'null'}


def _json_kind(value):
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'boolean'
    if isinstance(value, int):
        return 'integer'
    if isinstance(value, float):
        return 'number'
    if isinstance(value, str):
        return 'string'
    if isinstance(value, list):
        return 'array'
    if isinstance(value, dict):
        return 'object'
    return type(value).__name__


def _json_type_match(actual, expected):
    kind = _json_kind(actual)
    if expected == 'number':
        return kind in ('integer', 'number')
    if expected == 'integer':
        return kind == 'integer'
    return kind == expected


def _json_member(actual, expected):
    """Strict JSON equality for `in` (True must not match 1)."""
    for item in expected:
        if isinstance(actual, bool) != isinstance(item, bool):
            continue
        if isinstance(actual, (int, float)) and isinstance(item, (int, float)):
            if actual == item:
                return True
            continue
        if isinstance(actual, (list, dict)):
            try:
                if json.loads(json.dumps(actual)) == item:
                    return True
            except (TypeError, ValueError):
                continue
            continue
        if type(actual) is type(item) and actual == item:
            return True
    return False


def _compare_member(actual, operator, expected):
    """JSON 与只读数据库断言共用的取值比较算子。"""
    if operator == 'eq':
        return actual == expected
    if operator == 'ne':
        return actual != expected
    if operator == 'exists':
        return (actual is not None) == bool(expected)
    if operator == 'type':
        return _json_type_match(actual, expected)
    if operator == 'in':
        return _json_member(actual, expected)
    if operator == 'gte':
        return isinstance(actual, (int, float)) and not isinstance(actual, bool) and actual >= expected
    if operator == 'lte':
        return isinstance(actual, (int, float)) and not isinstance(actual, bool) and actual <= expected
    if operator == 'matches':
        return isinstance(actual, str) and re.search(expected, actual) is not None
    raise ValueError('不支持的断言操作符：' + str(operator))


def _assert_response(result, assertions, scope, default=True):
    response = result.get('response')
    if not response:
        raise ValueError('未收到 HTTP 响应')
    if not assertions and default and not result['assertions']:
        _log(result, 'No assertions configured; default assertion verifies HTTP 2xx.')
        passed = 200 <= response['status'] < 300
        assertion = {'name': '默认断言：HTTP 状态码为 2xx', 'passed': passed,
                     'expected': '2xx', 'actual': response['status']}
        if not passed:
            message = 'HTTP 状态码为 %s，期望 2xx' % response['status']
            assertion['message'] = message
            assertion['error'] = message
        result['assertions'].append(assertion)
    for assertion in assertions or []:
        kind = assertion.get('type', '')
        operator = assertion.get('op', 'eq')
        if kind == 'eventually':
            # 轮询断言由 _http 的轮询循环按时间窗重发请求后自行落结果；这里跳过，
            # 避免把窗口内某一次的响应当成最终判定。非 HTTP 执行器在 execute_case 拦截。
            continue
        if kind in ('json', 'sql') and assertion.get('path'):
            name = kind + (OP_SYMBOLS.get(operator, '') if kind == 'json' else '') + ': ' + str(assertion['path'])
        elif kind == 'json':
            name = 'json' + OP_SYMBOLS.get(operator, '')
        else:
            name = kind
        entry = {'name': name, 'passed': False}
        actual = None  # schema / eventually 等断言不产生单一 actual，失败摘要里由 entry 自带明细。
        try:
            expected = _resolve(assertion.get('expected'), scope)
            entry['expected'] = expected
            if kind == 'status':
                actual = response['status']
                passed = actual == int(expected)
            elif kind == 'contains':
                actual = response['body']
                passed = str(expected) in actual
                # 完整响应体可能很大，结构化 actual 只保留可展示的片段。
                entry['actual'] = actual if len(actual) <= 500 else actual[:500] + '…'
            elif kind == 'json':
                data = json.loads(response['body'])
                if operator == 'exists':
                    try:
                        actual = _json_path(data, assertion.get('path', '$'))
                        present = actual is not None
                    except (KeyError, IndexError, TypeError, ValueError):
                        actual = None
                        present = False
                    passed = present == bool(expected)
                    entry['actual'] = actual
                else:
                    actual = _json_path(data, assertion.get('path', '$'))
                    passed = _compare_member(actual, operator, expected)
                    entry['actual'] = actual
            elif kind == 'schema':
                schema_spec = assertion.get('schema')
                if not isinstance(schema_spec, dict):
                    raise ValueError('契约断言缺少内嵌 schema：请提供 JSON Schema 对象，或使用按 OpenAPI 文档解析后的断言。')
                data = json.loads(response['body'])
                violations = validate_schema(data, schema_spec)
                passed = not violations
                entry['violations'] = violations[:10]
                entry['actual'] = ('契约违反 %d 处' % len(violations)) if violations else '契约校验通过'
            elif kind == 'sql':
                from backend.sql_assertion import query_value
                from .config import Config
                sql_text = _resolve(assertion.get('sql'), scope)
                scoped = dict(scope)
                scoped['_sql_text'] = sql_text
                entry['sql'] = str(assertion.get('sql') or '')[:500]
                env_ctx, data_dir = _SQL_CONTEXT.get() or ({}, Config.from_env().data_dir)
                actual, meta = query_value(assertion, scoped, env_ctx, data_dir)
                passed = _compare_member(actual, operator, expected)
                entry['actual'] = actual
                entry['query'] = meta
            elif kind == 'duration':
                actual = response.get('elapsedMs')
                low, high = expected
                passed = actual is not None and low <= actual <= high
            else:
                raise ValueError('不支持的断言类型：' + str(kind))
            if kind in ('status', 'duration'):
                entry['actual'] = actual
            entry['passed'] = passed
            if not passed:
                message = _assertion_failure_message(kind, operator, expected, actual, entry)
                message = message[:MAX_LOG_LENGTH]
                entry['message'] = message
                entry['error'] = message
        except Exception as exc:
            message = str(exc)[:MAX_LOG_LENGTH]
            entry['message'] = message
            entry['error'] = message
        result['assertions'].append(entry)
    if any(not entry['passed'] for entry in result['assertions']):
        result['status'] = 'failed'
        hint = _contract_drift_hint(result)
        if hint:
            result['contractHint'] = hint


def _assertion_failure_message(kind, operator, expected, actual, entry):
    if kind == 'schema':
        return '契约校验未通过：%s' % summarize_violations(entry.get('violations') or [])
    if kind in ('json', 'sql'):
        path = entry['name'].split(': ', 1)[1] if ': ' in entry['name'] else ''
        if operator == 'exists':
            if expected:
                return '期望字段 %s 存在且不为 null，实际缺失或为 null' % path
            return '期望字段 %s 缺失或为 null，实际存在 %r' % (path, actual)
        if operator == 'type':
            return '期望字段 %s 类型为 %s（%s），实际为 %s（%r）' % (
                path, expected, TYPE_LABELS.get(expected, expected), _json_kind(actual), actual)
        if operator == 'in':
            return '期望字段 %s 取值属于 %r，实际 %r' % (path, expected, actual)
        if operator == 'gte':
            return '期望字段 %s ≥ %r，实际 %r' % (path, expected, actual)
        if operator == 'lte':
            return '期望字段 %s ≤ %r，实际 %r' % (path, expected, actual)
        if operator == 'matches':
            return '期望字段 %s 匹配 /%s/，实际 %r' % (path, expected, actual)
        template = '期望不等于 %r，实际 %r' if operator == 'ne' else '期望 %r，实际 %r'
        return template % (expected, actual)
    return '期望 %r，实际 %r' % (expected, actual)


def _extract(result, extracts):
    if not extracts:
        return
    try:
        data = json.loads(result['response']['body'])
        for item in extracts:
            if not item.get('name'):
                raise ValueError('提取变量名不能为空')
            result['variables'][item['name']] = _json_path(data, item.get('path', '$'))
    except Exception as exc:
        raise ValueError('响应变量提取失败：' + str(exc)) from exc


def _extract_into(target, response, extracts):
    """把提取变量写入外部作用域（前置造数 / 后置清理的变量单向传递用）。"""
    if not extracts:
        return
    data = json.loads(response.get('body') or '')
    for item in extracts:
        if not item.get('name'):
            raise ValueError('提取变量名不能为空')
        target[item['name']] = _json_path(data, item.get('path', '$'))


def _prepare_request(request, environment, variables, result, run_batch_no=None):
    """解析一个请求（变量替换 + 批次头），并写入 result['request'] 展示快照。"""
    scope = _scope(environment, variables, run_batch_no)
    request = _resolve(request, scope)
    url = _url(request['url'], scope)
    headers = {str(key): str(value) for key, value in (request.get('headers') or {}).items()}
    headers = _batch_headers(headers, run_batch_no)
    body = request.get('body')
    if body is not None and not isinstance(body, (str, bytes)):
        body = json.dumps(body)
    method = str(request.get('method') or 'GET').upper()
    shown = body.decode('utf-8', errors='replace') if isinstance(body, bytes) else body
    result['request'] = {'method': method, 'url': url, 'headers': headers,
                         'body': shown[:MAX_BODY] if shown is not None else None}
    return scope, method, url, headers, body


async def _send_stream(client, method, url, headers, body, result):
    """发一次请求并把响应写入 result['response']，返回响应快照。"""
    started = time.monotonic()
    async with client.stream(method, url, headers=headers, content=body) as response:
        chunks = bytearray()
        async for chunk in response.aiter_bytes():
            chunks.extend(chunk[:MAX_BODY + 1 - len(chunks)])
            if len(chunks) > MAX_BODY:
                _log(result, 'Response body truncated at %s bytes.' % MAX_BODY)
                break
        return {'status': response.status_code, 'headers': dict(response.headers),
                'body': bytes(chunks[:MAX_BODY]).decode(response.encoding or 'utf-8', errors='replace'),
                'elapsedMs': round((time.monotonic() - started) * 1000, 2)}


def _evaluate_assertions(response, assertions, scope, prefix=''):
    """在独立临时结果上评估一组断言（轮询 / 前置后置用），不污染主结果状态。"""
    temp = {'status': 'passed', 'assertions': [], 'response': response, 'logs': []}
    _assert_response(temp, assertions, scope)
    entries = temp['assertions']
    if prefix:
        for entry in entries:
            entry['name'] = prefix + (entry.get('name') or '')
    return temp['status'] == 'passed', entries


async def _poll_http(client, method, url, headers, body, poll_assertions, scope, result):
    """轮询断言执行：时间窗内按间隔重发请求，直到子断言全部通过或超时。

    超时按最后一次实际响应产出失败摘要（人话化复用既有断言消息）；每条轮询
    断言落一个聚合条目，子断言明细收在 sub 里供详情查看。
    """
    poll = poll_assertions[0].get('poll') or {}
    max_seconds = int(poll.get('maxSeconds') or 10)
    interval = int(poll.get('intervalSeconds') or 1)
    deadline = time.monotonic() + max_seconds
    attempts = 0
    verdicts = {}
    while True:
        attempts += 1
        result['response'] = await _send_stream(client, method, url, headers, body, result)
        all_ok = True
        for assertion in poll_assertions:
            ok, entries = _evaluate_assertions(result['response'], assertion.get('assertions') or [], scope)
            verdicts[id(assertion)] = (ok, entries)
            all_ok = all_ok and ok
        if all_ok or time.monotonic() >= deadline:
            break
        await asyncio.sleep(interval)
    for assertion in poll_assertions:
        ok, entries = verdicts[id(assertion)]
        entry = {'name': 'eventually: 轮询断言（最长 %s 秒 · 间隔 %s 秒）' % (max_seconds, interval),
                 'passed': ok, 'attempts': attempts, 'expected': '时间窗内全部子断言通过',
                 'sub': entries}
        if ok:
            entry['actual'] = '第 %s 次尝试通过' % attempts
        else:
            failed = next((item for item in entries if not item.get('passed')), {})
            message = '轮询 %s 秒（%s 次）仍未满足：%s' % (
                max_seconds, attempts, failed.get('message') or '子断言未通过')
            entry['actual'] = '最后一次响应 HTTP %s' % (result.get('response') or {}).get('status')
            entry['message'] = message[:MAX_LOG_LENGTH]
            entry['error'] = entry['message']
        result['assertions'].append(entry)
    result['poll'] = {'attempts': attempts, 'maxSeconds': max_seconds, 'intervalSeconds': interval}


async def _http(case, environment, variables, result, timeout, run_batch_no=None):
    try:
        import httpx
    except ImportError as exc:
        raise Blocked('HTTP 执行器缺少 httpx 依赖') from exc
    setup_steps = case.get('setup') or []
    teardown_steps = case.get('teardown') or []
    poll_assertions = [a for a in case.get('assertions') or [] if a.get('type') == 'eventually']
    # flow 是步骤间单向传递的变量作用域：setup 提取 → 主请求 → teardown。
    flow = dict(variables or {})
    main_request_snapshot = None
    main_response = None
    # 在任何传输发生前先做保留变量守卫（_scope 对保留 secret 抛 Blocked），
    # 保证历史快照里的私有地址不会触发网络边界。
    _scope(environment, flow, run_batch_no)
    async with httpx.AsyncClient(timeout=timeout, trust_env=False, follow_redirects=False) as client:
        for index, step in enumerate(setup_steps):
            try:
                scope, method, url, headers, body = _prepare_request(
                    step.get('request') or {}, environment, flow, result, run_batch_no)
            except Exception as exc:
                raise Blocked('前置造数第 %d 步请求无效：%s' % (index + 1, str(exc)[:300])) from exc
            result['response'] = await _send_stream(client, method, url, headers, body, result)
            passed, entries = _evaluate_assertions(result['response'], step.get('assertions'), scope,
                                                   prefix='前置 %d · ' % (index + 1))
            result['assertions'].extend(entries)
            if not passed:
                first = next((item.get('message') for item in entries if not item.get('passed')), '')
                raise Blocked('前置造数失败（第 %d 步）：%s 主请求未发起，该结果标记为 blocked。'
                              % (index + 1, str(first)[:300] or '断言未通过。'))
            try:
                _extract_into(flow, result['response'], step.get('extract'))
            except Exception as exc:
                raise Blocked('前置造数失败（第 %d 步）：%s' % (index + 1, str(exc)[:300])) from exc
        scope, method, url, headers, body = _prepare_request(
            case.get('request') or {}, environment, flow, result, run_batch_no)
        if poll_assertions:
            await _poll_http(client, method, url, headers, body, poll_assertions, scope, result)
        else:
            result['response'] = await _send_stream(client, method, url, headers, body, result)
        # 主请求的请求 / 响应是对外展示的快照：前置后置步骤的请求响应只保留断言明细。
        main_request_snapshot = copy.deepcopy(result['request'])
        main_response = copy.deepcopy(result['response'])
        _assert_response(result, case.get('assertions'), scope)
        _extract(result, case.get('extract'))
        flow.update(result.get('variables') or {})
        for index, step in enumerate(teardown_steps):
            try:
                scope_t, method_t, url_t, headers_t, body_t = _prepare_request(
                    step.get('request') or {}, environment, flow, result, run_batch_no)
            except Exception as exc:
                _log(result, '后置清理第 %d 步请求无效：%s（不影响用例结论）' % (index + 1, str(exc)[:300]))
                continue
            result['response'] = await _send_stream(client, method_t, url_t, headers_t, body_t, result)
            passed, entries = _evaluate_assertions(result['response'], step.get('assertions'), scope_t)
            if not passed:
                failed = next((item for item in entries if not item.get('passed')), {})
                _log(result, '后置清理第 %d 步未通过：%s（不影响用例结论，请检查清理接口）'
                     % (index + 1, str(failed.get('message'))[:300] or '断言未通过'))
            else:
                with contextlib.suppress(Exception):
                    _extract_into(flow, result['response'], step.get('extract'))
    if main_request_snapshot is not None:
        result['request'] = main_request_snapshot
        result['response'] = main_response


async def _terminate(process):
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            process.terminate()
        try:
            await asyncio.wait_for(process.wait(), .5)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()
    else:
        await process.wait()


async def _bounded_read(stream, limit):
    data = bytearray()
    while True:
        chunk = await stream.read(16384)
        if not chunk:
            return bytes(data)
        data.extend(chunk[:limit + 1 - len(data)])
        if len(data) > limit:
            raise ValueError('Newman 桥接输出超出大小限制')


async def _postman(case, environment, variables, collection, result, timeout, variable_overrides=None,
                   run_batch_no=None):
    # Validate historical snapshots before Newman can start or send a request.
    scope = _scope(environment, variables, run_batch_no)
    node = shutil.which('node')
    if not node:
        raise Blocked('Postman 执行需要 Node.js 与 Newman')
    bridge = Path(__file__).with_name('newman_runner.cjs')
    if not bridge.exists():
        raise Blocked('Newman 桥接脚本未安装')
    payload = json.dumps({'collection': collection, 'environment': environment,
                          'variables': variables or {}, 'explicitOverrides': variable_overrides or {},
                          'itemId': case['itemId'], 'runBatchNo': run_batch_no,
                          'timeoutMs': max(1, int(timeout * 1000)),
                          'hasAssertions': bool(case.get('assertions'))}).encode()
    with tempfile.TemporaryDirectory(prefix='regression-newman-') as cwd:
        # Do not inherit API credentials, NODE_OPTIONS, proxies, or other backend state.
        env = {'PATH': os.path.dirname(node) + os.pathsep + os.defpath,
               'HOME': cwd, 'TMPDIR': cwd, 'LANG': 'en_US.UTF-8'}
        process = await asyncio.create_subprocess_exec(node, str(bridge), cwd=cwd, env=env,
                                                       stdin=asyncio.subprocess.PIPE,
                                                       stdout=asyncio.subprocess.PIPE,
                                                       stderr=asyncio.subprocess.PIPE)
        readers = []
        try:
            readers = [asyncio.create_task(_bounded_read(process.stdout, 2 * 1024 * 1024)),
                       asyncio.create_task(_bounded_read(process.stderr, 65536))]
            process.stdin.write(payload)
            await process.stdin.drain()
            process.stdin.close()
            stdout, stderr = await asyncio.gather(*readers)
            await process.wait()
            try:
                exported = json.loads(stdout)
            except (ValueError, UnicodeDecodeError) as exc:
                raise ValueError('Newman 桥接输出无效：' + stderr.decode(errors='replace')[:1000]) from exc
            if not isinstance(exported, dict) or exported.get('status') not in ('passed', 'failed', 'error', 'blocked'):
                raise ValueError('Newman 返回结果无效')
            result.update({key: exported[key] for key in ('status', 'assertions', 'variables', 'request', 'response', 'error') if key in exported})
            for line in exported.get('logs', []):
                _log(result, line)
            if process.returncode and result['status'] == 'passed':
                raise ValueError('Newman 桥接进程异常退出（code %s）' % process.returncode)
            if result['status'] in ('passed', 'failed'):
                _assert_response(result, case.get('assertions'), scope)
                _extract(result, case.get('extract'))
                # Python extractions are new overrides, even if equal to a Newman
                # export. Exclude them from the carry-over equality baseline so
                # the next execution applies them to the environment exactly once.
                for key, state in result['variables'].items():
                    if (key.startswith('__regression_newman_scope__') and isinstance(state, dict)
                            and state.get('format') == 'regression-newman-scopes/v1'
                            and isinstance(state.get('collections'), dict)
                            and all(isinstance(values, list) for values in state['collections'].values())
                            and isinstance(state.get('environment'), list)
                            and isinstance(state.get('exported'), dict)):
                        for item in case.get('extract') or []:
                            state['exported'].pop(item['name'], None)
                        break
        finally:
            await _terminate(process)
            for reader in readers:
                if not reader.done():
                    reader.cancel()
            if readers:
                await asyncio.gather(*readers, return_exceptions=True)


async def _browser_action(operation, browser):
    # Cancelling a Playwright protocol await directly can leave its internal
    # response future unobserved. Close the target, then drain the live action.
    task = asyncio.create_task(operation)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        with contextlib.suppress(Exception):
            await asyncio.wait_for(browser.close(), 1)
        with contextlib.suppress(Exception):
            await asyncio.wait_for(asyncio.shield(task), .5)
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        raise


async def _browser(case, environment, variables, result, timeout, run_batch_no=None):
    try:
        from playwright.async_api import async_playwright, expect
    except ImportError as exc:
        raise Blocked('浏览器执行需要 Python Playwright') from exc
    scope = _scope(environment, variables, run_batch_no)
    headers = _batch_headers({}, run_batch_no)
    steps = _resolve(case['browserSteps'], scope)
    allowed = {'goto', 'click', 'fill', 'expect_text', 'expect_url'}
    # click/fill/expect_text act on the first match: list-style selectors (".row summary") are normal in UI cases.
    for step in steps:
        action = step.get('action')
        if action not in allowed:
            raise ValueError('不支持的浏览器动作：' + str(action))
        if action in ('click', 'fill', 'expect_text') and not step.get('selector'):
            raise ValueError('浏览器动作缺少选择器：' + action)
        if action == 'goto':
            step['value'] = _url(step.get('value', ''), scope)
    result['browserSteps'] = steps
    async with async_playwright() as playwright:
        executable = Path(playwright.chromium.executable_path)
        options = {'headless': True}
        if not executable.exists():
            candidates = [Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'),
                          Path.home() / 'Applications/Google Chrome.app/Contents/MacOS/Google Chrome']
            chrome = next((path for path in candidates if path.exists()), None)
            if not chrome:
                raise Blocked('未找到 Chromium 或 Chrome，请先安装浏览器')
            options['executable_path'] = str(chrome)
        browser = await playwright.chromium.launch(**options)
        # Browser startup is setup, not action time: a cold launch must not eat
        # the caller's per-case budget and turn a real assertion failure into a
        # goto timeout. The controller grants a matching startup allowance.
        started = time.monotonic()
        try:
            context = await browser.new_context(extra_http_headers=headers or None)
            page = await context.new_page()
            page.on('console', lambda message: _log(result, 'browser: ' + message.text))
            latest_response = None
            captured_response = None

            def track_response(response):
                nonlocal latest_response
                if response.request.is_navigation_request() and response.frame == page.main_frame:
                    latest_response = response

            async def capture_response():
                nonlocal captured_response
                # Read in the controlled execution, not in detached event callbacks.
                while latest_response is not None and latest_response is not captured_response:
                    response = latest_response
                    body = await _browser_action(response.body(), browser)
                    if len(body) > MAX_BODY:
                        _log(result, 'Response body truncated at %s bytes.' % MAX_BODY)
                    result['response'] = {'status': response.status,
                                          'body': body[:MAX_BODY].decode('utf-8', errors='replace')}
                    captured_response = response

            page.on('response', track_response)
            for step in steps:
                action = step['action']
                remaining_ms = max(1, (timeout - (time.monotonic() - started)) * 1000 - 150)
                _log(result, 'Browser action: ' + action)
                if action == 'goto':
                    await _browser_action(page.goto(step['value'], timeout=remaining_ms,
                                                    wait_until='domcontentloaded'), browser)
                    await capture_response()
                elif action == 'click':
                    await _browser_action(page.locator(step['selector']).first.click(timeout=remaining_ms), browser)
                elif action == 'fill':
                    await _browser_action(page.locator(step['selector']).first.fill(str(step.get('value', '')),
                                                                            timeout=remaining_ms), browser)
                else:
                    expected = str(step.get('value', ''))
                    entry = {'name': action + ': ' + str(step.get('selector', expected)),
                             'passed': False, 'expected': expected}
                    result['assertions'].append(entry)
                    try:
                        if action == 'expect_text':
                            await _browser_action(expect(page.locator(step['selector']).first).to_contain_text(
                                expected, timeout=remaining_ms), browser)
                        else:
                            await _browser_action(expect(page).to_have_url(expected,
                                                                         timeout=remaining_ms), browser)
                        entry['passed'] = True
                    except AssertionError as exc:
                        message = str(exc)[:MAX_LOG_LENGTH]
                        entry['message'] = message
                        entry['error'] = message
                        result['status'] = 'failed'
                        break
            await capture_response()
            if case.get('assertions') or not result['assertions']:
                _assert_response(result, case.get('assertions'), scope)
            _extract(result, case.get('extract'))
        finally:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(browser.close(), 1)


async def _controlled(operation, timeout, cancel_event, grace=0):
    task = asyncio.create_task(operation)
    cancellation = asyncio.create_task(cancel_event.wait()) if cancel_event is not None else None
    try:
        waiters = [task] + ([cancellation] if cancellation else [])
        done, _ = await asyncio.wait(waiters, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
        if cancellation and cancellation in done:
            raise ExecutionCancelled('执行已取消')
        if task not in done:
            # Browser resource cleanup can finish just past the action budget.
            # Only callers that opt in get the grace; protocol executors such as
            # HTTP must surface the controller timeout at the exact deadline.
            done, _ = await asyncio.wait([task] + ([cancellation] if cancellation else []),
                                         timeout=grace, return_when=asyncio.FIRST_COMPLETED)
            if cancellation and cancellation in done:
                raise ExecutionCancelled('执行已取消')
            if task not in done:
                raise asyncio.TimeoutError('执行超时')
        return await task
    finally:
        for pending in (task, cancellation):
            if pending and not pending.done():
                pending.cancel()
        await asyncio.gather(*[pending for pending in (task, cancellation) if pending], return_exceptions=True)


def _skip_missing(case, environment, variables, run_batch_no=None):
    """Variables required to run the case that are absent from env, secrets and process env."""
    rule = case.get('skipWhen')
    if not isinstance(rule, dict):
        return []
    required = rule.get('envMissing')
    if not isinstance(required, (list, tuple)):
        required = [required] if required else []
    available = set(environment.get('variables') or {})
    available.update(environment.get('secrets') or {})
    available.update(variables or {})
    available.update(os.environ)
    if run_batch_no:
        available.add('run.batchNo')
    return [str(name) for name in required if name and str(name) not in available]


async def execute_case(case: dict, environment: dict, collection: Optional[dict] = None,
                       variables: Optional[dict] = None,
                       cancel_event: Optional[asyncio.Event] = None,
                       variable_overrides: Optional[dict] = None,
                       run_batch_no: Optional[str] = None) -> dict:
    """Execute a case; variable_overrides identifies explicit values in combined variables."""
    from .config import Config
    sql_token = _SQL_CONTEXT.set((environment, Config.from_env().data_dir))
    start = time.monotonic()
    result = {'status': 'passed', 'durationMs': 0, 'assertions': [], 'logs': [], 'variables': {}}
    try:
        if cancel_event is not None and cancel_event.is_set():
            raise ExecutionCancelled('执行开始前已取消')
        missing = _skip_missing(case, environment, variables, run_batch_no)
        if missing:
            reason = '环境缺少变量 %s，按 skipWhen 跳过' % '、'.join(missing)
            result.update(status='skipped', skipReason=reason, durationMs=0)
            _log(result, reason)
            _SQL_CONTEXT.reset(sql_token)
            return result
        automation = str(case.get('automation') or '').lower()
        if str(case.get('type') or '').upper() in ('MANUAL', 'UNIT') or automation not in ('http', 'postman', 'browser'):
            raise Blocked('手动 / UNIT 用例或未配置执行方式的用例不能自动执行')
        assertions = case.get('assertions') or []
        if any(a.get('type') == 'eventually' for a in assertions) and automation != 'http':
            raise Blocked('轮询断言（eventually）仅支持 HTTP 执行方式')
        request = case.get('request') or {}
        if automation == 'http' and not request.get('url'):
            raise Blocked('HTTP 请求 URL 未配置')
        if automation == 'postman' and (not collection or not case.get('itemId')):
            raise Blocked('缺少 Postman Collection 或所选请求 itemId')
        if automation == 'browser' and not case.get('browserSteps'):
            raise Blocked('浏览器步骤未配置')
        timeout = float(request.get('timeout', 30))
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError('超时必须是正数（秒）')
        timeout = min(MAX_TIMEOUT, timeout)
        # 轮询断言把执行时间拉长：总预算 = 单请求超时 + 各轮询断言的最长等待之和。
        poll_budget = sum(int((a.get('poll') or {}).get('maxSeconds') or 0)
                          for a in assertions if a.get('type') == 'eventually')
        if automation == 'http':
            operation = _http(case, environment, variables, result, timeout, run_batch_no)
        elif automation == 'postman':
            operation = _postman(case, environment, variables, collection, result, timeout, variable_overrides,
                                 run_batch_no)
        else:
            operation = _browser(case, environment, variables, result, timeout, run_batch_no)
        # Browsers need a cold-start allowance outside the action budget, plus a
        # short cleanup grace so an assertion failure is not reported as timeout.
        if automation == 'browser':
            await _controlled(operation, timeout + 5, cancel_event, 1.5)
        elif automation == 'http' and poll_budget:
            await _controlled(operation, timeout + poll_budget, cancel_event)
        else:
            await _controlled(operation, timeout, cancel_event)
    except Blocked as exc:
        result.update(status='blocked', error=str(exc))
    except (ExecutionCancelled, asyncio.CancelledError) as exc:
        result.update(status='cancelled', error=str(exc) or '执行已取消')
    except asyncio.TimeoutError:
        # A completed browser assertion can consume its action budget; cleanup must
        # not erase that meaningful failure with a less specific timeout result.
        if result['status'] == 'failed':
            _log(result, 'Deadline reached while closing resources after assertion failure.')
        else:
            result.update(status='error', error='执行超时（单用例最长 60 秒）')
    except Exception as exc:
        message = str(exc) or type(exc).__name__
        result.update(status='error', error=message[:MAX_LOG_LENGTH])
    result['durationMs'] = round((time.monotonic() - start) * 1000, 2)
    _SQL_CONTEXT.reset(sql_token)
    return result
