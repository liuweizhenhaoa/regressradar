"""闭环 R2/R3/R4：Mock→TradeAgent 四类场景一键造数+驱动+自动校验+反馈入口（契约 closedloop-v1.3 §7.6/§7.7/§5/§8）。

一条命令完成：环境预检 → mock 规则幂等确保（只增不改，绝不 PUT/删除已有规则）→
按场景经真实 TradeAgent API 造数并驱动业务步骤（全部带同一 X-Trade-Batch）→
逐步断言业务 code 与关键字段 → 回填 mock 命中证据（mockRuleId/mockTraceId + 日志）→
自动 Check 校验（R3：批次对账 case 3 + 孤儿探针 case 4 + 逐单场景预期比对，--skip-check 可关）→
失败时自动反馈提案（R4：feedback/todo/mock-scenarios 三件，只提案不应用，--skip-feedback 可关）→
落 JSON 报告（anchors + check + feedback 即交给 R4 回流/R5 汇总的契约产物）。

场景（契约 §8，业务域=电商交易）：
  S1 正常成交：quote→create→pay→callback/pay→payment/query→ship→callback/logistics→confirm→orders 查询
  S2 撤单：S2.close 未付关单 / S2.payclose 已付支付单关单保护（命中 mock /close）/
           S2.refund 已付全额退款+审核 APPROVED→SUCCESS
  S3 部分成交：部分退款(60.0)→审核→PARTIAL_REFUNDED→超额负向 40907→续退剩余(119.8)→REFUNDED
  S4 异常行情：pay-timeout/pay-5xx/pay-duplicate/pay-balance 四态，
     断言 50200+FAILED+errorCode+mock 日志命中规则（契约 §3.4/§4.1）

克隆实测冻结语义（契约 v1.1 §4.2 注）：trade.payment.placeholder=true（默认）→
网关下单成功后同步直通已付（PAY_CALLBACK 事件），显式 callback/pay 为幂等确认；
payment/close 对 SUCCESS 支付单只记录网关结果不回写状态；trade/close 仅关 CREATED/PAYING 子单。

退出码：0 全通过；1 业务失败（fail）；2 环境/执行错误（error）——与 Check 三态对齐。

用法：.venv/bin/python scripts/run_trade_scenarios.py --scenario all \
        [--batch E2E-local-…] [--trade-url http://127.0.0.1:18080] [--mock-url http://127.0.0.1:8081] \
        [--check-url http://127.0.0.1:8000] [--skip-check] [--skip-feedback] \
        [--report-dir DIR] [--skip-seed] [--timeout 600] [--s4-key pay-balance]
前置：trade18080 测试克隆与 mock 克隆（经宿主 8081 转发器）健康；回调密钥默认
      container-callback-secret（克隆容器配置，可经 TRADE_CALLBACK_SECRET 覆盖）。
约束：只造新数据（独立用户/SKU 短后缀，防 40906/40910/40911），不删不改任何现有数据；
      不触碰生产链路（默认 URL 即测试克隆）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import uuid
from pathlib import Path
from urllib import error, request

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
from radar_suite import make_batch  # noqa: E402  逻辑批次同式 E2E-{env}-{yyyyMMdd}-{seq}
import check_trade_batch  # noqa: E402  R3 自动校验（契约 §7.7）
import feedback_loop  # noqa: E402  R4 反馈翻译层（契约 §5，失败时只提案不应用）

CONTRACT = 'closedloop-v1.3'
SELLER = 's-pilot-1'
UNIT_PRICE = 89.9
QUANTITY = 2
AMOUNT = round(UNIT_PRICE * QUANTITY, 2)  # 179.8
PARTIAL_AMOUNT = 60.0
REMAIN_AMOUNT = round(AMOUNT - PARTIAL_AMOUNT, 2)  # 119.8
S4_EXPECT = {
    'pay-timeout': {'errorCode': 'INTERRUPTED', 'ruleId': 147, 'duration': (4500, 15000)},
    'pay-5xx': {'errorCode': 'GATEWAY_5XX', 'ruleId': 148},
    'pay-duplicate': {'errorCode': 'DUPLICATE_PAYMENT', 'ruleId': 149},
    'pay-balance': {'errorCode': 'INSUFFICIENT_BALANCE', 'ruleId': 150},
}
# 规则确保基准（克隆库实测 id 68-71/147-150 的字段；缺失时按此创建，permanent=true）。
BASE_RULES = [
    {'method': 'POST', 'path': '/pay', 'matchHeaders': {}, 'delayMs': 50, 'priority': 0, 'statusCode': 200,
     'responseBody': '{"code":"SUCCESS","gatewayTradeNo":"PGW-MOCK-001","payUrl":"https://mock.local/pay"}'},
    {'method': 'POST', 'path': '/refund', 'matchHeaders': {}, 'delayMs': 0, 'priority': 0, 'statusCode': 200,
     'responseBody': '{"code":"SUCCESS","refundNo":"RF-MOCK-001"}'},
    {'method': 'POST', 'path': '/query', 'matchHeaders': {}, 'delayMs': 0, 'priority': 0, 'statusCode': 200,
     'responseBody': '{"code":"SUCCESS","status":"SUCCESS"}'},
    {'method': 'POST', 'path': '/close', 'matchHeaders': {}, 'delayMs': 0, 'priority': 0, 'statusCode': 200,
     'responseBody': '{"code":"SUCCESS","closed":true}'},
]
SCENARIO_RULES = [
    {'method': 'POST', 'path': '/pay', 'matchHeaders': {'X-Mock-Scenario': 'pay-timeout'},
     'delayMs': 8000, 'priority': 100, 'statusCode': 200,
     'responseBody': '{"code": "SUCCESS", "gatewayTradeNo": "PGW-MOCK-TIMEOUT", "payUrl": "https://mock.local/pay"}'},
    {'method': 'POST', 'path': '/pay', 'matchHeaders': {'X-Mock-Scenario': 'pay-5xx'},
     'delayMs': 0, 'priority': 100, 'statusCode': 503,
     'responseBody': '{"code": "GATEWAY_5XX", "message": "mock upstream 5xx"}'},
    {'method': 'POST', 'path': '/pay', 'matchHeaders': {'X-Mock-Scenario': 'pay-duplicate'},
     'delayMs': 0, 'priority': 100, 'statusCode': 200,
     'responseBody': '{"success": false, "errorCode": "DUPLICATE_PAYMENT", "errorMessage": "重复支付"}'},
    {'method': 'POST', 'path': '/pay', 'matchHeaders': {'X-Mock-Scenario': 'pay-balance'},
     'delayMs': 0, 'priority': 100, 'statusCode': 200,
     'responseBody': '{"success": false, "errorCode": "INSUFFICIENT_BALANCE", "errorMessage": "余额不足"}'},
]


def compact(fields):
    """回调 rawBody：ASCII 转义（X-Raw-Body 头受 latin-1 限制），签名与解析口径不变。"""
    return json.dumps(fields, separators=(',', ':'), ensure_ascii=True)


def http_json(base, method, path, body=None, headers=None, timeout=40):
    """返回 (httpStatus, parsedJson, elapsedMs)；网络异常向上抛（场景级捕获记 error）。"""
    data = json.dumps(body).encode() if body is not None else None
    req = request.Request(base.rstrip('/') + path, data=data, method=method,
                          headers={'Content-Type': 'application/json', 'Accept': 'application/json',
                                   **(headers or {})})
    started = time.monotonic()
    try:
        with request.urlopen(req, timeout=timeout) as resp:
            status, raw = resp.status, resp.read().decode()
    except error.HTTPError as exc:
        status, raw = exc.code, exc.read().decode()
    elapsed = round((time.monotonic() - started) * 1000)
    try:
        parsed = json.loads(raw) if raw else None
    except json.JSONDecodeError:
        parsed = {'_raw': raw[:500]}
    return status, parsed, elapsed


def norm_headers(value):
    """mock API 的 matchHeaders 回显为 JSON 字符串，统一解码为 dict 判重。"""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            value = {}
    return value or {}


def parse_raw_headers(text):
    """mock 日志 requestHeaders 为原始 HTTP 头文本（name: value 行，小写名）。"""
    headers = {}
    for line in (text or '').splitlines():
        if ':' in line:
            name, _, value = line.partition(':')
            headers[name.strip().lower()] = value.strip()
    return headers


def guarded(sc, body):
    """执行场景体；异常记 error 并保留已执行步骤（不丢现场）。"""
    try:
        body(sc)
    except Exception as exc:
        sc.verdict, sc.error = 'error', '%s: %s' % (type(exc).__name__, exc)
    return sc


class Scenario:
    """单场景执行器：逐步记录 http/code/耗时/断言，anchors 汇总单号。"""

    def __init__(self, key, trade, batch, secret, deadline):
        self.key, self.trade, self.batch = key, trade.rstrip('/'), batch
        self.secret, self.deadline = secret, deadline
        self.suffix = '%d-%s' % (int(time.time() * 1000), uuid.uuid4().hex[:4])
        self.user = 'u-cl-%s' % self.suffix
        self.item = {'skuId': 'SKU-CL-%s' % self.suffix, 'skuName': '闭环R2场景T恤',
                     'productId': 'SPU-CL-%s' % self.suffix, 'productName': '闭环R2场景商品',
                     'unitPrice': UNIT_PRICE, 'quantity': QUANTITY}
        self.steps, self.anchors = [], {}
        self.mock_evidence = {'ruleIds': [], 'traceIds': [], 'logCount': 0}
        self.verdict, self.error, self.note = 'pass', None, None
        self.last_pay = None

    # ---- 断言原语：全部作用于最近一步 ----
    def _add_check(self, label, actual, expected, ok):
        self.steps[-1]['checks'].append({'label': label, 'actual': actual, 'expected': expected, 'ok': ok})
        self.steps[-1]['ok'] = self.steps[-1]['ok'] and ok
        if not ok:
            self.verdict = 'fail'

    def expect(self, label, actual, expected):
        self._add_check(label, actual, expected, actual == expected)

    def expect_contains(self, label, haystack, needle):
        self._add_check(label, str(haystack)[:200], 'contains:%s' % needle, needle in (haystack or ''))

    def expect_range(self, label, value, lo, hi):
        self._add_check(label, value, '[%s,%s]' % (lo, hi), lo <= value <= hi)

    def evidence(self, step, label, actual, expected):
        """独立证据步（mock 日志核对等），不走 TradeAgent。"""
        ok = actual == expected
        self.steps.append({'step': step, 'method': 'EVIDENCE', 'path': '', 'httpStatus': None,
                           'code': None, 'elapsedMs': 0, 'ok': ok, 'message': '',
                           'checks': [{'label': label, 'actual': actual, 'expected': expected, 'ok': ok}]})
        if not ok:
            self.verdict = 'fail'

    def call(self, step, method, path, body=None, headers=None, expect_code=0):
        if time.monotonic() > self.deadline:
            raise TimeoutError('场景总超时（--timeout）')
        hdrs = {'X-Trade-Batch': self.batch, **(headers or {})}
        status, envelope, elapsed = http_json(self.trade, method, path, body, hdrs)
        envelope = envelope or {}
        code = envelope.get('code')
        data = envelope.get('data') or {}
        ok = status == 200 and (expect_code is None or code == expect_code)
        checks = [{'label': 'httpStatus', 'actual': status, 'expected': 200, 'ok': status == 200}]
        if expect_code is not None:
            checks.append({'label': 'code', 'actual': code, 'expected': expect_code, 'ok': code == expect_code})
        self.steps.append({'step': step, 'method': method, 'path': path, 'httpStatus': status,
                           'code': code, 'elapsedMs': elapsed, 'ok': ok, 'checks': checks,
                           'message': str(envelope.get('message'))[:200]})
        if not ok:
            self.verdict = 'fail'
        for field in ('mockRuleId', 'mockTraceId'):
            value = data.get(field)
            if value:
                bucket = self.mock_evidence['ruleIds' if field == 'mockRuleId' else 'traceIds']
                if str(value) not in bucket:
                    bucket.append(str(value))
        return data, envelope, elapsed

    # ---- 业务组合 ----
    def new_order(self, tag, pay=False, callback=False):
        sfx = '%s-%s' % (self.suffix, tag)
        quote, _, _ = self.call('quote', 'POST', '/api/trade/quote',
                                {'env': 'dev', 'sellerId': SELLER, 'userId': self.user, 'items': [self.item]})
        created, _, _ = self.call('create', 'POST', '/api/trade/create',
                                  {'env': 'dev', 'sellerId': SELLER, 'userId': self.user,
                                   'outOrderNo': 'CL-D-%s' % sfx, 'idempotentKey': 'CL-D-%s' % sfx,
                                   'subject': '闭环R2 %s %s' % (self.key, tag),
                                   'quoteNo': quote.get('quoteNo'), 'items': [self.item]})
        self.anchors['orderNo'] = created.get('orderNo')
        self.anchors['itemOrderNo'] = (created.get('items') or [{}])[0].get('itemOrderNo')
        if pay:
            paid, _, _ = self.call('pay', 'POST', '/api/trade/pay',
                                   {'env': 'dev', 'sellerId': SELLER, 'userId': self.user,
                                    'orderNo': created['orderNo'], 'idempotentKey': 'CL-PAY-%s' % sfx,
                                    'outPaymentNo': 'CL-OUT-%s' % sfx,
                                    'components': [{'payMethod': 'WECHAT', 'amount': AMOUNT}]})
            self.anchors['paymentOrderNo'] = paid.get('paymentOrderNo')
            self.last_pay = paid
            if callback:
                self.callback_pay(paid['paymentOrderNo'])
        return created

    def callback_pay(self, payment_order_no):
        raw = compact({'paymentOrderNo': payment_order_no, 'status': 'SUCCESS'})
        ts, nonce = str(int(time.time())), str(uuid.uuid4())
        sig = hashlib.sha256(('%s|%s|%s|%s' % (raw, ts, nonce, self.secret)).encode()).hexdigest()
        self.call('callback/pay', 'POST', '/api/callback/pay',
                  {'paymentOrderNo': payment_order_no, 'status': 'SUCCESS',
                   'rawBody': raw, 'timestamp': ts, 'nonce': nonce, 'signature': sig})

    def refund_apply(self, tag, amount, expect_code=0):
        sfx = '%s-%s' % (self.suffix, tag)
        data, _, _ = self.call('refund/apply(%s)' % amount, 'POST', '/api/refund/apply',
                               {'env': 'dev', 'sellerId': SELLER, 'userId': self.user,
                                'itemOrderNo': self.anchors['itemOrderNo'],
                                'outRefundNo': 'CL-RF-%s' % sfx, 'idempotentKey': 'CL-RF-%s' % sfx,
                                'amount': amount, 'reason': '闭环R2 %s' % self.key,
                                'splitPolicy': 'PROPORTIONAL'}, expect_code=expect_code)
        if data.get('refundNo'):
            self.anchors.setdefault('refundNos', []).append(data['refundNo'])
        return data

    def refund_audit(self, refund_no, tag):
        data, _, _ = self.call('refund/audit(%s)' % tag, 'POST', '/api/refund/audit',
                               {'env': 'dev', 'refundNo': refund_no, 'auditorId': 'closedloop-r2',
                                'decision': 'APPROVED', 'remark': '闭环R2 %s 审核通过' % self.key})
        return data

    def finish(self):
        return {'key': self.key, 'verdict': self.verdict, 'anchors': self.anchors,
                'steps': self.steps, 'mockEvidence': self.mock_evidence,
                'error': self.error, 'note': self.note}


# ---------------------------------------------------------------- 场景编排

def run_s1(trade, batch, secret, deadline):
    sc = Scenario('S1', trade, batch, secret, deadline)

    def body(sc):
        sc.new_order('S1', pay=True, callback=True)
        data, _, _ = sc.call('payment/query', 'GET', '/api/payment/%s/query' % sc.anchors['paymentOrderNo'])
        sc.expect('paid', data.get('paid'), True)
        sc.expect('payment.status', data.get('status'), 'SUCCESS')
        tracking = 'SF-%s' % sc.suffix
        sc.call('ship', 'POST', '/api/trade/ship',
                {'env': 'dev', 'itemOrderNo': sc.anchors['itemOrderNo'], 'carrier': 'SF',
                 'trackingNo': tracking, 'warehouseId': 'WH-DEFAULT',
                 'outShipmentNo': 'CL-SHIP-%s' % sc.suffix, 'operator': 'closedloop-r2'})
        raw = compact({'env': 'dev', 'itemOrderNo': sc.anchors['itemOrderNo'],
                       'trackingNo': tracking, 'status': 'SIGNED', 'note': 'closedloop-r2 signed'})
        ts, nonce = str(int(time.time())), str(uuid.uuid4())
        sig = hashlib.sha256(('%s|%s|%s|%s' % (raw, ts, nonce, secret)).encode()).hexdigest()
        sc.call('callback/logistics', 'POST', '/api/callback/logistics',
                {'env': 'dev', 'itemOrderNo': sc.anchors['itemOrderNo'], 'trackingNo': tracking,
                 'status': 'SIGNED', 'note': 'closedloop-r2 signed'},
                {'X-Raw-Body': raw, 'X-Timestamp': ts, 'X-Nonce': nonce, 'X-Signature': sig})
        data, _, _ = sc.call('confirm', 'POST', '/api/trade/confirm',
                             {'env': 'dev', 'itemOrderNo': sc.anchors['itemOrderNo']})
        sc.expect('confirm.status', data.get('status'), 'CONFIRMED')
        data, _, _ = sc.call('orders/query', 'GET', '/api/trade/orders/%s' % sc.anchors['orderNo'])
        items = data.get('items') or []
        sc.expect('item.status', items[0].get('status') if items else None, 'CONFIRMED')

    return [guarded(sc, body)]


def run_s2(trade, batch, secret, deadline):
    results = []
    # S2.close 未付关单
    sc = Scenario('S2.close', trade, batch, secret, deadline)

    def close_body(sc):
        sc.new_order('C')
        data, _, _ = sc.call('trade/close', 'POST', '/api/trade/close',
                             {'env': 'dev', 'orderNo': sc.anchors['orderNo'], 'reason': '闭环R2未付撤单'})
        sc.expect('close.status', data.get('status'), 'CLOSED')
        data, _, _ = sc.call('orders/query', 'GET', '/api/trade/orders/%s' % sc.anchors['orderNo'])
        items = data.get('items') or []
        sc.expect('item.status', items[0].get('status') if items else None, 'CLOSED')

    results.append(guarded(sc, close_body))
    # S2.payclose 已付支付单关单保护（placeholder 直通 → SUCCESS；命中 mock /close）
    sc = Scenario('S2.payclose', trade, batch, secret, deadline)
    sc.note = ('克隆 trade.payment.placeholder=true：pay 网关成功即同步直通 SUCCESS（PAY_CALLBACK 事件）；'
               'payment/close 对已付单只记录网关结果不回写状态（PaymentService.closePayment 注释口径）；'
               'trade/close 仅关 CREATED/PAYING 子单，PAID 保持。本子链验证 mock /close 可达与已付保护语义。')

    def payclose_body(sc):
        sc.new_order('PC', pay=True)
        sc.expect('pay.status(placeholder直通)', (sc.last_pay or {}).get('status'), 'SUCCESS')
        data, _, _ = sc.call('payment/close', 'POST', '/api/payment/close',
                             {'paymentOrderNo': sc.anchors['paymentOrderNo'], 'reason': '闭环R2支付单关单'})
        sc.expect('close.success', data.get('success'), True)
        sc.expect('close.closed', data.get('closed'), True)
        sc.expect('payment.status(已付保护)', data.get('status'), 'SUCCESS')
        data, _, _ = sc.call('trade/close', 'POST', '/api/trade/close',
                             {'env': 'dev', 'orderNo': sc.anchors['orderNo'], 'reason': '闭环R2关单'})
        sc.expect('order.status(已付不可关)', data.get('status'), 'PAID')

    results.append(guarded(sc, payclose_body))
    # S2.refund 已付全额退款 + 审核 APPROVED → SUCCESS（dev 阈值 0 全部待审）
    sc = Scenario('S2.refund', trade, batch, secret, deadline)

    def refund_body(sc):
        sc.new_order('RF', pay=True, callback=True)
        data = sc.refund_apply('FULL', AMOUNT)
        sc.expect('apply.auditRequired', data.get('auditRequired'), True)
        sc.expect('apply.status', data.get('status'), 'PENDING_AUDIT')
        refund_no = data.get('refundNo')
        sc.anchors['refundNo'] = refund_no
        data = sc.refund_audit(refund_no, 'FULL')
        sc.expect('audit.status', data.get('status'), 'SUCCESS')
        sc.expect('audit.itemStatus', data.get('itemStatus'), 'REFUNDED')
        data, _, _ = sc.call('refund/query', 'GET', '/api/refund/%s' % refund_no)
        sc.expect('refund.status', data.get('status'), 'SUCCESS')
        data, _, _ = sc.call('item/query', 'GET', '/api/trade/items/%s' % sc.anchors['itemOrderNo'])
        sc.expect('item.status', data.get('status'), 'REFUNDED')
        data, _, _ = sc.call('refund/gateway-query', 'GET', '/api/refund/%s/gateway-query' % refund_no)
        sc.expect('gateway-query.status', data.get('status'), 'SUCCESS')

    results.append(guarded(sc, refund_body))
    return results


def run_s3(trade, batch, secret, deadline):
    sc = Scenario('S3', trade, batch, secret, deadline)

    def body(sc):
        sc.new_order('S3', pay=True, callback=True)
        # 部分退款 60.0 → 审核 → SUCCESS + PARTIAL_REFUNDED
        data = sc.refund_apply('P1', PARTIAL_AMOUNT)
        sc.expect('apply.status', data.get('status'), 'PENDING_AUDIT')
        first_no = data.get('refundNo')
        data = sc.refund_audit(first_no, 'P1')
        sc.expect('audit.status', data.get('status'), 'SUCCESS')
        sc.expect('audit.itemStatus', data.get('itemStatus'), 'PARTIAL_REFUNDED')
        sc.expect('refund.amount', float(data.get('amount') or 0), PARTIAL_AMOUNT)
        # 负向：PARTIAL_REFUNDED 状态下超额申请（已占 60 + 200 > 实付 179.8）→ 40907
        sc.refund_apply('NEG', 200.0, expect_code=40907)
        # 续退剩余 119.8 → 审核 → SUCCESS + REFUNDED
        data = sc.refund_apply('P2', REMAIN_AMOUNT)
        sc.expect('apply.status', data.get('status'), 'PENDING_AUDIT')
        second_no = data.get('refundNo')
        data = sc.refund_audit(second_no, 'P2')
        sc.expect('audit.status', data.get('status'), 'SUCCESS')
        sc.expect('audit.itemStatus', data.get('itemStatus'), 'REFUNDED')
        data, _, _ = sc.call('item/query', 'GET', '/api/trade/items/%s' % sc.anchors['itemOrderNo'])
        sc.expect('item.status', data.get('status'), 'REFUNDED')

    return [guarded(sc, body)]


def run_s4(trade, batch, secret, deadline, mock, project_id, keys):
    results = []
    for key in keys:
        spec = S4_EXPECT[key]
        sc = Scenario('S4.%s' % key, trade, batch, secret, deadline)

        def body(sc, key=key, spec=spec):
            sc.new_order(key.replace('-', '').upper()[:6])
            data, envelope, elapsed = sc.call(
                'pay(%s)' % key, 'POST', '/api/trade/pay',
                {'env': 'dev', 'sellerId': SELLER, 'userId': sc.user, 'orderNo': sc.anchors['orderNo'],
                 'idempotentKey': 'CL-PAY-%s-%s' % (sc.suffix, key),
                 'outPaymentNo': 'CL-OUT-%s-%s' % (sc.suffix, key),
                 'components': [{'payMethod': 'WECHAT', 'amount': AMOUNT}]},
                {'X-Mock-Scenario': key}, expect_code=50200)
            sc.expect('data.status', data.get('status'), 'FAILED')
            sc.expect('data.payUrl', data.get('payUrl'), None)
            comps = data.get('components') or []
            sc.expect('component.status', comps[0].get('status') if comps else None, 'FAILED')
            sc.expect('data.errorCode', data.get('errorCode'), spec['errorCode'])
            sc.expect_contains('message.errorCode', envelope.get('message'), spec['errorCode'])
            if spec.get('duration'):
                sc.expect_range('elapsedMs', elapsed, *spec['duration'])
            # mock 日志命中核对（契约 §8 重放约定：必须验证 ruleId 与场景头）。
            # pay-timeout 网关 5s 超时拿不到 mockTraceId（合成 INTERRUPTED 结果），
            # 且 mock 侧 8s 延迟后才落日志 → 按 tradeBatch+ruleId 轮询取证。
            trace_id = data.get('mockTraceId')
            hit = {}
            if trace_id:
                status, page, _ = http_json(mock, 'GET',
                                            '/api/projects/%s/logs?type=HTTP&traceId=%s&size=5'
                                            % (project_id, trace_id))
                content = (page or {}).get('content') or []
                hit = content[0] if content else {}
                sc.mock_evidence['logCount'] = len(content)
            else:
                wait_until = time.monotonic() + 12
                while time.monotonic() < wait_until:
                    status, page, _ = http_json(
                        mock, 'GET', '/api/projects/%s/logs?type=HTTP&tradeBatch=%s&ruleId=%s&size=5'
                        % (project_id, batch, spec['ruleId']))
                    content = (page or {}).get('content') or []
                    if content:
                        hit = content[0]
                        sc.mock_evidence['logCount'] = len(content)
                        break
                    time.sleep(1)
            sc.evidence('mock/log', 'ruleId', hit.get('ruleId'), spec['ruleId'])
            sc.evidence('mock/log', 'matched', hit.get('matched'), True)
            headers = parse_raw_headers(hit.get('requestHeaders'))
            sc.evidence('mock/log', 'x-mock-scenario', headers.get('x-mock-scenario'), key)
            sc.evidence('mock/log', 'x-trade-batch', headers.get('x-trade-batch'), batch)

        results.append(guarded(sc, body))
    return results


# ---------------------------------------------------------------- 规则确保与预检

def preflight(trade, mock):
    status, body, _ = http_json(trade, 'GET', '/actuator/health', timeout=10)
    if status != 200 or (body or {}).get('status') != 'UP':
        raise RuntimeError('TradeAgent 健康检查失败: %s %s' % (status, body))
    status, body, _ = http_json(mock, 'GET', '/api/health', timeout=10)
    if status != 200 or (body or {}).get('status') != 'UP':
        raise RuntimeError('Mock 健康检查失败: %s %s' % (status, body))


def ensure_rules(mock, project_code, env_code):
    """幂等确保基础 4 + 场景 4 规则：缺失才创建（permanent=true）；禁用则启用；绝不 PUT/删除。"""
    status, projects, _ = http_json(mock, 'GET', '/api/projects')
    project = next((p for p in projects or [] if p.get('code') == project_code), None)
    if not project:
        raise RuntimeError('mock 项目 %s 不存在' % project_code)
    pid = project['id']
    status, envs, _ = http_json(mock, 'GET', '/api/projects/%s/environments' % pid)
    env = next((e for e in envs or [] if e.get('code') == env_code), None)
    if not env:
        raise RuntimeError('mock 环境 %s 不存在' % env_code)
    eid = env['id']
    status, rules, _ = http_json(mock, 'GET', '/api/projects/%s/http-rules' % pid)
    rules = rules if isinstance(rules, list) else (rules or {}).get('content') or []
    report = {'projectId': pid, 'environmentId': eid, 'ensured': [], 'created': [], 'enabled': [], 'warnings': []}
    for spec in BASE_RULES + SCENARIO_RULES:
        label = '%s %s %s' % (spec['method'], spec['path'], spec['matchHeaders'] or '')
        matches = [r for r in rules
                   if r.get('environmentId') == eid
                   and str(r.get('method', '')).upper() == spec['method']
                   and r.get('path') == spec['path']
                   and norm_headers(r.get('matchHeaders')) == spec['matchHeaders']]
        if matches:
            rule = matches[0]
            report['ensured'].append({'id': rule['id'], 'spec': label})
            if not rule.get('enabled'):
                http_json(mock, 'POST', '/api/projects/%s/rules/HTTP_RULE/%s/enable' % (pid, rule['id']))
                report['enabled'].append(rule['id'])
            if rule.get('expiresAt') is not None:
                report['warnings'].append('规则 %s 非永久（expiresAt=%s），未改写（只增不改原则）'
                                          % (rule['id'], rule.get('expiresAt')))
            continue
        payload = {'name': 'closedloop-r2 %s' % label.strip(), 'method': spec['method'], 'path': spec['path'],
                   'matchHeaders': spec['matchHeaders'], 'matchQuery': {}, 'bodyMatchType': 'NONE',
                   'bodyMatchValue': None, 'statusCode': spec['statusCode'], 'contentType': 'application/json',
                   'responseBody': spec['responseBody'], 'responseHeaders': {}, 'delayMs': spec['delayMs'],
                   'priority': spec['priority'], 'enabled': True, 'environmentId': eid, 'permanent': True}
        status, saved, _ = http_json(mock, 'POST', '/api/projects/%s/http-rules' % pid, payload)
        if status not in (200, 201):
            raise RuntimeError('创建规则失败 %s -> %s %s' % (label, status, saved))
        report['created'].append({'id': (saved or {}).get('id'), 'spec': label})
    return report


def batch_evidence(mock, pid, batch):
    time.sleep(1)  # 日志落库缓冲
    status, page, _ = http_json(mock, 'GET',
                                '/api/projects/%s/logs?type=HTTP&tradeBatch=%s&size=200' % (pid, batch))
    content = (page or {}).get('content') or []
    rule_ids = {}
    for entry in content:
        rid = str(entry.get('ruleId'))
        rule_ids[rid] = rule_ids.get(rid, 0) + 1
    return {'tradeBatch': batch, 'logCount': len(content), 'ruleIdHistogram': rule_ids,
            'paths': sorted({entry.get('requestPath') for entry in content if entry.get('requestPath')})}


# ---------------------------------------------------------------- 主流程

def main():
    parser = argparse.ArgumentParser(description='闭环 R2 四类场景一键造数+驱动（契约 closedloop-v1.1 §7.6）')
    parser.add_argument('--scenario', default='all', choices=['all', 'S1', 'S2', 'S3', 'S4'])
    parser.add_argument('--s4-key', choices=sorted(S4_EXPECT), help='只跑 S4 的单个场景键')
    parser.add_argument('--batch', default=None, help='逻辑批次（缺省 make_batch 生成）')
    parser.add_argument('--trade-url', default='http://127.0.0.1:18080')
    parser.add_argument('--mock-url', default='http://127.0.0.1:8081')
    parser.add_argument('--mock-project', default='trade')
    parser.add_argument('--mock-env', default='dev')
    parser.add_argument('--check-url', default='http://127.0.0.1:8000')
    parser.add_argument('--skip-check', action='store_true', help='跳过 R3 自动 Check 校验（批次对账+孤儿+逐单预期）')
    parser.add_argument('--skip-feedback', action='store_true', help='跳过 R4 失败自动反馈提案（feedback/todo/mock-scenarios）')
    parser.add_argument('--report-dir', default=str(ROOT / 'artifacts'))
    parser.add_argument('--skip-seed', action='store_true', help='跳过 mock 规则确保')
    parser.add_argument('--timeout', type=int, default=600, help='总超时秒数')
    parser.add_argument('--secret', default=os.environ.get('TRADE_CALLBACK_SECRET', 'container-callback-secret'))
    args = parser.parse_args()

    batch = args.batch or make_batch('local')
    deadline = time.monotonic() + args.timeout
    report = {'contract': CONTRACT, 'batch': batch, 'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
              'tradeUrl': args.trade_url, 'mockUrl': args.mock_url, 'scenarioArg': args.scenario,
              'rules': None, 'scenarios': [], 'batchEvidence': None, 'check': None, 'feedback': None,
              'summary': {'total': 0, 'passed': 0, 'failed': 0, 'errors': 0}}
    try:
        preflight(args.trade_url, args.mock_url)
        print('[preflight] trade=%s mock=%s UP' % (args.trade_url, args.mock_url))
        if not args.skip_seed:
            report['rules'] = ensure_rules(args.mock_url, args.mock_project, args.mock_env)
            print('[rules] ensured=%d created=%d enabled=%d warnings=%d'
                  % (len(report['rules']['ensured']), len(report['rules']['created']),
                     len(report['rules']['enabled']), len(report['rules']['warnings'])))
        pid = (report['rules'] or {}).get('projectId')
        if pid is None:
            status, projects, _ = http_json(args.mock_url, 'GET', '/api/projects')
            pid = next(p['id'] for p in projects if p.get('code') == args.mock_project)
        selected = ['S1', 'S2', 'S3', 'S4'] if args.scenario == 'all' else [args.scenario]
        runners = {'S1': lambda: run_s1(args.trade_url, batch, args.secret, deadline),
                   'S2': lambda: run_s2(args.trade_url, batch, args.secret, deadline),
                   'S3': lambda: run_s3(args.trade_url, batch, args.secret, deadline),
                   'S4': lambda: run_s4(args.trade_url, batch, args.secret, deadline, args.mock_url, pid,
                                        [args.s4_key] if args.s4_key else sorted(S4_EXPECT))}
        for name in selected:
            for sc in runners[name]():
                result = sc.finish()
                report['scenarios'].append(result)
                failed = [c['label'] for s in result['steps'] for c in s['checks'] if not c['ok']]
                print('[%s] %s steps=%d%s' % (result['key'], result['verdict'].upper(), len(result['steps']),
                                              (' failed=' + ','.join(failed)) if failed else ''))
                if result['error']:
                    print('    error: %s' % result['error'])
        report['batchEvidence'] = batch_evidence(args.mock_url, pid, batch)
        print('[batch-evidence] mock logs=%d rules=%s'
              % (report['batchEvidence']['logCount'], report['batchEvidence']['ruleIdHistogram']))
        if not args.skip_check:
            # R3 自动校验（契约 §7.6 第 5 步 / §7.7）：场景完成后同批触发 Check。
            expectations = check_trade_batch.derive_expectations(report)
            check = check_trade_batch.verify_batch(args.check_url, batch, expectations=expectations)
            check['expectations']['source'] = 'scenarios-%s.json' % batch
            report['check'] = check
            recon = check.get('recon') or {}
            print('[check] recon run=%s status=%s rows=%s/%s diff=%s | orphan=%s | verdict=%s'
                  % (recon.get('runId'), recon.get('status'), recon.get('leftRows'),
                     recon.get('rightRows'), recon.get('diffCount'),
                     (check.get('orphan') or {}).get('status'), check['summary']['verdict']))
            for row in check['expectations']['rows']:
                if not row['ok']:
                    print('    [expect MISMATCH] %s order=%s expected=%s left=%s right=%s'
                          % (row['scenarioKey'], row['orderNo'], row['expected'], row['left'], row['right']))
            for row in check['expectations']['absent']:
                if not row['ok']:
                    print('    [absent UNEXPECTED] %s order=%s' % (row['scenarioKey'], row['orderNo']))
            if check.get('error'):
                print('    [check error] %s' % check['error'])
        if not args.skip_feedback:
            # R4 自动反馈（契约 §7.6 第 5.5 步 / §5.4）：失败/差异时生成提案，永不自动应用。
            feedback = feedback_loop.generate_for_report(report.get('check'), report, args.mock_url,
                                                         args.mock_project, args.mock_env, args.report_dir)
            report['feedback'] = feedback
            if feedback and feedback.get('error'):
                print('[feedback] 生成失败（不影响场景退出码）: %s' % feedback['error'])
            elif feedback:
                print('[feedback] items=%d rule_create=%d -> %s'
                      % (feedback['items'], feedback['ruleCreateProposals'], feedback['file']))
    except Exception as exc:
        report['summary']['errors'] += 1
        report['fatal'] = '%s: %s' % (type(exc).__name__, exc)
        print('[fatal] %s' % report['fatal'], file=sys.stderr)

    for result in report['scenarios']:
        report['summary']['total'] += 1
        report['summary'][{'pass': 'passed', 'fail': 'failed', 'error': 'errors'}[result['verdict']]] += 1
    out_dir = Path(args.report_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / ('scenarios-%s.json' % batch)
    out_file.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    check = report.get('check')
    if check is not None:
        check_file = out_dir / ('check-%s.json' % batch)
        check_file.write_text(json.dumps(check, ensure_ascii=False, indent=2))
        print('[check-report] %s' % check_file)
    print('[report] %s' % out_file)
    print('[summary] %s' % json.dumps(report['summary']))
    check_verdict = (check or {}).get('summary', {}).get('verdict')
    if check_verdict == 'error':
        return 2
    if report['summary']['errors'] or report.get('fatal'):
        return 2
    return 1 if report['summary']['failed'] or check_verdict == 'fail' else 0


if __name__ == '__main__':
    sys.exit(main())