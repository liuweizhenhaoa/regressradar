# RegressRadar 交接说明

更新：2026-12-30

## 唯一入口

**唯一入口：`http://127.0.0.1:8767`。8765 不再维护，也不再启动。**

- 运行形态：Docker Compose（`api` + `db`），PostgreSQL 持久化，`restart: unless-stopped`；回归由 `api` 内联执行（standalone 单执行者），不再运行独立 worker 容器。
- 启停：`docker compose up -d` / `docker compose down`；改代码后 `docker compose build api && docker compose up -d`。
- 数据：只有 8767 的 PostgreSQL 一套；历史 8765 SQLite 库不再同步、不再迁移。
- 健康检查：`curl http://127.0.0.1:8767/api/health` → `{"status":"ok","mode":"standalone","worker":true}`。
- 版本检查：`curl http://127.0.0.1:8767/api/version` → `{"version":"1.0.0","release":"2026.12.14","mode":"standalone"}`；首页同时显示「已从 8765 迁移」提示。
- 端口：宿主机端口取自 `.env` 的 `RADAR_PORT`（当前 8767）；容器内部仍监听 8765，由 compose 映射，内部端口不是对外入口。

### 8765 的历史状态

- `scripts/dev.sh` 已加弃用闸门：默认直接退出，仅当显式设置 `RADAR_ALLOW_LEGACY_8765=1` 时才允许复现旧本地环境。
- `scripts/setup.sh`、`compose.yaml`、`.env.example` 的新默认端口已改为 8767；已有 `.env` 不被覆写。
- `scripts/verify_*.py`、`persona_*` 等脚本默认已统一指向 8767；只有历史 `build_*` 证据脚本与 `scripts/dev.sh` 的弃用闸门仍保留 8765。对当前部署验证也可用 `scripts/verify_compose.py --url http://127.0.0.1:8767`。
- 可回溯说明集中在 README「历史入口 8765（deprecated）」。
- 宿主机上如仍有旧 `uvicorn ... --port 8765` 进程，应停止；对外只保留 8767 一个入口。

## 工作区数据约定

- 演示/验收系统（`验收 · 身份服务`、`验收 · 订单服务`、`验收 · 支付服务`）已通过系统 `archived=true` **归档而非删除**：
  - 保留其域、能力、用例、场景与全部历史运行记录，不清库；
  - 系统页默认只显示在用系统，点「显示已归档」可查看并「恢复」；
  - 各页面的系统选择器默认排除已归档系统。
- 归档是数据标记，不改 schema 版本，也不影响用例/场景计数。

## TradeAgent 鉴权

- Radar 中 TradeAgent 导入环境（`TradeAgent 交易服务 · 导入环境`）已保存密钥 `agentToken`；值取自 TradeAgent 本机 `dev` 配置（`src/main/resources/application-dev.yml` 的 `trade.agent.access-token`，对应容器 `SPRING_PROFILES_ACTIVE=dev`）。**不在文档中记录明文，也不要在接口/报告里回显。**
- 需要鉴权的 Agent / Trace 用例统一使用请求头 `X-Agent-Auth: {{agentToken}}`；界面、接口与报告只显示 `[REDACTED]`，执行时解析原值。
- 缺少鉴权头的负向用例保持无该请求头，用于验证 401 分支。

### 链路追踪用例断言口径

- 鉴权优先：缺少 `X-Agent-Auth` 时固定为 HTTP 401 / code 40100，与追踪开关无关。
- 鉴权通过后，`TradeAgent` 检查 `trade.trace.enabled`；本机容器追踪关闭，`GET /api/trace` 与 `GET /api/trace/{traceId}` 均返回 HTTP 503 / code 50301 / message `链路追踪未启用`。
- 因此正常请求与 404 探测变体在本机都断言 503/50301，而不是 200；只有开启追踪后，正常请求才会返回 200，未知 traceId 才会进入 404/40401 分支。
- 若后续为容器开启追踪，需把这几条断言语义切回 200 或 404，并重新执行一次基线。
- 执行器已支持契约漂移诊断（2026-12-22）：失败且命中双契约切换时，运行结果带 `contractHint` 中文提示并在运行详情展示——追踪未开启时说明降级契约与开启方式（需重建容器）；追踪已开启而断言仍是 503/50301 时，指引用「按最近执行建议断言」一键切回业务断言（带 run 来源），人工核对后保存。提示不改变断言语义与执行结果。


## 回归执行约定

