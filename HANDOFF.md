# RegressRadar 交接说明

更新：2026-12-10

## 唯一入口

**唯一入口：`http://127.0.0.1:8767`。8765 不再维护，也不再启动。**

- 运行形态：Docker Compose（`api` + `db`），PostgreSQL 持久化，`restart: unless-stopped`；回归由 `api` 内联执行（standalone 单执行者），不再运行独立 worker 容器。
- 启停：`docker compose up -d` / `docker compose down`；改代码后 `docker compose build api && docker compose up -d`。
- 数据：只有 8767 的 PostgreSQL 一套；历史 8765 SQLite 库不再同步、不再迁移。
- 健康检查：`curl http://127.0.0.1:8767/api/health` → `{"status":"ok","mode":"standalone","worker":true}`。
- 端口：宿主机端口取自 `.env` 的 `RADAR_PORT`（当前 8767）；容器内部仍监听 8765，由 compose 映射，内部端口不是对外入口。

### 8765 的历史状态

- `scripts/dev.sh` 已加弃用闸门：默认直接退出，仅当显式设置 `RADAR_ALLOW_LEGACY_8765=1` 时才允许复现旧本地环境。
- `scripts/setup.sh`、`compose.yaml`、`.env.example` 的新默认端口已改为 8767；已有 `.env` 不被覆写。
- `scripts/verify_*.py`、`persona_*`、`build_*` 等历史脚本仍以 8765 为默认值，仅用于旧环境复现；对当前部署验证请用 `scripts/verify_compose.py --url http://127.0.0.1:8767` 或显式传 `--url`。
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


## 验证基线

```bash
.venv/bin/python -m pytest -q
npm --prefix web test
npm --prefix web run build
curl http://127.0.0.1:8767/api/health
```

计数基线：系统 4（在用 1 + 归档 3）、用例 100（其中 TradeAgent 常规回归 76 条、N2 支付异常 4 条）、场景 15。归档/密钥操作不得改变用例与场景计数。
