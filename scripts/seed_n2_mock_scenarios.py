"""启用 N2 的 4 条支付异常场景用例（幂等，可重复执行）。

TradeAgent 已支持入站 `X-Mock-Scenario`（白名单 pay-timeout / pay-5xx /
pay-duplicate / pay-balance）。脚本每次执行都会：

1. 经真实 TradeAgent API 新建 4 笔未支付订单（每场景一笔，独立用户与 SKU）；
2. 带对应 `X-Mock-Scenario` 调用 `POST /api/trade/pay`，记录实测契约与耗时；
3. 按实测契约更新 4 条用例（去掉 pending，写入 fresh orderNo 与可审计断言）；
4. 创建/更新独立场景集「N2 · 支付异常场景集」，不混入 76 条常规回归。

实测契约（2026-12-15 R2 复核，当前克隆 jar=12-13 构建）：HTTP 200、**业务 code=50200**
（PAYMENT_GATEWAY_ERROR 专用失败信封）、data.status=FAILED、data.components[0].status=FAILED、
payUrl=null、**data.errorCode 直接返回**（INTERRUPTED / GATEWAY_5XX / DUPLICATE_PAYMENT /
INSUFFICIENT_BALANCE），message 形如「支付网关异常: <errorMessage>；errorCode=<errorCode>」。
历史注：12-12 旧 jar 曾返回 code=0+FAILED（errorCode 只落 attributes），12-13 构建已改为
50200 信封（TradeController.pay → Result.fail，契约 closedloop-v1.1 §4.1/§3.4）；
本脚本断言已按当前契约对齐，pay-timeout 无 mockTraceId（网关 5s 超时合成 INTERRUPTED）。

用法：.venv/bin/python scripts/seed_n2_mock_scenarios.py \
        [--base-url http://127.0.0.1:8767] [--trade-url http://127.0.0.1:18080]
"""
import argparse
import json
import time
import uuid
from pathlib import Path
from urllib import error, request

ROOT = Path(__file__).resolve().parent.parent
SELLER = 's-pilot-1'
AMOUNT = 179.8
SCENARIO_SET = 'N2 · 支付异常场景集（X-Mock-Scenario）'
SCENARIOS = [
    {
        'scenario': 'pay-timeout',
        'errorCode': 'INTERRUPTED',
        'title': 'N2 · 订单支付 · 支付网关超时（X-Mock-Scenario: pay-timeout）',
        'expected': '入站 X-Mock-Scenario 命中 pay-timeout：网关延迟 8s 触发 5 秒超时，外层 code=50200，'
                    '支付单与组件状态为 FAILED、payUrl 为空、data.errorCode=INTERRUPTED，订单不进入 PAID。',
        'duration': [4500, 15000],
    },
    {
        'scenario': 'pay-5xx',
        'errorCode': 'GATEWAY_5XX',
        'title': 'N2 · 订单支付 · 支付网关 5xx（X-Mock-Scenario: pay-5xx）',
        'expected': '入站 X-Mock-Scenario 命中 pay-5xx：网关返回 503，外层 code=50200，'
                    '支付单与组件状态为 FAILED、payUrl 为空、data.errorCode=GATEWAY_5XX，订单保持未支付。',
    },
    {
        'scenario': 'pay-duplicate',
        'errorCode': 'DUPLICATE_PAYMENT',
        'title': 'N2 · 订单支付 · 重复支付幂等（X-Mock-Scenario: pay-duplicate）',
        'expected': '入站 X-Mock-Scenario 命中 pay-duplicate：网关返回 success=false，外层 code=50200，'
                    '支付单与组件状态为 FAILED、payUrl 为空、data.errorCode=DUPLICATE_PAYMENT，不生成成功支付记录。',
    },
    {
        'scenario': 'pay-balance',
        'errorCode': 'INSUFFICIENT_BALANCE',
        'title': 'N2 · 订单支付 · 余额不足（X-Mock-Scenario: pay-balance）',
        'expected': '入站 X-Mock-Scenario 命中 pay-balance：网关返回 success=false，外层 code=50200，'
                    '支付单与组件状态为 FAILED、payUrl 为空、data.errorCode=INSUFFICIENT_BALANCE，订单保持未支付。',
    },
]
ITEM = {'skuId': 'SKU-A100', 'skuName': '纯棉白T恤-L', 'productId': 'SPU-A001',
        'productName': '基础款纯棉T恤', 'unitPrice': 89.9, 'quantity': 2}


