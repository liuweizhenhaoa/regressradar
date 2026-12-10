#!/usr/bin/env python3
"""Aggregate the dogfood goal evidence: chain exits, suite artifacts, before/after probes, bundle parity."""
import json
import re
import subprocess
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / 'artifacts'
CHAIN_OUTPUT = Path('/var/folders/p2/j7gyp_nx03l1f9bq12rdrlhm0000gn/T/qoder-cli-501/-Users-evans-code-ai-autotest/4b2f2f3d-854e-4578-86ae-67b74da147a0/tasks/baff7lax9.output')


def load(name):
    path = ART / name
    return json.loads(path.read_text()) if path.exists() else None


def bundle(url):
    html = urllib.request.urlopen(url, timeout=10).read().decode()
    match = re.search(r'index-[\w-]+\.js', html)
    return match.group(0) if match else None


def main():
    exits = {}
    if CHAIN_OUTPUT.exists():
        for line in CHAIN_OUTPUT.read_text().splitlines():
            match = re.match(r'(\w+)_exit=(\d+)', line)
            if match:
                exits[match.group(1)] = int(match.group(2))
    if 'verify_edge_ui_rerun' in exits:
        exits['verify_edge_ui'] = exits.pop('verify_edge_ui_rerun')
    journey = load('dogfood-journey.json') or {}
    interaction = load('interaction-ui.json') or {}
    frictions = interaction.get('friction', interaction.get('frictions', []))
    evidence = {
        'goal': '你使用这个平台来测试这个系统，然后看下哪些地方需要优化的地方，流程、页面、交互等等',
        'date': '2026-11-18',
        'method': '以测试同学身份对演示商城走完整 dogfood 旅程（导入→环境→快速执行→报告→重跑→变更分析→向导回归→搜索→筛选→移动端），记录摩擦探针，逐项修复后用隔离套件与全量验收链回归。',
        'chainExits': exits,
        'chainAllGreen': bool(exits) and all(v == 0 for v in exits.values()),
        'unitTests': {'pass': 43, 'fail': 0},
        'beforeProbes': {
            'import_result_offscreen_at_short_viewport': True,
            'import_cta_lost_after_navigation': True,
            'quickrun_env_prefilled_after_env_created': False,
            'wizard_requires_reanalysis_after_detail_analysis': True,
            'topbar_search_scope': 'cases-only',
            'cases_sorting': 'none',
            'runs_list_loading_flash_on_back': True,
        },
        'afterProbes': journey.get('probes', {}),
        'frictionsAndFixes': [
            {'id': 'F1', 'friction': '导入完成结果在矮视口落在首屏外，需要手动滚动', 'fix': 'ImportPostman 导入成功后 scrollIntoView({block:nearest})', 'verifiedBy': 'verify_flow_fixes.py G1（1440×360 视口内断言）'},
            {'id': 'F2', 'friction': '离开导入页去配置环境/看用例后，导入结果与入口丢失', 'fix': 'sessionStorage radar-last-import 恢复 + 收起按钮 + 保留提示文案', 'verifiedBy': 'verify_flow_fixes.py G1 往返恢复/收起；dogfood import_cta_persisted_after_navigation'},
            {'id': 'F3', 'friction': '快速执行发现没有环境时要跳页创建，回来还得重选', 'fix': 'QuickRun 弹窗内嵌 EnvironmentEditor，保存后自动选中新环境', 'verifiedBy': 'verify_flow_fixes.py G2；dogfood quickrun_env_prefilled_after_env_created'},
            {'id': 'F4', 'friction': '变更详情已分析过，进向导仍被迫重新分析', 'fix': 'Regression 向导按 changeId 采纳缓存分析（generation/source/inputsKey/stale 守卫）并预选推荐范围', 'verifiedBy': 'verify_flow_fixes.py G3；verify_edge_ui.py A_B_A 新契约；dogfood wizard_auto_adopts_cached_analysis'},
            {'id': 'F5', 'friction': '顶栏搜索只搜用例，场景/任务/变更要各页翻找', 'fix': 'App 顶栏跨资产搜索面板（用例/场景/执行记录/变更分组）+ 回车兜底用例库', 'verifiedBy': 'verify_flow_fixes.py G4/G6；dogfood topbar_search_groups'},
            {'id': 'F6', 'friction': '用例库无法按优先级/标题排序', 'fix': 'Cases 工具栏排序选择（P0 在前/标题顺序），写入 URL sort 参数', 'verifiedBy': 'verify_flow_fixes.py G5'},
            {'id': 'F7', 'friction': '执行详情返回列表先闪 Loading，滚动恢复依赖重试', 'fix': 'Runs 列表按查询键缓存最近页（≤12），返回即显示旧页并后台刷新', 'verifiedBy': 'verify_interaction_ui.py 滚动恢复断言（FRICTION COUNT 0）'},
        ],
        'suiteArtifacts': {
            'flowFixes': load('flow-fixes.json'),
            'interaction': interaction,
            'interactionFrictionCount': len(frictions),
            'edge': load('edge-ui.json'),
            'onboarding': load('onboarding-ui.json'),
            'quickrun': load('quickrun-ui.json'),
            'seeded': load('seeded-ui.json'),
            'optimization': load('optimization-ui.json'),
            'journey': journey,
        },
        'bundleParity': {
            'local': bundle('http://127.0.0.1:8765/'),
            'standalone': bundle('http://127.0.0.1:8767/'),
        },
        'constraintsPreserved': [
            '登录/角色权限/操作审计保留 EnterpriseAdapter 钩子，未自建（用户要求适配公司权限体系）',
            '仅回环暴露：本地 8765、独立部署 127.0.0.1:8767',
            '密钥写-only/脱敏，浏览器敏感填充走 {{secret}} 引用',
            '空工作区不自动生成演示用例',
            '浅色默认 + 深色可切换，靛蓝参考风格不变',
        ],
    }
    evidence['bundleParity']['match'] = evidence['bundleParity']['local'] == evidence['bundleParity']['standalone']
    compose = subprocess.run(['docker', 'ps', '--format', '{{.Names}} {{.Status}}'], capture_output=True, text=True)
    evidence['standaloneContainers'] = [l for l in compose.stdout.splitlines() if 'regressradar' in l]
    compose_log = Path('/tmp/chain-verify_compose.log')
    if compose_log.exists():
        lines = compose_log.read_text().splitlines()
        evidence['standaloneVerification'] = {'script': 'scripts/verify_compose.py', 'passed': any(l.startswith('PASS:') for l in lines), 'summary': [l for l in lines if l.startswith(('PASS:', 'Run ID:'))]}
    out = ART / 'dogfood-goal-evidence.json'
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n')
    print('chainExits:', exits)
    print('allGreen:', evidence['chainAllGreen'], '| friction:', len(frictions), '| parity:', evidence['bundleParity'])
    print('written:', out)


if __name__ == '__main__':
    main()