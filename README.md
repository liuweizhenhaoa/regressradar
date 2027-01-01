# RegressRadar · 回归测试工作台

以「能力」为枢纽的回归测试平台：系统 → 域 → 能力 → 分支用例建模，场景是能力的有序组合；代码变更经影响分析推荐回归范围，真实执行（HTTP / Postman-Newman / Chromium）后按能力聚合报告。

## 唯一入口：独立容器（8767）

RegressRadar 自 2026-12-10 起只保留一个维护入口：`http://127.0.0.1:8767`（Docker Compose + PostgreSQL，`restart: unless-stopped` 常驻）。**8765 的本地开发形态已弃用：不再维护、不再作为推荐入口，也不要再启动。** 相关内容仅作历史回溯保留，见「历史入口 8765（deprecated）」。

| 项 | 值 |
|---|---|
| 入口 | `http://127.0.0.1:8767`（宿主机端口由本机 `.env` 的 `RADAR_PORT` 决定） |
| 启动 | `docker compose up -d`（首次或改代码后先 `docker compose build api`） |
| 存储 | PostgreSQL（compose `postgres_data` 卷） |
| 执行器 | `api` 内置执行器（standalone 单执行者，不再单独起 worker 容器） |
| 适用 | 日常使用、验收、真实执行；数据只有这一套 |

- **只维护这一套数据**：8765 的 SQLite 库与 8767 的 PostgreSQL 互不相通，旧本地库不再同步、不再提供迁移入口。
- **端口以 `.env` 为准**：`scripts/setup.sh` 现在生成 `RADAR_PORT=8767`；compose 在未设置时也回退到 8767。容器内部监听端口仍为 8765，由 compose 映射到宿主机 8767（内部端口不是入口，不要直接访问）。
- **页头横幅常驻显示连接信息**：每个页面顶部都会标明当前是「独立部署工作区」、存储为容器 PostgreSQL，以及浏览器实际访问的入口端口；以横幅为准确认自己正在操作哪一套库。
- **本地前端热更新**：`npm --prefix web run dev` 的 `/api` 代理默认指向 `http://127.0.0.1:8767`，直接对接唯一入口即可。

## 快速开始

### 独立容器部署（唯一入口）

```bash
bash scripts/setup.sh                 # 生成 .env（随机数据库密码，不回显；默认 RADAR_PORT=8767）；已有 .env 会保留
# 如端口被占用，编辑 .env 的 RADAR_PORT
docker compose build api              # 构建镜像（前端构建 + Python 3.12 + Chromium）
docker compose up -d                  # 端口取自 .env；api + db 两容器，API 内联执行
curl http://127.0.0.1:8767/api/health # {"status":"ok","mode":"standalone","worker":true}
curl http://127.0.0.1:8767/api/version # {"version":"1.0.0","release":"2026.12.14","mode":"standalone"}
```

依赖：Docker（Compose v2）。更新代码后必须 `docker compose build api` 再 `docker compose up -d`，否则容器仍是旧 bundle。

### 演示靶标与验收样例

- `scripts/demo_target.py`：独立演示靶标（默认 `127.0.0.1:8766`），提供 /health、/orders 等接口供平台真实执行；`POST /orders` 需要 `Authorization: Bearer demo-token`（环境密钥配 `token=demo-token`）。它不是平台本身，历史验收套件依赖它在跑。
- `scripts/seed_acceptance.py`：向工作区幂等填充带前缀的验收样例（系统/能力/用例/场景），重复运行不重复建资产。**演示/验收系统默认已归档**：保留用例与运行记录，但从系统列表和选择器默认隐藏，可在系统页「显示已归档」中查看和恢复。
- `examples/shop.postman_collection.json`：导入页「载入商城示例」使用的真实 Collection。

## 日常运维能力

