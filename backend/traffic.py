"""录制流量 → 骨架用例草稿：支持 HAR（log.entries）与 mock 平台录制的请求/响应列表。

纯规划模块：把录制到的请求/响应归一为「方法 + 路径模板（{{baseUrl}} 占位）」，
同一接口的多条录制合并成一条用例草稿，断言取自录制响应并扩展为必填/类型/枚举/边界建议，
统一打上「断言待校验」标签进入既有骨架校准闭环。录制的敏感请求头（Authorization/Cookie/Token 等）
会被丢弃，不写入用例库。
"""
import json
import re
from urllib.parse import urlsplit

from backend.assertion_suggest import build_suggestions, parse_body
from backend.openapi import PENDING_TAG

MAX_RECORDS = 50
TRAFFIC_TAG = '录制流量'
SENSITIVE_HEADER = re.compile(
    r'^(authorization|proxy-authorization|cookie|set-cookie|x-api-key|api-key|x-auth-token|'
    r'x-access-token|token|.*secret.*|.*password.*|.*credential.*)$', re.I)
HOP_HEADERS = {'host', 'content-length', 'connection', 'accept-encoding', 'transfer-encoding',
               'upgrade', 'keep-alive', 'proxy-connection', ':authority', 'origin', 'referer'}
DRAFT_SUFFIX = ' · 录制草稿'


class TrafficError(ValueError):
    """录制内容无法解析或缺少必要字段。"""


def _headers(value):
    if isinstance(value, dict):
        items = value.items()
    elif isinstance(value, list):
        items = ((item.get('name'), item.get('value')) for item in value if isinstance(item, dict))
    else:
        return {}
    result = {}
    for name, raw in items:
        if not isinstance(name, str) or not name.strip():
            continue
        if isinstance(raw, (dict, list)):
            continue
        text = str(raw if raw is not None else '')
        if len(text) > 2000:
            continue
        result[name.strip()] = text
    return result


def _filtered_headers(headers):
    return {name: value for name, value in headers.items()
            if name.lower() not in HOP_HEADERS and not SENSITIVE_HEADER.match(name)}


def _body_text(value):
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    if isinstance(value, dict) and isinstance(value.get('text'), str):
        return value['text']
    return json.dumps(value, ensure_ascii=False)


def _normalize(raw, index):
    if not isinstance(raw, dict):
        raise TrafficError('第 %d 条录制不是 JSON 对象。' % index)
    request = raw.get('request') if isinstance(raw.get('request'), dict) else raw
    response = raw.get('response') if isinstance(raw.get('response'), dict) else {}
    method = str(request.get('method') or raw.get('method') or 'GET').strip().upper()
    if not re.fullmatch(r'[A-Z]{2,10}', method):
        raise TrafficError('第 %d 条录制的 HTTP 方法无效：%s。' % (index, method))
    raw_url = str(request.get('url') or raw.get('url') or raw.get('path') or '').strip()
    if not raw_url:
        raise TrafficError('第 %d 条录制缺少请求地址（url 或 path）。' % index)
    if raw_url.startswith('/'):
        path_part, _, query = raw_url.partition('?')
        path = path_part or '/'
        url_template = '{{baseUrl}}' + raw_url
    else:
        parsed = urlsplit(raw_url)
        if parsed.scheme not in ('http', 'https') or not parsed.netloc:
            raise TrafficError('第 %d 条录制的请求地址无法识别：%s。' % (index, raw_url[:120]))
        path = parsed.path or '/'
        url_template = '{{baseUrl}}' + path + (('?' + parsed.query) if parsed.query else '')
    raw_status = response.get('status', raw.get('status'))
    try:
        status = int(raw_status)
    except (TypeError, ValueError):
        raise TrafficError('第 %d 条录制缺少有效的响应状态码。' % index) from None
    if not 100 <= status <= 599:
        raise TrafficError('第 %d 条录制的响应状态码超出范围：%s。' % (index, status))
    request_headers = _filtered_headers(_headers(request.get('headers')))
    request_body = _body_text(request.get('body') if request.get('body') is not None
                              else request.get('postData') if request.get('postData') is not None
                              else raw.get('requestBody'))
    response_body = _body_text(response.get('body') if response.get('body') is not None
                               else response.get('content') if response.get('content') is not None
                               else raw.get('responseBody'))
    name = str(raw.get('name') or raw.get('title') or raw.get('summary') or '').strip()[:200]
    return {'index': index, 'name': name, 'method': method, 'path': path, 'url': url_template,
            'headers': request_headers, 'body': request_body[:200000], 'status': status,
            'responseBody': response_body}


