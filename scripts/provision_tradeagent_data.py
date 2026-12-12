"""TradeAgent 正向用例前置数据自动造数（经真实 API，不改 TradeAgent 源码/库结构）。

背景：76 条骨架中正向用例锚定的订单/退款单/退货单/事件需真实存在；回调需有效签名。
本脚本每次执行都造一套全新锚点（新 userId 规避累计限购 40911），把生产 8767 的
TradeAgent 用例请求替换为新实值；回调用 {{$timestamp}}/{{$uuid}} + {{$sha256(变量名)}}
动态签名（签名原文与密钥放环境变量/密钥），可重复执行而不过期、不撞 nonce 重放。
默认每次使用新的 SKU-RADAR-<epoch-ms>（也可用 --sku 指定）：TradeAgent 按 SKU 累计
预占/提交库存（默认上限 100），固定 SKU 跑多轮会耗尽库存导致 40910。

用法：.venv/bin/python scripts/provision_tradeagent_data.py [--base-url http://127.0.0.1:8767]
      [--trade-url http://127.0.0.1:18080] [--sku SKU-...] [--dry-run]
前置：TradeAgent 18080 可达；回调共享密钥经 TRADE_CALLBACK_SECRET 提供（默认
      container-callback-secret，即 trade18080 容器配置）；eventId 经只读 MySQL 查询。
注意：一次性状态用例（支付/发货/确认/关闭/审核/退货发货/退货入库/回调）执行后消耗锚点，
      每轮回归前需重跑本脚本。证据落 artifacts/tradeagent-data-anchors.json。
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from urllib import request

ROOT = Path(__file__).resolve().parent.parent
SELLER = 's-pilot-1'
ITEM = {'skuId': 'SKU-A100', 'skuName': '纯棉白T恤-L', 'productId': 'SPU-A001',
        'productName': '基础款纯棉T恤', 'unitPrice': 89.9, 'quantity': 2}
AMOUNT = 179.8
MYSQL = '/usr/local/opt/mysql-client/bin/mysql'


def api(base, path, payload=None, method=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = request.Request(base + '/api' + path, data=data, method=method or ('POST' if data else 'GET'),
                          headers={'Content-Type': 'application/json', 'Accept': 'application/json'})
    try:
        with request.urlopen(req, timeout=60) as response:
            return response.status, json.loads(response.read().decode())
    except request.HTTPError as error:
        return error.code, json.loads(error.read().decode() or '{}')


class Trade:
    def __init__(self, base, secret):
        self.base, self.secret = base.rstrip('/'), secret
        self.calls = []

    def call(self, method, path, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        req = request.Request(self.base + path, data=data, method=method,
                              headers={'Content-Type': 'application/json', **(headers or {})})
        with request.urlopen(req, timeout=30) as response:
            result = json.loads(response.read().decode())
        self.calls.append({'method': method, 'path': path, 'code': result.get('code')})
        if result.get('code') != 0:
            raise RuntimeError('造数失败 %s %s -> %s' % (method, path, json.dumps(result, ensure_ascii=False)[:300]))
        return result.get('data') or {}

    def signed_callback(self, path, fields, raw):
        ts, nonce = str(int(time.time())), str(uuid.uuid4())
        sig = hashlib.sha256(('%s|%s|%s|%s' % (raw, ts, nonce, self.secret)).encode('utf-8')).hexdigest()
        return self.call('POST', path, dict(fields, rawBody=raw, timestamp=ts, nonce=nonce, signature=sig))

    def new_order(self, tag, pay=True, ship=False, sign=False):
        suffix = '%d-%s' % (int(time.time() * 1000), tag)
        # 风控限购按 (userId, skuId) 累计（默认 ≤5）：每条订单链用独立用户，避免 40911。
        user = 'u-radar-%s' % suffix
        quote = self.call('POST', '/api/trade/quote',
                          {'env': 'dev', 'sellerId': SELLER, 'userId': user, 'items': [dict(ITEM)]})
        created = self.call('POST', '/api/trade/create',
                            {'env': 'dev', 'sellerId': SELLER, 'userId': user,
                             'outOrderNo': 'RADAR-D-%s' % suffix, 'idempotentKey': 'RADAR-D-%s' % suffix,
                             'subject': 'Radar 回归造数', 'quoteNo': quote['quoteNo'], 'items': [dict(ITEM)]})
        anchor = {'orderNo': created['orderNo'], 'itemOrderNo': created['items'][0]['itemOrderNo'],
                  'suffix': suffix, 'amount': AMOUNT, 'user': user}
        if pay:
            paid = self.call('POST', '/api/trade/pay',
                             {'env': 'dev', 'sellerId': SELLER, 'userId': user, 'orderNo': anchor['orderNo'],
                              'idempotentKey': 'PAY-%s' % suffix, 'outPaymentNo': 'OUTPAY-%s' % suffix,
                              'components': [{'payMethod': 'WECHAT', 'amount': AMOUNT}]})
            anchor['paymentOrderNo'] = paid['paymentOrderNo']
            raw = json.dumps({'paymentOrderNo': paid['paymentOrderNo'], 'status': 'SUCCESS'}, separators=(',', ':'))
            self.signed_callback('/api/callback/pay', {'paymentOrderNo': paid['paymentOrderNo'], 'status': 'SUCCESS'}, raw)
        if ship:
            tracking = 'SF-%s' % suffix
            self.call('POST', '/api/trade/ship',
                      {'env': 'dev', 'itemOrderNo': anchor['itemOrderNo'], 'carrier': 'SF', 'trackingNo': tracking,
                       'warehouseId': 'WH-DEFAULT', 'outShipmentNo': 'SHIP-%s' % suffix, 'operator': 'radar'})
            anchor['trackingNo'] = tracking
        if sign:
            raw = json.dumps({'env': 'dev', 'itemOrderNo': anchor['itemOrderNo'], 'trackingNo': anchor['trackingNo'],
                              'status': 'SIGNED', 'note': 'Radar provision signed'}, separators=(',', ':'))
            ts, nonce = str(int(time.time())), str(uuid.uuid4())
            sig = hashlib.sha256(('%s|%s|%s|%s' % (raw, ts, nonce, self.secret)).encode('utf-8')).hexdigest()
            self.call('POST', '/api/callback/logistics',
                      {'env': 'dev', 'itemOrderNo': anchor['itemOrderNo'], 'trackingNo': anchor['trackingNo'],
                       'status': 'SIGNED', 'note': 'Radar provision signed'},
                      {'X-Raw-Body': raw, 'X-Timestamp': ts, 'X-Nonce': nonce, 'X-Signature': sig})
        return anchor

    def refund_apply(self, anchor):
        suffix = anchor['suffix'] + '-RF'
        data = self.call('POST', '/api/refund/apply',
                         {'env': 'dev', 'sellerId': SELLER, 'userId': anchor['user'], 'itemOrderNo': anchor['itemOrderNo'],
                          'outRefundNo': 'RADAR-D-%s' % suffix, 'idempotentKey': 'RADAR-D-%s' % suffix,
                          'amount': 50.0, 'reason': 'Radar 回归造数', 'splitPolicy': 'PROPORTIONAL'})
        return data['refundNo']

    def return_apply(self, anchor):
        suffix = anchor['suffix'] + '-RT'
        data = self.call('POST', '/api/refund/return-apply',
                         {'env': 'dev', 'sellerId': SELLER, 'userId': anchor['user'], 'itemOrderNo': anchor['itemOrderNo'],
                          'outReturnNo': 'RADAR-D-%s' % suffix, 'idempotentKey': 'RADAR-D-%s' % suffix,
                          'amount': 50.0, 'reason': 'Radar 回归造数', 'expireHours': 168, 'splitPolicy': 'PROPORTIONAL'})
        return data['returnNo']


def latest_event_id():
    try:
        out = subprocess.run([MYSQL, '-uroot', '-p123456', '-h127.0.0.1', '-N', '-e',
                              'SELECT eventId FROM trade.trade_event ORDER BY id DESC LIMIT 1'],
                             capture_output=True, text=True, timeout=15)
        value = out.stdout.strip()
        return value or None
    except (OSError, subprocess.TimeoutExpired):
        return None


def compact(fields):
    return json.dumps(fields, separators=(',', ':'), ensure_ascii=False)


def build_plan(trade):
    """造一套互不干扰的锚点：每个一次性状态用例独占一条订单链。"""
    a = {}
    a['query'] = trade.new_order('Q')                                   # 查询主单/子单/补偿
    a['pay'] = trade.new_order('P', pay=False)                          # 订单支付（CREATED）
    a['cbpay'] = trade.new_order('CP')                                  # 支付回调（paymentOrderNo 待回调）
    a['ship'] = trade.new_order('S')                                    # 子单发货（PAID）
    a['logi'] = trade.new_order('L', ship=True)                         # 物流签收回调（SHIPPED）
    a['confirm'] = trade.new_order('CF', ship=True, sign=True)          # 确认收货（SIGNED）
    a['close'] = trade.new_order('C', pay=False)                        # 关闭订单（CREATED）
    a['refund'] = trade.new_order('RF')                                 # 申请仅退款（PAID）
    audit_order = trade.new_order('AU')                                 # 退款审核（PENDING_AUDIT）
    a['audit'] = dict(audit_order, refundNo=trade.refund_apply(audit_order))
    refundcb_order = trade.new_order('RC')                              # 退款结果回调（已审核）
    refund_no = trade.refund_apply(refundcb_order)
    trade.call('POST', '/api/refund/audit', {'env': 'dev', 'refundNo': refund_no, 'auditorId': 'radar-auditor',
                                             'decision': 'APPROVED', 'remark': 'Radar 回归造数'})
    a['refundcb'] = dict(refundcb_order, refundNo=refund_no)
    a['rapply'] = trade.new_order('RA')                                 # 退货退款申请（PAID）
    rship_order = trade.new_order('RS')                                 # 退货发货 + 查询退货单
    a['rship'] = dict(rship_order, returnNo=trade.return_apply(rship_order))
    rrecv_order = trade.new_order('RR')                                 # 退货入库（已寄回）
    return_no = trade.return_apply(rrecv_order)
    trade.call('POST', '/api/refund/return-shipped',
               {'env': 'dev', 'returnNo': return_no, 'carrier': 'SF', 'trackingNo': 'SF-RT-%s' % rrecv_order['suffix']})
    a['rrecv'] = dict(rrecv_order, returnNo=return_no)
    a['eventId'] = latest_event_id()
    return a


def sign_vars(a):
    pay_raw = compact({'paymentOrderNo': a['cbpay']['paymentOrderNo'], 'status': 'SUCCESS'})
    refund_raw = compact({'refundNo': a['refundcb']['refundNo'], 'status': 'SUCCESS'})
    # 物流回调的验签原文走 X-Raw-Body 请求头：HTTP 头只允许 ASCII/latin-1，note 必须纯 ASCII。
    logi_raw = compact({'env': 'dev', 'itemOrderNo': a['logi']['itemOrderNo'],
                        'trackingNo': a['logi']['trackingNo'], 'status': 'SIGNED', 'note': 'Radar logistics signed callback'})
    variables = {
        'payRaw': pay_raw, 'paySignSrc': '{{payRaw}}|{{$timestamp}}|{{$uuid}}|{{callbackSecret}}',
        'refundRaw': refund_raw, 'refundSignSrc': '{{refundRaw}}|{{$timestamp}}|{{$uuid}}|{{callbackSecret}}',
        'logiRaw': logi_raw, 'logiSignSrc': '{{logiRaw}}|{{$timestamp}}|{{$uuid}}|{{callbackSecret}}',
    }
    return variables, pay_raw, refund_raw, logi_raw


def normal_requests(a, pay_raw, refund_raw, logi_raw):
    """标题基名 -> 新正常请求（相对路径，baseUrl 由环境提供）。"""
    def req(method, url, body=None, headers=None):
        return {'method': method, 'url': '{{baseUrl}}' + url,
                'headers': headers or ({'Content-Type': 'application/json'} if body is not None else {}),
                'body': json.dumps(body, ensure_ascii=False) if body is not None else '', 'timeout': 30.0}
    return {
        '订单支付': req('POST', '/api/trade/pay', {'env': 'dev', 'sellerId': SELLER, 'userId': a['pay']['user'], 'orderNo': a['pay']['orderNo'],
                    'idempotentKey': 'PAY-CASE-%s' % a['pay']['suffix'], 'outPaymentNo': 'OUTPAY-CASE-%s' % a['pay']['suffix'],
                    'components': [{'payMethod': 'WECHAT', 'amount': AMOUNT}]}),
        '查询主单及子单列表': req('GET', '/api/trade/orders/%s' % a['query']['orderNo']),
        '查询子单': req('GET', '/api/trade/items/%s' % a['query']['itemOrderNo']),
        '子单发货': req('POST', '/api/trade/ship', {'env': 'dev', 'itemOrderNo': a['ship']['itemOrderNo'],
                    'carrier': 'SF', 'trackingNo': 'SF-CASE-%s' % a['ship']['suffix'], 'warehouseId': 'WH-DEFAULT',
                    'outShipmentNo': 'SHIP-CASE-%s' % a['ship']['suffix'], 'operator': 'radar'}),
        '确认收货（主单或子单）': req('POST', '/api/trade/confirm', {'env': 'dev', 'itemOrderNo': a['confirm']['itemOrderNo']}),
        '关闭订单': req('POST', '/api/trade/close', {'env': 'dev', 'itemOrderNo': a['close']['itemOrderNo'], 'reason': 'Radar 关闭锚点'}),
        '申请仅退款': req('POST', '/api/refund/apply', {'env': 'dev', 'sellerId': SELLER, 'userId': a['refund']['user'], 'itemOrderNo': a['refund']['itemOrderNo'],
                    'outRefundNo': 'RADAR-CASE-%s' % a['refund']['suffix'], 'idempotentKey': 'RADAR-CASE-%s' % a['refund']['suffix'],
                    'amount': 50.0, 'reason': 'Radar 退款锚点', 'splitPolicy': 'PROPORTIONAL'}),
        '退款审核（通过/拒绝）': req('POST', '/api/refund/audit', {'env': 'dev', 'refundNo': a['audit']['refundNo'],
                    'auditorId': 'radar-auditor', 'decision': 'APPROVED', 'remark': 'Radar 审核锚点'}),
        '查询退款单': req('GET', '/api/refund/%s' % a['audit']['refundNo']),
        '退货退款申请': req('POST', '/api/refund/return-apply', {'env': 'dev', 'sellerId': SELLER, 'userId': a['rapply']['user'], 'itemOrderNo': a['rapply']['itemOrderNo'],
                    'outReturnNo': 'RADAR-CASE-%s' % a['rapply']['suffix'], 'idempotentKey': 'RADAR-CASE-%s' % a['rapply']['suffix'],
                    'amount': 50.0, 'reason': 'Radar 退货锚点', 'expireHours': 168, 'splitPolicy': 'PROPORTIONAL'}),
        '退货发货（用户寄回）': req('POST', '/api/refund/return-shipped', {'env': 'dev', 'returnNo': a['rship']['returnNo'],
                    'carrier': 'SF', 'trackingNo': 'SF-RT-CASE-%s' % a['rship']['suffix']}),
        '查询退货单': req('GET', '/api/refund/return/%s' % a['rship']['returnNo']),
        '退货入库（自动创建退款单）': req('POST', '/api/refund/return-received', {'env': 'dev', 'returnNo': a['rrecv']['returnNo'],
                    'note': 'Radar 退货入库锚点'}),
        '支付结果回调': req('POST', '/api/callback/pay', {'paymentOrderNo': a['cbpay']['paymentOrderNo'], 'status': 'SUCCESS',
                    'rawBody': pay_raw, 'timestamp': '{{$timestamp}}', 'nonce': '{{$uuid}}',
                    'signature': '{{$sha256(paySignSrc)}}'}),
        '退款结果回调': req('POST', '/api/callback/refund', {'refundNo': a['refundcb']['refundNo'], 'status': 'SUCCESS',
                    'rawBody': refund_raw, 'timestamp': '{{$timestamp}}', 'nonce': '{{$uuid}}',
                    'signature': '{{$sha256(refundSignSrc)}}'}),
        '物流签收回调': req('POST', '/api/callback/logistics', {'env': 'dev', 'itemOrderNo': a['logi']['itemOrderNo'],
                    'trackingNo': a['logi']['trackingNo'], 'status': 'SIGNED', 'note': 'Radar logistics signed callback'},
                    {'Content-Type': 'application/json', 'X-Raw-Body': logi_raw, 'X-Timestamp': '{{$timestamp}}',
                     'X-Nonce': '{{$uuid}}', 'X-Signature': '{{$sha256(logiSignSrc)}}'}),
        '主单聚合状态补偿': req('POST', '/api/ops/compensate/aggregate/%s' % a['query']['orderNo']),
    }


def replacements(old_request, new_request):
    """从旧正常请求提取旧实值，映射到新值；用于同步替换同接口其它变体里的旧锚点。"""
    pairs = {}
    old_body = json.loads(old_request['body']) if old_request.get('body') else {}
    new_body = json.loads(new_request['body']) if new_request.get('body') else {}
    for field in ('orderNo', 'itemOrderNo', 'refundNo', 'returnNo', 'paymentOrderNo'):
        if field in old_body and field in new_body and old_body[field] != new_body[field]:
            pairs[str(old_body[field])] = str(new_body[field])
    for field in ('trackingNo', 'outShipmentNo', 'outRefundNo', 'outReturnNo', 'idempotentKey', 'outPaymentNo'):
        if old_body.get(field) and new_body.get(field) and old_body[field] != new_body[field]:
            pairs[old_body[field]] = new_body[field]
    if old_body.get('userId') and new_body.get('userId') and old_body['userId'] != new_body['userId']:
        pairs[old_body['userId']] = new_body['userId']
    old_url, new_url = old_request['url'], new_request['url']
    if old_url != new_url:
        import re
        old_ids = re.findall(r'/(\d{6,}|[0-9a-f]{32})(?=/|$)', old_url)
        new_ids = re.findall(r'/(\d{6,}|[0-9a-f]{32})(?=/|$)', new_url)
        for old, new in zip(old_ids, new_ids):
            if old != new:
                pairs[old] = new
    return pairs


def apply_replacements(request_, pairs):
    updated = dict(request_)
    for key in ('url', 'body'):
        value = updated.get(key) or ''
        for old, new in pairs.items():
            value = value.replace(old, new)
        updated[key] = value
    if updated.get('headers'):
        updated['headers'] = {k: _replace_str(v, pairs) for k, v in updated['headers'].items()}
    return updated


def _replace_str(value, pairs):
    for old, new in pairs.items():
        value = value.replace(old, new)
    return value


def case_payload(existing, new_request):
    payload = {key: existing[key] for key in ('title', 'systemId', 'type', 'priority', 'tags', 'steps', 'expected', 'automation')
               if key in existing}
    for key in ('moduleId', 'collectionId', 'itemId'):
        if existing.get(key):
            payload[key] = existing[key]
    if existing.get('extract'):
        payload['extract'] = existing['extract']
    if existing.get('assertions') is not None:
        payload['assertions'] = existing['assertions']
    # 保留 N5 的环境缺变量跳过规则，避免每轮造数把它清掉。
    if existing.get('skipWhen') is not None:
        payload['skipWhen'] = existing['skipWhen']
    payload['request'] = new_request
    return payload


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-url', default='http://127.0.0.1:8767')
    parser.add_argument('--trade-url', default='http://127.0.0.1:18080')
    parser.add_argument('--sku', help='order SKU; defaults to a fresh SKU-RADAR-<epoch-ms> so repeated '
                                      'runs do not exhaust the 100-unit stock of one SKU')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()

    global ITEM
    sku = args.sku or 'SKU-RADAR-%d' % int(time.time() * 1000)
    if sku != ITEM['skuId']:
        ITEM = {**ITEM, 'skuId': sku, 'productId': 'SPU-' + sku,
                'skuName': 'Radar 回归商品', 'productName': 'Radar 回归商品'}
    secret = os.getenv('TRADE_CALLBACK_SECRET', 'container-callback-secret')
    base = args.base_url

    status, cases = api(base, '/cases?limit=500')
    assert status == 200, cases
    status, systems = api(base, '/systems')
    system = next(s for s in systems if s['name'] == 'TradeAgent 交易服务')
    pilot = [c for c in cases if c.get('systemId') == system['id']]
    assert pilot, '未找到 TradeAgent 用例'
    by_title = {c['title']: c for c in pilot}

    trade = Trade(args.trade_url, secret)
    anchors = build_plan(trade)
    variables, pay_raw, refund_raw, logi_raw = sign_vars(anchors)
    templates = normal_requests(anchors, pay_raw, refund_raw, logi_raw)
    if anchors.get('eventId'):
        templates['交易事件重放'] = {'method': 'POST', 'url': '{{baseUrl}}/api/ops/events/%s/replay' % anchors['eventId'],
                                     'headers': {}, 'body': '', 'timeout': 30.0}

    changes, skipped = [], []
    for title_base, template in templates.items():
        normal_title = title_base + ' · 正常请求'
        normal = by_title.get(normal_title)
        if normal is None:
            skipped.append({'title': normal_title, 'reason': '未找到用例'})
            continue
        pairs = replacements(normal['request'], template)
        group = [c for c in pilot if c['title'].split(' · ')[0] == title_base]
        for case in group:
            new_request = template if case['title'] == normal_title else apply_replacements(case['request'], pairs)
            if new_request == case['request']:
                continue
            changes.append({'id': case['id'], 'title': case['title'], 'request': new_request,
                            'before': case['request']})
    if not anchors.get('eventId'):
        skipped.append({'title': '交易事件重放 · 正常请求', 'reason': 'MySQL 不可用，无法取 eventId'})

    status, envs = api(base, '/environments')
    env = next(e for e in envs if e.get('systemId') == system['id'] and '18080' in e.get('baseUrl', ''))
    merged_vars = dict(env.get('variables') or {}, **variables)

    if not args.dry_run:
        for change in changes:
            existing = next(c for c in pilot if c['id'] == change['id'])
            status, saved = api(base, '/cases/' + change['id'], case_payload(existing, change['request']), method='PUT')
            assert status == 200, {'title': change['title'], 'status': status, 'detail': saved}
            assert saved['request']['url'] == change['request']['url'], change['title']
        status, saved_env = api(base, '/environments/' + env['id'],
                                {'name': env['name'], 'systemId': env['systemId'], 'baseUrl': env['baseUrl'],
                                 'variables': merged_vars, 'secrets': {'callbackSecret': secret}}, method='PUT')
        assert status == 200, saved_env

    evidence = {'createdAt': time.strftime('%Y-%m-%dT%H:%M:%S%z'), 'backend': base, 'tradeUrl': args.trade_url,
                'mode': 'dry-run' if args.dry_run else 'apply',
                'anchors': anchors, 'envVariables': variables, 'envId': env['id'],
                'tradeCalls': len(trade.calls), 'updatedCount': len(changes),
                'updated': [{'id': c['id'], 'title': c['title']} for c in changes],
                'skipped': skipped,
                'note': '一次性状态用例执行后消耗锚点；每轮回归前重跑本脚本。回调签名用动态变量，可重复执行。'}
    out = ROOT / 'artifacts' / ('tradeagent-data-anchors%s.json' % ('-dryrun' if args.dry_run else ''))
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2))
    print(json.dumps({'mode': evidence['mode'], 'tradeCalls': len(trade.calls),
                      'updated': len(changes), 'skipped': skipped, 'eventId': anchors.get('eventId'),
                      'evidence': str(out)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())