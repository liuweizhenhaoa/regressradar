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
