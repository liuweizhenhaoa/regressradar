"""按业务结果审计 TradeAgent 试点 run，统计「假通过」（实际业务失败却被判通过）。

用法：
  审计已有快照：.venv/bin/python scripts/audit_tradeagent_run.py --label before --run-json /tmp/run89.json
  重跑并审计：  .venv/bin/python scripts/audit_tradeagent_run.py --label after --base-url http://127.0.0.1:8765 --execute

判据（TradeAgent 统一 HTTP 200 + 业务 code，0=成功；Trace 接口例外用真实 HTTP 状态）：
  正常请求：通过但 code≠0（或无业务码时 HTTP≥400）→ 假通过。
  必填缺失/边界值：通过但 code==0（服务端未拒绝），或报错未提及目标字段（校验错位/系统异常）→ 假通过。
  404 探测：通过但业务成功 → 假通过。
同时核对必填缺失用例的请求确实不含目标字段；失败按「服务端未校验必填 / 报错未提及目标字段」等归类。
"""
import argparse
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path
from urllib import parse, request

ROOT = Path(__file__).resolve().parent.parent
VARIANT_PATTERNS = [('missing', re.compile(r'· 缺少必填 (\S+)$')),
                    ('boundary', re.compile(r'· 边界值 (\S+) 超出')),
                    ('error', re.compile(r'· 不存在的资源')),
                    ('normal', re.compile(r'· 正常请求$'))]


