# radarctl — RegressRadar 自动化测试平台 CLI 用法文档

入口：`bin/radarctl`（可执行，纯 Python3 标准库，Python 3.9+，无第三方依赖；复用 `scripts/radar_suite.py` 纯标准库封装）。
默认服务地址：`http://127.0.0.1:8767`（standalone）；覆盖方式：`--base-url URL` 或环境变量 `RADAR_BASE_URL`（兼容旧 `RADAR_URL`）。

## 统一约定（三平台 CLI 一致）

- 人类可读输出为默认；`--json` 输出 API 原始 JSON（stdout 单一 JSON 文档）。
- 退出码：`0`=成功（run status=passed）；`1`=业务失败/资源不存在（HTTP 4xx、run 未通过）；`2`=用法/连接/服务端错误（HTTP 5xx、超时）。
- 错误一律打印到 stderr（HTTP 状态 + 服务端 detail），绝不静默失败。
- 全局参数：`--base-url`、`--json`、`--timeout`（单请求秒数，默认 30）。
- **不实现任何删除类操作**（实体 DELETE、runs/prune、maintenance/cleanup 一律不包装）。
- standalone 无认证；服务端 Host 白名单强制 loopback（端口任意），urllib 直连 127.0.0.1:8767 天然满足；非 GET 不带 Origin 直接放行。

## 命令清单

| 命令 | 说明 | 关键参数 |
|---|---|---|
| `status` | 健康与版本（/api/health + /api/version） | — |
| `list <kind>` | 列表：runs/cases/environments/scenarios/systems/domains/modules/changes | runs 专用：`--limit`（1-100，默认 20）、`--status`、`--batch`、`--q`（名称模糊） |
| `get <kind> <id>` | 详情：`run <id>` 或 `<kind> <id>`（run 人类可读输出附非 passed 项摘要） | — |
| `run` | **创建并等待运行**（默认等待终态） | `--case ID`（可重复）、`--scenario ID`（可重复）、`--suite smoke\|full`、`--with-scenarios`、`--env ID`（缺省按用例系统自动匹配）、`--batch`（缺省 E2E-cli-<时间>）、`--name`、`--parallel 1-8`、`--retries 0-2`、`--fail-fast`、`--no-wait`、`--wait-timeout`（默认 300s） |
| `report <runId>` | 运行报告 | `--format json\|md\|html`（默认 json）、`--out F`（html 建议必用） |
| `retry <runId>` | 重跑失败项（仅终态 run；未结束 409） | `--no-wait`、`--wait-timeout` |
| `cancel <runId>` | 取消运行 | — |
| `quick` | **即席单请求**（不创建 run、不落库，最轻试跑路径） | `--env ID`（必填）、`--url`（必填）、`--method`（默认 GET）、`--header K:V`（可重复）、`--body JSON\|@file`、`--request-timeout 1-60` |
| `coverage` | 能力覆盖统计 | `--days 1-90`（默认 7）、`--env ID` |
| `create <kind>` | 创建实体（JSON 文件载荷，服务端 extra=forbid 严格校验，多字段 422） | `--file F`（必填） |
| `update <kind> <id>` | **全量 PUT** 更新实体（慎用；environments secrets 掩码原样回传=保留） | `--file F`（必填） |

kind（create/update）：systems/domains/modules/environments/cases/scenarios/changes。

## 示例

```bash
bin/radarctl status
bin/radarctl list runs --limit 5 --status passed
bin/radarctl list runs --batch E2E-local-20261215-125456
bin/radarctl list cases --json
bin/radarctl get run eb809889e3a64e03bb5c637b768f61ad

# 单条只读用例跑批（只新增 run 记录；batchNo 注入 X-Trade-Batch 头贯通批次）
bin/radarctl run --case 6d0fe1b117355f5fab8a7c88ebbad41e \
    --env 4e9f674e7e1552918d57c94dbe20fe8b --batch CLI-$(date +%s)
# 套件（只读选择，不补标签；smoke 有状态用例需先造数，完整闭环用 scripts/closedloop.sh）
bin/radarctl run --suite smoke --no-wait
bin/radarctl run --suite full --with-scenarios --parallel 4

bin/radarctl report <runId> --format md --out /tmp/report.md
bin/radarctl report <runId> --format html --out /tmp/report.html
bin/radarctl retry <runId>
bin/radarctl cancel <runId>

# 即席探测（不落库）：经 Radar 环境打 TradeAgent 健康
bin/radarctl quick --env 4e9f674e7e1552918d57c94dbe20fe8b \
    --url http://host.docker.internal:18080/actuator/health
bin/radarctl coverage --days 7

# mock 录制流量 → 「断言待校验」骨架用例草稿（HAR 或录制数组，敏感请求头自动剔除）
bin/radarctl import-traffic --system <systemId> --module <moduleId> --file capture.har
bin/radarctl import-traffic --system <systemId> --text '{"log":{"entries":[...]}}'
```

## 域语义备忘

- run 终态：passed/failed/error/cancelled；stats{total,passed,failed,blocked,skipped}。
- `run --suite` 走 radar_suite.select_cases **ensure_tags=False**（纯只读选择，不给用例补标签，避免写操作）；smoke 兜底按固定标题选择。
- batchNo → 请求头 X-Trade-Batch（契约 §2.2 批次贯通）；PB*/RB* 为单据级业务批次，双键关联。
- create 载荷须精确匹配服务端 schema（extra=forbid）：case 必填 title/systemId；environment 必填 name；run 展开至少 1 用例否则 400，环境 systemId 须匹配用例系统。
- `quick` 与 `run` 的区别：quick 不创建 run、不落库，适合即席探测；run 留完整证据链。

## 范围裁剪（v1 决策）

覆盖闭环核心域：健康/版本、7 类实体列表/详情/创建/全量更新、runs 执行/等待/报告（json/md/html）/重试/取消、quick 即席请求、coverage 统计、gate 合并门禁（调用端算 changedFiles）、import-traffic 录制流量草稿。
**未包装**（留待后续）：导入（cases/postman/openapi，含 preview）、git/diff、analyze、settings PUT（AI 配置）、environments/bulk-update、cases/last-run、bootstrap 全量快照、clone。
理由：日常自动化只需"跑批 + 查报告 + 管运行 + 即席探测"；导入/分析/AI 配置属低频作者操作，前端与既有脚本（run_regression.py、provision_*）成熟，先不硬凑。
与既有脚本关系：`scripts/closedloop.sh`（统一闭环编排）与 `run_regression.py`（回归入口）保持不变；radarctl 是平台级通用 CLI，闭环编排内部仍走 radar_suite，二者共享同一封装不重复造轮子。

## 实测记录

见 `closedloop-iteration/reports/cli/`（r01–r09：查询、quick 即席、单用例 run passed、report md、coverage、404 负例）。