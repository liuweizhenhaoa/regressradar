# PR 合并门禁与发布前全量卡点（CI 接入）

按 git 变更范围自动找受影响用例，实时跑一轮回归，用退出码决定 PR 是否允许合并。不依赖大模型，规则确定、可重复。
`scope=release`（G6-4）复用同一执行与判定路径做发布前全量卡点：不看变更范围，跑全部在用系统的可执行用例。

## 规则

1. 取 `base...head` 的 diff 文件列表（`read_diff`，只读 git 命令）。
2. 变更文件命中能力的 `paths`（文件路径或目录前缀，如 `orders/app.py`、`services/orders`）即该能力受影响。
3. 依赖受影响能力的下游能力（`module.dependencies` 传递闭包）一并受影响。
4. 只选在用系统（未归档）里可自动执行的用例：`automation` 为 `http/postman/browser`，且 `type` 不是 `MANUAL/UNIT`。
5. 没有受影响用例：直接放行（`decision=pass`，`reason=no-affected-cases`），不创建执行。
6. 有受影响用例：自动匹配唯一环境（受影响用例所属系统对应的环境；匹配到多个或没有时要求显式传 `environmentId`），创建执行并等待终态：
   - 执行 `passed` → `decision=pass`，退出码 0；
   - 执行 `failed/error/cancelled` → `decision=fail`，退出码 1；
   - 等待超时 → `decision=timeout`，退出码 2（任务仍在后台跑，可按 runId 继续查）；
   - `--dry-run` → `decision=planned`，不创建执行，退出码 0。

## 接口

`POST /api/ci/gate`

```json
{
  "repoPath": "/path/to/repo",
  "baseRef": "main",
  "headRef": "HEAD",
  "environmentId": "可选；缺省自动匹配唯一环境",
  "parallel": 2,
  "retries": 0,
  "failFast": false,
  "dryRun": false,
  "waitSeconds": 120,
  "name": "可选；缺省 PR 门禁 · main...HEAD",
  "batchNo": "可选；缺省 CI-<yyyyMMdd-HHmmss>"
}
```

响应包含：`decision`（pass/fail/planned/pending/timeout）、`reason`、`message`、`changedFiles`、`matchedModules`（含命中的配置路径与文件）、`dependentModules`、`caseIds`、`run`（id/status/batchNo/stats/acceptanceStats）、`gateId`。

`GET /api/ci/gates?limit=20` 返回最近的门禁记录（保留在 records 的 `ciGates` kind，无迁移）。

### 发布前全量卡点（scope=release）

```json
{
  "scope": "release",
  "systemId": "可选；收敛到单个在用系统（发布单个服务时用）",
  "environmentId": "可选；缺省按范围内用例系统自动匹配唯一环境",
  "parallel": 2,
  "retries": 0,
  "failFast": false,
  "dryRun": false,
  "waitSeconds": 300,
  "name": "可选；缺省 发布卡点 · 全量回归",
  "batchNo": "可选；缺省 REL-<yyyyMMdd-HHmmss>"
}
```

- 范围与 PR 门禁同口径：在用系统（未归档）、可自动执行（http/postman/browser 且非 MANUAL/UNIT）；已隔离（flaky）用例不进入执行，单独计入 `quarantinedCaseIds`。
- 不需要 `changedFiles` / `repoPath` / `baseRef`；响应里 `changedFiles=[]`、`matchedModules=[]`、`range="发布全量 · 全部在用系统"`（或 `发布全量 · <系统名>`）。
- 范围内没有可执行用例：`decision=pass`、`reason=no-executable-cases`（未执行即放行，提示先补齐自动化用例）；全部已隔离：`reason=quarantined-only`。
- 判定消息用「全量用例」措辞；历史记录带 `scope` 字段（旧记录缺省按 change 处理）。

前端「门禁记录」页（路由 `/ci/gate`，侧栏「验证工作」组）只读消费该接口：按时间倒序列出范围、类型（PR 变更 / 发布全量）、结论（放行/拦截/等待超时/未等待结果）、用例数与执行结果摘要；支持关键词（范围/仓库/批次/变更文件）、类型与结论筛选，点击行在右侧看结论原因、命中能力（仅 PR 变更，含下游依赖）、用例清单与已隔离用例、变更文件（仅 PR 变更），并跳转执行详情。报告推送正文里的「门禁页面」链接即指向本页。页面上不发起门禁——发起仍走 CI 调用 `POST /api/ci/gate` 或 `bin/radarctl gate / release-gate`。

