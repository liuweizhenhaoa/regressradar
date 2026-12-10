"""Preview or apply a bulk baseUrl rewrite through the running RegressRadar API.

Default migration: host.docker.internal -> 127.0.0.1. That rewrite is only safe
when the API process shares the host network namespace (local development). In
standalone Docker, 127.0.0.1 points at the container itself, so the script
refuses unless --force is explicit.
"""
import argparse
import json
import re
import sys

import httpx

LOOPBACK = re.compile(r'\b(?:localhost|127\.0\.0\.1|::1)\b')


def main():
    parser = argparse.ArgumentParser(description='Bulk rewrite environment baseUrl via the RegressRadar API')
    parser.add_argument('--url', default='http://127.0.0.1:8767')
    parser.add_argument('--from', dest='match', default='host.docker.internal')
    parser.add_argument('--to', dest='replace', default='127.0.0.1')
    parser.add_argument('--actor', default='baseUrl-migration')
    parser.add_argument('--apply', action='store_true', help='write changes; default only previews')
    parser.add_argument('--force', action='store_true', help='allow loopback targets in standalone mode')
    parser.add_argument('--yes', action='store_true', help='skip the interactive confirmation with --apply')
    args = parser.parse_args()

    with httpx.Client(base_url=args.url, trust_env=False, timeout=15) as client:
        health = client.get('/api/health').json()
        payload = {'match': args.match, 'replace': args.replace, 'actor': args.actor, 'apply': False}
        preview = client.post('/api/environments/bulk-update', json=payload)
        preview.raise_for_status()
        plan = preview.json()
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        if not args.apply:
            print('\nDRY RUN: no environment was changed. Re-run with --apply to write.', file=sys.stderr)
            return 0
        if plan['count'] == 0:
            print('No environment matches the requested text.', file=sys.stderr)
            return 0
        if health.get('mode') == 'standalone' and LOOPBACK.search(args.replace) and not args.force:
            print('REFUSED: standalone containers resolve 127.0.0.1/localhost to the container itself.\n'
                  'Use host.docker.internal on macOS Docker, or map a host-gateway hostname on Linux.\n'
                  'Pass --force only if you have verified another network route.', file=sys.stderr)
            return 2
        if not args.yes and input('Apply to %d environments? [y/N] ' % plan['count']).strip().lower() not in ('y', 'yes'):
            return 0
        payload['apply'] = True
        result = client.post('/api/environments/bulk-update', json=payload)
        result.raise_for_status()
        print(json.dumps(result.json(), ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
