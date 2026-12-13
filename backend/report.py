import html
import json
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


SENSITIVE = re.compile(r'token|secret|password|authorization|cookie|api.?key', re.I)

try:
    DISPLAY_TZ = ZoneInfo('Asia/Shanghai')
except ZoneInfoNotFoundError:  # 精简镜像可能缺少 tzdata，退化为固定 +08:00。
    DISPLAY_TZ = timezone(timedelta(hours=8))


def display_time(value):
    """报告展示时间统一为 Asia/Shanghai 墙钟；无法解析的历史值原样返回。"""
    if not value:
        return value
    text = str(value)
    try:
        parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        return text
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(DISPLAY_TZ).strftime('%Y-%m-%d %H:%M:%S')


def is_scope_metadata(key, value):
    return (key.startswith('__regression_newman_scope__') and isinstance(value, dict)
            and value.get('format') == 'regression-newman-scopes/v1'
            and isinstance(value.get('collections'), dict)
            and all(isinstance(scope, list) for scope in value['collections'].values())
            and isinstance(value.get('environment'), list) and isinstance(value.get('exported'), dict))


def public_run(run):
    values = set()
    snapshot = run.get('snapshot', {})

    def collect(value, sensitive=False):
        if isinstance(value, dict):
            for key, item in value.items():
                collect(item, sensitive or bool(SENSITIVE.search(key)))
            if isinstance(value.get('key'), str) and SENSITIVE.search(value['key']):
                collect(value.get('value'), True)
        elif isinstance(value, list):
            for item in value:
                collect(item, sensitive)
        elif isinstance(value, str):
            if sensitive and value:
                values.add(value)
            elif value.lstrip().startswith(('{', '[')):
                try:
                    collect(json.loads(value))
                except (ValueError, RecursionError):
                    pass

    collect(snapshot)
    collect(run.get('results', []))
    secrets = sorted(values, key=len, reverse=True)

    def clean(value):
        if isinstance(value, dict):
            return {key: '[REDACTED]' if SENSITIVE.search(key) else clean(item) for key, item in value.items() if key != 'snapshot' and not is_scope_metadata(key, item)}
        if isinstance(value, list):
            return [clean(item) for item in value]
        if isinstance(value, str):
            if value.lstrip().startswith(('{', '[')):
                try:
                    value = json.dumps(clean(json.loads(value)), ensure_ascii=False)
                except (ValueError, TypeError):
                    pass
            for secret in secrets:
                value = value.replace(secret, '[REDACTED]')
            value = re.sub(r'(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+', r'\1[REDACTED]', value)
            return value
        return value

    return clean(run)


VERDICT_LABELS = {'failed': '失败', 'blocked': '阻塞', 'pending': '未完成', 'passed': '通过'}
_VERDICT_ORDER = {'failed': 0, 'blocked': 1, 'pending': 2, 'passed': 3}


def capability_summary(results, case_index):
    groups = {}
    for result in results or []:
        entries = result.get('steps') if 'steps' in result else [result]
        for position, entry in enumerate(entries or [], 1):
            info = case_index.get(entry.get('caseId')) or {}
            module_id = info.get('moduleId')
            name = info.get('capability') or ('未知能力' if module_id else '未关联能力')
            key = module_id or '__unassigned__'
            group = groups.setdefault(key, {'moduleId': module_id, 'capability': name, 'system': info.get('system'),
                                            'total': 0, 'passed': 0, 'failed': 0, 'blocked': 0,
                                            'skipped': 0, 'items': []})
            status = entry.get('status')
            group['total'] += 1
            if status == 'passed':
                group['passed'] += 1
            elif status in ('failed', 'error'):
                group['failed'] += 1
            elif status == 'blocked':
                group['blocked'] += 1
            elif status == 'skipped':
                group['skipped'] += 1
            reason = entry.get('error') or next((a.get('error') for a in entry.get('assertions', []) if not a.get('passed')), '')
            group['items'].append({'resultId': result.get('id'), 'stepId': entry.get('id') if 'steps' in result else None,
                                   'name': entry.get('name', ''), 'status': status,
                                   'skeleton': bool(info.get('skeleton') or entry.get('skeleton')),
                                   'source': '场景「%s」· 步骤 %d' % (result.get('name', ''), position) if 'steps' in result else None,
                                   'error': reason})
    for group in groups.values():
        group['status'] = ('failed' if group['failed'] else 'blocked' if group['blocked']
                           else 'passed' if group['passed'] + group['skipped'] == group['total'] else 'pending')
    return sorted(groups.values(), key=lambda g: (_VERDICT_ORDER[g['status']], g['capability'] == '未关联能力',
                                                  g['system'] or '', g['capability']))


