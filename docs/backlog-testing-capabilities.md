# 自动化测试平台能力 Backlog

> 2026-12-31 整理。基线：本轮迭代后已具备断言建议、三种用例草稿来源（OpenAPI / 录制流量 / 失败样本）、数据驱动（用例级）、测试套件（冒烟/回归/定时巡检）、PR 门禁（含 flaky 隔离）、覆盖缺口、缺陷单回执、失败摘要人话化、示例项目、自监控与备份演练。
> 下一阶段的短板集中在三处：失败之后的定位效率、验证深度、测试数据管理。按杠杆排序列入本 backlog。
>
> **2027-01-01 更新：T1–T9 已全部落地（第一梯队 T1–T4、第二梯队 T5–T9）。** 第二梯队实现位置：`backend/notifications.py` + `GET/POST/PUT/DELETE /api/report-subscriptions`、`PUT /api/report-subscriptions/smtp`、设置页「报告推送订阅」与套件编辑弹窗绑定（T5）；`backend/sql_assertion.py` + `sql` 断言类型 + 环境密钥 `db.<连接名>` 只读 SELECT 白名单（T6）；`backend/revisions.py` + `GET /api/cases/{id}/revisions` + 用例详情「变更历史」（T7）；`backend/assertion_strength.py` + `/api/cases/attention` 的 `weakAssertions` + 用例库弱断言提示（T8）；`CaseInput.requirementKey` + `GET /api/coverage/requirements` + 覆盖看板「需求 / 单据覆盖矩阵」（T9）。示例项目扩到 8 用例（含只读数据库断言用例与需求单据号）。测试：`tests/test_report_subscriptions.py`、`test_sql_assertion.py`、`test_case_revisions.py`、`test_assertion_strength.py`、`test_requirement_coverage.py`；UI 验收 `scripts/verify_iteration5_ui.py`（6 探针）。
>
> **2027-01-01 更新：第一梯队 T1–T4 已全部落地。** 实现位置：`backend/attribution.py` + `GET /api/runs/{id}/attribution` + 运行详情「失败归因」面板（事件级重跑复用 retry，环境类失败计入 `contractFlips` 不计入 `flips`）；`eventually` 轮询断言（`backend/runner.py` 轮询循环，超时按最后一次响应给失败摘要）；用例级 `setup`/`teardown`（前置失败标 blocked、后置失败只记日志）；`schema` 契约断言（`backend/jsonschema_lite.py` 轻量校验子集，失败逐条列违反点，保存时解析 docId+operationKey）。示例项目新增轮询 / 前置后置 / 契约三条演示用例与异步演示接口 `/api/demo/orders-async/{id}`。测试：`tests/test_attribution.py`、`test_eventually.py`、`test_setup_teardown.py`、`test_schema_assertion.py`；UI 验收 `scripts/verify_iteration4_ui.py`（7 探针）。

## 第一梯队

### T1 失败聚类归因

**现状缺口**：失败摘要已人话化并带复现命令，但一批次 30 条失败仍要逐条查看。一次环境抖动（目标服务重启、超时、证书过期）会导致整批失败，人工逐条分诊成本高。

**方案要点**：
- 后端纯规划模块（同 `gaps.py` / `gate.py` 风格）：按执行批次聚合失败结果，抽取错误特征（错误消息模式、失败接口、断言字段、HTTP 状态码、错误类型）。
- 聚类规则确定性优先：同一接口 + 同类错误消息 → 归为同一事件；错误类型为连接超时 / DNS 失败 / 5xx 占比超阈值 → 标「疑似环境问题」。
- 运行详情新增「失败归因」面板：N 条失败收敛为 M 个事件（M << N），每个事件给出特征、涉及用例数、一键批量重跑（复用既有 retry）。
- 与 flaky 隔离联动：环境类失败不计入用例稳定性翻转（复用契约漂移降权思路）。

**验收标准**：造一批含 2 类真实失败 + 10 条同源环境失败的执行，归因面板收敛为 3 个事件且环境类标记正确；批量重跑只重跑事件内用例。

**依赖与风险**：无新依赖。风险是聚类过粗或过细，规则先用「接口 + 错误消息前缀」，后续可调。

### T2 异步轮询断言

**现状缺口**：断言全部同步，请求返回即刻判定。渠道类业务大量异步（下单后状态从「处理中」变「成功」、回调后落库），当前只能靠 sleep 或无法覆盖。

**方案要点**：
- 新断言类型 `eventually`：`{type: 'eventually', poll: {maxSeconds, intervalSeconds, settleSeconds}, assertions: [...]}`，在窗口内按间隔重复请求（或复用最后一次请求的响应）直到子断言全部通过或超时。
- 执行器在 `runner.py` 内实现轮询循环；超时按最后一次实际响应产出失败摘要（人话化逻辑复用）。
- 校验器约束：`eventually` 内嵌套断言复用现有算子；`maxSeconds` 上限（如 300s）防止占用执行线程。
- 用例编辑器断言构建器加「轮询断言」入口；断言建议不主动生成 `eventually`（由作者显式添加）。
- 门禁与套件的 `waitSeconds` 需考虑轮询用例拉长执行时间，文档说明。

