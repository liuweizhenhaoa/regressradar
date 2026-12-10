#!/usr/bin/env python3
"""Bundle hierarchy-round evidence: chain results, migration snapshot, probes, parity, test counts."""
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
    expected = int(sys.argv[2]) if len(sys.argv) > 2 else 10
    pytest_log = Path('/tmp/radar-pytest-full.log').read_text()
    backend_passed = int(re.search(r'(\d+) passed', pytest_log).group(1))
    web_log = Path('/tmp/radar-webtest.log').read_text()
    web_passed = int(re.search(r'pass (\d+)', web_log).group(1))
    module_jump = json.loads((ART / 'module-jump-ui.json').read_text())
    env_system = json.loads((ART / 'env-system-ui.json').read_text())
    coverage_ui = json.loads((ART / 'coverage-ui.json').read_text())
    shoot = json.loads(Path('/tmp/radar-hierarchy-shots.log').read_text())
    systems, domains, modules = api(8765, '/systems'), api(8765, '/domains'), api(8765, '/modules')
    environments = api(8765, '/environments')
    cases = api(8765, '/cases')
    coverage = api(8765, '/coverage?days=7')
    imported = [c for c in cases if c.get('collectionId')]
    local, standalone = bundle(8765), bundle(8767)
    evidence = {
        'round': '信息架构重构：系统 → 域 → 能力 → 分支用例，场景 = 能力组合；P1-1 环境按系统绑定；P1-2 能力覆盖看板 + 导入→能力映射',
        'chainResults': results,
        'chainAllGreen': len(results) == expected and all(v == 'PASS' for v in results.values()),
        'composeVerifyExit': Path('/tmp/radar-compose-exit.txt').read_text().strip(),
        'migration': {
            'systems': len(systems), 'domains': len(domains), 'capabilities': len(modules),
            'everySystemHasDomain': all(any(d['systemId'] == s['id'] for d in domains) for s in systems),
            'everyCapabilityInDomain': all(m.get('domainId') and any(d['id'] == m['domainId'] and d['systemId'] == m['systemId'] for d in domains) for m in modules),
        },
        'hierarchyProbes': module_jump['probes'],
        'envBinding': {
            'probes': env_system['probes'],
            'boundEnvironments': [{'name': e['name'], 'systemId': e.get('systemId')} for e in environments if e.get('systemId')],
            'sharedEnvironments': [e['name'] for e in environments if not e.get('systemId')],
        },
        'coverage': {
            'probes': coverage_ui['probes'],
            'windowRunCount': coverage['runCount'],
            'capabilitiesWithWindowStats': len(coverage['capabilities']),
            'importedCases': len(imported),
            'importedWithoutCapability': sum(not c.get('moduleId') for c in imported),
            'unassignedCases': sum(not c.get('moduleId') for c in cases),
        },
        'parity': {'local': local, 'standalone': standalone, 'match': local == standalone},
        'tests': {'backendPassed': backend_passed, 'webUnitPassed': web_passed},
        'changes': [
            'backend/schemas.py: DomainInput 实体；ModuleInput.domainId；ENTITY_SCHEMAS 增加 domains',
            'backend/app.py: 启动幂等迁移（每系统补核心域、能力回填 domainId）；域引用/跨系统校验；系统创建自动建默认域',
            'backend/analysis.py + case_import.py: 推荐理由与导入错误统一「能力」词汇；CSV 表头 能力/模块/capability 兼容',
            'web/src/Systems.tsx: 系统 · 域 · 能力页（域目录 + 能力目录 + 能力详情：分支用例表 / 代码路径依赖 / 被组合于场景）',
            'web/src/CaseEditor.tsx: 系统 → 域 → 能力 → 分支四级联动，跨域/跨系统选择即时校验',
            'web/src/Scenarios.tsx: 步骤先选能力再选分支用例；场景详情能力组合链（compose rail）',
            'web/src/Cases.tsx / Impact.tsx / Changes.tsx / Overview.tsx / Help.tsx / ImportPostman.tsx: 全量词汇与筛选同步',
            'tests/test_hierarchy.py: 迁移 / 默认域 / 引用保护 / CSV 兼容 4 组后端测试',
            'web/src/domain.test.ts: 域筛选与 capabilityOf/domainOf 单测',
            'backend/schemas.py + app.py: EnvironmentInput.systemId 可选归属；创建/更新校验归属存在；_snapshot_payload 拦截跨系统误选环境（400 含系统名与共享提示）',
            'web/src/Environments.tsx: 环境按共享/系统分组、归属筛选、编辑器所属系统选择',
            'web/src/Regression.tsx + QuickRun.tsx: 环境候选按回归范围系统过滤（runSystemIds/environmentsForRun），范围变化自动清空失配环境',
            'web/src/Runs.tsx + Help.tsx: 执行摘要环境归属徽标；术语表补充归属语义',
            'tests/test_env_binding.py + scripts/verify_env_system.py: 归属契约 4 组后端测试与 18 项 UI 探针',
            'backend/app.py: 导入用例自动挂能力（末级文件夹名复用/创建能力，无文件夹归入 collection 名能力，默认域兜底，显式 moduleId 保留）',
            'backend/app.py: GET /api/coverage 窗口统计（仅完成且非取消 run，场景步骤展开到能力，lastRunAt/lastStatus）',
            'web/src/domain.ts: coverageRollup 纯函数（能力行 + 域/系统上卷 + 未挂能力用例缺口）',
            'web/src/Coverage.tsx + App.tsx: 覆盖看板页（系统卡/域上卷/能力明细/窗口与缺口筛选）与导航入口',
            'web/src/styles.css: 覆盖表桌面列宽与移动端 fixed 布局（隐藏次要列、表头换行）',
            'tests/test_import_capability.py + tests/test_coverage.py: 导入映射 5 组与窗口统计 4 组后端测试',
            'scripts/verify_coverage_ui.py: 隔离工作区 13 项探针（上卷数值/窗口切换/筛选/导入映射/移动端溢出）',
        ],
        'screenshots': module_jump['screenshots'] + shoot['screenshots'] + env_system['screenshots'] + coverage_ui['screenshots'],
        'consoleErrors': module_jump['consoleErrors'] + shoot['pageErrors'] + env_system['consoleErrors'] + env_system['pageErrors'] + coverage_ui['consoleErrors'] + coverage_ui['pageErrors'],
    }
    out = ART / 'hierarchy-evidence.json'
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'chainAllGreen': evidence['chainAllGreen'], 'migration': evidence['migration'],
                      'envProbesAllTrue': all(v is True for v in evidence['envBinding']['probes'].values()),
                      'coverageProbesAllTrue': all(v is True for v in evidence['coverage']['probes'].values()),
                      'importedWithoutCapability': evidence['coverage']['importedWithoutCapability'],
                      'parity': evidence['parity'], 'tests': evidence['tests']}, ensure_ascii=False))


if __name__ == '__main__':
    main()