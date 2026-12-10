# RegressRadar · 回归测试工作台

以「能力」为枢纽的回归测试平台：系统 → 域 → 能力 → 分支用例建模，场景是能力的有序组合；代码变更经影响分析推荐回归范围，真实执行（HTTP / Postman-Newman / Chromium）后按能力聚合报告。

## 先读这里：两种部署形态，数据互不相通

| 形态 | 入口 | 启动方式 | 存储 | 执行器 | 适用 |
|---|---|---|---|---|---|
| 本地开发 | `http://127.0.0.1:8765` | `bash scripts/dev.sh` | SQLite `.data/radar.db` | 内置于 API 进程 | 开发调试、跑验收套件 |
| 独立容器（推荐日常使用） | `http://127.0.0.1:8767`（本机 `.env` 设定） | Docker Compose | PostgreSQL（`postgres_data` 卷） | 独立 worker 容器 | 日常使用，`restart: unless-stopped` 常驻 |

- **本地 dev 进程不是常驻服务**：终端/会话结束即退出，「昨天还好好的今天打不开」多半是它停了；重新 `bash scripts/dev.sh` 即可。需要开机常驻请自行配置 launchd/systemd（属系统级变更，仓库不默认安装）。
- **两套环境各自一套库**：8765 建的用例/环境/执行记录在 8767 看不到，反之亦然。请固定在一个入口工作。
- **端口以 `.env` 为准**：compose 的 `RADAR_PORT` 默认 8765，本机 `.env` 覆盖为 8767。新环境先跑 `scripts/setup.sh` 生成 `.env`，再按需改 `RADAR_PORT`（参考 `.env.example`）。
- **页头横幅常驻显示连接信息**：每个页面顶部都会标明当前是「本地工作区」还是「独立部署工作区」、存储是本地 SQLite 还是容器 PostgreSQL，以及浏览器实际访问的入口端口（本机为 8765 / 8767）；以横幅为准确认自己正在操作哪一套库。

## 快速开始

### 形态一：本地开发（8765）

```bash
bash scripts/dev.sh
# 自动完成：venv + Python 依赖 + Playwright Chromium + npm ci + 前端构建 + uvicorn
# 服务地址 http://127.0.0.1:8765（RADAR_MODE=local，worker 内置）
```

依赖：Python 3.9+、Node.js 18+（开发机为 Node 24）、Docker（仅独立形态需要）。

### 形态二：独立容器部署（standalone + PostgreSQL）

```bash
bash scripts/setup.sh                 # 生成 .env（随机数据库密码，不回显）；已有 .env 会保留
# 编辑 .env 的 RADAR_PORT（本机为 8767）
docker compose build api              # 构建镜像（前端构建 + Python 3.12 + Chromium）
docker compose up -d                  # 端口取自 .env；api + worker + db 三容器
curl http://127.0.0.1:8767/api/health # {"status":"ok","mode":"standalone","worker":false}
```

更新代码后必须 `docker compose build api` 再 `docker compose up -d`，否则容器仍是旧 bundle。

### 形态三：演示靶标与验收样例

- `scripts/demo_target.py`：独立演示靶标（默认 `127.0.0.1:8766`），提供 /health、/orders 等接口供平台真实执行；`POST /orders` 需要 `Authorization: Bearer demo-token`（环境密钥配 `token=demo-token`）。它不是平台本身，验收套件依赖它在跑。
- `scripts/seed_acceptance.py`：向工作区幂等填充带前缀的验收样例（系统/能力/用例/场景），重复运行不重复建资产。
- `examples/shop.postman_collection.json`：导入页「载入商城示例」使用的真实 Collection。

## 日常运维能力