- 运行批次号会注入每个请求头 `X-Trade-Batch`，并作为 `{{run.batchNo}}` 模板变量可用；运行详情记录实际请求头。同一用例换批次执行会产生新的支付单号，不做幂等回放。
- `scripts/run_smoke.sh` 真实执行前自动调用 `scripts/provision_tradeagent_data.py` 造新订单/支付/退款/回调锚点，可连续重复跑；复用既有数据时加 `--no-provision`。
- 带 `断言待校验` 标签的骨架用例默认不计入验收通过率，界面/报告标注「不作为验收依据」；校准断言后移除标签即可纳入。原始执行统计不受影响。
- 用例库校准状态一键可见可筛（2026-12-30）：工具栏新增「校准状态」下拉（待校准（骨架）/ 已校准（计入验收））与一键「只看待校准（N）」按钮，筛选写入 URL `calibration=pending|ready`，刷新可还原；列表概览与右栏常驻「待校准」计数，选中骨架用例时右栏给「骨架用例 · 不计入验收」警告并可一键「校准断言」打开编辑器；筛选无命中时空态按校准状态给专属指引。纯前端改动，不改 API 契约与验收统计口径。隔离验收：`scripts/verify_calibration_ui.py`。
- 骨架用例批量校准闭环（2026-12-30）：校准计数行新增「批量校准（N）」次级按钮（N=当前筛选内骨架用例数），弹窗按每条用例最近一次带响应的执行并发 3 拉取只读断言建议，逐条展示状态码/业务码/断言明细与来源任务；有建议默认勾选、可单项取消，无带响应执行的用例禁用并提示「先跑一轮再来校准」。确认后逐条 PUT 写回：断言替换为带 `run:<runId>` 来源标记的建议、只摘「断言待校验」等骨架标签（其余标签与字段原样，密钥掩码由后端还原），失败逐条常驻可读。撤销持久化（2026-12-30 第 5 轮）：应用成功后把 before/after 快照（断言/标签）、来源 run、操作人落库为校准记录（`calibrationBatches` kind，通用 records 表，无迁移）；用例库常驻「最近批量校准：N 条用例 · 相对时间 · 操作人」横幅并可展开明细，刷新页面后撤销入口仍在。边界：只允许撤销最近一次（更早记录仅供查看，撤销返回 409）、同一批不能重复撤销（409）、保留最近 20 条（创建时按 createdAt 裁剪）；撤销逐条冲突检测——用例已删或校准后断言/标签被改过则跳过不覆盖他人改动，逐条给出原因；恢复只动断言与标签，密钥与其余字段原样。记录落库失败不否定已应用的校准，但页面常驻警示刷新后无法一键撤销。端点：`POST/GET /api/calibration-batches`、`GET /api/calibration-batches/latest`、`POST /api/calibration-batches/{id}/undo`。契约测试：`tests/test_batch_calibration_contract.py`、`tests/test_calibration_batch_undo.py`；隔离验收：`scripts/verify_batch_calibration_ui.py`、`scripts/verify_calibration_undo_persistence_ui.py`。
- 执行失败项契约漂移分流（2026-12-30）：运行详情在「执行结果」前新增「失败分流 · N」面板（任务结束且有失败/错误/阻塞时出现），按叶子结果把失败分成三组默认收起的折叠区——契约漂移（failed 且带 `contractHint`，疑似上游契约变更）、业务断言失败（failed 无诊断）、执行异常（error/blocked）；场景按叶子步骤分流不重复计父行。漂移组明示「不是业务回归」，给「复跑漂移项」（复用快速执行弹窗，只圈选漂移用例、场景步骤按用例单独复跑，任务名带「漂移复跑」）与「去用例库校准」入口；业务组按真实回归排查，异常组引导核对环境与查看运行日志；逐项「定位结果」直达执行结果行（含场景步骤展开）。全部次级按钮，不改页面唯一主按钮；纯前端只读归类，不改执行语义、API 契约与验收口径。隔离验收：`scripts/verify_failure_triage_ui.py`。
- 运行详情提供「回归差异」折叠区：`GET /api/runs/{id}/diff` 自动对比最近一次更早的已完成执行（可用 `?against=<runId>` 指定基线），按用例给出新增失败/恢复通过/持续失败/新增/移除；场景步骤按用例展开，跳过与取消不参与迁移分类，错误文本先脱敏。断言级扩展（2026-12-29）：配对用例条目带 `assertionChanges`（flipped/added/removed，按「断言名+期望值」配对，含基线/目标通过态与失败消息），界面在每条迁移行下默认收起的「断言变化 n」折叠区展开明细；新增/移除用例条目该字段为空数组。
- 用例稳定性（2026-12-23）：`GET /api/cases/stability?limit=N`（默认 10，钳制 2–50）按最近 N 次已完成执行聚合每条用例的通过率、通过/失败翻转次数与最近状态序列；flips≥2 标记 flaky（单次通过→失败视为新增回归而非 flaky）。用例页列表行对 flaky 用例显示「不稳定 · 失败先复跑」标签，详情侧栏「执行稳定性」面板给出摘要与状态序列；只读统计，不改数据。时间窗扩展（2026-12-30）：可选 `days=N`（钳制 1–365）改为按时间窗聚合窗口内**全部**已完成执行（忽略 limit），窗口按 finishedAt（缺失退回 createdAt）与当前 UTC 时间比较；响应带 `windowDays` 不带 `limit`，不带 days 时契约不变。侧栏「统计窗口」可选 最近 10 次 / 近 7 天 / 近 30 天，列表 flaky 标签跟随所选窗口；窗口内无已完成执行时给出明确提示，把「当下稳不稳」与历史翻转分开。契约漂移降权（2026-12-30）：翻转的失败侧带 `contractHint`（执行器诊断为环境契约切换，如链路追踪开关双契约）时，该次翻转计入 `contractFlips` 而不计入 `flips`/flaky——环境契约切换不是业务反复横跳；通过率、执行次数与 recent 等原始统计不受影响，无降权时响应不带 `contractFlips`（契约保持原样），limit 与 days 双模式同口径。侧栏摘要与 flaky 标签悬停说明会单独解释降权次数。隔离验收：`scripts/verify_stability_drift_ui.py`。重试通过口径打通（2027-01-01，G4-4）：结果 `flaky=True`（执行内失败后重试通过，worker 标记）计为 `retryPasses` 写入稳定性摘要，`flaky = flips>=2 或 retryPasses>0`——跨执行翻转看不见「一次执行内先败后过」，两套口径统一；为 0 时响应不带 `retryPasses`（契约保持原样），limit/days 双模式同口径，场景步骤按用例去重后同样计入。UI：用例列表 flaky 标签与侧栏摘要解释重试通过来源；覆盖看板不稳定榜纳入「仅执行 1 次但重试才通过」的用例，排序按 flips+retryPasses 合计，行内单列重试通过次数。测试 `tests/test_case_stability.py`（+7）。
- 环境连通性一键测试（2026-12-29）：`POST /api/environments/{id}/probe` 只读 GET 探测 baseUrl（5 秒超时，不发送任何密钥/鉴权头与业务数据）；任何 HTTP 响应（含 401/404/5xx）判为可达，连接失败/超时判不可达并给中文排查指引（standalone 下 localhost 地址额外提示改用 host.docker.internal）。摘要持久化到环境记录 `probe` 字段（ok/status/latencyMs/at），编辑环境时 baseUrl 未变保留、变了即失效；不写变更日志。环境详情「常用动作」提供「测试连接」按钮，概要徽标与 Base URL 面板回显结果。可选 body `{"baseUrl": ...}` 覆盖探测目标（非法 URL 返回 422），响应带 `baseUrl` 标明实际探测地址；覆盖时只探测、不持久化摘要。
- 执行前自动连通性预检（2026-12-29）：回归向导第 3 步与快速执行弹窗在选中带基础地址的环境时自动调用上述 probe 端点（只读、不改执行语义）；预检通过回显 HTTP 状态与耗时，不可达时给出原因与「重新预检」，且必须勾选「我已知晓环境不可达，仍要创建执行」才放行提交；探测中禁止提交防抢跑；环境无基础地址（用例用绝对 URL）跳过预检；预检请求本身失败只提示不阻断。`POST /runs` 契约不变，脚本/CLI 不受影响。
- 环境列表连通性列与批量测试（2026-12-29）：环境列表新增「连通性」列，按持久化 probe 摘要显示 可达·HTTP n / 不可达 / 未测试 / 无基础地址 / 探测中… 五态（悬停看摘要与时间）；工具栏「测试全部连通性」按当前筛选并发 3 逐个调用 probe 端点（无基础地址的环境跳过），逐行回显并汇总通知 可达/不可达/请求失败 计数；纯前端编排，不新增后端端点。
- 重试失败项的快照感知预检（2026-12-29）：Runs 详情「按原快照重试失败项」确认弹窗自动对**原任务快照地址**预检（probe 端点带 `{"baseUrl"}` 覆盖，只探测不写环境摘要）；不可达须勾选知晓风险才放行重试，探测中禁止提交防抢跑；快照地址与当前环境配置不同时弹窗明示重试不使用当前配置；环境记录已删或快照无地址时跳过预检仅提示不阻断。运行详情新增 `retryEnvironment.baseUrl` 最小投影供预检取原地址（快照子树仍不对外）。`POST /runs/{id}/retry` 契约不变。

