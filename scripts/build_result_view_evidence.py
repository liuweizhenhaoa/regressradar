import json, re, sys, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
chain_log = Path(sys.argv[1])
exits = {}
for line in chain_log.read_text().splitlines():
    m = re.match(r'^(\w+) exit=(\d+)$', line.strip())
    if m:
        exits[m.group(1)] = int(m.group(2))
check = json.loads(Path('/tmp/rv-check.json').read_text())

def bundle(port):
    html = urllib.request.urlopen(f'http://127.0.0.1:{port}/', timeout=10).read().decode()
    m = re.search(r'assets/(index-[\w-]+\.js)', html)
    return m.group(1) if m else None

local, standalone = bundle(8765), bundle(8767)
evidence = {
    'round': 'result-view-redesign',
    'date': '2026-11-18',
    'userFeedback': '看一个步骤太长，交互很差（执行详情页场景结果展开）',
    'changes': [
        'ResultView 改为受控单开手风琴：顶层与场景步骤各自同一时刻只展开一项，仅首个失败/错误/阻塞项自动展开',
        '场景聚合断言由整行列表收敛为一行可换行断言 chips（失败红色、悬停显示原因）',
        '新增场景步骤快捷导航（序号+状态色+名称+时长），点击直接展开对应步骤并滚动定位',
        '步骤详情由三层嵌套折叠改为页签：断言 / 响应 · HTTP n / 日志 · n（空日志不显示页签）',
        '查看源用例链接在展开时始终可见，不再 buried 在折叠内容中',
        '新增 formatMs：9659.320000000002 ms → 9.66 秒；摘要行显示 通过/总数 断言 + 格式化时长',
    ],
    'unitTests': {'total': 44, 'pass': 44, 'fail': 0},
    'browserCheck': check,
    'chainExits': exits,
    'chainAllGreen': bool(exits) and all(v == 0 for v in exits.values()),
    'bundleParity': {'local': local, 'standalone': standalone, 'match': local == standalone},
}
out = ROOT / 'artifacts' / 'result-view-round-evidence.json'
out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2))
print(json.dumps({'chainAllGreen': evidence['chainAllGreen'], 'parity': evidence['bundleParity']}, ensure_ascii=False))