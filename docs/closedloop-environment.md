# 闭环运行环境：拓扑、引导与恢复指引（R5，B4 收口）

契约：`closedloop-iteration/docs/契约.md` closedloop-v1.4 §7.8（2026-12-15 实测成文）。
自检/引导入口：`scripts/closedloop_env.py --check | --bootstrap`（只启动缺失组件，绝不重启在跑服务）。
统一闭环入口：`scripts/closedloop.sh`（契约 §7.4）。

## 1. 拓扑（当前运行实例）

```
宿主 macOS
├─ docker 网络 trade-e2e
│  ├─ trade18080        192.168.148.2  0.0.0.0:18080->18080  TradeAgent 克隆（dev profile）
│  │    python:3.12-slim + 挂载 JDK21 + TradeAgent target/trade-0.1.0.jar（只读）
│  │    MySQL: host.docker.internal:3306/trade（宿主 MySQL）
│  │    /etc/hosts 克隆：localhost / host.docker.internal → 0.250.250.254（宿主别名）
│  │    支付出站 TRADE_PAYMENT_BASE_URL=http://localhost:8081 → 宿主转发器
│  └─ trade-mock-clone  192.168.148.3  无宿主端口  mock 克隆（8081，H2，MOCK_AUTH_ENABLED=false）
├─ 宿主 8081：python3 mock-forward.py（TCP 转发 → 192.168.148.3:8081）
├─ Check 8000：check-platform `python -m app.serve`（launchd_supervisor.sh 守护，worker 崩溃 ~2s 自愈）
└─ Radar standalone：regressradar-api-1（127.0.0.1:8767->8765）+ regressradar-db-1（compose）
```

TradeAgent 生产实例只读、不在本拓扑内；闭环全部走克隆。

## 2. 日常自检与引导

```bash
cd /Users/evans/code/ai/autotest
.venv/bin/python scripts/closedloop_env.py --check                 # exit 0=ok 1=degraded 2=down
.venv/bin/python scripts/closedloop_env.py --bootstrap             # 只启动缺失组件（全在跑=no-op）
.venv/bin/python scripts/closedloop_env.py --check --json /tmp/env-check.json
bash scripts/closedloop.sh --bootstrap                             # 闭环运行前自动引导
```

degraded = 四系统健康但 /tmp 脆弱资产缺失（当前可运行，宿主重启后不可自动恢复）。

## 3. /tmp 脆弱资产清单与保全副本

| /tmp 资产 | 用途 | 保全副本 / 重建方式 |
|---|---|---|
| `/tmp/wb_round2/mock-forward.py` | 宿主 8081 转发器源码 | `closedloop-iteration/scripts/reference/mock-forward.py`（bootstrap 自动复制+动态解析目标 IP 启动） |
| `/tmp/trade-hosts-clone` | trade18080 的 /etc/hosts 克隆 | `closedloop-iteration/reports/round-1/trade-hosts-clone.txt`（原样复制回去即可） |
| `/tmp/trade-jre/jdk-21.0.2` | 两容器共用的 JDK21 挂载 | 无副本（体积大）；重装任一 JDK21 到该路径即可（Temurin/Oracle 均可，容器只读挂载） |
| `/tmp/mock-clone-data/mock.jar` | mock 克隆 jar | mock-platform 构建产物；`mock-platform/scripts/deploy-clone-container.sh` 会 copy jar |
| `/tmp/mock-clone-data/mockdb.mv.db` | mock 克隆 H2 数据（规则/日志） | **无副本（活数据）**。丢失后：重建容器→规则用 `run_trade_scenarios.py` 规则确保（68-71/147-150 幂等重造）+ `seed_n2_mock_scenarios.py`；历史调用日志不可恢复 |

## 4. 组件级恢复命令

### 4.1 容器已存在但停止（bootstrap 自动执行）

```bash
docker start trade18080          # TradeAgent 克隆（restart=unless-stopped，宿主重启后通常自启）
docker start trade-mock-clone    # mock 克隆（restart=no，宿主重启后需手动/引导启动）
docker start regressradar-api-1  # Radar（compose 项目，db 容器同理 docker start regressradar-db-1）
```

### 4.2 转发器缺失（bootstrap 自动执行；手动等价命令）

```bash
mkdir -p /tmp/wb_round2
cp /Users/evans/code/ai/closedloop-iteration/scripts/reference/mock-forward.py /tmp/wb_round2/
IP=$(docker inspect -f '{{(index .NetworkSettings.Networks "trade-e2e").IPAddress}}' trade-mock-clone)
cd /tmp/wb_round2 && FORWARD_TARGET_HOST="$IP" FORWARD_TARGET_PORT=8081 \
  FORWARD_LISTEN_HOST=0.0.0.0 FORWARD_LISTEN_PORT=8081 \
  nohup python3 mock-forward.py > /tmp/mock-forward-bootstrap.log 2>&1 &
```