STATUS_LABELS = {'passed': '通过', 'failed': '失败', 'error': '错误', 'blocked': '阻塞', 'skipped': '跳过',
                 'cancelled': '已取消', 'queued': '排队中', 'running': '执行中', 'pending': '未完成'}
_MD_BODY_LIMIT = 8000
_BAD_STATUSES = ('failed', 'error', 'blocked')


def _status_label(status):
    return STATUS_LABELS.get(status, status or '未知')


def _pretty_body(body):
    if not isinstance(body, str) or not body:
        return body or ''
    try:
        return json.dumps(json.loads(body), ensure_ascii=False, indent=2)
    except (ValueError, TypeError):
        return body


def _clip(text, limit):
    text = str(text)
    return text if len(text) <= limit else text[:limit] + ' …（已截断，完整内容见 JSON 报告）'


def _wall_seconds(run):
    try:
        delta = datetime.fromisoformat(run['finishedAt']) - datetime.fromisoformat(run['startedAt'])
        return max(0.0, delta.total_seconds())
    except (KeyError, TypeError, ValueError):
        return None


def _failure_reason(result):
    for position, step in enumerate(result.get('steps') or [], 1):
        if step.get('status') in _BAD_STATUSES:
            reason = step.get('error') or next((a.get('error') for a in step.get('assertions', []) if not a.get('passed')), '') or '未通过'
            return '步骤 %d「%s」：%s' % (position, step.get('name', ''), reason)
    return result.get('error') or next((a.get('error') for a in result.get('assertions', []) if not a.get('passed')), '') or '未通过'


def _context(run):
    items = []
    if run.get('environmentName'):
        items.append(('环境', str(run['environmentName'])))
    if run.get('changeTitle'):
        items.append(('变更', str(run['changeTitle'])))
    stats = run.get('stats') or {}
    if stats:
        items.append(('执行项统计（独立用例或场景）', '总计 %s · 通过 %s · 失败 %s · 阻塞 %s · 跳过 %s' % (
            stats.get('total', 0), stats.get('passed', 0), stats.get('failed', 0), stats.get('blocked', 0),
            stats.get('skipped', 0))))
    acceptance = run.get('acceptanceStats')
    if acceptance:
        rate = acceptance.get('passRate')
        items.append(('验收通过率（不含骨架用例）', '%s · 验收项 %s · 通过 %s · 排除骨架 %s' % (
            '—' if rate is None else '%.1f%%' % rate, acceptance.get('total', 0),
            acceptance.get('passed', 0), acceptance.get('excluded', 0))))
    if run.get('batchNo'):
        items.append(('批次', str(run['batchNo'])))
    items.append(('执行参数', '并发 %s · 失败重试 %s 次 · 失败即停 %s' % (
        run.get('parallel', 4), run.get('retries', 0), '开' if run.get('failFast') else '关')))
    wall = _wall_seconds(run)
    if wall is not None:
        items.append(('总耗时', '%.2f 秒' % wall))
    return items


def _variable_text(value, limit=200):
    return _clip(json.dumps(value, ensure_ascii=False), limit)


def _md_http(result):
    lines = []
    request = result.get('request')
    if request:
        lines.append('**请求**：%s %s' % (request.get('method', 'GET'), request.get('url', '')))
        if request.get('headers'):
            lines.append('请求头：')
            lines += ['- %s: %s' % (key, value) for key, value in request['headers'].items()]
        if request.get('body'):
            lines += ['请求体：', '```', _clip(_pretty_body(request['body']), _MD_BODY_LIMIT), '```']
    response = result.get('response')
    if response:
        lines.append('**响应**：HTTP %s' % response.get('status'))
        if response.get('headers'):
            lines.append('响应头：')
            lines += ['- %s: %s' % (key, value) for key, value in response['headers'].items()]
        lines += ['响应体：', '```', _clip(_pretty_body(response.get('body', '')), _MD_BODY_LIMIT), '```']
    return lines


