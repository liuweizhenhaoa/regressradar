# 批次号命名规范（四系统联调）

本文统一 mock / TradeAgent / check / Radar 在一次联调中的批次标识，便于按批次串联日志、
订单、对账结果与回归报告。**逻辑批次号与各系统自动生成的业务批次号是两套概念，不要混用。**

## 1. 跨系统逻辑批次号（推荐）

格式：

```text
E2E-{env}-{yyyyMMdd}-{seq}
```

| 段 | 说明 | 示例 |
|---|---|---|
| `E2E` | 固定前缀，表示跨系统联调 | `E2E` |
| `{env}` | 环境标识；只允许字母、数字、`.`、`_`、`-` | `local`、`dev`、`sit` |
| `{yyyyMMdd}` | 发起批次当天日期 | `20261211` |
| `{seq}` | 当日序号；建议 3 位补零 `001`，脚本也接受 `HHMMSS` 保证唯一 | `001`、`031500` |

示例：`E2E-local-20261211-001`、`E2E-sit-20261211-031500`。

约束：

- 只使用 ASCII，长度不超过 100；不得包含空格、`/`、`#`、中文或密钥信息。
- 同一次联调的所有系统、脚本、报告使用同一个逻辑批次号；重跑时生成新批次，不复用旧批次。
- Radar 运行通过 `POST /api/runs` 的 `batchNo` 字段保存；运行详情固定展示，缺失显示「未指定」。
- `scripts/run_smoke.sh`、`scripts/run_full.sh`、`scripts/e2e.sh` 在未显式传 `--batch` 时，
  默认生成 `E2E-{--batch-env}-{yyyyMMdd}-{HHMMSS}`，`--batch-env` 默认 `local`。

## 2. TradeAgent 业务批次号（自动生成）

TradeAgent 的订单 / 支付 / 退款批次号由 `BatchNoGenerator` 在应用层确定性生成：

```text
OB|RB|PB + SHA-256(env|sellerId|seed) 前 30 位大写十六进制
```

- `OB`：订单装载批次；`RB`：退款批次；`PB`：支付批次。
- `seed` 优先级：`IDEM|{idempotentKey}` → `OUT|{outBizNo}` → `NO|{fallbackNo}`。
- 同一幂等键 / 外部单号重复请求会得到相同业务批次号，用于网关幂等与对账聚合。
- 入站请求头 `X-Trade-Batch` 优先于请求体 `batchNo`；两者都缺省才走哈希生成。
- **不要把 `E2E-...` 写成 TradeAgent「自动生成」的格式**；它只是联调方通过
  `X-Trade-Batch` 注入的业务批次（TradeAgent 会原样保存）。

`scripts/e2e.sh` 会给 quote / create / pay / refund / 查询等所有 TradeAgent 调用注入
`X-Trade-Batch: {逻辑批次号}`，因此在 TradeAgent 单据上也能按同一批次检索。

## 3. check 平台的对账批次

- check 的 `Run.batch_no` 来自数据集 SQL 实际绑定的 `batch_no` 参数，而不是 HTTP 请求头。
- 若用例模板使用 `{% if batch_no %}` / `{{ batch_no }}`，触发时通过 `job params` 或
  `dry-run` 的 `params.batch_no` 传入；未绑定时 `batch_no` 为 `null`，报告展示「未指定」。
- 逻辑批次号可以作为 `X-Check-Environment` 或幂等键的一部分用于定位，但不要假设它会自动
  写入 `Run.batch_no`。

## 4. mock 平台

- mock 只接收并记录调用方传入的 `X-Trade-Batch`，用于调用日志筛选；**不生成批次号**。
- 联调时保持与 TradeAgent、Radar 相同的逻辑批次，便于在 mock 调用日志中按批次过滤。

## 5. 一次联调的批次流转

| 环节 | 批次写法 | 载体 |
|---|---|---|
| E2E 编排 | `E2E-local-20261211-001` | 脚本变量 / 报告标题 |
| mock | 同上 | `X-Trade-Batch` 请求头 → 调用日志 |
| TradeAgent | 同上（注入）或 `OB/RB/PB...`（自动） | 请求头 `X-Trade-Batch` / 单据 `batchNo` |
| check | SQL 参数 `batch_no`（可为逻辑批次或业务子批次） | `Run.batch_no` |
| Radar | 同上 | `Run.batchNo`、运行详情、报告 |

## 6. 报告引用

统一结论报告至少记录：逻辑批次号、Radar run ID、check run ID / `batch_no`、TradeAgent
订单号 / 支付单号 / 退款单号、mock 调用日志筛选条件。模板见
[`e2e-report-template.md`](e2e-report-template.md)。
