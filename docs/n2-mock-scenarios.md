# N2：支付异常场景（4 条，pending）

## 现状

在 TradeAgent 源码中检索 `X-Mock-Scenario` / `Mock-Scenario` **无命中**：

```bash
grep -rn "X-Mock-Scenario\|Mock-Scenario" /Users/evans/code/person/TradeAgent/src/main/java
# 无输出
```

`TradeController#pay` 只按 `PayRequest` 处理请求，未读取该请求头。因此 4 条用例先落库，
统一打 `pending` 标签，不纳入 76 条常规回归，也不改 TradeAgent 代码。

## 用例

| 用例 | 请求头 | 预期行为（接入后） | 落库状态（接入后） |
|---|---|---|---|
| N2 · 订单支付 · 支付网关超时 | `X-Mock-Scenario: pay-timeout` | code≠0，message 含“超时” | 支付单失败/可重试，订单不进入 PAID |
| N2 · 订单支付 · 支付网关 5xx | `X-Mock-Scenario: pay-5xx` | code≠0，message 含“500” | 支付单失败/可重试，订单保持未支付 |
| N2 · 订单支付 · 重复支付幂等 | `X-Mock-Scenario: pay-duplicate` | code=0，返回同一 paymentOrderNo | 不新增第二条支付单，订单只进入一次 PAID |
| N2 · 订单支付 · 余额不足 | `X-Mock-Scenario: pay-balance` | code≠0，message 含“余额” | 无成功支付记录，订单保持未支付 |

所有用例均为真实 `POST {{baseUrl}}/api/trade/pay`，带 `env=dev` 与有效金额组成；
重复支付用例额外提取 `paymentOrderNo`，用于接入后比较两次请求的落库单号。

## 写入与后续

```bash
.venv/bin/python scripts/seed_n2_mock_scenarios.py
# created 4, updated 0, pending=4（2026-12-12 实测）
```

TradeAgent 接入 `X-Mock-Scenario` 后：

1. 去掉用例的 `pending` 标签；
2. 先跑造数脚本准备未支付订单，再单独执行这 4 条；
3. 对“落库状态”补充一次查询类断言（GET 订单/支付单）或独立场景，再纳入常规回归。
