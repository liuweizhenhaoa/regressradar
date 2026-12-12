# N2：支付异常场景（4 条，已启用）

## 结论

TradeAgent 已支持入站 `X-Mock-Scenario`：`MockScenarioHeaderFilter` 读取该请求头并在
白名单内生效（`pay-timeout` / `pay-5xx` / `pay-duplicate` / `pay-balance`），优先级高于
`PaymentGatewayProperties.mockScenario`；`remote` 支付模式与 `prod` profile 下忽略该头。

4 条用例已去掉 `pending`、写入 fresh 未支付订单，并按实测契约补齐可审计断言。
它们归入独立场景集「N2 · 支付异常场景集（X-Mock-Scenario）」，不带
`swagger:TradeAgent 交易服务` 标签，因此不进入 76 条常规回归。

## 实测契约（2026-12-12）

4 个场景的真实 `POST {{baseUrl}}/api/trade/pay` 均返回：

- HTTP `200`，业务 `code=0`；
- `data.status=FAILED`，`data.payUrl=null`；
- `data.components[0].status=FAILED`，`data.components[0].payUrl=null`；
- 订单保持 `PAYING`，未进入 `PAID`。

`errorCode` 不在 `PayResponse` / `PaymentQueryResponse` 中返回，只落在
`trade.payment_order.attributes`。本次执行的落库证据：

| 场景 | 耗时 | 支付单 | errorCode | 订单状态 |
|---|---|---|---|---|
| pay-timeout | 5106 ms | FAILED | INTERRUPTED | PAYING |
| pay-5xx | 124 ms | FAILED | GATEWAY_5XX | PAYING |
| pay-duplicate | 85 ms | FAILED | DUPLICATE_PAYMENT | PAYING |
| pay-balance | 98 ms | FAILED | INSUFFICIENT_BALANCE | PAYING |

超时用例的 5 秒来自 TradeAgent dev 配置 `payment.timeout-seconds=5`；mock 规则延迟
8000 ms，故请求在约 5 秒被网关超时截断。

## 断言

每条用例断言（均记录 expected / actual）：

```json
[
  {"type": "status", "expected": 200},
  {"type": "json", "path": "code", "expected": 0},
  {"type": "json", "path": "data.status", "expected": "FAILED"},
  {"type": "json", "path": "data.payUrl", "expected": null},
  {"type": "json", "path": "data.components[0].status", "expected": "FAILED"},
  {"type": "json", "path": "data.components[0].payUrl", "expected": null}
]
```

`pay-timeout` 额外增加耗时区间断言：

```json
{"type": "duration", "expected": [4500, 15000]}
```

`duration` 为本次新增断言类型：执行器记录 HTTP 请求耗时 `response.elapsedMs`，
断言校验 `最小毫秒 <= actual <= 最大毫秒`；报告显示「期望 [4500, 15000] · 实际 5105.63」。
同时修复了用例保存时 `expected: null` 被 `exclude_none` 丢弃的问题，保证
`data.payUrl=null` 这类断言可审计。

## 写入

```bash
.venv/bin/python scripts/seed_n2_mock_scenarios.py
```

脚本每次执行：

1. 先用 4 笔探针订单实测各场景契约与耗时；
2. 再为 4 条用例创建全新的未支付订单（避免探针支付消耗幂等键）；
3. 更新用例标题、请求头、订单号、标签与断言，去掉 `pending`；
4. 创建/更新场景集「N2 · 支付异常场景集（X-Mock-Scenario）」并写回 4 个步骤；
5. 证据写入 `artifacts/n2-mock-measurements.json`。

## 执行结果

场景集 run `af8d8b452702403bba7f29905ec6ebb2`：

```text
status passed
4/4 步骤通过
pay-timeout 5106.49 ms · duration 期望 [4500, 15000] 实际 5105.63
pay-5xx 124.08 ms
pay-duplicate 84.84 ms
pay-balance 97.69 ms
```

报告：`artifacts/n2-mock-scenarios-report.{html,md,json}`。

随后 76 条常规回归 run `e36f9f5e76c4414f8eba81977f08ccf3`：
`{total:76, passed:75, failed:0, blocked:0, skipped:1}`。唯一 skipped 是
`Agent 对话（自然语言交易） · 正常请求`（缺少 `DASHSCOPE_API_KEY`，按 N5 skipWhen 跳过）。
76 条中不含 N2 用例。

## 遗留

- `errorCode` 只能查 DB attributes，接口无字段；若后续 `PayResponse` 暴露 errorCode，
  可把 INTERRUPTED / GATEWAY_5XX / DUPLICATE_PAYMENT / INSUFFICIENT_BALANCE 提升为响应断言。
- 用例仍保留 `env=dev`：TradeAgent DTO 的 `@NotBlank` 不允许删除（见 R3 文档）。
- mock 规则中 duplicate / balance 的 `errorMessage` 在库内为 `????`（mock 数据编码问题），
  `errorCode` 正确；不影响断言。