**验收标准**：内置演示接口加一个异步端点（创建后延迟数秒变为终态），`eventually` 用例在窗口内通过；超时用例的失败摘要含最后一次实际值。

**依赖与风险**：执行线程占用时间变长，需限制并发下的总轮询时长。

### T3 前置造数 / 后置清理

**现状缺口**：数据驱动只是入参变量。用例强依赖库里恰好有测试数据，换环境就挂，用例不可移植。

**方案要点**：
- 用例/场景级 `setup` / `teardown` 步骤：各自是一组 API 请求（复用 `RequestInput`），`setup` 失败则该结果标 `blocked`（错误文案「前置造数失败」），不判业务失败。
- `setup` 步骤支持 `extract`，提取的变量（如新建单号）注入主请求与 `teardown`，打通「造单 → 用单号测 → 删单」闭环。
- 套件级 `setup`/`teardown`（全局一次）后续版本再加，先做用例/场景级。
- 快照语义：run 快照里带 setup/teardown 原文，重跑与门禁行为一致。
- 编辑器在「执行配置」下新增「前置造数 / 后置清理」折叠区，复用请求编辑控件。

**验收标准**：示例项目加一条带前置造数的用例（先 POST 建单、主请求查该单、teardown 删单），跨两次执行均通过；setup 失败时结果为 blocked 且主请求未发起。

**依赖与风险**：与场景步骤的 `variables/extract` 机制对齐，注意变量作用域（setup → 主请求 → teardown 单向传递）。

### T4 契约级 schema 断言

**现状缺口**：断言逐字段维护成本高且容易漏。逐字段写 10 条断言不如直接按 OpenAPI 响应 schema 整体校验一条。

**方案要点**：
- 新断言类型 `schema`：`{type: 'schema', docId?, operationKey?}` 或内嵌 JSON Schema；执行时按响应体整体校验必填 / 类型 / 枚举 / 额外字段策略。
- 执行器内置轻量 JSON Schema 校验（支持 type/required/properties/enum/minimum 等核心子集），不引重型依赖。
- 与 OpenAPI 导入打通：导入文档已落库 `operations` 索引，编辑器选「契约断言」时按能力/接口下拉选择，自动带出响应 schema。
- 与断言建议 2.0 衔接：schema 断言与逐字段建议互斥提示（已有 schema 断言时不再堆逐字段建议）。
- 失败摘要逐条列出违反点（哪个字段、期望什么类型、实际是什么），纳入人话化。

**验收标准**：对内置演示接口的响应加 schema 断言通过；构造缺字段 / 类型错的响应用例失败且摘要列出全部违反点。

**依赖与风险**：schema 子集覆盖不全时降级为「按已知关键字段校验」并告警，不静默通过。

## 第二梯队

| 编号 | 能力 | 说明 | 关键接点 |
|---|---|---|---|
| T5 | 报告推送订阅 | 套件执行终态后把结论（含失败摘要、复现命令、门禁链接）推送到 Webhook / 邮件 | 复用缺陷单通道的推送与回执框架；套件 `schedule` 加通知配置 |
| T6 | 数据库 / 下游断言 | API 调完查库验证落库结果（只读连接，SELECT 白名单） | 新断言类型 `sql`；连接配置放环境 secrets（脱敏复用 `_redact`） |
| T7 | 用例变更历史 | 记录谁在何时改了什么字段，断言放松可追溯 | 通用 PUT 路径旁挂 `caseRevisions` 记录；UI 用例详情加「变更历史」 |
| T8 | 断言强度评分 | 只断言 status=200 的用例标记「断言过弱」，纳入校准优先级 | 复用 `case_executable` / 骨架标签体系；attention 接口加一类待办 |
| T9 | 需求 / 单据关联 | 用例关联需求或单据号，产出改动覆盖矩阵供验收使用 | 用例加 `requirementKey`；覆盖看板按单据号出矩阵 |

## 暂缓项

- 场景步骤内展开数据集、cron 定时策略：现有线性步骤与固定间隔覆盖主要场景。
- 分布式执行 / 多 worker：当前数据量单 worker 够用，出现排队瓶颈再上。
- 视觉回归、性能基准：与回归平台定位不同，不混入。

## 取舍

只做三件事的话选 T1 失败聚类归因、T2 异步轮询断言、T3 前置造数：分别解决「失败多了看不过来」「异步业务测不了」「换环境就挂」，是平台从能用走到离不开的分界线。T4 schema 断言随后，进一步降低断言维护成本。
