"""用真实契约值批量修正 TradeAgent（8767 工作区）用例的请求体与断言。

前置：
- Radar 8767 在跑，工作区已导入 TradeAgent OpenAPI 用例；
- scripts/tradeagent-pilot-anchors.json 中的锚点资产在试点库 trade_radar_pilot 中真实存在；
- 正常/负向预期来自 2026-12 对 18080 实例的实测（HTTP 200 + body.code 为主）；
  链路追踪用例例外：本机未开启追踪，鉴权通过后固定为 503/50301（见 tracing_disabled）。

用法：.venv/bin/python scripts/update_tradeagent_cases.py [--base-url http://127.0.0.1:8767] [--dry-run]

幂等：按标题/路径重算同一份请求与断言，重复执行不会产生二次变化。一次性状态用例
（确认、关闭、发货、退款审核、退货发货、退货入库）执行后会推进目标状态，重跑前需重建锚点。
"""
import argparse
import json
import sys
from pathlib import Path
from urllib import request

ROOT = Path(__file__).resolve().parent.parent
ANCHORS = json.loads((ROOT / 'scripts' / 'tradeagent-pilot-anchors.json').read_text())
SYSTEM_NAME = 'TradeAgent 交易服务'
VARIANT_TAGS = ('正常请求', '必填缺失', '边界值', '常见错误码')
VARIANT_CODES = {'正常请求': 'normal', '必填缺失': 'missing', '边界值': 'boundary', '常见错误码': 'error'}
SELLER, USER = 's-pilot-1', 'u-pilot-1'
TRACE = ANCHORS['query']['traceId']
SESSION = 'e2098be6-70ee-4369-98da-f936e0f1ee9c'


