#!/usr/bin/env python3
"""Bundle novice-guard round evidence: report verdicts, chain results, probes, parity, test counts, compose gate."""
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
    expected = int(sys.argv[2]) if len(sys.argv) > 2 else 15
    pytest_log = Path('/tmp/radar-suite-pytest.log').read_text()
    backend_passed = int(re.search(r'(\d+) passed', pytest_log).group(1))
    web_log = Path('/tmp/radar-suite-webtest.log').read_text()
    web_passed = int(re.search(r'pass (\d+)', web_log).group(1))
    novice = json.loads((ART / 'novice-guard-ui.json').read_text())
    local, standalone = bundle(8765), bundle(8767)
    evidence = {
        'round': '新手防线轮：错误路径设防（URL 路径校验 / 缺失变量中文指路 / AI 报错分类 / 报错中文化）+ 概念墙拆除（下拉 hint / 变量依赖标注 / 脱敏值解释 / 标识与路径警告）',
        'reportSource': '/Users/evans/Workbuddy/2026-11-19-10-13-42/RegressRadar-新人实测报告.md',
        'verdicts': [
            '#1 中文系统标识静默成功：部分真实。非空+大小写不敏感唯一校验早已存在；标识仅展示/搜索用。live 外部系统 code=商城，硬格式拒绝会破坏其编辑，故改非阻断警告+默认域说明',
            '#2 能力代码路径填 URL 静默成功：真实缺口（最严重）。schemas paths validator 422 拒绝 + 编辑器即时警告 + hint 明示「不要填 URL」',
            '#2 附「表单也没说」：误报。代码路径 hint 原本就存在，本轮增强举例与 URL 禁令',
            '#3 token 变 [REDACTED] 无解释：真实缺口。环境卡片+编辑器 info 解释脱敏语义与保留原值行为',
            '#4 请求头 JSON 报错清晰：属实，保持',
            '#5 Missing variable 英文死锁：真实缺口。worker 翻译为中文并查 store 指路来源用例/场景；无来源指路环境配置；断言级同样翻译',
            '#6 Expected 200/received 201 清晰：属实，本轮进一步中文化「期望 200，实际 201」',
            '#7 AI 502 英文未分类：真实缺口。analysis 按鉴权/HTTP n/超时/连接/解析/配置六类中文报错',
            '#8 阻塞措辞清晰：属实，本轮中文化阻塞原因',
            '概念墙（8 下拉无解释）：真实缺口。CaseEditor 七个下拉加举例式 hint',
            '建议7 新手清单：误报（已实现）。Overview 引导卡四步+状态驱动下一步早已存在',
        ],
        'chainResults': results,
        'chainAllGreen': len(results) == expected and all(v == 'PASS' for v in results.values()),
        'composeVerifyExit': Path('/tmp/radar-compose-exit.txt').read_text().strip(),
        'noviceProbes': novice['probes'],
        'noviceProbesAllTrue': all(v is True for v in novice['probes'].values()),
        'parity': {'local': local, 'standalone': standalone, 'match': local == standalone},
        'tests': {'backendPassed': backend_passed, 'webUnitPassed': web_passed},
        'changes': [
            'backend/schemas.py: ModuleInput.paths field_validator 拒绝 URL（:// 或 http(s): 前缀），中文指引',
            'backend/app.py: 422 safe_hints 白名单收录 paths validator 原文',
            'backend/worker.py: _explain_missing_variable 翻译 Missing variable 标记并查 store 指路来源（用例 extract / 场景步骤 extract），顶层与断言级 error 均翻译',
            'backend/analysis.py: AI 失败六类中文分类（配置无效/配置不完整/鉴权/HTTP n/超时/连接/解析），不泄异常细节',
            'backend/runner.py + newman_runner.cjs: 用户可见报错全量中文化；保留内部标记 Missing variable、英文日志与断言名 2xx 子串（测试契约）',
            'web/src/ui.tsx: SelectField 支持 hint prop',
            'web/src/domain.ts + domain.test.ts: referencedVariables / variableSources 纯函数与 4 组单测',
            'web/src/CaseEditor.tsx: 七个下拉概念 hint + 「本用例引用变量」信息 Alert（来源指路/环境配置指路，排除自身提取与 baseUrl）',
            'web/src/Cases.tsx: 用例详情「引用变量 · N」面板',
            'web/src/Systems.tsx: 系统标识 hint+非阻断格式警告+新建默认域说明；能力代码路径 hint 增强+URL 即时警告',
            'web/src/Environments.tsx: 环境卡片与编辑器 [REDACTED] 语义解释（保留原样即保留原值）',
            'tests/test_novice_guard.py: 8 组后端测试（路径校验/变量指路含无来源/断言级翻译/无关错误不动/AI 六类 MockTransport/断言中文化/阻塞中文化）',
            'scripts/verify_novice_guard.py: 隔离工作区 11 探针（真实 execute_run 打 8766 触发缺失变量、AI 打不可达端口触发连接分类、UI 全组+移动端溢出）',
            'scripts/verify_interaction_ui.py: 所属系统/用例类型 exact 定位同步为非 exact（hint 计入 accessible name 的契约变更）',
        ],
        'screenshots': novice['screenshots'],
        'consoleErrors': novice['consoleErrors'] + novice['pageErrors'],
        'httpErrors': novice['httpErrors'],
    }
    out = ART / 'novice-guard-evidence.json'
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'chainAllGreen': evidence['chainAllGreen'], 'noviceProbesAllTrue': evidence['noviceProbesAllTrue'],
                      'composeVerifyExit': evidence['composeVerifyExit'], 'parity': evidence['parity'],
                      'tests': evidence['tests']}, ensure_ascii=False))


if __name__ == '__main__':
    main()