# R3：用例 body 中的 `"env":"dev"`（2026-12-12 核实后暂不删除）

## 结论

**未批量删除**。当前 TradeAgent 的 `PayRequest`、`QuoteRequest` 等 DTO 把 `env` 声明为
`@NotBlank`；删除 body 里的 `env` 会让 39 条用例（14 条正常请求 + 25 条缺字段/边界变体）
直接变成 `40000 env:must not be blank`，不是无回归的数据清理。

## 实测证据

用不存在的订单探针验证字段校验先于业务逻辑：

```bash
# 不带 env
curl -s -X POST http://127.0.0.1:18080/api/trade/pay \
  -H 'Content-Type: application/json' \
  -d '{"sellerId":"s-radar-probe","userId":"u-radar-probe","orderNo":1,
       "idempotentKey":"RADAR-PROBE-NOENV-20261212",
       "components":[{"payMethod":"WECHAT","amount":0.01}]}'
# {"code":40000,"message":"env:must not be blank",...}

# 带 env
curl -s -X POST http://127.0.0.1:18080/api/trade/pay \
  -H 'Content-Type: application/json' \
  -d '{"env":"dev","sellerId":"s-radar-probe","userId":"u-radar-probe","orderNo":1,
       "idempotentKey":"RADAR-PROBE-ENV-20261212",
       "components":[{"payMethod":"WECHAT","amount":0.01}]}'
# {"code":40401,"message":"订单不存在",...}
```

源码对应：`TradeAgent/src/main/java/com/trade/interfaces/http/dto/TradeDtos.java` 的
`PayRequest.env`（`@NotBlank`）等字段。

此外，`scripts/provision_tradeagent_data.py` 在每轮全量回归前会重新写入带 `env: dev`
的 40 条用例；即使手工删除，也会在造数时被还原，无法稳定保持。

## 解除条件

当 TradeAgent 改为从请求头/环境配置注入 `env`、且 DTO 不再要求 body 内 `env` 后，
再执行批量删除并用受影响用例回归。届时只需移除 39 条 body 中的 `env` 字段，其他内容不变。