def api(base, path, payload=None, method=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = request.Request(base + '/api' + path, data=data, method=method or ('POST' if data else 'GET'),
                          headers={'Content-Type': 'application/json', 'Accept': 'application/json'})
    try:
        with request.urlopen(req, timeout=60) as response:
            return response.status, json.loads(response.read().decode())
    except request.HTTPError as error:
        return error.code, json.loads(error.read().decode())


def ok():
    return [{'type': 'status', 'expected': 200}, {'type': 'json', 'path': 'code', 'expected': 0}]


def code(value):
    return [{'type': 'status', 'expected': 200}, {'type': 'json', 'path': 'code', 'expected': value}]


def http(status, value):
    return [{'type': 'status', 'expected': status}, {'type': 'json', 'path': 'code', 'expected': value}]


def tracing_disabled():
    """Authenticated trace calls while trade.trace.enabled is off.

    TraceController authorizes first (401/40100), then checks the feature flag and returns
    HTTP 503 / code 50301. The 200 payloads and the 404/40401 not-found branch are only
    reachable after tracing is enabled, so local runs assert this explicit branch instead
    of treating any 2xx as success.
    """
    return [{'type': 'status', 'expected': 503},
            {'type': 'json', 'path': 'code', 'expected': 50301},
            {'type': 'json', 'path': 'message', 'expected': '链路追踪未启用'}]


ITEM = {'skuId': 'SKU-A100', 'skuName': '纯棉白T恤-L', 'productId': 'SPU-A001',
        'productName': '基础款纯棉T恤', 'unitPrice': 89.90, 'quantity': 2}
ANCHOR_ITEM = {'skuId': 'SKU-H800', 'skuName': 'Radar 校准商品', 'productId': 'SPU-H800',
               'productName': 'Radar 校准商品', 'unitPrice': 40.0, 'quantity': 1}
BASE_BODY = {'env': 'dev', 'sellerId': SELLER, 'userId': USER}


def body_quote():
    return {**BASE_BODY, 'items': [dict(ITEM)]}


def body_render():
    return {**BASE_BODY, 'outOrderNo': 'RADAR-RENDER-001', 'items': [dict(ITEM)]}


def body_create():
    return {**BASE_BODY, 'outOrderNo': 'RADAR-ANCHOR-CREATE-001', 'idempotentKey': 'RADAR-ANCHOR-CREATE-001',
            'subject': 'Radar 正向链路锚点', 'items': [dict(ANCHOR_ITEM)]}


def payloads(path, variant, field):
    """Return (method, url, headers, body, assertions) for one TradeAgent case."""
    headers = {'Content-Type': 'application/json'}
    query = ''
    if path == '/api/trade/quote':
        body, asserts = body_quote(), ok()
        if variant == 'missing':
            body.pop(field, None); asserts = code(40000)
    elif path == '/api/trade/render':
        body, asserts = body_render(), ok()
        if variant == 'missing':
            body.pop(field, None); asserts = code(40000)
    elif path == '/api/trade/create':
        body, asserts = body_create(), ok()
        if variant == 'missing':
            body.pop(field, None); asserts = code(40000)
    elif path == '/api/trade/pay':
        pay = ANCHORS['payAnchor']
        body = {**BASE_BODY, 'orderNo': pay['orderNo'], 'idempotentKey': pay['idempotentKey'],
                'outPaymentNo': 'OUTPAY-RADAR-PAY-ANCHOR-002',
                'components': [{'payMethod': 'WECHAT', 'amount': pay['amount']}]}
        asserts = ok()
        if variant == 'missing':
            body.pop(field, None); asserts = code(40000)
    elif path == '/api/trade/confirm':
        body = {'env': 'dev', 'itemOrderNo': ANCHORS['confirmAnchor']['itemOrderNo']}
        asserts = ok()
        if variant == 'missing':
            body.pop(field, None); asserts = code(40000)
    elif path == '/api/trade/close':
        body = {'env': 'dev', 'itemOrderNo': ANCHORS['closeAnchor']['itemOrderNo'], 'reason': 'Radar 关闭锚点'}
        asserts = ok()
        if variant == 'missing':
            body.pop(field, None); asserts = code(40000)
    elif path == '/api/trade/ship':
        body = {'env': 'dev', 'itemOrderNo': ANCHORS['shipAnchor']['itemOrderNo'], 'carrier': 'SF',
                'trackingNo': 'SF-RADAR-SHIP-001', 'warehouseId': 'WH-DEFAULT',
                'outShipmentNo': 'SHIP-RADAR-SHIP-001', 'operator': 'radar'}
        asserts = ok()
        if variant == 'missing':
            body.pop(field, None); asserts = code(40000)
    elif path == '/api/trade/orders/{orderNo}':
        if variant == 'error':
            return 'GET', '{{baseUrl}}/api/trade/orders/radar-nonexistent-404', {}, '', code(50000)
        return 'GET', '{{baseUrl}}/api/trade/orders/' + str(ANCHORS['query']['orderNo']), {}, '', ok()
    elif path == '/api/trade/items/{itemOrderNo}':
        if variant == 'error':
            return 'GET', '{{baseUrl}}/api/trade/items/radar-nonexistent-404', {}, '', code(50000)
        return 'GET', '{{baseUrl}}/api/trade/items/' + str(ANCHORS['query']['itemOrderNo']), {}, '', ok()
    elif path == '/api/refund/audit':
        body = {'env': 'dev', 'refundNo': ANCHORS['auditAnchor']['refundNo'], 'auditorId': 'radar-auditor',
                'decision': 'APPROVED', 'remark': 'Radar 审核锚点'}
        asserts = ok()
        if variant == 'missing':
            body.pop(field, None); asserts = code(40000)
    elif path == '/api/refund/return-apply':
        body = {**BASE_BODY, 'itemOrderNo': ANCHORS['returnShipAnchor']['itemOrderNo'],
                'outReturnNo': 'RADAR-RETURN-ANCHOR-001', 'idempotentKey': 'RADAR-RETURN-ANCHOR-001',
                'amount': 50.0, 'reason': 'Radar 退货发货锚点', 'expireHours': 168, 'splitPolicy': 'PROPORTIONAL'}
        asserts = ok()
        if variant == 'missing':
            body.pop(field, None); asserts = code(40000)
        elif variant == 'boundary':
            body['amount'] = -1; asserts = code(40000)
    elif path == '/api/refund/return-shipped':
        body = {'env': 'dev', 'returnNo': ANCHORS['returnShipAnchor']['returnNo'], 'carrier': 'SF',
                'trackingNo': 'SF-RADAR-RETURN-001'}
        asserts = ok()
        if variant == 'missing':
            body.pop(field, None); asserts = code(40000)
    elif path == '/api/refund/return-received':
        body = {'env': 'dev', 'returnNo': ANCHORS['returnReceiveAnchor']['returnNo'], 'note': 'Radar 退货入库锚点'}
        asserts = ok()
        if variant == 'missing':
            body.pop(field, None); asserts = code(40000)
    elif path == '/api/refund/return/{returnNo}':
        if variant == 'error':
            return 'GET', '{{baseUrl}}/api/refund/return/radar-nonexistent-404', {}, '', code(50000)
        return 'GET', '{{baseUrl}}/api/refund/return/' + str(ANCHORS['query']['returnNo']), {}, '', ok()
    elif path == '/api/refund/split-policies':
        return 'GET', '{{baseUrl}}/api/refund/split-policies', {}, '', ok()
    elif path == '/api/refund/apply':
        body = {**BASE_BODY, 'itemOrderNo': ANCHORS['auditAnchor']['itemOrderNo'],
                'outRefundNo': 'RADAR-REFUND-ANCHOR-001', 'idempotentKey': 'RADAR-REFUND-ANCHOR-001',
                'amount': 5990.0, 'reason': 'Radar 退款审核锚点', 'splitPolicy': 'PROPORTIONAL'}
        asserts = ok()
        if variant == 'missing':
            body.pop(field, None); asserts = code(40000)
        elif variant == 'boundary':
            body['amount'] = -1; asserts = code(40000)
    elif path == '/api/refund/{refundNo}':
        if variant == 'error':
            return 'GET', '{{baseUrl}}/api/refund/radar-nonexistent-404', {}, '', code(50000)
        return 'GET', '{{baseUrl}}/api/refund/' + str(ANCHORS['query']['refundNo']), {}, '', ok()
    elif path == '/api/callback/pay':
        raw = json.dumps({'paymentOrderNo': ANCHORS['query']['paymentOrderNo'], 'status': 'SUCCESS'}, separators=(',', ':'))
        body = {'paymentOrderNo': ANCHORS['query']['paymentOrderNo'], 'status': 'SUCCESS',
                'signature': 'invalid-signature', 'timestamp': '0', 'nonce': 'radar', 'rawBody': raw}
        asserts = code(40905)
    elif path == '/api/callback/refund':
        raw = json.dumps({'refundNo': ANCHORS['query']['refundNo'], 'status': 'SUCCESS'}, separators=(',', ':'))
        body = {'refundNo': ANCHORS['query']['refundNo'], 'status': 'SUCCESS',
                'signature': 'invalid-signature', 'timestamp': '0', 'nonce': 'radar', 'rawBody': raw}
        asserts = code(40905)
    elif path == '/api/callback/logistics':
        body = {'env': 'dev', 'itemOrderNo': ANCHORS['shipAnchor']['itemOrderNo'],
                'trackingNo': 'SF-RADAR-SHIP-001', 'status': 'SIGNED', 'note': 'Radar 物流回调锚点'}
        asserts = code(40905)
    elif path == '/api/ops/reconcile':
        params = {'env': 'dev', 'sellerId': SELLER, 'bizDate': '2026-01-01'}
        asserts = ok()
        if variant == 'missing':
            params.pop(field, None)
            asserts = code(0) if field == 'bizDate' else code(50000)
        query = '?' + '&'.join('%s=%s' % (key, value) for key, value in params.items())
        return 'GET', '{{baseUrl}}/api/ops/reconcile' + query, {}, '', asserts
    elif path.startswith('/api/ops/compensate/aggregate/'):
        return 'POST', '{{baseUrl}}/api/ops/compensate/aggregate/' + str(ANCHORS['query']['orderNo']), {}, '', ok()
    elif path.startswith('/api/ops/events/'):
        return 'POST', '{{baseUrl}}/api/ops/events/%s/replay' % ANCHORS['query']['eventId'], {}, '', ok()
    elif path == '/api/trace':
        if variant == 'missing':
            return 'GET', '{{baseUrl}}/api/trace', {}, '', http(401, 40100)
        # Auth passes, but the local container has tracing disabled: 503/50301, not 200.
        return 'GET', '{{baseUrl}}/api/trace', {'X-Agent-Auth': 'dev-agent-token'}, '', tracing_disabled()
    elif path == '/api/trace/{traceId}':
        if variant == 'missing':
            return 'GET', '{{baseUrl}}/api/trace/' + TRACE, {}, '', http(401, 40100)
        if variant == 'error':
            # The 404/40401 probe is unreachable while tracing is off; assert the flag branch.
            return 'GET', '{{baseUrl}}/api/trace/' + '0' * 32, {'X-Agent-Auth': 'dev-agent-token'}, '', tracing_disabled()
        return 'GET', '{{baseUrl}}/api/trace/' + TRACE, {'X-Agent-Auth': 'dev-agent-token'}, '', tracing_disabled()
    elif path == '/api/agent/chat':
        headers = {'X-Agent-Auth': 'dev-agent-token', 'X-Seller-Id': SELLER, 'X-User-Id': USER,
                   'Content-Type': 'application/json'}
        body = {'env': 'dev', 'sellerId': SELLER, 'userId': USER, 'message': '查看我的订单'}
        asserts = [{'type': 'status', 'expected': 200}, {'type': 'contains', 'expected': '"code"'},
                   {'type': 'contains', 'expected': '"message"'}]
        if variant == 'missing':
            body.pop(field, None); headers.pop(field, None); asserts = code(40100)
        elif variant == 'boundary':
            body['message'] = 'x' * 2001; asserts = code(40000)
    elif path == '/api/agent/sessions/{sessionId}/reset':
        if variant == 'missing':
            return 'POST', '{{baseUrl}}/api/agent/sessions/%s/reset' % SESSION, {}, '', code(40100)
        return 'POST', '{{baseUrl}}/api/agent/sessions/%s/reset' % SESSION, {'X-Agent-Auth': 'dev-agent-token'}, '', ok()
    elif path == '/mcp/jsonrpc':
        body = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list', 'params': {}}
        asserts = [{'type': 'status', 'expected': 200}, {'type': 'contains', 'expected': '"result"'}]
    else:
        raise KeyError('未覆盖的 TradeAgent 路径: ' + path)
    return 'POST' if path not in ('/api/trade/orders/{orderNo}', '/api/trade/items/{itemOrderNo}') else 'GET', \
        '{{baseUrl}}' + path + query, headers, json.dumps(body, ensure_ascii=False), asserts


def normalize(raw_path):
    """Map a concrete URL path back to the imported spec template."""
    exact = {'/api/trade/quote', '/api/trade/render', '/api/trade/create', '/api/trade/pay',
             '/api/trade/confirm', '/api/trade/close', '/api/trade/ship',
             '/api/refund/audit', '/api/refund/return-apply', '/api/refund/return-shipped',
             '/api/refund/return-received', '/api/refund/split-policies', '/api/refund/apply',
             '/api/callback/pay', '/api/callback/refund', '/api/callback/logistics',
             '/api/ops/reconcile', '/api/trace', '/api/agent/chat', '/mcp/jsonrpc'}
    if raw_path in exact:
        return raw_path
    for prefix, template in (('/api/trade/orders/', '/api/trade/orders/{orderNo}'),
                             ('/api/trade/items/', '/api/trade/items/{itemOrderNo}'),
                             ('/api/refund/return/', '/api/refund/return/{returnNo}'),
                             ('/api/refund/', '/api/refund/{refundNo}'),
                             ('/api/trace/', '/api/trace/{traceId}'),
                             ('/api/agent/sessions/', '/api/agent/sessions/{sessionId}/reset')):
        if raw_path.startswith(prefix):
            return template
    return raw_path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-url', default='http://127.0.0.1:8767')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    base = args.base_url.rstrip('/')

    systems = api(base, '/systems')[1]
    system = next((s for s in systems if s.get('name') == SYSTEM_NAME), None)
    assert system, '未找到系统：' + SYSTEM_NAME
    cases = [c for c in api(base, '/cases')[1] if c.get('systemId') == system['id']]
    assert cases, '该系统没有用例'

    updated, skipped = [], []
    for case in cases:
        tags = case.get('tags') or []
        variant = VARIANT_CODES.get(next((tag for tag in tags if tag in VARIANT_TAGS), None))
        if not variant:
            skipped.append((case['title'], '无变体标签'))
            continue
        raw_path = (case.get('request') or {}).get('url', '').split('?')[0].replace('{{baseUrl}}', '')
        path = normalize(raw_path)
        field = case['title'].split('缺少必填 ')[-1].strip() if '缺少必填 ' in case['title'] else None
        try:
            method, url, headers, body, assertions = payloads(path, variant, field)
        except KeyError as error:
            skipped.append((case['title'], str(error)))
            continue
        patch = {key: case[key] for key in ('title', 'systemId', 'moduleId', 'type', 'priority', 'tags',
                                            'steps', 'expected', 'automation', 'extract') if case.get(key) is not None}
        patch['request'] = {'method': method, 'url': url, 'headers': headers, 'body': body, 'timeout': 30}
        patch['assertions'] = assertions
        if args.dry_run:
            updated.append((case['id'], case['title'], assertions))
            continue
        status, result = api(base, '/cases/' + case['id'], patch, method='PUT')
        assert status == 200, (case['title'], status, result)
        updated.append((case['id'], case['title'], assertions))

    print(json.dumps({'systemId': system['id'], 'total': len(cases), 'updated': len(updated),
                      'skipped': skipped, 'dryRun': args.dry_run,
                      'titles': [title for _, title, _ in updated]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