- **接口快速测**：左侧导航「接口快速测」（`/quick`）选择一个环境，填方法、路径、请求头与请求体即可发送单次 HTTP 请求，查看 HTTP 状态、执行状态、耗时、响应头/响应体与日志；结果可「另存为用例」进入正式建模。请求头/请求体支持 `{{变量}}` 与 `{{密钥名}}`，执行时解析，界面与结果中的密钥值统一 `[REDACTED]`。
- **批量改环境地址**：环境页「批量改地址」（或 `POST /api/environments/bulk-update`）按字面量预览/替换所有环境的 `baseUrl`，先预览命中清单再应用，变更写入环境变更记录。命令行等价脚本：`scripts/migrate_baseurl.py`（默认预览 `host.docker.internal` → `127.0.0.1`，`--apply` 执行；`--force` 才允许在独立部署内改成回环地址）。
- **环境变更记录**：环境详情显示最近一次变更的操作人、时间与字段（如 `secrets.token`），可展开历史；只记录字段名，从不回显密钥值。操作人可来自请求头 `X-Radar-Actor` 或界面「本次操作人」。
- **验收残留清理**：设置页「运维与企业集成 → 验收残留清理」（或 `POST /api/maintenance/cleanup`）按系统 code 前缀识别 `scripts/verify_compose.py` 留下的验收资产，先预览将删除的清单，再执行；被真实资产或历史执行引用的对象会保留并说明原因，执行记录永不删除。
- **容器内访问宿主机**：macOS Docker Desktop 下容器内 `127.0.0.1` 指向容器自身，访问宿主机服务默认用 `host.docker.internal`。独立部署环境不要盲目把 baseUrl 改成 `127.0.0.1`；`migrate_baseurl.py` 默认只预览，且在独立部署下拒绝无 `--force` 的回环迁移。
- **工作区地址可注入，不写死宿主机别名**：`scripts/run_tradeagent_prod.py` 的执行地址优先读环境变量 `TRADEAGENT_PROD_BASE_URL`，未设置时回退到现有默认值 `http://host.docker.internal:18080`，因此现状不受影响。需要切换已有环境的 baseUrl 时，先用 `scripts/migrate_baseurl.py --from host.docker.internal --to <新地址>` 预览，确认后再加 `--apply`。**迁移前必须在容器内实测新地址能连通目标端口**，例如 `docker compose exec api python -c "import socket; socket.create_connection(('<主机>', <端口>), 3)"`；实测不通就保留默认值，只保留注入能力。

## 备份与恢复

```bash
.venv/bin/python scripts/backup.py                    # 本地 SQLite → backups/radar-<时间戳>.db
.venv/bin/python scripts/backup.py --restore <文件>   # 恢复前先停止服务
```

独立容器形态请改用 `pg_dump` / `pg_restore` 备份 compose 的 db 卷。

## 测试与验收

```bash
.venv/bin/python -m pytest -q        # 后端单测
npm --prefix web test                # 前端单测
npm --prefix web run build           # 前端构建（产物 web/dist，双形态共用同一 bundle）
```

离线/内网环境用项目内脚本创建虚拟环境，默认只从 `wheelhouse/` 安装，不访问包索引：

```bash
scripts/bootstrap_venv.sh                                  # 离线：.venv + wheelhouse
WHEELHOUSE=/opt/autotest-wheelhouse scripts/bootstrap_venv.sh
PIP_INDEX_URL=<内部镜像> scripts/bootstrap_venv.sh --download  # 联网准备 wheelhouse 后再离线安装
```

`--download-only` 只下载依赖；`--allow-sdist` 允许源码包。`wheelhouse/` 不入库，二进制 wheel 与 Python 版本/架构绑定，换平台需在目标平台重新准备。Playwright 浏览器不在 `requirements.txt` 内，离线机仍需另外准备 Chromium。

UI 验收套件在 `scripts/verify_*.py`（Playwright，隔离工作区 + 真实执行）：

- 依赖本地 8765 提供前端 bundle、8766 靶标在跑；**套件必须顺序执行**，运行期间不要改源码或重新构建。
- `scripts/verify_compose.py --url http://127.0.0.1:8767` 验证独立部署；它**不构建镜像**，更新后先 build。
- 验收证据汇总在 `artifacts/*.json` 与截图。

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