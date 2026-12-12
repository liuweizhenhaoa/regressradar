# U2：断言通过也记录 expected / actual（2026-12-12）

## 结论

执行器的断言结果在通过时也写 `expected` / `actual`（此前已有），本轮补齐报告展示与
向后兼容测试：

- 断言结构保持 `{name, passed, expected?, actual?, error?}`；
- 旧结果缺少 `expected` / `actual` 时不报错、不伪造；
- Markdown 与 HTML 报告的断言列显示「期望 … · 实际 …」，失败时再追加错误；
- 前端详情继续显示同一结构。

## 取证

只读用例 `查询退款拆分策略列表 · 正常请求` 单条执行（run
`38b132ec98c74807aa51ef9e298529da`，状态 passed）：

```text
- [通过] status · 期望 200 · 实际 200
- [通过] json: code · 期望 0 · 实际 0
- [通过] contains · 期望 "code" · 实际 {"code":0,...}
- [通过] contains · 期望 "message" · 实际 {"code":0,...}
```

## 测试

- `tests/test_runner.py::test_passed_assertions_record_expected_and_actual`
- `tests/test_report.py::test_report_shows_expected_and_actual_for_passed_assertions`

## 后续补齐（2026-12-12）

N2 支付异常用例需要「耗时」与「期望 null」两类断言，本轮顺带补齐：

- 新增 `duration` 断言：`{"type":"duration","expected":[4500,15000]}`，执行器基于
  `response.elapsedMs` 校验区间，报告显示「期望 [4500, 15000] · 实际 5105.63」；
- 保存用例时不再用 `exclude_none` 丢弃 `assertions[].expected=null`，
  保证 `data.payUrl=null` 断言仍能显示期望值；
- 前端结构化编辑器增加「耗时区间（毫秒）」类型，领域校验要求
  `[最小毫秒, 最大毫秒]` 且最小值不大于最大值。

测试新增：

- `tests/test_runner.py::test_http_duration_assertion_uses_measured_elapsed`
- `tests/test_openapi.py::test_assertion_op_validation`（duration 校验与 null 保留）
- `web/src/domain.test.ts`（duration 合法/非法区间）
