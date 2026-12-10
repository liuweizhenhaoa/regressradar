"""Persona round 2: developer registering a real diff and reading impact analysis."""
import json
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / 'artifacts'
client = httpx.Client(base_url='http://127.0.0.1:8765', trust_env=False, timeout=30)
findings = {'journey': [], 'friction': []}


def note(step, detail):
    findings['journey'].append({'step': step, 'detail': detail})
    print('STEP', step, json.dumps(detail, ensure_ascii=False)[:300], flush=True)


def friction(area, observation):
    findings['friction'].append({'area': area, 'observation': observation})
    print('FRICTION', area, observation, flush=True)


diff = ('diff --git a/services/identity/login.py b/services/identity/login.py\n'
        '--- a/services/identity/login.py\n+++ b/services/identity/login.py\n'
        '@@ -10,6 +10,7 @@ def issue_token(user):\n'
        '+    payload["tenant"] = user.tenant_id\n'
        'diff --git a/services/legacy/unknown.py b/services/legacy/unknown.py\n'
        '--- /dev/null\n+++ b/services/legacy/unknown.py\n'
        '@@ -0,0 +1,3 @@\n+def legacy_helper():\n+    return 1\n')
change = client.post('/api/changes', json={'title': '人格·开发提交令牌租户字段', 'description': '登录令牌增加 tenant 字段，另新增遗留辅助脚本。', 'diff': diff, 'modules': []}).json()
note('register change', {'id': change['id']})
analysis = client.post('/api/analyze', json={'changeId': change['id']}).json()
note('analyze', {'provider': analysis['provider'], 'impacted': analysis['impactedModuleIds'], 'recs': len(analysis['recommendations'])})
if 'fileMatches' not in analysis:
    friction('analysis', '结果不含文件级匹配（fileMatches），开发无法知道每个变更文件命中了哪个模块')
else:
    unmatched = [f for f in analysis['fileMatches'] if not f['moduleIds']]
    note('file matches', analysis['fileMatches'])
    if not unmatched:
        friction('analysis', '未匹配文件没有单独列出')
if not any('services/legacy/unknown.py' in r for r in analysis['risks']):
    friction('analysis', '未匹配任何模块的变更文件没有进入 risks 提示，开发不知道要补模块路径')
saved = client.get(f"/api/changes/{change['id']}/analysis").json()
if saved and 'fileMatches' not in saved:
    friction('analysis persistence', '保存后的分析丢失文件级匹配')
note('recommendation reason sample', analysis['recommendations'][0]['reason'] if analysis['recommendations'] else None)
(ART / 'persona-r2-journey.json').write_text(json.dumps(findings, ensure_ascii=False, indent=2), encoding='utf-8')
print('FRICTION COUNT', len(findings['friction']), flush=True)