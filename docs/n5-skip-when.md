# N5：环境缺变量时 skipped（2026-12-12）

## 语义

用例可声明：

```json
{"skipWhen": {"envMissing": ["DASHSCOPE_API_KEY"]}}
```

执行器在发起请求前检查环境 variables、secrets、运行变量与进程环境；缺少列出的变量时
直接返回 `skipped`，记录 `skipReason`，不发送请求、不产生断言、不计入 failed。

- `stats` 增加 `skipped`；
- run 只有在出现 `failed` / `error` / `blocked` 时才判失败；
- 报告与前端显示「跳过」和跳过原因，能力汇总把 skipped 视为非失败项；
- 场景中单步 skipped 不触发中止；全部步骤 skipped 时场景判 skipped。

## 应用到 Agent 用例

数据库中的 `Agent 对话（自然语言交易） · 正常请求` 用例通过 API 写入 skipWhen：

```bash
.venv/bin/python scripts/apply_agent_skipwhen.py
# updated d1a3e4793569571098db72f210e71137 skipWhen={'envMissing': ['DASHSCOPE_API_KEY']}
```

`scripts/provision_tradeagent_data.py` 已保留已有 skipWhen，避免每轮造数清掉该规则。

## 取证

无 `DASHSCOPE_API_KEY` 时单条执行：

```text
run ac60d96caeba4fe58b4be71fa2d5221a
status passed
stats {"total":1,"passed":0,"failed":0,"blocked":0,"skipped":1}
result skipped · 环境缺少变量 DASHSCOPE_API_KEY，按 skipWhen 跳过 · 0 assertions
```

其余 75 条用例不注入该规则，语义不变。

## 测试

- `tests/test_runner.py::test_skip_when_env_missing_never_sends_request`
- `tests/test_worker.py::test_skipped_case_does_not_fail_run_and_is_counted`
- 报告 skipped 展示与不判失败见 `tests/test_report.py`。
