#!/usr/bin/env python3
"""Bundle dynamic-variable round evidence: chain results, probes, parity, test counts, compose gate."""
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
    expected = int(sys.argv[2]) if len(sys.argv) > 2 else 17
    pytest_log = Path('/tmp/radar-suite-pytest.log').read_text()
    backend_passed = int(re.search(r'(\d+) passed', pytest_log).group(1))
    web_log = Path('/tmp/radar-suite-webtest.log').read_text()
    web_passed = int(re.search(r'pass (\d+)', web_log).group(1))
    dyn = json.loads((ART / 'dynamic-vars-ui.json').read_text())
    local, standalone = bundle(8765), bundle(8767)
    evidence = {
        'round': '内置动态变量 + {{ 自动补全：原生执行路径支持 {{$timestamp}}/{{$isoTimestamp}}/{{$uuid}}/{{$randomString(n)}}，执行时生成、请求内一致、跨执行新鲜；编辑器输入 {{ 弹候选（动态/提取/环境密钥名），键盘可选可插；依赖标注/编辑器提示/新手指南同步',
        'userRequest': '调用接口需要设置当前时间、动态生成字符串等参数；使用时希望自动补全提示，不然使用者不知道该怎么用（2026-11-19 用户提出）',
        'chainResults': results,
        'chainAllGreen': len(results) == expected and all(v == 'PASS' for v in results.values()),
        'composeVerifyExit': Path('/tmp/radar-compose-exit.txt').read_text().strip(),
        'dynamicProbes': dyn['probes'],
        'dynamicProbesAllTrue': all(v is True for v in dyn['probes'].values()),
        'parity': {'local': local, 'standalone': standalone, 'match': local == standalone},
        'tests': {'backendPassed': backend_passed, 'webUnitPassed': web_passed},
        'changes': [
            'backend/runner.py: _dynamic 生成器（$timestamp Unix 秒 / $isoTimestamp UTC 毫秒 Z / $uuid uuid4 / $randomString(n) 字母数字默认 8 位 1..128）；_resolve lookup 对 $ 前缀未知名生成并缓存进每请求 scope（url/headers/body/断言同值），未知 $ 名中文报错列支持项；显式同名变量优先',
            'tests/test_dynamic_vars.py: 7 组后端测试（生成格式/请求内一致+断言同值/跨执行新鲜/未知中文报错不发请求/长度越界/环境变量嵌套引用/显式覆盖）',
            'web/src/domain.ts: isDynamicVariable；variableSuggestions 纯函数（动态内置在前，去重合并用例/场景提取变量与按系统过滤的环境变量/密钥名，排除本用例自提取）；domain.test.ts 增 3 组',
            'web/src/Cases.tsx: 引用变量面板对 $ 名标注「执行时动态生成…无需在环境配置」，不再误指路环境',
            'web/src/CaseEditor.tsx: 引用变量 Alert 动态分类；请求体 hint 列四类动态变量用法；请求 URL/请求头/请求体/浏览器步骤四字段接入 suggest 候选',
            'web/src/ui.tsx: TextField/TextArea 增 opt-in suggest prop + useVariableCompletion（{{ 触发、子串过滤取 8、↑↓ 循环、Enter/Tab 插入、Escape 关闭、listbox/option ARIA）',
            'web/src/styles.css: .suggest-anchor/.suggest-pop/.suggest-item 弹层样式（复用 bg1/bg2/ln1 token，浅深主题通用）',
            'web/src/Help.tsx: 「变量与密钥怎么写」增动态变量段与补全操作说明（术语表保持 9 条，onboarding 契约不变）',
            'scripts/verify_dynamic_vars.py: 隔离工作区 12 探针（自带真实回显靶+8766 演示靶兼容；场景两步新鲜值；UI 标注/编辑器/补全过滤与键盘插入/提取与密钥候选/帮助/移动端）',
            'scripts/verify_ui.py: 报告契约对齐中文化报告（md 数「结果：通过」==5；html 数 h3/h4 标题内 b-passed 徽标==5）；报告中文化由并行会话完成，本轮只对齐契约、不回改 report.py',
        ],
        'designDecisions': [
            '生成值缓存进每请求 scope：同一请求内同一占位符同值（幂等键/单号场景），跨步骤与重试重新生成；断言与请求共享 scope 故 contains {{$uuid}} 可断言自身请求值',
            'Newman/Postman 路径不改：pm.variables.replaceIn 原生支持 Postman 动态变量（{{$guid}}/{{$timestamp}} 等），语义为每次出现独立求值；$randomString 为原生路径扩展',
            'Postman 导入缺失变量检查的正则 [\\w.-]+ 本就不匹配 $ 名，无需改动；worker 缺失变量指路只翻译 Missing variable 标记，动态变量不会缺失',
            '补全为 opt-in suggest prop：未传候选的输入框行为与 DOM 完全不变，既有套件定位器不受影响；fill() 写入完整 {{...}} 不会触发弹层',
            '候选同步用 onChange+onSelect 而非 onClick：label 激活会向 input 转发合成 click，用 onClick 会在插入后以旧 DOM 值重开弹层',
            'Enter/Tab 插入与 Escape 关闭均 preventDefault：前者避免触发表单提交，后者避免关闭 Modal；密钥候选只给名（secretKeys），永不带值',
            '跨会话冲突处置：并行会话 15:52 将报告状态中文化并重构 html meta/handoff 差集，导致 verify_ui 旧契约（结果：passed）失败；保留其 report.py 改动，仅对齐套件契约，不回改他人工作',
        ],
        'screenshots': dyn['screenshots'],
        'consoleErrors': dyn['consoleErrors'] + dyn['pageErrors'],
        'httpErrors': dyn['httpErrors'],
    }
    out = ART / 'dynamic-vars-evidence.json'
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'chainAllGreen': evidence['chainAllGreen'], 'dynamicProbesAllTrue': evidence['dynamicProbesAllTrue'],
                      'composeVerifyExit': evidence['composeVerifyExit'], 'parity': evidence['parity'],
                      'tests': evidence['tests']}, ensure_ascii=False))


if __name__ == '__main__':
    main()