## 验证基线

```bash
.venv/bin/python -m pytest -q
npm --prefix web test
npm --prefix web run build
curl http://127.0.0.1:8767/api/health
```

计数基线：系统 4（在用 1 + 归档 3）、用例 100（其中 TradeAgent 常规回归 76 条、N2 支付异常 4 条）、场景 15。归档/密钥操作不得改变用例与场景计数。

## 2026-12-31 产品视角迭代（用例资产 / 执行闭环 / 集成体验 / 地基）

- 用例来源与断言（第 1 批，已部署）：断言建议 2.0（按 OpenAPI 声明 + 最近响应样本给必填/类型/枚举/边界建议，新增 `exists/type/in/gte/lte/matches` 等算子与 `ne`）、批量校准建议逐条理由、校准记录回看弹窗（`GET /api/calibration-batches`）、失败摘要人话化 + 一键复现命令（`bin/radarctl run --case ... --env ... --batch REPRO-...`）、失败样本存为用例草稿（`POST /api/cases/drafts/from-failure`）、用例责任人（`owner`）、过期待校准提醒（`GET /api/cases/attention?staleDays=14`）、覆盖看板质量趋势与不稳定用例榜（`GET /api/metrics/trends`）。初始验收：`scripts/verify_iteration_ui.py`（10 探针）。
- 接口覆盖缺口（第 2 批）：`backend/gaps.py` 纯规划；`GET /api/coverage/gaps?systemId=` 返回六类缺口（至今无用例 / 仅手工不可执行 / 仅骨架待校准 / 从未执行 / 最近未通过 / 已覆盖）与能力缺口；覆盖看板新增「接口覆盖缺口」面板与「能力缺口」折叠区。导入 OpenAPI 时 `openapiDocs` 落库 `operations` 索引供对照。
- PR 合并门禁（第 2 批）：`backend/gate.py` 纯规划；`POST /api/ci/gate` 支持 `changedFiles`（调用端算好，compose 容器无需 git）或 `repoPath/baseRef/headRef` 由服务端 `git diff`；`match_modules` 按能力 `paths` 命中并带下游依赖闭包，自动选唯一匹配环境，`parallel/retries/failFast/waitSeconds/dryRun`；`GET /api/ci/gates` 保留最近门禁记录。CLI：`bin/radarctl gate ...`（`--json` 为全局参数须写在子命令前）；文档 `docs/ci-gate.md`（含门禁分层 L1 观察 / L2 PR 阻断 / L3 发布前全量回归）、示例 `examples/ci/pr-gate-github-actions.yml`。门禁历史页（2027-01-01，G3-4/G6-3）：前端路由 `/ci/gate`（侧栏「验证工作」组「门禁记录」），只读消费 `GET /api/ci/gates?limit=100`——倒序列表（提交范围/结论徽标/受影响用例数/执行结果摘要/时间），关键词与结论筛选，行点击右侧详情（结论原因、命中能力与下游、受影响与已隔离用例、变更文件、执行详情入口）；报告推送「门禁页面」链接落到本页不再 404。页面不发起门禁，发起仍走 CI/CLI。发布前全量卡点（2027-01-01，G6-4）：`CiGateInput.scope: 'change'|'release'`（默认 change，旧记录无 scope 前端按 change 处理）+ 可选 `systemId` 收敛单系统；release 跳过变更来源校验，`backend/gate.py` 的 `plan_release_gate(cases, systems, system_id=None)` 纯函数圈定在用系统可执行用例（隔离单独回报），响应/记录带 `scope`、`range='发布全量 · 全部在用系统|<系统名>'`、`changedFiles/matchedModules=[]`；空范围 `reason=no-executable-cases` 未执行即放行（提示补齐自动化用例）、全部隔离 `quarantined-only`；默认名「发布卡点 · 全量回归」、批次 `REL-` 前缀（change 仍 `CI-`）、判定消息用「全量用例」措辞；CLI `bin/radarctl release-gate`（`--system/--env/--parallel/--retries/--fail-fast/--dry-run/--no-wait/--wait-seconds` 默认 300/`--name/--batch`，无需 repo/base，退出码同 gate：pass/planned→0 fail→1 其他→2）；门禁记录页增类型列（PR 变更/发布全量 tag）与类型筛选，release 详情隐藏命中能力与变更文件 Panel、用例清单标题「全量用例」；`domain.ts` 的 `gateScope/gateScopeLabel` + `gateReasonLabels['no-executable-cases']`；`docs/ci-gate.md` L3 行改为 release-gate 真卡点。测试：`tests/test_ci_gate.py` 12 项（含纯函数 scope/quarantine、dry-run+history+guards、真实执行器 pass/fail 判定、CLI payload 与退出码）、隔离 UX 36 项（含 release 记录展示/筛选/详情口径）。
- 失败一键建缺陷单（第 2 批）：`backend/defects.py`；`GET/PUT /api/defects/channel` 配置 Jira / 禅道 / Webhook 推送通道（令牌只回 `hasToken`，更新留空沿用、空串清除）；`POST /api/defects` 仅允许失败/错误/阻塞结果，预填人话摘要与复现命令，配置并启用通道则推送并回执外部单号（`x-issue-key` 响应头或 body key/issueKey/bugID/id 等）；`POST /api/defects/{id}/retry-push` 重推；`GET /api/defects?runId=`。UI：运行详情业务组每行「建缺陷单」按钮 + 弹窗 + 行内回执（`web/src/DefectDialog.tsx`）；工作区设置「缺陷单推送通道」表单（`web/src/DefectChannelSettings.tsx`）。验收：`scripts/verify_iteration2_ui.py`（7 探针）。
- 测试套件（第 3 批）：新增实体 `suites`（`SuiteInput`，用途 `smoke/regression/patrol`，用例/场景/环境/并行/重试/失败即停/定时 `schedule{enabled,intervalMinutes}`），通用 CRUD `/api/suites*`，`POST /api/suites/{id}/run` 按套件创建一次执行（快照语义与普通回归一致，执行记录带 `suiteId`，名称默认「冒烟集 · 套件名」等）；定时巡检由 `backend/suites.py` 的 `due_suites/trigger_due` 驱动，`backend/worker.py` 每 5 秒 `sweep_patrol` 扫描到期套件自动建执行并写 `patrol{lastTriggeredAt,lastRunId,lastError}`，触发失败按间隔等待并记录 `lastError`，编辑套件保留巡检痕迹；用例/场景被套件引用时拒绝删除（409）。动态筛选集（2027-01-01，G3-1）：`SuiteInput.selection{enabled,tags,owner,priorities,moduleIds}`，按标签（任一命中 OR）/责任人（精确）/优先级/能力模块圈定用例，各维度取交集，系统范围沿用套件 systemId；`backend/suites.py` 的 `selection_active/match_selection/resolve_selection` 为纯函数，`build_suite_run` 每次执行（手动与定时巡检共用）实时解析并与固定勾选取并集去重后落快照，新增符合条件的用例自动纳入、历史执行不受影响；开启但零条件 422、保存时零命中且无固定内容 400、运行期零命中 400（中文原因）、筛选模块必须属于所选系统、被启用筛选引用的模块拒删（409，关闭筛选后可删）；纯规则套件可不勾选任何用例。前端编辑器「动态筛选集」区块（标签/责任人/优先级/模块多选 + 实时命中预览），列表内容列显示「动态筛选 · 当前命中 N 条」与规则摘要（`domain.ts` 同口径镜像 `selectionActive/matchSelection/resolveSelection/selectionRuleText`）。UI：侧栏「测试套件」页（`web/src/Suites.tsx`）：列表/搜索/用途筛选、新建与编辑弹窗（用例与场景勾选、并行/重试/失败即停、定时开关与间隔）、立即执行跳转运行详情、二次确认删除。
- 数据驱动（第 3 批）：`CaseInput.datasets: [{label, values{变量名: 值}}]`（最多 50 组；每组至少一列、列名字母数字下划线、重复取值拒绝）；`backend/worker.py` 按组把数据集展开为多条执行结果（名称「用例标题 · 标签/第 N 组」，带 `datasetRow{index,label}`，结果不回显入参原文），每组入参作为显式变量覆盖同名环境变量；失败按组隔离，`failFast` 时后续组阻塞；未配置数据集保持单次执行。UI：用例编辑器「数据驱动 · 多组入参」入参表（每行 `标签 | 变量=值; 变量2=值2`，`formatDatasetRows/parseDatasetRows` 纯函数 + 207 项前端领域测试）。边界：回归场景步骤仍按步骤变量执行，不展开数据集。
- 录制流量生成草稿（第 3 批）：`POST /api/cases/drafts/from-traffic`（body：`systemId`、可选 `moduleId`、`text`（HAR/录制数组 JSON）或 `records`）；`backend/traffic.py` 解析 HAR `log.entries` 与 mock 录制数组，同接口（方法+路径）多条录制合并、请求地址的协议主机替换为 `{{baseUrl}}`、剔除 Authorization/Cookie/Token 等敏感头与逐跳头，断言由录制响应经 `build_suggestions` 扩展（source=`traffic`），统一打「录制流量」+「断言待校验」标签进入既有校准闭环；坏条目跳过并在 `skipped` 回报，最多 50 条。UI：导入测试资产页「mock 录制流量」类型（`web/src/TrafficImport.tsx`），上传或粘贴后预览生成草稿表与跳转用例库。
- 示例项目一键配置（第 3 批）：`POST /api/examples/demo`（`backend/examples.py`）一次创建「示例 · 商城订单」系统/域/2 能力/环境/4 用例（含数据驱动两组入参）/回归场景（创建→提取 orderId→回查）/冒烟套件，已存在（`code=demo-mall`）返回 409；环境指向内置演示接口 `GET /api/demo/orders/{id}`、`POST /api/demo/orders`（确定性无状态实现，不依赖外部服务，也不写入工作区数据）。实测示例套件对内置演示接口执行 5 条结果全部通过（`tests/test_examples.py` 起临时 uvicorn 端口验证）。UI：工作区设置「示例项目」面板与概览「准备工作」面板「一键载入示例项目」（载入后直达测试套件页）。
- 地基：`GET /api/selfcheck` 自监控摘要（数据库类型与可写、队列 queued/running/completed、定时巡检套件数与到期名单、执行器开关，并给出「未启用执行器但队列有任务」「巡检到期等待扫描」中文告警）；`scripts/backup_drill.sh` 备份恢复演练（pg_dump 当前库 → 恢复到临时库 → 对比 records 各 kind 与 jobs 数量一致 → 自动清理临时库，不触碰业务库；已在本机 8767 实测通过：7.1MB、100 用例、64 任务一致）；`docs/ci-gate.md` 补「门禁分层」。
- 测试与验收：新增 `tests/test_coverage_gaps.py`、`tests/test_ci_gate.py`、`tests/test_defects.py`、`tests/test_suites.py`、`tests/test_datasets.py`、`tests/test_examples.py`、`tests/test_traffic.py`、`tests/test_selfcheck.py`；隔离 UI 验收 `scripts/verify_iteration3_ui.py`（11 探针：套件 CRUD/执行/定时巡检痕迹/删除、用例数据集入参表、示例项目两处入口、录制流量草稿、390 窄屏无溢出）。`tests/test_asset_ux_isolated.py` 夹具补齐 `/api/defects` 与 `suites: []`。
- flaky 显式隔离（第 3 批补充）：`CaseInput.quarantined`（默认 False，普通 PUT 编辑可带）；`POST /api/cases/{id}/quarantine`（body `{quarantined: bool, note?}`）隔离写 `quarantinedAt` + 可选 `quarantineNote`，解除清空痕迹；`backend/gate.py` `plan_gate` 把命中且可执行但已隔离的用例移出 `caseIds`、单独计入 `quarantinedCaseIds`，门禁端点响应带 `quarantinedCount/quarantinedCaseIds`，全部隔离时 `reason=quarantined-only` 不创建执行直接放行，部分隔离时 pass/planned 消息附「另有 N 条已隔离（flaky）用例未纳入本次门禁」；`GET /api/cases/stability` 每项带 `quarantined`。套件与手动执行不受隔离影响。UI：覆盖看板「不稳定用例榜」行内「隔离/解除隔离」按钮与「已隔离」标记（`web/src/Coverage.tsx`），用例列表行「已隔离」标签（`web/src/Cases.tsx`）。验收 `scripts/verify_iteration3_ui.py` 12 探针；`tests/test_flaky_quarantine.py` 3 项。
- 自监控 UI（第 3 批补充）：设置页「自监控」面板（`web/src/SelfCheckPanel`，`web/src/SelfCheck.tsx`）拉取 `GET /api/selfcheck` 只读展示：模式/执行器开关/数据库类型与可读写、执行队列 queued/running/completed、定时巡检套件数与到期名单、服务端中文告警与检查时间，带手动刷新。
- 录制流量 CLI（第 3 批补充）：`bin/radarctl import-traffic --system <id> [--module <id>] (--file <har> | --text <json>)`，走 `POST /api/cases/drafts/from-traffic`；人类输出列出跳过条目与草稿明细，`--json` 为全局参数。已在 8767 实测（生成 + 跳过回报 + 缺来源用法错误 exit=2），测试草稿已清理。
- 尚未完成（留待后续）：套件层面独立的定时策略编辑（当前仅固定间隔分钟）、场景步骤内展开数据集。