def _md_detail(result, level=3, step_index=None, skeleton_ids=frozenset()):
    prefix = '步骤 %d · ' % step_index if step_index else ''
    lines = ['#' * level + ' ' + prefix + result.get('name', ''),
             '结果：%s · 耗时：%s ms' % (_status_label(result.get('status')), result.get('durationMs', 0))]
    if result.get('caseId') in skeleton_ids:
        lines.append('标记：骨架用例 · 不作为验收依据（未纳入验收通过率）')
    if result.get('error'):
        lines.append('错误：' + str(result['error']))
    if result.get('skipReason'):
        lines.append('跳过原因：' + str(result['skipReason']))
    lines += _md_http(result)
    if result.get('browserSteps'):
        lines.append('浏览器执行路径：')
        for position, step in enumerate(result['browserSteps'], 1):
            description = str(step.get('action', ''))
            if step.get('selector'):
                description += ' ' + str(step['selector'])
            if step.get('value') is not None:
                description += ' = ' + str(step['value'])
            lines.append('%d. %s' % (position, description))
    if result.get('assertions'):
        lines.append('断言：')
        for assertion in result['assertions']:
            detail = ' · '.join(part for part in (_assertion_pair(assertion), assertion.get('error') or '') if part)
            lines.append('- [%s] %s%s' % ('通过' if assertion.get('passed') else '失败', assertion.get('name', ''),
                                          ' · ' + detail if detail else ''))
    if result.get('variables'):
        lines.append('提取变量（传递给后续步骤）：')
        lines += ['- %s = %s' % (key, _variable_text(value)) for key, value in result['variables'].items()]
    attempts = result.get('attempts') or []
    if len(attempts) > 1:
        lines.append('重试历史：')
        for number, attempt in enumerate(attempts, 1):
            line = '- 第 %d 次：%s · %s ms' % (number, _status_label(attempt.get('status')), attempt.get('durationMs', 0))
            if attempt.get('error'):
                line += ' · ' + str(attempt['error'])
            lines.append(line)
    if result.get('flaky'):
        lines.append('注意：重试后通过，存在不稳定因素。')
    if result.get('logs'):
        lines.append('日志：')
        lines += ['- ' + str(line) for line in result['logs']]
    for index, step in enumerate(result.get('steps', []), 1):
        lines += _md_detail(step, min(level + 1, 6), index, skeleton_ids)
    return lines + ['']


def _handoff_variables(step, previous):
    current = step.get('variables') or {}
    return {key: value for key, value in current.items() if key not in previous or previous[key] != value}


def _md_path(run):
    scenarios = [result for result in run.get('results', []) if 'steps' in result]
    if not scenarios:
        return []
    lines = ['## 执行路径']
    for result in scenarios:
        chain = ' → '.join('%d.%s[%s]' % (position, step.get('name', ''), _status_label(step.get('status')))
                           for position, step in enumerate(result['steps'], 1))
        lines.append('- 场景「%s」：%s' % (result.get('name', ''), chain))
        previous = {}
        for position, step in enumerate(result['steps'], 1):
            handoff = _handoff_variables(step, previous)
            if handoff:
                rendered = '、'.join('%s=%s' % (key, _variable_text(value, 80)) for key, value in handoff.items())
                lines.append('  - 步骤 %d 提取并传递给后续步骤：%s' % (position, rendered))
            previous = step.get('variables') or {}
    return lines + ['']


def _md_capability(summary):
    lines = ['## 能力汇总', '能力计数单位：叶子用例/步骤']
    for group in summary:
        label = '能力「%s」' % group['capability'] if group['moduleId'] or group['capability'] == '未知能力' else group['capability']
        if group['system']:
            label += '（系统 %s）' % group['system']
        lines.append('- %s：判定 %s · 总 %d · 通过 %d · 失败 %d · 阻塞 %d · 跳过 %d' % (
            label, VERDICT_LABELS[group['status']], group['total'], group['passed'], group['failed'], group['blocked'],
            group.get('skipped', 0)))
        for item in group['items']:
            lines.append('  - %s%s：%s%s' % (item['name'], '（%s）' % item['source'] if item['source'] else '',
                                             item['status'], ' · 骨架用例，不作为验收依据' if item.get('skeleton') else ''))
    return lines + ['']


