#!/usr/bin/env python3
"""Bundle UX-report fix-round evidence: chain results, probes, parity, test counts, compose gate."""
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


def api(port, path):
    with urllib.request.urlopen(f'http://127.0.0.1:{port}/api{path}', timeout=10) as response:
        return json.load(response)


def main():
    chain_log = Path(sys.argv[1]).read_text()
    results = dict(re.findall(r'(\w+) (PASS|FAIL)', chain_log))
    expected = int(sys.argv[2]) if len(sys.argv) > 2 else 14
    pytest_log = Path('/tmp/radar-suite-pytest.log').read_text()
    backend_passed = int(re.search(r'(\d+) passed', pytest_log).group(1))
    web_log = Path('/tmp/radar-suite-webtest.log').read_text()
    web_passed = int(re.search(r'pass (\d+)', web_log).group(1))
    ux = json.loads((ART / 'ux-report-ui.json').read_text())
    last_run_local = api(8765, '/cases/last-run')
    last_run_standalone = api(8767, '/cases/last-run')
    local, standalone = bundle(8765), bundle(8767)
    evidence = {
        'round': '体验报告修复轮：A 分析链路提示与配置透明 / B 执行记录列表效率 / C 用例库最近执行与批量操作 / D 徽标图标·Impact 行动入口·搜索键盘导航',
        'reportSource': '/Users/evans/Workbuddy/2026-11-19-10-13-42/RegressRadar-使用体验报告.md',
        'misreportsRejected': [
            'P0-1 变更上下文丢失：?change= 深链与列表/详情入口早已存在（Changes.tsx）',
            'P0-2 强制重新分析：新鲜缓存自动采纳早已存在（Regression.tsx adoption effect）；报告所见红色阻断为过期守卫正确触发',
            '错别字（有9业务验证锚点/非点用/。，/应责）：源码不存在这些字符串，属外部会话数据或误读',
        ],
        'chainResults': results,
        'chainAllGreen': len(results) == expected and all(v == 'PASS' for v in results.values()),
        'composeVerifyExit': Path('/tmp/radar-compose-exit.txt').read_text().strip(),
        'uxProbes': ux['probes'],
        'uxProbesAllTrue': all(v is True for v in ux['probes'].values()),
        'lastRunEndpoint': {
            'localCasesWithLastRun': len(last_run_local['items']),
            'standaloneCasesWithLastRun': len(last_run_standalone['items']),
        },
        'parity': {'local': local, 'standalone': standalone, 'match': local == standalone},
        'tests': {'backendPassed': backend_passed, 'webUnitPassed': web_passed},
        'changes': [
            'backend/app.py: GET /api/cases/last-run（窗口外全量已完成 run，场景步骤展开，按用例取最新一次）',
            'tests/test_case_last_run.py: 最近执行聚合 3 组后端测试（最新性/场景展开/取消与排队排除/删除用例排除）',
            'web/src/Changes.tsx: 过期分析时详情 CTA 降级为非primary并加 title 提示',
            'web/src/Regression.tsx: 过期缓存不自动采纳并显示 info 提示；parseScopeParams 支持 ?cases=/?scenario= 入口预选',
            'web/src/QuickRun.tsx: 警告文案透明展示沿用的并行/重试/失败即停配置',
            'web/src/Runs.tsx: 状态快捷筛选 chips、行内重跑/报告/取消、失败行底色、每页条数与跳至页、失败提示仅有失败时显示',
            'web/src/Cases.tsx: 全选/单选 checkbox、最近执行列（徽标+相对时间+详情链接）、批量执行与批量删除（被引用保留）',
            'web/src/ui.tsx: 状态徽标统一配 lucide 图标（aria-hidden）',
            'web/src/Impact.tsx: 能力卡「带这些用例发起回归」深链入口',
            'web/src/App.tsx: 顶栏搜索 ArrowUp/ArrowDown 循环高亮 + Enter 直达 + aria-activedescendant',
            'web/src/domain.ts + domain.test.ts: readRunList/runListSearch 分页尺寸、parseScopeParams、nextHitIndex 纯函数与单测',
            'web/src/styles.css: runs/cases 新列宽与移动端隐藏列、row-bad 底色、search-hit.active 高亮',
            'scripts/verify_flow_fixes.py: 优先级列定位同步 nth-child(4)→(5)',
            'scripts/verify_ux_report.py: 隔离工作区 18 项探针（A–D 全组 + 移动端溢出）',
        ],
        'screenshots': ux['screenshots'],
        'consoleErrors': ux['consoleErrors'] + ux['pageErrors'],
        'httpErrors': ux['httpErrors'],
    }
    out = ART / 'ux-report-evidence.json'
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'chainAllGreen': evidence['chainAllGreen'], 'uxProbesAllTrue': evidence['uxProbesAllTrue'],
                      'composeVerifyExit': evidence['composeVerifyExit'], 'parity': evidence['parity'],
                      'tests': evidence['tests'], 'lastRunEndpoint': evidence['lastRunEndpoint']}, ensure_ascii=False))


if __name__ == '__main__':
    main()