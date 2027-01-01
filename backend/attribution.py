"""失败聚类归因（纯规划模块，风格同 gaps.py / gate.py）：把一次执行的一批失败
收敛为少数几个可分诊的事件。

规则确定性优先：
- 失败特征签名 = 接口（请求路径，缺省退回用例 ID） + 归一化后的错误消息前缀；
  同一签名归为同一事件。
- 归一化把数字与长十六进制串等易变片段替换为占位符，避免同一类错误因具体
  单号 / UUID 不同而被拆散成多个事件。
- 环境类失败：连接超时 / DNS / 连接被拒 / TLS / 5xx 等特征命中时按环境问题
  计；事件内环境类占比过半则整事件标「疑似环境问题」。环境类失败不计入
  用例稳定性翻转（与契约漂移降权同一思路），见 app.case_stability。
"""
import re

# 环境类失败特征：错误消息（中英文）与响应状态码两类信号。
ENV_MESSAGE_PATTERNS = (
    (re.compile(r'timeout|timed?\s*out|超时', re.I), '请求超时'),
    (re.compile(r'getaddrinfo|dns|name\s*resolution|域名解析', re.I), 'DNS 解析失败'),
    (re.compile(r'connection\s*(refused|reset|closed)|connect\w*\s*error|连接被(拒|重置)|网络错误', re.I), '连接失败'),
    (re.compile(r'ssl|tls|certificate|证书', re.I), 'TLS / 证书错误'),
    (re.compile(r'execution\s*cancelled|执行超时（单用例', re.I), '执行器超时'),
)

NORMALIZE_PATTERNS = (
    (re.compile(r'[0-9a-fA-F]{8,}'), 'H'),   # 长十六进制（UUID / 单号 / 哈希）
    (re.compile(r'\d+(\.\d+)?'), 'N'),       # 数字（金额 / 状态码以外的变化值）
)

SIGNATURE_PREFIX = 120


def normalize_message(text):
    """归一化错误消息：数字与长十六进制串替换为占位符，压缩空白。"""
    text = str(text or '')
    for pattern, replacement in NORMALIZE_PATTERNS:
        text = pattern.sub(replacement, text)
    return re.sub(r'\s+', ' ', text).strip()[:SIGNATURE_PREFIX]


def request_path(entry):
    request = entry.get('request') or {}
    url = str(request.get('url') or '')
    path = url.split('?', 1)[0]
    return path or None


def failed_assertion(entry):
    for assertion in entry.get('assertions') or []:
        if not assertion.get('passed'):
            return assertion
    return None


def failure_message(entry):
    failed = failed_assertion(entry)
    return str(entry.get('error') or '') or str((failed or {}).get('message') or (failed or {}).get('error') or '')


def is_environment_failure(entry):
    """单条结果是否命中环境类特征：错误消息模式或实际响应 5xx。"""
    message = failure_message(entry)
    for pattern, _ in ENV_MESSAGE_PATTERNS:
        if pattern.search(message):
            return True
    response = entry.get('response') or {}
    status = response.get('status')
    return isinstance(status, int) and status >= 500


def env_reason(entry):
    message = failure_message(entry)
    for pattern, label in ENV_MESSAGE_PATTERNS:
        if pattern.search(message):
            return label
    status = (entry.get('response') or {}).get('status')
    if isinstance(status, int) and status >= 500:
        return 'HTTP %s 服务端错误' % status
    return ''


def event_title(signature_parts):
    """事件标题：接口（若可识别）+ 错误摘要，给分诊列表一眼可读的第一行。"""
    path, message = signature_parts
    message = message if len(message) <= 60 else message[:57] + '…'
    return '%s：%s' % (path or '同批失败', message or '未捕获错误信息')


def attribute_results(results, next_event_id=1):
    """把一次执行的失败结果（含场景步骤条目）聚类为事件列表。

    results：run['results']（顶层结果；场景结果内部按 steps 展开）。
    返回 (events, summary)：events 按「环境类优先、条数多优先」排序。
    """
    buckets = {}
    order = []
    for result in results or []:
        entries = (result.get('steps') if isinstance(result.get('steps'), list) else [result])
        for entry in entries or []:
            status = entry.get('status')
            if status not in ('failed', 'error'):
                continue
            message = failure_message(entry)
            path = request_path(entry)
            signature = (path or entry.get('caseId') or '', normalize_message(message))
            bucket = buckets.get(signature)
            if bucket is None:
                bucket = buckets[signature] = {'signature': signature, 'items': []}
                order.append(signature)
            bucket['items'].append({
                'resultId': result.get('id'),
                'stepId': entry.get('id') if entry is not result else None,
                'caseId': entry.get('caseId'),
                'name': entry.get('name') or entry.get('title') or entry.get('caseId') or '',
                'status': status,
                'message': message[:500],
                'envHit': is_environment_failure(entry),
            })
    events = []
    for signature in order:
        bucket = buckets[signature]
        items = bucket['items']
        env_flags = [item.pop('envHit') for item in items]
        env_ratio = (sum(1 for flag in env_flags if flag) / len(env_flags)) if env_flags else 0.0
        suspected = env_ratio >= 0.5
        reasons = []
        for item, flag in zip(items, env_flags):
            if not flag:
                continue
            reason = ''
            for pattern, label in ENV_MESSAGE_PATTERNS:
                if pattern.search(item['message']):
                    reason = label
                    break
            if reason and reason not in reasons:
                reasons.append(reason)
        events.append({
            'id': 'E%d' % next_event_id,
            'title': event_title(bucket['signature']),
            'signaturePath': bucket['signature'][0],
            'signatureMessage': bucket['signature'][1],
            'suspectedEnvironment': suspected,
            'envRatio': round(env_ratio, 4),
            'envReasons': reasons[:3],
            'count': len(items),
            'items': items,
        })
        next_event_id += 1
    events.sort(key=lambda event: (not event['suspectedEnvironment'], -event['count']))
    summary = {'failedCount': sum(event['count'] for event in events),
               'eventCount': len(events),
               'environmentEventCount': sum(1 for event in events if event['suspectedEnvironment'])}
    return events, summary


def rerun_result_ids(events, event_ids=None):
    """一键批量重跑：取事件（缺省全部）内涉及的顶层结果 ID 去重保序。"""
    wanted = set(event_ids or [])
    ids = []
    for event in events:
        if wanted and event['id'] not in wanted:
            continue
        for item in event['items']:
            if item.get('resultId') and item['resultId'] not in ids:
                ids.append(item['resultId'])
    return ids