def _render_md(run, summary, skeleton_ids=frozenset()):
    lines = ['# 回归报告 · ' + run.get('name', run.get('id', '')), '',
             '状态：' + _status_label(run.get('status')),
             '开始：' + str(display_time(run.get('startedAt')) or '未开始'), '结束：' + str(display_time(run.get('finishedAt')) or '未结束'), '']
    if run.get('status') not in ('passed', 'failed'):
        lines += ['本次执行尚未完整结束，不可作为发布依据。', '']
    context = _context(run)
    if context:
        lines += ['## 执行上下文'] + ['%s：%s' % pair for pair in context] + ['']
    acceptance = run.get('acceptanceStats') or {}
    if acceptance.get('excluded'):
        lines += ['> 标记「断言待校验」的骨架用例共 %s 项，已从验收通过率中排除，不作为验收依据；'
                  '校准断言后移除该标签即可纳入。' % acceptance['excluded'], '']
    if summary is not None:
        lines += _md_capability(summary)
    bad = [result for result in run.get('results', []) if result.get('status') in _BAD_STATUSES]
    if bad:
        lines += ['## 失败与阻塞']
        for result in bad:
            lines.append('- %s（%s）：%s' % (result.get('name', ''), _status_label(result.get('status')), _failure_reason(result)))
        lines.append('')
    if any(result.get('flaky') or any(step.get('flaky') for step in result.get('steps', [])) for result in run.get('results', [])):
        lines += ['存在重试后通过的用例，请排查不稳定因素。', '']
    if run.get('analysis'):
        lines += ['## 变更分析', run['analysis'].get('summary', ''), '分析来源：' + run['analysis'].get('provider', 'rules'), '']
    lines += _md_path(run)
    lines += ['## 接口与用例详情']
    for result in run.get('results', []):
        lines += _md_detail(result, skeleton_ids=skeleton_ids)
    lines += ['## 执行日志'] + run.get('logs', [])
    return '\n'.join(lines)


def _esc(value):
    return html.escape(str(value))


def _badge(status):
    return '<span class="badge b-%s">%s</span>' % (_esc(status or 'pending'), _esc(_status_label(status)))


def _headers_table(headers):
    if not headers:
        return ''
    rows = ''.join('<tr><th>%s</th><td>%s</td></tr>' % (_esc(key), _esc(value)) for key, value in headers.items())
    return '<table class="kv">%s</table>' % rows


def _http_html(result):
    parts = []
    request = result.get('request')
    if request:
        inner = ['<p class="reqline"><span class="method">%s</span> <code>%s</code></p>' % (
            _esc(request.get('method', 'GET')), _esc(request.get('url', '')))]
        if request.get('headers'):
            inner.append('<p class="sublabel">请求头</p>' + _headers_table(request['headers']))
        if request.get('body'):
            inner.append('<p class="sublabel">请求体</p><pre>%s</pre>' % _esc(_pretty_body(request['body'])))
        parts.append('<details open><summary>请求</summary>%s</details>' % ''.join(inner))
    response = result.get('response')
    if response:
        inner = []
        if response.get('headers'):
            inner.append('<p class="sublabel">响应头</p>' + _headers_table(response['headers']))
        inner.append('<p class="sublabel">响应体</p><pre>%s</pre>' % _esc(_pretty_body(response.get('body', ''))))
        parts.append('<details open><summary>响应 · HTTP %s</summary>%s</details>' % (_esc(response.get('status')), ''.join(inner)))
    return ''.join(parts)


def _assertion_value(value):
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


def _assertion_pair(assertion):
    parts = []
    if 'expected' in assertion:
        parts.append('期望 %s' % _assertion_value(assertion['expected']))
    if 'actual' in assertion:
        parts.append('实际 %s' % _assertion_value(assertion['actual']))
    return ' · '.join(parts)