## 2027-01-01 自动化测试能力迭代（第一梯队 T1–T4）

按 `docs/backlog-testing-capabilities.md` 第一梯队全部落地，部署 8767（镜像重建，health ok）：

- 失败聚类归因（T1）：`backend/attribution.py` 纯规划模块——失败按「接口 + 归一化消息特征（数字/十六进制串替换为占位符）」聚类为事件，连接超时 / DNS / 拒绝连接 / SSL / 5xx 判为疑似环境；`GET /api/runs/{id}/attribution`（未结束 409）；事件带 `rerunResultIds`，`POST /api/runs/{id}/retry` 支持 body `{resultIds}` 只重跑选中事件内的结果（非失败项 400 明确拒绝）；稳定性统计中环境类失败计入 `contractFlips` 不计入 `flips`（复用契约漂移降权，环境抖动不把用例误标 flaky）。UI：运行详情侧栏「失败归因」面板（事件列表、疑似环境标记、特征说明、事件级重跑按钮）。测试 `tests/test_attribution.py`（6 项）。
- 异步轮询断言（T2）：断言类型 `eventually`（`poll{maxSeconds≤300, intervalSeconds≤60}` + 1–20 条子断言，子断言复用现有算子且不可再嵌套轮询；仅 HTTP 执行方式，保存与执行两处校验）。`backend/runner.py` 轮询循环：时间窗内按间隔重发请求，子断言全过即停；超时按最后一次实际响应产出失败摘要（「轮询 N 秒（M 次）仍未满足：…」）；结果带 `poll{attempts,...}` 与子断言明细 `sub`。总执行预算 = 单请求超时 + 各轮询窗口之和。演示项目新增异步接口 `GET /api/demo/orders-async/{id}`（单号编码创建时间，3 秒后 PROCESSING→SUCCESS）与演示用例。测试 `tests/test_eventually.py`（4 项）。
- 前置造数 / 后置清理（T3）：用例级 `setup`/`teardown`（`SetupStepInput{request, assertions?, extract?}`，最多 10 步，仅 HTTP 执行方式）。`setup` 提取的变量单向传递（setup → 主请求 → teardown）；前置断言失败或请求无效 → 结果 `blocked`（「前置造数失败（第 N 步）：…」），主请求不发起；teardown 失败只记日志与明细，不影响用例结论；主请求的请求/响应快照保持对外展示口径。示例项目新增「前置造数 · 查单 · 后置清理」用例。测试 `tests/test_setup_teardown.py`（4 项）。
- 契约级 schema 断言（T4）：断言类型 `schema`（内嵌 JSON Schema，或 `docId + operationKey` 在保存时从 OpenAPI 导入存档解析成功响应 schema）；`backend/jsonschema_lite.py` 轻量校验子集（type/required/properties/items/enum/minimum/maximum/长度/数量/pattern/additionalProperties=false/nullable，深度与规模上限，未知关键字保存时拒绝并给出中文提示）；失败摘要逐条列出违反点（路径 + 中文原因，上限 50 条）。带契约断言的用例不再生成重复的逐字段断言建议。演示项目新增契约校验用例。测试 `tests/test_schema_assertion.py`（6 项）。
- 前端：`types.ts` 断言/结果类型扩展；用例编辑器断言类型下拉新增「轮询断言」「契约断言」（轮询窗口数字输入、类型说明、`validateCase` 客户端校验同步）与「前置造数 / 后置清理」JSON 编辑折叠区（非法 JSON 行内告警、保存落库）；运行详情失败归因面板与事件级重跑（`web/src/Runs.tsx` `AttributionPanel`）、断言明细支持轮询尝试次数 / 子断言清单 / 契约违反点、断言结果头部轮询摘要。前端域测试 207 项通过。
- 验收：`scripts/verify_iteration4_ui.py`（7 探针：轮询/契约断言结构化编辑与保存、前置后置编辑器与校验、失败归因面板业务/环境事件与特征、事件级重跑创建新任务、轮询结果摘要展示）。后端全量 pytest 686+ 通过；`tests/test_examples.py` 示例项目计数更新为 7 用例。
- 回归期修复：`runner.py` 断言循环 `actual` 未初始化导致 schema 失败摘要抛 UnboundLocalError；`_http` 重构后保留变量守卫（`_scope`）提前到任何传输发生前（安全边界测试回归）；`app.py` `safe_hints` 白名单补轮询/前置后置/契约校验文案。