- **接口快速测**：左侧导航「接口快速测」（`/quick`）选择一个环境，填方法、路径、请求头与请求体即可发送单次 HTTP 请求，查看 HTTP 状态、执行状态、耗时、响应头/响应体与日志；结果可「另存为用例」进入正式建模。请求头/请求体支持 `{{变量}}` 与 `{{密钥名}}`，执行时解析，界面与结果中的密钥值统一 `[REDACTED]`。
- **批量改环境地址**：环境页「批量改地址」（或 `POST /api/environments/bulk-update`）按字面量预览/替换所有环境的 `baseUrl`，先预览命中清单再应用，变更写入环境变更记录。命令行等价脚本：`scripts/migrate_baseurl.py`（默认预览 `host.docker.internal` → `127.0.0.1`，`--apply` 执行；`--force` 才允许在独立部署内改成回环地址）。
- **切换 TradeAgent 地址**：`scripts/switch_tradeagent_baseurl.py --mode host|local` 只处理指向 `:18080` 的环境，默认预览、`--apply` 写入。`host` 使用 `host.docker.internal:18080`（Radar 在容器内，默认现状）；`local` 使用 `127.0.0.1:18080`（Radar 直接跑在宿主机），独立部署下会被拒绝，确需切换时加 `--force`。切换前先在容器内实测目标地址可达。
- **一键启动四系统**：`bash scripts/start-all.sh` 按 mock → check → TradeAgent → Radar 顺序检查健康并只启动未运行的服务，不 kill / 不重启已有进程；目录可用 `MOCK_DIR`、`CHECK_DIR`、`TRADEAGENT_DIR`、`RADAR_DIR` 覆盖，日志在 `logs/start-all/`。
- **环境变更记录**：环境详情显示最近一次变更的操作人、时间与字段（如 `secrets.token`），可展开历史；只记录字段名，从不回显密钥值。操作人可来自请求头 `X-Radar-Actor` 或界面「本次操作人」。
- **验收残留清理**：设置页「运维与企业集成 → 验收残留清理」（或 `POST /api/maintenance/cleanup`）按系统 code 前缀识别 `scripts/verify_compose.py` 留下的验收资产，先预览将删除的清单，再执行；被真实资产或历史执行引用的对象会保留并说明原因，执行记录永不删除。
- **容器内访问宿主机**：macOS Docker Desktop 下容器内 `127.0.0.1` 指向容器自身，访问宿主机服务默认用 `host.docker.internal`。独立部署环境不要盲目把 baseUrl 改成 `127.0.0.1`；`migrate_baseurl.py` 默认只预览，且在独立部署下拒绝无 `--force` 的回环迁移。
- **工作区地址可注入，不写死宿主机别名**：`scripts/run_tradeagent_prod.py` 的执行地址优先读环境变量 `TRADEAGENT_PROD_BASE_URL`，未设置时回退到现有默认值 `http://host.docker.internal:18080`，因此现状不受影响。需要切换已有环境的 baseUrl 时，先用 `scripts/migrate_baseurl.py --from host.docker.internal --to <新地址>` 预览，确认后再加 `--apply`。**迁移前必须在容器内实测新地址能连通目标端口**，例如 `docker compose exec api python -c "import socket; socket.create_connection(('<主机>', <端口>), 3)"`；实测不通就保留默认值，只保留注入能力。

## 回归分层与四系统 E2E

| 入口 | 范围 | 说明 |
|---|---|---|
| `scripts/run_smoke.sh` | 约 10 条核心交易链路 | 用例打 `smoke` 标签；标签缺失时按固定标题自动补齐。适合每次改动后的快速回归。 |
| `scripts/run_full.sh` | 当前未归档系统的全部可自动执行用例 | 排除 `MANUAL` / `UNIT` / `manual`；默认不跑场景，加 `--with-scenarios` 才加入未归档系统的场景。 |
| `scripts/e2e.sh` | mock 核心规则 → TradeAgent 下单/支付/退款 → check 对账 → Radar smoke | 失败即停，输出步骤、单号、批次号、check run ID 与 Radar run ID。 |

三个入口都支持 `--batch`（默认 `E2E-{env}-{yyyyMMdd}-{HHMMSS}`）、`--url`、`--dry-run` 等参数；
批次号规范见 [docs/batch-numbering.md](docs/batch-numbering.md)，统一结论报告模板见
[docs/e2e-report-template.md](docs/e2e-report-template.md)。

`--batch` 不只记录在运行上：执行器会为每个用例请求注入 `X-Trade-Batch: <batch>`（HTTP、Postman-Newman、浏览器一致），
用例模板也可用 `{{run.batchNo}}` 引用；运行详情中的请求头就是本次实际发出的头。
`run_smoke.sh` 在真实执行前会自动运行 `scripts/provision_tradeagent_data.py` 造一套新锚点
（新订单/支付/退款/回调签名），因此可连续重复执行；需要复用既有数据时加 `--no-provision`。