def _assertions_html(assertions):
    if not assertions:
        return ''
    rows = ''.join('<tr><td>%s</td><td>%s</td><td>%s</td></tr>' % (
        _badge('passed' if assertion.get('passed') else 'failed'), _esc(assertion.get('name', '')),
        _esc(' · '.join(part for part in (_assertion_pair(assertion), assertion.get('error') or '') if part)))
        for assertion in assertions)
    return '<p class="sublabel">断言</p><table><thead><tr><th>结果</th><th>断言</th><th>期望 vs 实际 / 错误</th></tr></thead><tbody>%s</tbody></table>' % rows


def _variables_html(variables):
    if not variables:
        return ''
    items = ''.join('<li><code>%s</code> = <code>%s</code></li>' % (_esc(key), _esc(_variable_text(value)))
                    for key, value in variables.items())
    return '<p class="sublabel">提取变量（传递给后续步骤）</p><ul class="vars">%s</ul>' % items


def _attempts_html(attempts):
    if len(attempts or []) < 2:
        return ''
    rows = ''.join('<tr><td>%d</td><td>%s</td><td>%s ms</td><td>%s</td></tr>' % (
        number, _badge(attempt.get('status')), _esc(attempt.get('durationMs', 0)), _esc(attempt.get('error') or ''))
        for number, attempt in enumerate(attempts, 1))
    return '<p class="sublabel">重试历史</p><table><thead><tr><th>次数</th><th>状态</th><th>耗时</th><th>错误</th></tr></thead><tbody>%s</tbody></table>' % rows


def _browser_path_html(steps):
    if not steps:
        return ''
    items = []
    for step in steps:
        description = '<code>%s</code>' % _esc(step.get('action', ''))
        if step.get('selector'):
            description += ' <code>%s</code>' % _esc(step['selector'])
        if step.get('value') is not None:
            description += ' = <code>%s</code>' % _esc(step['value'])
        items.append('<li>%s</li>' % description)
    return '<p class="sublabel">浏览器执行路径</p><ol class="path">%s</ol>' % ''.join(items)


def _detail_html(result, step_index=None, skeleton_ids=frozenset()):
    bad = result.get('status') in _BAD_STATUSES
    title = ('步骤 %d · ' % step_index if step_index else '') + result.get('name', '')
    tag = 'h4' if step_index else 'h3'
    parts = ['<section class="case%s">' % (' bad' if bad else ''),
             '<%s>%s %s</%s>' % (tag, _esc(title), _badge(result.get('status')), tag),
             '<p class="meta">耗时 %s ms</p>' % _esc(result.get('durationMs', 0))]
    if result.get('caseId') in skeleton_ids:
        parts.append('<p class="warning">骨架用例 · 不作为验收依据（未纳入验收通过率）</p>')
    if result.get('error'):
        parts.append('<p class="error">%s</p>' % _esc(result['error']))
    if result.get('skipReason'):
        parts.append('<p class="meta">跳过原因：%s</p>' % _esc(result['skipReason']))
    parts.append(_http_html(result))
    parts.append(_browser_path_html(result.get('browserSteps')))
    parts.append(_assertions_html(result.get('assertions')))
    parts.append(_variables_html(result.get('variables')))
    parts.append(_attempts_html(result.get('attempts')))
    if result.get('flaky'):
        parts.append('<p class="error">重试后通过，存在不稳定因素，请排查。</p>')
    if result.get('logs'):
        parts.append('<details open><summary>日志（%d 条）</summary><pre>%s</pre></details>' % (
            len(result['logs']), _esc('\n'.join(str(line) for line in result['logs']))))
    for index, step in enumerate(result.get('steps', []), 1):
        parts.append(_detail_html(step, index, skeleton_ids))
    parts.append('</section>')
    return ''.join(parts)


def _path_html(run):
    scenarios = [result for result in run.get('results', []) if 'steps' in result]
    if not scenarios:
        return ''
    parts = ['<h2>执行路径</h2>']
    for result in scenarios:
        items = []
        previous = {}
        for position, step in enumerate(result['steps'], 1):
            handoff = _handoff_variables(step, previous)
            variables = ''
            if handoff:
                variables = '<div class="handoff">提取并传递：%s</div>' % '、'.join(
                    '<code>%s=%s</code>' % (_esc(key), _esc(_variable_text(value, 80))) for key, value in handoff.items())
            items.append('<li>%s <strong>%d. %s</strong>%s</li>' % (_badge(step.get('status')), position, _esc(step.get('name', '')), variables))
            previous = step.get('variables') or {}
        parts.append('<div class="scenario-path"><p class="path-title">场景「%s」 %s</p><ol class="chain">%s</ol></div>' % (
            _esc(result.get('name', '')), _badge(result.get('status')), ''.join(items)))
    return ''.join(parts)