## 2027-01-01 自动化测试能力迭代（第二梯队 T5–T9）

按 `docs/backlog-testing-capabilities.md` 第二梯队全部落地，部署 8767（镜像重建，health ok，worker 启用）：

- 报告推送订阅（T5）：`backend/notifications.py`，套件执行终态后由 `worker.execute_run` 触发 `dispatch_suite_notifications`，推送结论（通过/失败、失败归因事件数、失败摘要、复现命令、门禁与运行链接）。支持 Webhook（Bearer 令牌、复用缺陷单通道的超时与回执模式，`_scrub_report` 复用全局密钥脱敏）与邮件（配置 SMTP 则真实发信，未配置落 `notificationDeliveries` 本地记录，正文可在设置页查看）。订阅支持按套件绑定与触发条件（每次/仅失败/仅通过），提供 `GET/POST/PUT/DELETE /api/report-subscriptions`、`POST /api/report-subscriptions/{id}/test`、`PUT /api/report-subscriptions/smtp`。UI：设置页「报告推送订阅」面板、套件编辑弹窗订阅勾选绑定、套件列表显示绑定数量。测试 `tests/test_report_subscriptions.py`（2 项，含本地 HTTP 接收端验证 payload 与脱敏）。
- 数据库断言（T6）：`backend/sql_assertion.py`，新断言类型 `sql`，连接存环境密钥 `db.<连接名>`（支持服务 data_dir 内只读 SQLite 与 PostgreSQL，公开视图不回传密钥）；只读白名单仅允许单条 SELECT / WITH，禁止分号、注释、写关键字与危险函数，行数/列数/单元格长度/执行时长受限；按列名或列序号取首行值，复用 JSON 比较算子与中文失败摘要。示例项目新增只读 SQLite 快照 `demo.sqlite3`、`db.demo` 连接与「查询订单 · 数据库落库断言」用例。测试 `tests/test_sql_assertion.py`（3 项）。
- 用例变更历史（T7）：`backend/revisions.py`，在 `PUT /api/cases/{id}` 的 mutation_lock 内旁挂 `caseRevisions`，记录字段级 diff、操作人、时间与断言放松标记（删断言、schema 必填减少、json 操作符变弱、边界放宽、轮询窗口缩短等确定性规则）。`GET /api/cases/{id}/revisions` 按时间倒序，每用例保留最近 100 条。UI：用例详情「变更历史」面板，默认收起，断言放松高亮并列出原因。测试 `tests/test_case_revisions.py`（2 项）。
- 断言强度评分（T8）：`backend/assertion_strength.py`，空断言/仅状态码/仅状态码加耗时标 weak，含 schema/sql/eventually 或 2 条以上有效 JSON 断言标 strong；`/api/cases/attention` 新增 `weakCount` 与 `weakAssertions`（排除骨架用例，按优先级排序），用例库顶部提示「断言过弱」并列出用例名。测试 `tests/test_assertion_strength.py`（2 项）。
- 需求 / 单据关联与覆盖矩阵（T9）：`CaseInput.requirementKey`（≤200 字符），用例编辑器新增「需求 / 单据号」字段，详情与列表展示并可跳转覆盖看板；`GET /api/coverage/requirements` 按单据号汇总用例数、通过/失败/阻塞/未执行与已执行覆盖率，支持系统与单据号筛选；覆盖看板新增「需求 / 单据覆盖矩阵」面板（无能力时同样可见）。示例用例带 `REQ-DEMO-001` / `REQ-DEMO-002`。测试 `tests/test_requirement_coverage.py`（1 项）。
- 前端：`types.ts` 扩展 sql 断言、变更历史、订阅与需求矩阵类型；`domain.ts` 客户端校验与 `assertionBrief` 同步 sql，修复结构化断言连续输入时的状态竞态（`rowsRef`）；`CaseEditor.tsx` 断言类型下拉新增「数据库断言」并修好连接名 `demo` / `db.demo` 两种写法；`Runs.tsx` 断言明细展示只读 SQL 与返回行列耗时；`Coverage.tsx` 需求矩阵；`Cases.tsx` 弱断言提示与变更历史；`ReportSubscriptions.tsx` 订阅管理；`Suites.tsx` 订阅绑定。前端域测试 210 项通过。
- 验收：`scripts/verify_iteration5_ui.py`（6 探针：SQL 断言与需求号编辑保存、变更历史与断言放松、弱断言提示、需求覆盖矩阵、本地邮件订阅与投递正文、套件订阅绑定）。后端全量 pytest 703 passed；前端 210 passed、构建通过。
- 回归期修复：`sql_assertion.connection_key` 对 `db.demo` 重复加前缀导致 422；`ReportSubscriptionPanel` 新建订阅弹窗状态误用编辑对象；`Coverage.tsx` 需求矩阵被「还没有能力」分支挡住；`Coverage.tsx` 卡片 `Panel` 为 section 元素。

