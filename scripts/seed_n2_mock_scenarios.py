"""写入 N2 的 4 条支付异常场景用例（幂等，可重复执行）。

当前 TradeAgent 源码尚未读取 `X-Mock-Scenario`（grep 无命中），因此用例标记
`pending`，不进入 76 条常规回归；等 TradeAgent 接入后去掉 pending 再执行。

用法：.venv/bin/python scripts/seed_n2_mock_scenarios.py \
        [--base-url http://127.0.0.1:8767]
"""
import argparse
import json
from urllib import error, request

SCENARIOS = [
    {
        'title': 'N2 · 订单支付 · 支付网关超时（X-Mock-Scenario: pay-timeout）',
        'scenario': 'pay-timeout',
        'expected': 'pending：TradeAgent 接入 X-Mock-Scenario 后，支付网关超时应返回业务失败（code≠0）并落库支付单为失败/可重试，订单不进入 PAID。',
        'assertions': [
            {'type': 'status', 'expected': 200},
            {'type': 'json', 'path': 'code', 'expected': 0, 'op': 'ne'},
            {'type': 'contains', 'expected': '超时'},
        ],
    },
    {
        'title': 'N2 · 订单支付 · 支付网关 5xx（X-Mock-Scenario: pay-5xx）',
        'scenario': 'pay-5xx',
        'expected': 'pending：网关 5xx 应被转换为业务失败（code≠0），支付单落库为失败/可重试，订单保持未支付。',
        'assertions': [
            {'type': 'status', 'expected': 200},
            {'type': 'json', 'path': 'code', 'expected': 0, 'op': 'ne'},
            {'type': 'contains', 'expected': '500'},
        ],
    },
    {
        'title': 'N2 · 订单支付 · 重复支付幂等（X-Mock-Scenario: pay-duplicate）',
        'scenario': 'pay-duplicate',
        'expected': 'pending：相同幂等键重复支付应复用同一 paymentOrderNo，不新增第二条支付单，订单只进入一次 PAID。',
        'assertions': [
            {'type': 'status', 'expected': 200},
            {'type': 'json', 'path': 'code', 'expected': 0},
            {'type': 'contains', 'expected': 'paymentOrderNo'},
        ],
        'extract': [{'name': 'n2PaymentOrderNo', 'path': 'paymentOrderNo'}],
    },
    {
        'title': 'N2 · 订单支付 · 余额不足（X-Mock-Scenario: pay-balance）',
        'scenario': 'pay-balance',
        'expected': 'pending：余额不足应返回业务失败（code≠0），不生成成功支付记录，订单保持未支付。',
        'assertions': [
            {'type': 'status', 'expected': 200},
            {'type': 'json', 'path': 'code', 'expected': 0, 'op': 'ne'},
            {'type': 'contains', 'expected': '余额'},
        ],
    },
]


def call(base, path, payload=None, method=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = request.Request(base.rstrip('/') + '/api' + path, data=data, method=method or ('POST' if data else 'GET'),
                          headers={'Content-Type': 'application/json', 'Accept': 'application/json'})
    try:
        with request.urlopen(req, timeout=30) as response:
            return json.loads(response.read().decode())
    except error.HTTPError as exc:
        raise SystemExit('Radar API %s %s -> %s %s' % (method or 'GET', path, exc.code, exc.read().decode()[:500]))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-url', default='http://127.0.0.1:8767')
    args = parser.parse_args()
    base = args.base_url

    systems = call(base, '/systems?limit=500')
    trade = next((item for item in systems if item.get('code') == 'tradeagent'), None)
    if not trade:
        raise SystemExit('TradeAgent system not found')
    cases = call(base, '/cases?limit=1000')
    pay = next((item for item in cases if item.get('title') == '订单支付 · 正常请求'), None)
    if not pay:
        raise SystemExit('pay case not found (needed for moduleId/orderNo)')
    order_no = json.loads(pay['request']['body']).get('orderNo') or 1
    module_id = pay.get('moduleId')

    created = updated = 0
    for spec in SCENARIOS:
        payload = {
            'title': spec['title'],
            'systemId': trade['id'],
            'moduleId': module_id,
            'type': 'API',
            'priority': 'P1',
            'tags': ['N2', 'pending', 'mock-scenario', spec['scenario']],
            'steps': 'POST /api/trade/pay，请求头 X-Mock-Scenario: %s' % spec['scenario'],
            'expected': spec['expected'],
            'automation': 'http',
            'request': {
                'method': 'POST',
                'url': '{{baseUrl}}/api/trade/pay',
                'headers': {'Content-Type': 'application/json', 'X-Mock-Scenario': spec['scenario']},
                'body': json.dumps({
                    'env': 'dev', 'sellerId': 's-pilot-1', 'userId': 'u-pilot-1', 'orderNo': order_no,
                    'idempotentKey': 'N2-%s-%s' % (spec['scenario'], order_no),
                    'outPaymentNo': 'N2-OUT-%s-%s' % (spec['scenario'], order_no),
                    'components': [{'payMethod': 'WECHAT', 'amount': 179.8}],
                }, ensure_ascii=False),
                'timeout': 30,
            },
            'assertions': spec['assertions'],
            'extract': spec.get('extract', []),
            'browserSteps': [],
        }
        existing = next((item for item in call(base, '/cases?limit=1000') if item.get('title') == spec['title']), None)
        if existing:
            call(base, '/cases/%s' % existing['id'], payload, 'PUT')
            updated += 1
        else:
            call(base, '/cases', payload, 'POST')
            created += 1
    print('created %d, updated %d, pending=4' % (created, updated))


if __name__ == '__main__':
    main()