def _capability_html(summary):
    rows = []
    for group in summary:
        label = '能力「%s」' % group['capability'] if group['moduleId'] or group['capability'] == '未知能力' else group['capability']
        if group['system']:
            label += '（系统 %s）' % group['system']
        items = ''.join('<li>%s%s：%s%s</li>' % (_esc(item['name']), '（%s）' % _esc(item['source']) if item['source'] else '',
                                                _esc(_status_label(item['status'])),
                                                ' · 骨架用例，不作为验收依据' if item.get('skeleton') else '') for item in group['items'])
        rows.append('<tr><td>%s</td><td>%s</td><td>%d / %d / %d / %d / %d</td><td><ul class="compact">%s</ul></td></tr>' % (
            _esc(label), _badge(group['status']), group['total'], group['passed'], group['failed'], group['blocked'],
            group.get('skipped', 0), items))
    return '<h2>能力汇总</h2><p class="meta">能力计数单位：叶子用例/步骤</p><table><thead><tr><th>能力</th><th>判定</th><th>总 / 通过 / 失败 / 阻塞 / 跳过</th><th>用例</th></tr></thead><tbody>%s</tbody></table>' % ''.join(rows)


_REPORT_CSS = '''body{background:#f2f4f7;color:#0c1424;font:15px/1.7 system-ui;margin:0;padding:32px}
main{max-width:1000px;margin:auto;background:#ffffff;border:1px solid #e6eaf0;border-radius:16px;padding:32px 40px}
h1{color:#4338ca;font-size:26px;margin:0 0 8px}
h2{border-top:1px solid #e6eaf0;padding-top:24px;font-size:19px;margin-top:32px}
h3{font-size:16px;margin:0 0 4px}h4{font-size:15px;margin:12px 0 4px}
p{margin:8px 0}
.badge{display:inline-block;padding:1px 10px;border-radius:999px;font-size:12px;font-weight:600;vertical-align:middle;white-space:nowrap}
.b-passed{color:#15803d;background:#f0fdf4}.b-failed,.b-error{color:#b91c1c;background:#fef2f2}
.b-blocked{color:#b45309;background:#fffbeb}.b-cancelled,.b-queued,.b-running,.b-pending{color:#475569;background:#f1f5f9}
.verdict{font-size:16px}.meta{color:#64748b;font-size:13px;margin:4px 0}
.error{color:#b91c1c;background:#fef2f2;border-radius:8px;padding:8px 12px;overflow-wrap:anywhere}
.warning{color:#b45309;background:#fffbeb;border-radius:8px;padding:8px 12px}
section.case{border:1px solid #e6eaf0;border-radius:12px;padding:16px 20px;margin:16px 0}
section.case.bad{border-color:#fecaca;background:#fffbfb}
section.case section.case{background:#ffffff;margin:12px 0 4px}
details{border:1px solid #e6eaf0;border-radius:8px;margin:8px 0}
summary{cursor:pointer;padding:8px 12px;font-weight:600;font-size:13px;color:#4338ca}
details[open] summary{border-bottom:1px solid #e6eaf0}
details>:not(summary){margin:8px 12px;max-width:calc(100% - 24px)}
pre{background:#f8fafc;border:1px solid #eef2f7;border-radius:8px;padding:12px;font:12px/1.6 ui-monospace,SFMono-Regular,Menlo,monospace;white-space:pre-wrap;overflow-wrap:anywhere;max-height:420px;overflow:auto}
table{border-collapse:collapse;width:100%;font-size:13px;margin:8px 0}
th,td{border:1px solid #e6eaf0;padding:6px 10px;text-align:left;vertical-align:top}
thead th{background:#f8fafc;color:#475569}
table.kv th{width:220px;color:#475569;font-weight:600;background:#f8fafc}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:13px;overflow-wrap:anywhere}
.method{font-weight:700;color:#4338ca}.reqline{margin:8px 12px}
.sublabel{color:#475569;font-size:12px;font-weight:600;margin:10px 0 2px}
ul.vars,ol.path,ol.chain{margin:6px 0;padding-left:22px}
ul.compact{margin:0;padding-left:18px;font-size:12px}
.handoff{color:#64748b;font-size:12px;margin:2px 0 6px}
.scenario-path{border:1px solid #e6eaf0;border-radius:12px;padding:12px 20px;margin:12px 0}
.path-title{font-weight:600;margin:4px 0}
ol.chain li{margin:8px 0}
@media print{body{background:#ffffff;padding:0}main{border:0;padding:0;max-width:none}details{border:0}summary{color:#0c1424}pre{max-height:none;overflow:visible}}'''


