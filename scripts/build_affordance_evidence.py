#!/usr/bin/env python3
"""Bundle affordance round evidence: chain results, probes, parity, test counts, compose gate."""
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
    expected = int(sys.argv[2]) if len(sys.argv) > 2 else 21
    pytest_log = Path('/tmp/radar-suite-pytest.log').read_text()
    backend_passed = int(re.search(r'(\d+) passed', pytest_log).group(1))
    web_log = Path('/tmp/radar-suite-webtest.log').read_text()
    web_passed = int(re.search(r'pass (\d+)', web_log).group(1))
    probes = json.loads((ART / 'affordance-ui.json').read_text())
    local, standalone = bundle(8765), bundle(8767)
    evidence = {
        'round': '可点击性审视与优化轮：ghost 按钮改浅色填充chip、表格标题链接用链接色、总览资产链接常驻下划线、check-card 悬停反馈、row-more 展开caret、结果/能力折叠chevron提亮、details summary 加字重、覆盖提示文案用链接色、删除未使用的 .stat 悬停位移',
        'userRequest': '页面有些没有突出，比如按钮,可点击的。重新审视下然后优化下页面、交互（2026-11-20）',
        'chainResults': results,
        'chainAllGreen': len(results) == expected and all(v == 'PASS' for v in results.values()),
        'composeVerifyExit': Path('/tmp/radar-compose-exit.txt').read_text().strip(),
        'affordanceProbes': probes['probes'],
        'affordanceProbesAllTrue': all(v is True for v in probes['probes'].values()),
        'parity': {'local': local, 'standalone': standalone, 'match': local == standalone},
        'tests': {'backendPassed': backend_passed, 'webUnitPassed': web_passed},
        'changes': [
            'web/src/styles.css .btn.ghost：透明底改 var(--bg2) 填充 + var(--ln2) 边框，悬停 bg3/ln3/tx1；覆盖 显示更多列/收起次要列、清除选择、清除能力筛选、返回上一页、前往用例库、变更行更多、执行记录图标动作、场景删除、hero 次按钮',
            'web/src/styles.css .cell-title：tx1 改 var(--cy-text)，与全站链接色一致；用例/变更/执行/系统/场景/覆盖/总览待办标题一眼可点',
            'web/src/styles.css .workspace-inventory a：常驻 underline（decoration ln3、offset 3px），悬停转 cy-text/cy-bd；数字 strong 保持 tx1',
            'web/src/styles.css .check-card:hover：ln3 边框 + bg2 底，置于 :has(input:checked) 规则之前，选中态 specificity 更高不被覆盖',
            'web/src/styles.css .row-more>summary:after：新增 › caret 并在 [open] 旋转 90deg，与 result-row/capability-row 同一展开语汇',
            'web/src/styles.css .result-row/.capability-row summary:before：chevron 颜色 tx3 提亮 tx2 + font-weight 600 + transform 过渡',
            'web/src/styles.css .details>summary：font-weight 500，折叠条读作控件而非正文',
            'web/src/styles.css .coverage-item .text-sm：补充用例 → 提示改 cy-text，行内动作可见',
            'web/src/styles.css .stat:hover 位移与过渡删除：.stat 类无组件使用（执行摘要实为 .summary-stats > div + .stat-number），悬停位移是死规则里的假可点信号',
            'scripts/verify_affordance_ui.py：隔离工作区 15 探针（ghost 边界/标题链接色/summary 字重/图标动作底色/row-more caret/资产下划线/覆盖提示色/check-card 悬停轮询/结果 chevron/摘要无位移/深色标题色/深色 ghost 边界/三类错误收集器为空）',
        ],
        'designDecisions': [
            '只改 styles.css，不动组件 DOM/类名/文案：19 个既有套件的 DOM 与文本契约保持原样',
            '按钮三级层级保持：primary 靛蓝填充 > default 白底 ln2 边框 > ghost bg2 填充 ln2 边框 tx2 文字；ghost 从「看不见」变为「安静的实体」，不抢 primary',
            '表格标题用链接色而非下划线：中文标题加下划线显脏，靛蓝与 panel-header/关联场景等既有链接语汇一致',
            'check-card 悬停规则写在选中规则之前：:has(input:checked) specificity (0,2,1) 高于 :hover (0,2,0)，选中态边框/底色不被悬停覆盖',
            '展开指示统一为 › 旋转语汇：details 原生 ▶ 保留（本身可见），row-more 补 caret，result/capability chevron 提亮',
            '深色主题零新增 token：全部改动走既有 --bg2/--ln1/--ln2/--ln3/--cy-text，dark 截图自查对比度合格',
            '探针断言计算样式而非截图像素：颜色/边框/字重/伪元素 content 可精确断言；check-card 悬停有 .13s 过渡，用 wait_for_function 轮询目标边框色（DOM 状态断言须轮询契约）',
        ],
        'screenshots': probes['screenshots'],
        'consoleErrors': probes['consoleErrors'] + probes['pageErrors'],
        'httpErrors': probes['httpErrors'],
    }
    out = ART / 'affordance-evidence.json'
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'chainAllGreen': evidence['chainAllGreen'], 'affordanceProbesAllTrue': evidence['affordanceProbesAllTrue'],
                      'composeVerifyExit': evidence['composeVerifyExit'], 'parity': evidence['parity'],
                      'tests': evidence['tests']}, ensure_ascii=False))


if __name__ == '__main__':
    main()