def radar(base, path, payload=None, method=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = request.Request(base.rstrip('/') + '/api' + path, data=data,
                          method=method or ('POST' if data else 'GET'),
                          headers={'Content-Type': 'application/json', 'Accept': 'application/json'})
    try:
        with request.urlopen(req, timeout=30) as response:
            return json.loads(response.read().decode())
    except error.HTTPError as exc:
        raise SystemExit('Radar API %s %s -> %s %s' % (method or 'GET', path, exc.code,
                                                       exc.read().decode()[:500]))


def trade(base, path, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = request.Request(base.rstrip('/') + path, data=data, method='POST' if data else 'GET',
                          headers={'Content-Type': 'application/json', **(headers or {})})
    started = time.monotonic()
    try:
        with request.urlopen(req, timeout=40) as response:
            status, raw = response.status, response.read().decode()
    except error.HTTPError as exc:
        status, raw = exc.code, exc.read().decode()
    elapsed = round((time.monotonic() - started) * 1000)
    return status, json.loads(raw), elapsed


def prepare_order(base, scenario, label):
    # TradeAgent userId/skuId 有长度上限，用短随机后缀避免 40906 唯一约束冲突。
    suffix = '%d-%s' % (int(time.time() * 1000), uuid.uuid4().hex[:6])
    item = {**ITEM, 'skuId': 'SKU-N2-%s' % suffix, 'productId': 'SPU-N2-%s' % suffix}
    user = 'u-n2-%s' % suffix
    _, quote, _ = trade(base, '/api/trade/quote',
                        {'env': 'dev', 'sellerId': SELLER, 'userId': user, 'items': [item]})
    assert quote.get('code') == 0, quote
    _, created, _ = trade(base, '/api/trade/create',
                          {'env': 'dev', 'sellerId': SELLER, 'userId': user,
                           'outOrderNo': 'N2-D-%s' % suffix, 'idempotentKey': 'N2-D-%s' % suffix,
                           'subject': 'N2 %s %s 造数' % (label, scenario),
                           'quoteNo': quote['data']['quoteNo'],
                           'items': [item]})
    assert created.get('code') == 0, created
    return {'orderNo': created['data']['orderNo'],
            'itemOrderNo': created['data']['items'][0]['itemOrderNo'],
            'user': user, 'suffix': suffix}


def pay(base, order, scenario):
    return trade(base, '/api/trade/pay', {
        'env': 'dev', 'sellerId': SELLER, 'userId': order['user'], 'orderNo': order['orderNo'],
        'idempotentKey': 'N2-PAY-%s' % order['suffix'],
        'outPaymentNo': 'N2-OUT-%s' % order['suffix'],
        'components': [{'payMethod': 'WECHAT', 'amount': AMOUNT}],
    }, {'X-Mock-Scenario': scenario})


def assertions_for(spec):
    assertions = [
        {'type': 'status', 'expected': 200},
        {'type': 'json', 'path': 'code', 'expected': 50200},
        {'type': 'json', 'path': 'data.status', 'expected': 'FAILED'},
        {'type': 'json', 'path': 'data.payUrl', 'expected': None},
        {'type': 'json', 'path': 'data.errorCode', 'expected': spec['errorCode']},
        {'type': 'json', 'path': 'data.components[0].status', 'expected': 'FAILED'},
        {'type': 'json', 'path': 'data.components[0].payUrl', 'expected': None},
    ]
    if spec.get('duration'):
        assertions.append({'type': 'duration', 'expected': spec['duration']})
    return assertions


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-url', default='http://127.0.0.1:8767')
    parser.add_argument('--trade-url', default='http://127.0.0.1:18080')
    args = parser.parse_args()

    systems = radar(args.base_url, '/systems?limit=500')
    trade_system = next((item for item in systems if item.get('code') == 'tradeagent'), None)
    if not trade_system:
        raise SystemExit('TradeAgent system not found')
    cases = radar(args.base_url, '/cases?limit=1000')
    pay_case = next((item for item in cases if item.get('title') == '订单支付 · 正常请求'), None)
    if not pay_case:
        raise SystemExit('pay case not found (needed for moduleId)')

    measurements = []
    case_ids = []
    for spec in SCENARIOS:
        # 先用探针订单实测契约，再为即将执行的用例准备一笔全新未支付订单。
        probe = prepare_order(args.trade_url, spec['scenario'], 'probe')
        status, body, elapsed = pay(args.trade_url, probe, spec['scenario'])
        data = body.get('data') or {}
        measurement = {'scenario': spec['scenario'], 'orderNo': probe['orderNo'],
                       'paymentOrderNo': data.get('paymentOrderNo'), 'httpStatus': status,
                       'elapsedMs': elapsed, 'code': body.get('code'),
                       'paymentStatus': data.get('status'), 'payUrl': data.get('payUrl'),
                       'errorCode': data.get('errorCode'), 'message': body.get('message'),
                       'componentStatus': ((data.get('components') or [{}])[0]).get('status')}
        measurements.append(measurement)
        assert status == 200 and body.get('code') == 50200, measurement
        assert data.get('status') == 'FAILED' and data.get('payUrl') is None, measurement
        assert data.get('errorCode') == spec['errorCode'], measurement
        if spec.get('duration'):
            low, high = spec['duration']
            assert low <= elapsed <= high, measurement

        order = prepare_order(args.trade_url, spec['scenario'], 'case')
        measurement['caseOrderNo'] = order['orderNo']
        payload = {
            'title': spec['title'],
            'systemId': trade_system['id'],
            'moduleId': pay_case.get('moduleId'),
            'type': 'API',
            'priority': 'P1',
            'tags': ['N2', 'mock-scenario', spec['scenario'], 'payment-exception'],
            'steps': 'POST /api/trade/pay，请求头 X-Mock-Scenario: %s' % spec['scenario'],
            'expected': spec['expected'],
            'automation': 'http',
            'request': {
                'method': 'POST',
                'url': '{{baseUrl}}/api/trade/pay',
                'headers': {'Content-Type': 'application/json', 'X-Mock-Scenario': spec['scenario']},
                'body': json.dumps({
                    'env': 'dev', 'sellerId': SELLER, 'userId': order['user'],
                    'orderNo': order['orderNo'],
                    'idempotentKey': 'N2-PAY-%s' % order['suffix'],
                    'outPaymentNo': 'N2-OUT-%s' % order['suffix'],
                    'components': [{'payMethod': 'WECHAT', 'amount': AMOUNT}],
                }, ensure_ascii=False),
                'timeout': 30,
            },
            'assertions': assertions_for(spec),
            'extract': [],
            'browserSteps': [],
        }
        existing = next((item for item in radar(args.base_url, '/cases?limit=1000')
                         if item.get('title') == spec['title']), None)
        if existing:
            saved = radar(args.base_url, '/cases/%s' % existing['id'], payload, 'PUT')
        else:
            saved = radar(args.base_url, '/cases', payload, 'POST')
        case_ids.append(saved['id'])

    steps = [{'caseId': identifier, 'variables': {}, 'extract': []} for identifier in case_ids]
    scenario_payload = {
        'name': SCENARIO_SET,
        'description': '4 条支付异常用例，请求头 X-Mock-Scenario 命中 TradeAgent mock 网关；'
                       '断言按实测契约校验 FAILED 语义与耗时，不纳入 76 条常规回归。',
        'systemId': trade_system['id'],
        'priority': 'P1',
        'steps': steps,
    }
    scenarios = radar(args.base_url, '/scenarios?limit=500')
    existing = next((item for item in scenarios if item.get('name') == SCENARIO_SET), None)
    if existing:
        saved_scenario = radar(args.base_url, '/scenarios/%s' % existing['id'], scenario_payload, 'PUT')
    else:
        saved_scenario = radar(args.base_url, '/scenarios', scenario_payload, 'POST')

    evidence = {'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
                'scenarioSet': {'id': saved_scenario['id'], 'name': saved_scenario['name']},
                'cases': case_ids, 'measurements': measurements}
    out = ROOT / 'artifacts' / 'n2-mock-measurements.json'
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2))
    print(json.dumps({'cases': case_ids, 'scenarioId': saved_scenario['id'],
                      'measurements': measurements, 'evidence': str(out)},
                     ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