## 2027-01-01 夜间批次（36 项缺口清单，逐项闭环）

按 `docs/capability-gap-2027-01.md` 推进；每项完整实现 + 后端/前端测试 + 隔离验证 + 部署 8767 实测 + push 复核。已闭环：G3-4/G6-3（门禁历史页，见上文）、G4-4（重试通过口径，见上文）、G3-1（动态筛选集，见上文）、G6-4（发布前全量卡点，见上文）、G5-1/G5-5（场景/流程覆盖，见下）、G4-1（主动复跑探测，见下）。

- 场景 / 流程覆盖（G5-1，含 G5-5 步骤级汇总）：`backend/scenario_coverage.py` 纯聚合模块——`scenario_coverage(scenarios, runs, cases)` 按 finishedAt 排序聚合窗口内每次场景执行（整体结论与 worker 场景判定同口径：任一 failed/error→failed、有 blocked→blocked、全 skipped→skipped、其余含 passed+skipped 混合→passed、空步骤→failed），每场景 runs/passed/failed/blocked/skipped/lastRunAt/lastStatus/lastRunId/neverExecuted；步骤按 caseId 对齐当前场景定义（同一用例多次出现合并计数），逐步 executed/passed/failed/blocked/skipped/lastStatus，回答「场景跑过但某步从未真正执行」；已删除场景的历史不进统计，引用已删用例的步骤保留占位（标题回退 id）。`scenario_coverage_summary` 给 total/executed/verified（最近一次通过）/neverExecuted/unexecutedSteps。端点 `GET /api/coverage/scenarios?days=1..90&systemId=&environmentId=`（默认 7 天，窗口口径同 `/api/coverage`：只计 passed/failed/error 终态任务）。UI：覆盖看板新增「场景 / 流程覆盖」Panel（概览徽标、缺口优先排序：从未执行→最近失败/阻塞→有未执行步骤→其余、同级按最近执行时间倒序；行内执行计数与通过/失败/阻塞摘要、最近状态与时间、「逐步明细」折叠区逐步状态徽标与计数、未执行步骤明确标记、链接场景/用例详情）；`domain.ts` 的 `scenarioStepSummary/scenarioCoverageRows` 纯函数。测试：`tests/test_scenario_coverage.py` 3 项（纯聚合与步骤、结论优先级、端点窗口/系统/环境过滤与参数钳制）、前端域测试 +2、隔离 UX +1（面板展示/排序/逐步明细/筛选透传/加载失败恢复）。

