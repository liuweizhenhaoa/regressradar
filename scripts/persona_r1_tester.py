"""Persona round 1: tester daily regression journey against the local API."""
import json
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / 'artifacts'
BASE = 'http://127.0.0.1:8765'
client = httpx.Client(base_url=BASE, trust_env=False, timeout=30)
findings = {'journey': [], 'friction': []}


def note(step, detail):
    findings['journey'].append({'step': step, 'detail': detail})
    print('STEP', step, json.dumps(detail, ensure_ascii=False)[:300], flush=True)


def friction(area, observation):
    findings['friction'].append({'area': area, 'observation': observation})
    print('FRICTION', area, observation, flush=True)


state = client.get('/api/bootstrap').json()
env = next(e for e in state['environments'] if e['name'] == '验收 · 交易联调环境')
health = next(c for c in state['cases'] if c['title'] == '验收 · HTTP 服务健康检查')
fail = next(c for c in state['cases'] if c['title'] == '验收 · 故意失败：将200断言为503')
manual = next(c for c in state['cases'] if c['automation'] == 'manual')
scene = next(s for s in state['scenarios'] if s['name'] == '验收 · HTTP 跨系统交易主链路')
change = next(c for c in state['changes'] if c['title'] == '验收 · 登录令牌字段调整')

run = client.post('/api/runs', json={
    'name': '人格·测试工程师日常回归', 'environmentId': env['id'], 'changeId': change['id'],
    'caseIds': [health['id'], fail['id'], manual['id']], 'scenarioIds': [scene['id']],
    'parallel': 2, 'retries': 1, 'failFast': False}).json()
note('create run', {'id': run['id'], 'status': run['status']})
deadline = time.monotonic() + 90
while time.monotonic() < deadline:
    run = client.get(f"/api/runs/{run['id']}").json()
    if run['status'] not in ('queued', 'running'):
        break
    time.sleep(0.4)
note('finish', {'status': run['status'], 'stats': run['stats']})

md = client.get(f"/api/runs/{run['id']}/report", params={'format': 'md'}).text
html = client.get(f"/api/runs/{run['id']}/report", params={'format': 'html'}).text
(ART / 'persona-r1-report.md').write_text(md, encoding='utf-8')
(ART / 'persona-r1-report.html').write_text(html, encoding='utf-8')
note('download reports', {'md_lines': len(md.splitlines()), 'html_bytes': len(html)})

for label, needle in [('环境名称', env['name']), ('关联变更', change['title']),
                      ('失败原因', '期望 503'), ('断言期望值', '200'),
                      ('阻塞说明', manual['title']), ('场景步骤链', '步骤')]:
    if needle not in md:
        friction('md report', f'缺少{label}（搜索 {needle!r} 无命中）')
if md.count('#') < 3:
    friction('md report', '标题层次过平，失败项没有置顶摘要')

failed_results = [r for r in run['results'] if r['status'] in ('failed', 'error')]
retry = client.post(f"/api/runs/{run['id']}/retry").json()
deadline = time.monotonic() + 90
while time.monotonic() < deadline:
    retry = client.get(f"/api/runs/{retry['id']}").json()
    if retry['status'] not in ('queued', 'running'):
        break
    time.sleep(0.4)
note('retry', {'id': retry['id'], 'status': retry['status'], 'scope': retry['caseIds'], 'stats': retry['stats']})
if set(retry['caseIds']) != {r['caseId'] for r in failed_results if r.get('caseId')}:
    friction('retry', '重试范围与失败项不一致')

detail = client.get(f"/api/runs/{run['id']}").json()
blocked = [r for r in detail['results'] if r['status'] == 'blocked']
note('blocked result', blocked[0] if blocked else None)
if blocked and not blocked[0].get('error'):
    friction('blocked result', '阻塞结果没有说明为什么不能自动执行')

(ART / 'persona-r1-journey.json').write_text(json.dumps(findings, ensure_ascii=False, indent=2), encoding='utf-8')
print('FRICTION COUNT', len(findings['friction']), flush=True)