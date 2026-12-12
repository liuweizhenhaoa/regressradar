# N7：standalone 单执行者收敛（2026-12-12）

## 问题

compose 同时定义了 `api` 和 `worker` 两套执行入口，且 `api` 的环境是
`RADAR_MODE=standalone`、`RADAR_WORKER=0`。取证时：

```bash
$ curl -s http://127.0.0.1:8767/api/health
{"status":"ok","mode":"standalone","worker":false}

$ docker logs regressradar-worker-1 | grep -m1 'connection to server'
psycopg.OperationalError: connection failed: connection to server at "192.168.147.4", port 5432 failed: Connection refused
```

- API 声明自己不执行（`worker:false`），唯一的 worker 容器又因旧数据库 IP 持续连接失败。
- 两者叠加后队列无人消费：新建 run 会一直停留在 `queued`。这是本轮实测到的真实矛盾。

## 决策

保留 **standalone 单执行者**，执行者就是 `api` 进程：

- `compose.yaml` 删除 `worker` 服务；
- `api` 设置 `RADAR_MODE=standalone`、`RADAR_WORKER=1`，由 API 的 lifespan 启动内联
  `run_loop` 领取任务；
- 不再有 `healthcheck: disable` 的容器，也不再存在第二个消费入口。

health 中 `worker:true` 的语义是“本 API 进程启用内联执行器”，与“只存在一个执行者”一致。

## 验证（2026-12-12 实测）

```bash
docker compose up -d --remove-orphans
docker ps --filter name=regressradar --format '{{.Names}} {{.Status}}'
# regressradar-api-1 Up (healthy) / regressradar-db-1 Up (healthy)，无 worker

curl -s http://127.0.0.1:8767/api/health
# {"status":"ok","mode":"standalone","worker":true}
```

在切换前（api `worker:false`）创建的单条 run `ac60d96caeba4fe58b4be71fa2d5221a`
一直停留在 `queued`；切换为 `api RADAR_WORKER=1` 并重建 api 后，该 run 立刻被执行：

```json
{"status":"passed","stats":{"total":1,"passed":0,"failed":0,"blocked":0,"skipped":1}}
```

`/api/runs` 中不再出现长期停留在 `queued` 的任务，health 与 runs 行为一致。