- 主动复跑探测（G4-1）：新实体 `flakyProbes`（name/caseId/environmentId/rounds 2–20 默认 5，通用 CRUD + 引用守护：手工/骨架用例与跨系统环境 400 拒建，被探测引用的用例/环境 409 拒删）。`POST /api/flakyProbes/{id}/run` 为每轮建独立执行（retries=0、parallel=1、batchNo `PROBE-<stamp>-NN`、RunInput 新增 `probeId` 来源标记，runs 摘要投影带 probeId），立即返回；`GET /api/flakyProbes/{id}/report` 用 `backend/flaky_probe.py` 纯函数 `summarize_probe` 聚合——样本 = 一轮里的一条执行结果（数据驱动按组展开），verdict 六态：既有通过又有失败→flaky、全失败→failing（更像回归，不建议按 flaky 隔离）、无失败有阻塞→blocked、全通过→stable、有未完成轮次→pending、否则 inconclusive；passRate=passed/(passed+failed) 四位小数，附中文建议 message。判定不依赖历史翻转：同样输入重复 N 轮，一次偶发通过掩盖不了问题。CLI：`radarctl probe --case <id> [--env] [--rounds N] [--no-wait] [--wait-timeout S]` 建探测并发起、轮询报告，退出码 stable→0 / flaky|failing→1 / 其他→2；`radarctl probe-report <id>` 同口径只读。UI：覆盖看板「主动复跑探测」Panel（结论徽标 + 建议、样本摘要与通过率、逐轮明细链接执行、pending 3s 自动轮询、再跑一轮、flaky 一键隔离（带 note）/解除隔离、删除探测保留各轮执行记录）；新建弹窗只列可自动执行用例、环境按用例系统过滤（共享不限）、选用例自动填名、创建即发起；执行详情 meta 行显示「来源 复跑探测」徽标。测试：`tests/test_flaky_probe.py` 4 项（纯函数六态与数据驱动样本、实体守护与 run/report 端点、ThreadingHTTPServer 交替 200/500 实测 flaky + 隔离流、CLI 退出码）、前端域测试 +2、隔离 UX +1（面板/徽标/样本/逐轮/隔离解除/再跑/新建校验与发起/删除/加载失败恢复）。