## CLI

```bash
bin/radarctl gate --repo /repos --base main --head HEAD --env <environmentId>
bin/radarctl --json gate --repo /repos --base main --head HEAD --dry-run
# 发布前全量卡点：无需 git 仓库；--system 可收敛到单系统
bin/radarctl release-gate --env <environmentId> --wait-seconds 300
bin/radarctl --json release-gate --system <systemId> --dry-run
```

退出码（gate 与 release-gate 同口径）：0 放行（含 dry-run）；1 拦截（存在失败/错误/取消）；2 用法/连接/服务端错误或等待超时。`--json` 是全局参数，写在子命令前输出原始 JSON。`release-gate` 默认等待 300 秒（全量比受影响范围慢），批次号默认 `REL-` 前缀。

### 变更文件由谁计算

- `bin/radarctl gate` 在调用端（CI runner / 本机）用 `git diff --no-renames --name-only base...head` 算好变更文件，
  通过 `changedFiles` 传给 `POST /api/ci/gate`；compose 部署的 API 容器不需要安装 git，也不需要挂载待测仓库。
- 调用端没有 git 时，CLI 自动回退为只传 `repoPath` / `baseRef` / `headRef`，由服务端执行只读 `git diff`
  （要求 API 所在环境能访问该路径且装有 git）。
- 也可以直接调用接口并传 `changedFiles: ["orders/app.py", ...]`，把变更判定放在自己的 CI 脚本里。

## GitHub Actions 示例

见 `examples/ci/pr-gate-github-actions.yml`：检出 PR 分支与基线、起 RegressRadar、调用 `bin/radarctl gate`，退出码非 0 即阻断合并。GitLab CI / Jenkins 同理，把最后一步替换为对 `POST /api/ci/gate` 的调用并判断退出码。

## 边界

- 门禁结论按执行原始状态（passed 才放行）；骨架用例仍计入执行但验收通过率另有 `acceptanceStats`，是否把骨架用例纳入门禁范围由用例标签与 `paths` 配置决定。
- 门禁只读 git，不修改仓库；创建的执行与普通执行一样进入执行记录，批次号默认 `CI-` 前缀便于筛选。

## 门禁分层（建议用法）

同一套 `POST /api/ci/gate` 与 `bin/radarctl gate` 可以按阻断强度分三层使用，不需要维护多套配置：

| 层级 | 触发时机 | 建议参数 | 结果用法 |
| --- | --- | --- | --- |
| L1 观察（不阻断） | 每次 push / PR 草稿阶段 | `--dry-run` 或 `--no-wait`（`waitSeconds=0`） | `decision=planned` / `pending`：只回显受影响能力与用例数，或只建执行不等结果；不拦合并，用于评估改动面与耗时。 |
| L2 PR 阻断门禁 | PR 就绪、要求评审前 | `--base origin/main --head HEAD --env <环境> --wait-seconds 300` | `decision=pass` 放行；`fail` 退出码 1 阻断合并；`timeout` 退出码 2 提示未等到结果（可放宽等待或改为定时巡检跟踪）。 |
| L3 发布前全量回归 | 打标签 / 发版前 | `bin/radarctl release-gate --env <环境> --wait-seconds 600`（单服务发布加 `--system <系统>`） | `decision=pass` 放行发布；`fail` 退出码 1 阻断发布；`timeout` 退出码 2 提示未等到结果。全量范围与 PR 门禁同口径（在用系统可执行用例，隔离用例除外），结论与失败详情进「门禁记录」页。 |

落地建议：PR 上同时挂 L1（快、不阻断、给作者反馈）与 L2（慢、阻断、只跑受影响用例）；
发版流水线上挂 L3 `release-gate` 做真卡点（任一全量用例失败即阻断发布），再辅以套件「定时巡检」按固定间隔跑冒烟/回归，发现失败先看运行详情「失败分流」再决定阻断还是回退。
分级只改变调用参数与 CI 里对退出码的处理：L1/L2 的判定口径是「受影响用例全部 passed 才放行」，L3 是「全量用例全部 passed 才放行」。