```bash
scripts/run_smoke.sh --dry-run              # 只列出将执行的用例，不创建运行
scripts/run_smoke.sh                        # 创建运行并等待结束；失败时退出码非 0
scripts/run_full.sh --with-scenarios
scripts/e2e.sh --batch E2E-local-20261211-001
```

运行详情固定展示**批次号、运行 ID 和每个结果的用例 ID**；批次号缺失时显示「未指定」。
断言结果在保留 `name` / `passed` / `error` 的同时提供结构化的
`expected` / `actual` / `message`，界面直接展示期望值、实际值与失败说明。

带 `断言待校验` 标签的骨架用例会标注「骨架用例 · 不作为验收依据」，默认从验收通过率中排除；
原始执行统计仍照常展示。用例详情提供「校准断言」入口，校准后移除该标签（或显式设置
`acceptanceBasis: true`）即可纳入验收。

## 执行与断言进阶能力

- **失败归因**：运行详情侧栏「失败归因」面板把一批失败按「接口 + 消息特征」收敛为少数事件；连接超时 / DNS / 5xx 等判定为「疑似环境」（环境类失败不计入用例稳定性翻转），每个事件支持一键只重跑该事件内的用例。
- **异步轮询断言**：断言类型「轮询断言」（`eventually`）在时间窗内按间隔重发请求，直到子断言全部通过或超时（超时按最后一次实际响应给出失败摘要）。适合下单后状态从「处理中」变「终态」的异步链路；最长窗口 300 秒。
- **前置造数 / 后置清理**：用例级 `setup`/`teardown` API 步骤，前置提取的变量（如新建单号）供主请求与后置清理引用；前置失败该结果标阻塞（主请求不发起），后置失败只记日志不影响结论。示例项目的「前置造数 · 查单 · 后置清理」用例即此闭环。
- **契约断言**：断言类型「契约断言」（`schema`）把整个响应体按 JSON Schema 校验（必填 / 类型 / 枚举 / 边界等核心子集），失败逐条列出违反点；也可在保存时从已导入的 OpenAPI 文档按接口解析响应 schema。
- **数据库断言**：断言类型「数据库断言」（`sql`）在接口请求后执行只读 `SELECT` 核对落库结果；连接写在环境密钥 `db.<连接名>`（支持服务数据目录内 SQLite 与 PostgreSQL），禁止写语句、多语句与注释，结果按列名或列序号与期望值比较。
- **报告推送订阅**：工作区设置里配置 Webhook 或邮件订阅，套件执行终态后自动推送结论、失败摘要、复现命令与门禁链接；未启用 SMTP 时邮件报告保存到本地投递记录，可查看正文，推送失败只记回执。套件编辑弹窗可直接勾选绑定订阅。
- **变更历史与断言强度**：用例每次保存记录字段级变更与操作人，断言放松会高亮并列出原因；用例库提示「断言过弱」（仅状态码 / 响应内容校验不足），纳入校准优先级。
- **需求 / 单据覆盖矩阵**：用例填「需求 / 单据号」后，覆盖看板按单据号汇总用例数、通过 / 失败 / 未执行与已执行覆盖率，可展开明细。

## 备份与恢复

唯一入口的数据在 compose 的 PostgreSQL 卷中，请用 `pg_dump` / `pg_restore` 备份与恢复：

```bash
docker compose exec -T db pg_dump -U radar -d radar -Fc > backups/radar-$(date +%Y%m%d-%H%M%S).dump
# 恢复前先停止 api
docker compose exec -T db pg_restore -U radar -d radar --clean --if-exists < backups/radar-<时间戳>.dump
```

`scripts/backup.py` 只服务已弃用的本地 SQLite 入口，不再作为日常备份方式。

定期演练备份可恢复性：`bash scripts/backup_drill.sh`（导出当前库到临时文件 → 恢复到临时库 → 对比各资产与任务数量 → 清理临时库，不触碰业务库；加 `--keep-dump` 保留导出文件）。自监控摘要：`curl http://127.0.0.1:8767/api/selfcheck`。

## 测试与验收