def parse_traffic(text=None, records=None):
    """解析录制内容，返回 (归一化的交换列表, 被跳过的条目说明, 总条数)。"""
    if records is None:
        if text is None or not str(text).strip():
            raise TrafficError('请提供录制内容：HAR（log.entries）或请求/响应数组（JSON）。')
        try:
            records = json.loads(text)
        except json.JSONDecodeError as error:
            raise TrafficError('录制内容不是合法 JSON：%s（第 %d 行第 %d 列）。'
                               % (error.msg, error.lineno, error.colno)) from None
    if isinstance(records, dict) and isinstance(records.get('log'), dict):
        raw_list = records['log'].get('entries')
    elif isinstance(records, dict):
        raw_list = next((records[key] for key in ('records', 'exchanges', 'traffic', 'data', 'items')
                         if isinstance(records.get(key), list)), None)
    elif isinstance(records, list):
        raw_list = records
    else:
        raw_list = None
    if raw_list is None:
        raise TrafficError('无法识别的录制格式：请提供 HAR（log.entries）或请求/响应数组。')
    if not raw_list:
        raise TrafficError('录制内容里没有请求记录。')
    exchanges, errors = [], []
    for index, raw in enumerate(raw_list[:MAX_RECORDS], start=1):
        try:
            exchanges.append(_normalize(raw, index))
        except TrafficError as error:
            errors.append(str(error))
    if not exchanges:
        raise TrafficError(errors[0] if errors else '录制内容里没有可用的请求记录。')
    return exchanges, errors, min(len(raw_list), MAX_RECORDS)


def build_drafts(exchanges, source='traffic'):
    """把归一化录制按（方法, 路径）合并为骨架用例草稿列表。"""
    groups = {}
    order = []
    for exchange in exchanges:
        key = (exchange['method'], exchange['path'])
        if key not in groups:
            groups[key] = {'first': exchange, 'items': []}
            order.append(key)
        groups[key]['items'].append(exchange)
    drafts = []
    for key in order:
        group = groups[key]
        first = group['first']
        items = group['items']
        samples = [parse_body(item['responseBody']) for item in items]
        statuses = [item['status'] for item in items]
        latest_status = statuses[0]
        suggestions = [{'type': 'status', 'expected': latest_status, 'op': 'eq', 'source': source}]
        first_body = samples[0]
        if isinstance(first_body, dict) and 'code' in first_body:
            suggestions.append({'type': 'json', 'path': 'code', 'expected': first_body['code'], 'op': 'eq',
                                'source': source})
        extra, _groups, _meta = build_suggestions(samples, None, source)
        seen = {(item['type'], item.get('path'), item.get('op')) for item in suggestions}
        for item in extra:
            marker = (item['type'], item.get('path'), item.get('op'))
            if marker not in seen:
                seen.add(marker)
                suggestions.append(item)
        base_title = first['name'] or ('%s %s' % (first['method'], first['path']))
        title = (base_title + DRAFT_SUFFIX)[:500]
        steps = ('由 %d 条录制流量生成（%s %s，录制状态 %s）；请求头已剔除敏感字段，'
                 '断言取自录制响应，请先执行一次再批量校准。'
                 % (len(items), first['method'], first['path'],
                    '、'.join(str(code) for code in sorted(set(statuses)))))[:500]
        drafts.append({
            'title': title, 'method': first['method'], 'path': first['path'],
            'request': {'method': first['method'], 'url': first['url'], 'headers': first['headers'],
                        'body': first['body'], 'timeout': 30},
            'assertions': suggestions,
            'tags': [TRAFFIC_TAG, PENDING_TAG],
            'steps': steps,
            'expected': ('录制草稿：核对断言并移除「%s」标签后，才纳入验收与门禁。' % PENDING_TAG),
            'recordings': len(items),
        })
    return drafts
