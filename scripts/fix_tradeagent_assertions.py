"""把 TradeAgent 试点骨架用例的断言迁移到业务结果校验（ne + contains + 正向 code eq）。

用法：.venv/bin/python scripts/fix_tradeagent_assertions.py [--base-url http://127.0.0.1:8765]
      [--refresh-requests] [--dry-run]

按确定性 uuid5 ID（fingerprint + systemId + case key）匹配已导入用例，仅更新断言；
默认保留原请求体（生产锚点请求不动）。--refresh-requests 同时换成修复后的内部值样例
（避免 amount=0 之类边界污染），仅用于本地验证。不新建/删除任何资产。
"""
import argparse
import json
import sys
import time
import uuid
from pathlib import Path
from urllib import request

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from backend.openapi import build_plan  # noqa: E402

SPEC_PATH = ROOT / 'artifacts' / 'tradeagent-openapi.json'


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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base-url', default='http://127.0.0.1:8765')
    parser.add_argument('--refresh-requests', action='store_true')
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    base = args.base_url

    plan = build_plan(json.loads(SPEC_PATH.read_text()))
    tag = plan['sourceTag']
    status, cases = api(base, '/cases')
    assert status == 200, cases
    pilot = [c for c in cases if tag in c.get('tags', [])]
    assert pilot, '未找到 sourceTag=%s 的试点用例' % tag
    system_ids = {c['systemId'] for c in pilot}
    assert len(system_ids) == 1, '试点用例分属多个系统：%s' % system_ids
    system_id = system_ids.pop()
    by_id = {c['id']: c for c in pilot}
    by_title = {}
    for c in pilot:
        by_title.setdefault(c['title'], []).append(c)

    updated, skipped, changes = [], [], []
    normalize = lambda rows: [{k: v for k, v in a.items() if not (k == 'op' and v == 'eq')} for a in rows or []]
    for generated in plan['cases']:
        expected_id = uuid.uuid5(uuid.NAMESPACE_URL,
                                 'regressradar-openapi:%s:%s:%s' % (plan['fingerprint'], system_id, generated['key'])).hex
        existing = by_id.get(expected_id)
        if existing is None:
            matches = by_title.get(generated['title'], [])
            existing = matches[0] if len(matches) == 1 else None
        if existing is None:
            skipped.append({'title': generated['title'], 'reason': '未匹配到已导入用例'})
            continue
        if normalize(existing.get('assertions')) == normalize(generated['assertions']) and not args.refresh_requests:
            skipped.append({'title': existing['title'], 'reason': '断言已是修复后形态'})
            continue
        payload = {key: existing[key] for key in ('title', 'systemId', 'type', 'priority', 'tags', 'steps', 'expected', 'automation')
                   if key in existing}
        for key in ('moduleId', 'collectionId', 'itemId'):
            if existing.get(key):
                payload[key] = existing[key]
        if existing.get('extract'):
            payload['extract'] = existing['extract']
        payload['assertions'] = generated['assertions']
        if args.refresh_requests:
            payload['request'] = generated['request']
        change = {'id': existing['id'], 'title': existing['title'],
                  'assertionsBefore': existing.get('assertions'), 'assertionsAfter': generated['assertions'],
                  'requestRefreshed': args.refresh_requests}
        if args.dry_run:
            changes.append(change)
            continue
        status, saved = api(base, '/cases/' + existing['id'], payload, method='PUT')
        assert status == 200, {'title': existing['title'], 'status': status, 'detail': saved}
        assert normalize(saved['assertions']) == normalize(generated['assertions']), existing['title']
        updated.append(existing['id'])
        changes.append(change)

    evidence = {'startedAt': time.strftime('%Y-%m-%dT%H:%M:%S%z'), 'backend': base,
                'mode': 'dry-run' if args.dry_run else 'apply', 'refreshRequests': args.refresh_requests,
                'sourceTag': tag, 'systemId': system_id, 'pilotCaseCount': len(pilot),
                'updatedCount': len(updated), 'plannedCount': len(changes), 'skipped': skipped, 'changes': changes}
    suffix = '-dryrun' if args.dry_run else ''
    port = base.rsplit(':', 1)[-1].strip('/')
    out = ROOT / 'artifacts' / ('tradeagent-assertion-migration-%s%s.json' % (port, suffix))
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2))
    print(json.dumps({'mode': evidence['mode'], 'pilotCaseCount': len(pilot),
                      'updated': len(updated), 'planned': len(changes), 'skipped': len(skipped),
                      'evidence': str(out)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())