def _render_html(run, summary, skeleton_ids=frozenset()):
    parts = ['<h1>回归报告 · %s</h1>' % _esc(run.get('name', run.get('id', ''))),
             '<p class="verdict">结论：%s</p>' % _badge(run.get('status'))]
    if run.get('status') not in ('passed', 'failed'):
        parts.append('<p class="warning">本次执行尚未完整结束，不可作为发布依据。</p>')
    parts.append('<p class="meta">开始：%s · 结束：%s</p>' % (
        _esc(display_time(run.get('startedAt')) or '未开始'), _esc(display_time(run.get('finishedAt')) or '未结束')))
    context = _context(run)
    if context:
        parts.append('<h2>执行上下文</h2><table class="kv">%s</table>' % ''.join(
            '<tr><th>%s</th><td>%s</td></tr>' % (_esc(key), _esc(value)) for key, value in context))
    acceptance = run.get('acceptanceStats') or {}
    if acceptance.get('excluded'):
        parts.append('<p class="warning">标记「断言待校验」的骨架用例共 %s 项，已从验收通过率中排除，'
                     '不作为验收依据；校准断言后移除该标签即可纳入。</p>' % _esc(acceptance['excluded']))
    if summary is not None:
        parts.append(_capability_html(summary))
    bad = [result for result in run.get('results', []) if result.get('status') in _BAD_STATUSES]
    if bad:
        items = ''.join('<li><strong>%s</strong> %s：%s</li>' % (
            _esc(result.get('name', '')), _badge(result.get('status')), _esc(_failure_reason(result))) for result in bad)
        parts.append('<h2>失败与阻塞</h2><ul>%s</ul>' % items)
    if any(result.get('flaky') or any(step.get('flaky') for step in result.get('steps', [])) for result in run.get('results', [])):
        parts.append('<p class="warning">存在重试后通过的用例，请排查不稳定因素。</p>')
    if run.get('analysis'):
        parts.append('<h2>变更分析</h2><p>%s</p><p class="meta">分析来源：%s</p>' % (
            _esc(run['analysis'].get('summary', '')), _esc(run['analysis'].get('provider', 'rules'))))
    parts.append(_path_html(run))
    parts.append('<h2>接口与用例详情</h2>')
    for result in run.get('results', []):
        parts.append(_detail_html(result, skeleton_ids=skeleton_ids))
    parts.append('<h2>执行日志</h2><pre>%s</pre>' % _esc('\n'.join(str(line) for line in run.get('logs', []))))
    title = _esc(run.get('name', '回归报告'))
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>'
            + title + '</title><style>' + _REPORT_CSS + '</style><main>' + ''.join(parts) + '</main></html>')


def render_report(run, format='html', case_index=None):
    run = public_run(run)
    summary = capability_summary(run.get('results', []), case_index) if case_index is not None else None
    skeleton_ids = set((run.get('acceptanceStats') or {}).get('skeletonCaseIds') or [])
    if format == 'json':
        if summary is not None:
            run = dict(run, capabilitySummary=summary)
        return json.dumps(run, ensure_ascii=False, indent=2)
    if format == 'md':
        return _render_md(run, summary, skeleton_ids)
    if format != 'html':
        raise ValueError('unsupported report format')
    return _render_html(run, summary, skeleton_ids)