目标 IP 动态解析（容器重建后 IP 可能变化，勿硬编码 192.168.148.3）。

### 4.3 Check 不健康

supervisor 在跑 → 等待 ~2s 自愈；supervisor 不在：

```bash
cd /Users/evans/code/ai/check-platform
nohup /bin/sh scripts/launchd_supervisor.sh > /tmp/check-bootstrap.log 2>&1 &
# 或恢复 launchd 常驻：launchctl kickstart gui/$(id -u)/<check-agent-label>
```

### 4.4 容器被删除（bootstrap 不自动重建，按快照手动恢复）

事实源：`closedloop-iteration/reports/round-1/docker-inspect.json`（口令已脱敏）。

```bash
# 前置：hosts 克隆与 JDK 就位（见 §3）；trade-e2e 网络存在（docker network create trade-e2e 如缺失）
# trade18080（密码取原容器 env SPRING_DATASOURCE_PASSWORD；快照脱敏，丢失时与宿主 MySQL root 密码对齐）
docker run -d --name trade18080 --network trade-e2e --ip 192.168.148.2 \
  --restart unless-stopped -p 18080:18080 \
  -v /Users/evans/code/person/TradeAgent/target/trade-0.1.0.jar:/app/app.jar:ro \
  -v /tmp/trade-hosts-clone:/etc/hosts:ro \
  -v /tmp/trade-jre/jdk-21.0.2:/opt/jdk:ro \
  -e SPRING_PROFILES_ACTIVE=dev -e SERVER_PORT=18080 \
  -e 'SPRING_DATASOURCE_URL=jdbc:mysql://host.docker.internal:3306/trade?serverTimezone=Asia/Shanghai&useUnicode=true&characterEncoding=utf8&useSSL=false&allowPublicKeyRetrieval=true' \
  -e SPRING_DATASOURCE_USERNAME=root -e SPRING_DATASOURCE_PASSWORD='<见原env>' \
  -e TRADE_PAYMENT_BASE_URL=http://localhost:8081 \
  -e TRADE_FEATURE_REDIS_ENABLED=false -e TRADE_RISK_FEATURE_ENABLED=false \
  -e TRADE_MQ_ORDER_EVENT_ENABLED=false -e TRADE_RISK_FEATURE_EMBEDDED_FLINK=false \
  -e MANAGEMENT_HEALTH_RABBIT_ENABLED=false -e SPRING_REDIS_HOST=host.docker.internal \
  python:3.12-slim /opt/jdk/bin/java -Xms256m -Xmx768m -jar /app/app.jar

# trade-mock-clone（jar/H2 见 §3；deploy-clone-container.sh 为等价自动化入口）
docker run -d --name trade-mock-clone --network trade-e2e --ip 192.168.148.3 \
  -v /tmp/mock-clone-data/mock.jar:/app/mock.jar:ro \
  -v /tmp/trade-jre/jdk-21.0.2:/opt/jdk:ro \
  -v /tmp/mock-clone-data:/app/data \
  -e MOCK_AUTH_ENABLED=false \
  python:3.12-slim /opt/jdk/bin/java -Xms128m -Xmx512m -jar /app/mock.jar \
  --server.port=8081 --server.address=0.0.0.0
```

Radar 容器重建走 RegressRadar compose（standalone 产物镜像内置，重建需 api 镜像——非闭环常规路径，本文不展开）。

### 4.5 mock H2 数据丢失后的规则重造（幂等）

```bash
cd /Users/evans/code/ai/autotest
.venv/bin/python scripts/run_trade_scenarios.py --scenario S1   # 规则确保：基础 4 + 场景 4 只增不改
.venv/bin/python scripts/seed_n2_mock_scenarios.py              # N2 Radar 用例 + 场景规则（如需）
```

R4 复现场景规则 227（fb-status-drift）丢失时：`feedback_loop.py --batch E2E-synth-20261215-130000 --apply`（提案文件在 closedloop-iteration/reports/round-4/，判重+探针双验证）。

## 5. 已知限制（如实记录）

- R5 实施时全组件在跑：bootstrap 的**恢复分支未在真实故障下实测**，仅实测幂等 no-op；恢复命令按 docker-inspect 快照与保全源码成文，留待真实故障验证。
- `--bootstrap` 不重建被删除的容器（涉及口令/网络决策，不自动代做）；不 kill/重启任何在跑服务。
- mock H2 为活数据无备份副本；历史调用日志丢失不可恢复（规则可幂等重造）。
- 宿主 MySQL（trade 库）与 Radar PostgreSQL 为共享资产，闭环只增不删，不在本文恢复范围。