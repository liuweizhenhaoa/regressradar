#!/usr/bin/env python3
"""Bundle WorkBuddy novice-report fix round evidence: chain results, probes, parity, test counts, compose gate."""
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / 'artifacts'


def bundle(port):
    html = urllib.request.urlopen(f'http://127.0.0.1:{port}/', timeout=10).read().decode()
    return re.search(r'index-[A-Za-z0-9_-]+\.js', html).group(0)


def main():
    chain_log = Path(sys.argv[1]).read_text()
    results = dict(re.findall(r'(\w+) (PASS|FAIL)', chain_log))
    expected = int(sys.argv[2]) if len(sys.argv) > 2 else 20
    pytest_log = Path('/tmp/radar-suite-pytest.log').read_text()
    backend_passed = int(re.search(r'(\d+) passed', pytest_log).group(1))
    web_log = Path('/tmp/radar-suite-webtest.log').read_text()
    web_passed = int(re.search(r'pass (\d+)', web_log).group(1))
    fixes = json.loads((ART / 'workbuddy-fixes-ui.json').read_text())
    local, standalone = bundle(8765), bundle(8767)
    evidence = {
        'round': 'WorkBuddy 新生体验报告修复轮：详情页 eyebrow 去 UUID（#78）、分析评分可信度（冒烟降权+请求摘要，#79）、覆盖/最近执行扫描 SQL 化（#80）、同系统重复 Postman 导入 409 拦截（#81）、README 三形态+.env.example 部署文档（#82）；P2/P4.2 核实为表述问题不改代码（#83）',
        'userRequest': '附件 /Users/evans/Workbuddy/2026-11-19-18-10-07/RegressRadar-新生使用体验与修复优化意见.md（2026-11-19）；按自定优先级 #78–84 修复，不照搬报告顺序',
        'chainResults': results,
        'chainAllGreen': len(results) == expected and all(v == 'PASS' for v in results.values()),
        'composeVerifyExit': Path('/tmp/radar-compose-exit.txt').read_text().strip(),
        'workbuddyProbes': fixes['probes'],
        'workbuddyProbesAllTrue': all(v is True for v in fixes['probes'].values()),
        'parity': {'local': local, 'standalone': standalone, 'match': local == standalone},
        'tests': {'backendPassed': backend_passed, 'webUnitPassed': web_passed},
        'changes': [
            '#78 web/src 五个详情页 eyebrow 改可读上下文：Changes=「变更」、Cases=「分支用例」、能力=「能力」、Scenarios=「场景 / 系统名」、Runs=「任务 / 环境名」，不再泄露原始 UUID；取消测试阈值放宽',
            '#79 backend/analyzer.py 评分可信度：健康检查/冒烟类（标题含健康检查/冒烟或 GET /health /healthz /ping）封顶 40 分并注明「降权推荐」；HTTP 用例推荐理由追加「请求 METHOD path。」摘要（剥离 scheme/host/查询串/fragment/{{baseUrl}}，不泄查询值与密钥）；基础分 min(100, 直接命中 85 否则 65 + P0:10/P1:5/P2:0)',
            '#80 backend/store.py 新增 iter_runs(statuses)：SQL status.in_ 过滤 + created desc/id desc 排序 + yield_per=20 流式解密，只解密命中行；backend/app.py coverage 与 case_last_run 改用之，不再全量解密 cancelled/queued/running 任务；case_last_run 以 finishedAt 比较取最新（平局保持 created 序，语义与旧稳定排序一致）',
            '#81 backend/app.py import_postman：内容指纹（sha256(collection)）命中且 systemId 已在记录 systemIds 列表 → HTTP 409「本次导入已跳过」，不产生重复用例/场景；collection 记录改为累积 systemIds 列表（collectionId 内容派生、跨系统共享），跨系统复用同一 Collection 仍合法；无 systemIds 的旧记录不拦截',
            '#82 README.md 重写：两种部署形态对照表（local 8765 dev.sh SQLite vs standalone 8767 compose Postgres，数据互不相通）、端口以 .env 为准、三形态快速开始、备份/恢复、测试与验收顺序、安全边界（loopback/密钥只写/[REDACTED]/企业权限预留 backend/enterprise.py）；.env.example 注释对齐；launchd 常驻属系统变更，留待用户确认不默认安装',
            'tests: test_coverage.py/test_case_last_run.py 各增只解密完成任务探针（monkeypatch _job_value 计数）+ finishedAt 优先于 created 序测试；test_api.py 重复导入改 409 契约 + 跨系统仍允许；test_import_capability.py 重导入改跳过且能力不变',
            'scripts/verify_workbuddy_fixes.py: 隔离工作区 9 探针（5 eyebrow 去 UUID + 评分降权/请求摘要 API 与 UI + 重复导入 UI 拦截与 API 409）；预期 409 同时从 httpErrors 与 consoleErrors 收集器过滤（console 用 m.location.url）',
            'scripts/verify_coverage_ui.py: 重导入探针改 409 契约；购物车覆盖断言 2/2→1/1（旧值编码了重复导入）；scripts/persona_r4_newcomer.py: 重复导入检查接受 409 或告警',
        ],
        'designDecisions': [
            'jobs.created 是插入 epoch（测试种子 1000.0），不能当 finishedAt 截止用；#80 用 SQL 状态过滤+流式解密而非时间窗，保持旧语义精确一致（平局序、finishedAt 取最新、快照归属测试全绿）',
            '#81 指纹是纯内容哈希、collectionId 由内容派生且跨系统共享：单 systemId 字段会被跨系统 put 覆盖而失效，故用累积 systemIds 列表；只拦同系统重复，跨系统复用是 verify_compose 依赖的合法场景',
            'P2 核实为表述问题（#83 不改代码）：QuickRun.tsx:35 与 Regression.tsx:148 创建后即 navigate 到任务详情；详情页 1s 轮询+执行摘要+失败自动展开+结束后可下载报告；最近执行列有状态徽标+链接（收纳进次要列是并行会话既定 UX 契约）。报告「停留列表页不跳转、无结果提示」与现码不符；完成 toast 在详情页冗余，全局完成监听需新增 store 级轮询机制，收益不抵侵入性',
            'P4.2 表述更正：折叠 details 是合法 ARIA 语义（summary 可聚焦、展开态正确传递），非可访问性缺陷，不改代码',
            '套件错误收集器契约：预期 4xx 必须同时过滤 httpErrors（response lambda）与 consoleErrors（console lambda 经 m.location.url，console 文本本身无 URL）',
            '修复顺序按自定优先级（可读性→评分可信→性能→数据重复→文档→可选项→验收），不照搬报告 P1–P4 顺序；报告各项指控先核实再修',
        ],
        'screenshots': fixes['screenshots'],
        'consoleErrors': fixes['consoleErrors'] + fixes['pageErrors'],
        'httpErrors': fixes['httpErrors'],
    }
    out = ART / 'workbuddy-evidence.json'
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'chainAllGreen': evidence['chainAllGreen'], 'workbuddyProbesAllTrue': evidence['workbuddyProbesAllTrue'],
                      'composeVerifyExit': evidence['composeVerifyExit'], 'parity': evidence['parity'],
                      'tests': evidence['tests']}, ensure_ascii=False))


if __name__ == '__main__':
    main()