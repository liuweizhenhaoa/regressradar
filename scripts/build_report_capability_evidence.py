#!/usr/bin/env python3
"""Bundle P1-3 capability-aggregated-report evidence: chain results, probes, parity, test counts, compose gate."""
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
    expected = int(sys.argv[2]) if len(sys.argv) > 2 else 16
    pytest_log = Path('/tmp/radar-suite-pytest.log').read_text()
    backend_passed = int(re.search(r'(\d+) passed', pytest_log).group(1))
    web_log = Path('/tmp/radar-suite-webtest.log').read_text()
    web_passed = int(re.search(r'pass (\d+)', web_log).group(1))
    cap = json.loads((ART / 'report-capability-ui.json').read_text())
    local, standalone = bundle(8765), bundle(8767)
    evidence = {
        'round': 'P1-3 报告按能力聚合：run 详情 capabilitySummary + MD/HTML「能力汇总」分节 + JSON capabilitySummary + 前端能力汇总面板（判定/系统/计数/成员回跳）',
        'roadmapSlice': 'P1-3（能力枢纽路线：P1-1 环境绑定 ✅ → P1-2 覆盖看板 ✅ → P1-3 报告聚合）',
        'chainResults': results,
        'chainAllGreen': len(results) == expected and all(v == 'PASS' for v in results.values()),
        'composeVerifyExit': Path('/tmp/radar-compose-exit.txt').read_text().strip(),
        'capabilityProbes': cap['probes'],
        'capabilityProbesAllTrue': all(v is True for v in cap['probes'].values()),
        'parity': {'local': local, 'standalone': standalone, 'match': local == standalone},
        'tests': {'backendPassed': backend_passed, 'webUnitPassed': web_passed},
        'changes': [
            'backend/report.py: capability_summary 纯函数（场景步骤展开到能力、来源「场景「X」· 步骤 N」+ resultId 回跳、未关联/未知能力兜底、判定 failed>blocked>pending>passed 且失败组置顶）；render_report 增 case_index 参数，MD/HTML 插入「## 能力汇总」分节、JSON 增 capabilitySummary',
            'backend/app.py: _case_capability_index（run snapshot cases 的 moduleId + store 能力/系统名）；GET /api/runs/{id} 附 capabilitySummary；report 端点传 case_index',
            'tests/test_report_capability.py: 8 组后端测试（分组计数/场景展开/兜底桶/判定排序/三格式分节与结果行不变/脱敏/详情端点/无快照兜底）',
            'web/src/types.ts: CapabilitySummaryGroup / CapabilitySummaryItem 类型',
            'web/src/Runs.tsx: RunDetail 能力汇总面板（单开手风琴、失败/阻塞组自动展开、成员点击清筛选并展开+滚动定位对应结果行）',
            'web/src/styles.css: capability-row summary 与结果行同款 flex 排版、capability-item 行按钮、移动端保留计数、result-row scroll-margin-top',
            'scripts/verify_report_capability.py: 隔离工作区 10 探针（真实 execute_run 打 8766：跨能力场景+失败+阻塞+未关联用例；API 三格式+脱敏；UI 面板/回跳/兜底/移动端）',
        ],
        'designDecisions': [
            '聚合在服务端算：公开 API 剥离 snapshot，前端拿不到 caseId→moduleId；snapshot 是执行时事实，能力改名/删除后仍按快照归属上卷',
            '执行明细保持平铺：保留场景叙事与全部套件契约（verify_ui count("结果：passed")==5、ResultView DOM、失败与阻塞置顶顺序）；能力汇总是置顶聚合层+回跳导航，与 P1-2 coverageRollup 同模式',
            'React 19 契约：details onToggle 的 setState updater 延迟执行时 e.currentTarget 已置空，open 必须同步读取（本轮曾因此崩溃，已修）',
        ],
        'screenshots': cap['screenshots'],
        'consoleErrors': cap['consoleErrors'] + cap['pageErrors'],
        'httpErrors': cap['httpErrors'],
    }
    out = ART / 'report-capability-evidence.json'
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'chainAllGreen': evidence['chainAllGreen'], 'capabilityProbesAllTrue': evidence['capabilityProbesAllTrue'],
                      'composeVerifyExit': evidence['composeVerifyExit'], 'parity': evidence['parity'],
                      'tests': evidence['tests']}, ensure_ascii=False))


if __name__ == '__main__':
    main()