```bash
.venv/bin/python -m pytest -q        # 后端单测
npm --prefix web test                # 前端单测
npm --prefix web run build           # 前端构建（产物 web/dist，唯一部署使用）
scripts/run_smoke.sh                 # 可选：真实执行 smoke 核心链路（依赖 18080 / 8767）
scripts/e2e.sh                       # 可选：四系统联调链路
```

离线/内网环境用项目内脚本创建虚拟环境，默认只从 `wheelhouse/` 安装，不访问包索引：

```bash
scripts/bootstrap_venv.sh                                  # 离线：.venv + wheelhouse
WHEELHOUSE=/opt/autotest-wheelhouse scripts/bootstrap_venv.sh
PIP_INDEX_URL=<内部镜像> scripts/bootstrap_venv.sh --download  # 联网准备 wheelhouse 后再离线安装
```

`--download-only` 只下载依赖；`--allow-sdist` 允许源码包。`wheelhouse/` 不入库，二进制 wheel 与 Python 版本/架构绑定，换平台需在目标平台重新准备。Playwright 浏览器不在 `requirements.txt` 内，离线机仍需另外准备 Chromium。

UI 验收套件在 `scripts/verify_*.py`（Playwright，隔离工作区 + 真实执行）：

- **当前部署验证**：`scripts/verify_compose.py --url http://127.0.0.1:8767` 验证独立部署；它**不构建镜像**，更新后先 build。
- 其余 `scripts/verify_*.py`、`persona_*` 等脚本默认已统一指向 `127.0.0.1:8767`；仍保留 8765 的只有可回溯的历史 `build_*` 证据脚本与 `scripts/dev.sh` 的弃用闸门。需要临时改目标时显式传 `--url`。
- **套件必须顺序执行**，运行期间不要改源码或重新构建。
- 验收证据汇总在 `artifacts/*.json` 与截图。

## 历史入口 8765（deprecated）

以下内容保留仅为可回溯，**不再维护、不再推荐、不要启动**：

- `bash scripts/dev.sh`：原本地开发入口（SQLite + 内置 worker）。脚本现已加入弃用闸门，直接运行会退出；只有显式设置 `RADAR_ALLOW_LEGACY_8765=1` 才允许复现历史环境。
- `backend/config.py` 的默认端口 `8765`：仅服务历史本地模式和容器内部监听；宿主机入口由 compose 映射到 8767，不要用 8765 访问。
- `web/vite.config.ts` 的旧代理目标：已改为默认指向 8767。
- `scripts/setup.sh`、`compose.yaml`、`.env.example` 的旧默认端口：已从 8765 改为 8767；已有 `.env` 中的历史值保持不变，不被覆写。

## 安全边界

- **默认无鉴权，仅限本机使用**：仓库不内置登录、会话和角色权限，任何能访问 API 端口的客户端都可以读写工作区。local 模式只绑定回环，standalone 也只映射到 `127.0.0.1`，所以默认仅适合本机单人使用。**在共享给他人、接入局域网/内网、或放到反向代理之后以前，必须先接入 `backend/enterprise.py` 的 `authenticate` / `authorize` / `audit` 钩子**，否则等于无条件开放全部用例、环境变量与真实执行能力。
- 仅回环暴露：local 模式强制 loopback；standalone 端口绑定 `127.0.0.1`，`RADAR_ALLOWED_HOSTS` 只接受显式主机名/IP 白名单（不接受 URL、端口、通配符）。
- 密钥写后不可读：环境 secrets 与 AI API Key 只写不回显，界面与报告一律 `[REDACTED]`（执行时仍用原值）。
- 登录、角色权限、操作审计不自建，仅由 `backend/enterprise.py` 适配钩子预留，待接入公司权限体系。
- 执行器会真实发送请求并执行 Postman 脚本：只导入可信 Collection，环境 baseUrl 不要指向生产系统。

## 目录速览

| 目录 | 内容 |
|---|---|
| `backend/` | FastAPI API、加密存储、执行器（HTTP/Newman/Chromium）、影响分析、报告 |
| `web/` | React 19 + Vite 前端（浅色默认、深色可切换） |
| `scripts/` | 启动/部署/备份/演示靶标/验收套件与证据构建 |
| `tests/` | 后端 pytest 单测 |
| `examples/` | 示例 Postman Collection |
| `artifacts/` | 验收证据 JSON 与截图 |