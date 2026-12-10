# TradeAgent 回归锚点（2026-12-11）

## 造数方式

- 脚本：`scripts/provision_tradeagent_data.py`（经 TradeAgent 真实 HTTP API，不改源码/库结构）。
- 每轮使用新的 `SKU-RADAR-<epoch-ms>`（默认自动生成，也可用 `--sku` 指定），避免固定 SKU
  累计预占/提交库存达到上限 100 后返回 `40910 库存不足`。
- 每条一次性状态用例独占一条订单链和独立 `userId`；回调用 `{{$timestamp}}`/`{{$uuid}}` 与
  `{{$sha256(变量名)}}` 动态签名，重复执行不会撞 nonce。
- 一次性状态用例（支付/发货/确认/关闭/审核/退货发货/退货入库/回调）执行后锚点即被消耗，
  **每轮全量回归前都要重跑造数脚本**。
- 本次证据：`artifacts/tradeagent-data-anchors.json`（被 `.gitignore` 忽略，仅本机留存）。

## 本轮锚点（2026-12-11 02:13 +08:00）

- SKU：`SKU-RADAR-1796926373375`（quantity=2，unitPrice=89.9，amount=179.8）
- TradeAgent：`http://127.0.0.1:18080`；Radar：`http://127.0.0.1:8767`
- 造数调用：57 次；更新用例：40 条；eventId：`86b36a11e31043b79ec98275b40c6cb0`
- 环境 ID：`4e9f674e7e1552918d57c94dbe20fe8b`

| 锚点 | orderNo | itemOrderNo | 备注 |
|---|---|---|---|
| query | 406538677334970368 | 406538682946949120 | 查询主单/子单/补偿，paymentOrderNo=406538684544978944 |
| pay | 406538689527812096 | 406538689854967808 | CREATED，待支付 |
| cbpay | 406538690358284288 | 406538690609942528 | 待支付回调，paymentOrderNo=406538691008401408 |
| ship | 406538692690317312 | 406538692937781248 | PAID，待发货 |
| logi | 406538694779080704 | 406538695009767424 | SHIPPED，待物流签收回调，trackingNo=SF-1796926377909-L |
| confirm | 406538697585070080 | 406538697832534016 | SIGNED，待确认收货 |
| close | 406538700625940480 | 406538700957290496 | CREATED，待关闭 |
| refund | 406538701473189888 | 406538701716459520 | PAID，待申请仅退款 |
| audit | 406538703939440640 | 406538704304345088 | PENDING_AUDIT，refundNo=406538707080974336 |
| refundcb | 406538707970166784 | 406538708343459840 | 已审核，refundNo=406538710759378944 |
| rapply | 406538712676175872 | 406538712902668288 | PAID，待退货退款申请 |
| rship | 406538714706219008 | 406538714920128512 | APPLIED，returnNo=406538717046640640 |
| rrecv | 406538717512208384 | 406538717810003968 | SHIPPED，returnNo=406538719609360384 |

## 复现命令

```bash
# 1) 重建本轮锚点并替换 40 条用例请求
.venv/bin/python scripts/provision_tradeagent_data.py

# 2) 全量执行 76 条并审计
.venv/bin/python scripts/audit_tradeagent_run.py --label <label> \
  --base-url http://127.0.0.1:8767 --execute

# 3)（可选）补齐/复核缺失字段的 message 断言
.venv/bin/python scripts/fix_tradeagent_missing_field_assertions.py --run
```

注意：`--dry-run` 仍会真实创建订单，只是不回写 Radar 用例；只想预览时不要对生产实例执行。
