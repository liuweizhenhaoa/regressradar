# TradeAgent 回归锚点（2026-12-11 03:13）

## 造数方式

- 脚本：`scripts/provision_tradeagent_data.py`（经 TradeAgent 真实 HTTP API，不改源码/库结构）。
- 每轮使用新的 `SKU-RADAR-<epoch-ms>`（默认自动生成，也可用 `--sku` 指定），避免固定 SKU
  累计预占/提交库存达到上限 100 后返回 `40910 库存不足`。
- 每条一次性状态用例独占一条订单链和独立 `userId`；回调用 `{{$timestamp}}`/`{{$uuid}}` 与
  `{{$sha256(变量名)}}` 动态签名，重复执行不会撞 nonce。
- 一次性状态用例（支付/发货/确认/关闭/审核/退货发货/退货入库/回调）执行后锚点即被消耗，
  **每轮全量回归前都要重跑造数脚本**。
- 本次证据：`artifacts/tradeagent-data-anchors.json`（被 `.gitignore` 忽略，仅本机留存）。

## 本轮锚点（2026-12-11 03:13 +08:00）

- SKU：`SKU-RADAR-1796929969351`（quantity=2，unitPrice=89.9，amount=179.8）
- TradeAgent：`http://127.0.0.1:18080`；Radar：`http://127.0.0.1:8767`
- 造数调用：57 次；更新用例：40 条；eventId：`f5fd2e0e724c44038839aee575a82804`
- 环境 ID：`4e9f674e7e1552918d57c94dbe20fe8b`

| 锚点 | orderNo | itemOrderNo | 备注 |
|---|---|---|---|
| query | 406553759590780928 | 406553760232509440 | 查询主单/子单/补偿，paymentOrderNo=406553761172033536 |
| pay | 406553763030110208 | 406553763264991232 | CREATED，待支付 |
| cbpay | 406553764024160256 | 406553764221292544 | 待支付回调，paymentOrderNo=406553764586196992 |
| ship | 406553765680910336 | 406553765852876800 | PAID，待发货 |
| logi | 406553767983583232 | 406553768176521216 | SHIPPED，待物流签收回调，trackingNo=SF-1796929971651-L |
| confirm | 406553772140138496 | 406553772429545472 | SIGNED，待确认收货 |
| close | 406553774874824704 | 406553775042596864 | CREATED，待关闭 |
| refund | 406553775411695616 | 406553775617216512 | PAID，待申请仅退款 |
| audit | 406553776946810880 | 406553777110388736 | PENDING_AUDIT，refundNo=406553778419011584 |
| refundcb | 406553778783916032 | 406553778926522368 | 已审核，refundNo=406553780235145216 |
| rapply | 406553781396967424 | 406553781556350976 | PAID，待退货退款申请 |
| rship | 406553782911111168 | 406553783083077632 | APPLIED，returnNo=406553784244899840 |
| rrecv | 406553784492363776 | 406553784647553024 | SHIPPED，returnNo=406553785918427136 |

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