def api(base, path, payload=None, method=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = request.Request(base + '/api' + path, data=data, method=method or ('POST' if data else 'GET'),
                          headers={'Content-Type': 'application/json', 'Accept': 'application/json'})
    try:
        with request.urlopen(req, timeout=60) as response:
            return response.status, json.loads(response.read().decode())
    except request.HTTPError as error:
        body = error.read().decode()
        try:
            return error.code, json.loads(body)
        except ValueError:
            return error.code, {'detail': body}


def classify(title):
    for variant, pattern in VARIANT_PATTERNS:
        match = pattern.search(title)
        if match:
            return variant, (match.group(1) if variant in ('missing', 'boundary') else None)
    return 'unknown', None


def business_view(result):
    response = result.get('response') or {}
    http = response.get('status')
    body = response.get('body') or ''
    code, message = None, body
    try:
        parsed = json.loads(body)
        if isinstance(parsed, dict) and 'code' in parsed:
            code = parsed.get('code')
            message = str(parsed.get('message') or '')
    except ValueError:
        pass
    success = (code == 0) if code is not None else (isinstance(http, int) and 200 <= http < 300)
    return {'httpStatus': http, 'businessCode': code, 'message': message[:300], 'businessSuccess': success}


def field_absent(result, field):
    req = result.get('request') or {}
    try:
        body = json.loads(req.get('body') or '')
    except ValueError:
        body = None
    if isinstance(body, dict) and field in body:
        return False
    query = parse.parse_qs(parse.urlsplit(req.get('url', '')).query)
    if field in query or field in (req.get('headers') or {}):
        return False
    return True


def audit(run):
    variants, false_passes, failure_reasons, field_issues = {}, [], [], []
    for result in run.get('results', []):
        title = result.get('name') or ''
        variant, field = classify(title)
        view = business_view(result)
        bucket = variants.setdefault(variant, Counter())
        bucket[result['status']] += 1
        # skipped 没有发起请求，不参与业务结果审计，也不能算成假通过/失败。
        if result.get('status') == 'skipped':
            continue
        passed = result['status'] == 'passed'
        if variant == 'normal':
            proper = view['businessSuccess']
            reason = '业务失败（code=%s）' % view['businessCode'] if not proper else None
        elif variant in ('missing', 'boundary'):
            if variant == 'missing' and not field_absent(result, field):
                field_issues.append({'title': title, 'issue': '请求仍包含目标字段 %s' % field})
            header_field = bool(field and re.match(r'^(?:x-|authorization$)', field, re.I))
            if view['businessSuccess']:
                proper, reason = False, '服务端未校验必填' if variant == 'missing' else '服务端未拒绝越界值'
            elif field and not header_field and field not in view['message']:
                proper, reason = False, '报错未提及目标字段（校验错位或系统异常，code=%s）' % view['businessCode']
            else:
                # 请求头字段由鉴权/网关层拒绝，报错不回显头名，业务失败即视为正确拒绝。
                proper, reason = True, None
        elif variant == 'error':
            proper = not view['businessSuccess']
            reason = None if proper else '不存在的资源仍返回业务成功'
        else:
            proper, reason = passed, None
        if passed and not proper:
            false_passes.append(dict({'title': title, 'variant': variant, 'reason': reason}, **view))
        if not passed and reason:
            failure_reasons.append(dict({'title': title, 'variant': variant, 'reason': reason}, **view))
    return {'runId': run.get('id'), 'runStatus': run.get('status'), 'stats': run.get('stats'),
            'variantStats': {k: dict(v) for k, v in variants.items()},
            'falsePassCount': len(false_passes), 'falsePasses': false_passes,
            'failureReasons': failure_reasons, 'requestFieldIssues': field_issues}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--label', required=True)
    parser.add_argument('--base-url', default='http://127.0.0.1:8765')
    parser.add_argument('--run-json')
    parser.add_argument('--run-id')
    parser.add_argument('--execute', action='store_true', help='用 sourceTag 试点用例新建 run 后审计')
    parser.add_argument('--source-tag', default='swagger:TradeAgent 交易服务')
    args = parser.parse_args()

    if args.run_json:
        run = json.loads(Path(args.run_json).read_text())
    elif args.run_id:
        status, run = api(args.base_url, '/runs/' + args.run_id)
        assert status == 200, run
    elif args.execute:
        status, cases = api(args.base_url, '/cases')
        assert status == 200, cases
        pilot = [c for c in cases if args.source_tag in c.get('tags', [])]
        assert pilot, '未找到试点用例'
        system_id = pilot[0]['systemId']
        status, environments = api(args.base_url, '/environments')
        envs = [e for e in environments if e.get('systemId') == system_id]
        assert envs, '试点系统没有环境'
        environment = next((e for e in envs if '18080' in e.get('baseUrl', '')), envs[0])
        status, run = api(args.base_url, '/runs', {'name': 'TradeAgent 断言修复验证（%s）' % args.label,
                                                   'environmentId': environment['id'],
                                                   'caseIds': [c['id'] for c in pilot], 'parallel': 4, 'retries': 0})
        assert status == 200, run
        run_id = run['id']
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            _, run = api(args.base_url, '/runs/' + run_id)
            if run['status'] not in ('queued', 'running'):
                break
            time.sleep(2)
        assert run['status'] in ('passed', 'failed', 'error'), run.get('status')
        for fmt in ('html', 'md', 'json'):
            req = request.Request(args.base_url + '/api/runs/%s/report?format=%s' % (run_id, fmt))
            with request.urlopen(req, timeout=60) as response:
                (ROOT / 'artifacts' / ('tradeagent-assertion-fix-%s-report.%s' % (args.label, fmt))).write_bytes(response.read())
    else:
        parser.error('需要 --run-json / --run-id / --execute 之一')

    report = audit(run)
    report.update(label=args.label, auditedAt=time.strftime('%Y-%m-%dT%H:%M:%S%z'),
                  criteria='正常请求须业务成功；必填缺失/边界值须业务失败且报错提及目标字段（请求头字段除外）；404 探测须业务失败')
    out = ROOT / 'artifacts' / ('tradeagent-assertion-fix-audit-%s.json' % args.label)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps({'label': args.label, 'runId': report['runId'], 'stats': report['stats'],
                      'variantStats': report['variantStats'], 'falsePassCount': report['falsePassCount'],
                      'requestFieldIssues': len(report['requestFieldIssues']),
                      'failureReasons': Counter(f['reason'].split('（')[0] for f in report['failureReasons']),
                      'evidence': str(out)}, ensure_ascii=False, indent=2, default=dict))
    return 0


if __name__ == '__main__':
    sys.exit(main())