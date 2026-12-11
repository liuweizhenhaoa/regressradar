"""切换指向 TradeAgent :18080 的环境 baseUrl（宿主 / 容器两种写法）。

模式：
  host  -> http://host.docker.internal:18080   （Radar 跑在 Docker 容器内，默认）
  local -> http://127.0.0.1:18080              （Radar 直接跑在宿主机）

默认只预览；加 --apply 才写入。独立部署（standalone）下，容器内的 127.0.0.1
指向容器自身，因此 local 模式会被拒绝，确有必要时显式加 --force。

示例：
  .venv/bin/python scripts/switch_tradeagent_baseurl.py --mode local
  .venv/bin/python scripts/switch_tradeagent_baseurl.py --mode local --apply --force
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from urllib import error, request

HOST = 'http://host.docker.internal:18080'
LOCAL = 'http://127.0.0.1:18080'
TARGET = re.compile(r':18080(?:/|$)')


class SwitchError(RuntimeError):
    pass


def api(base: str, path: str, method: str = 'GET', payload: dict | None = None) -> object:
    data = json.dumps(payload).encode() if payload is not None else None
    req = request.Request(base.rstrip('/') + path, data=data, method=method,
                          headers={'Content-Type': 'application/json', 'Accept': 'application/json'})
    try:
        with request.urlopen(req, timeout=20) as response:
            body = response.read().decode()
    except error.HTTPError as exc:
        raise SwitchError(f'{method} {path} -> HTTP {exc.code}: {exc.read().decode(errors="replace")[:500]}') from exc
    except error.URLError as exc:
        raise SwitchError(f'{method} {path} -> {exc.reason}') from exc
    return json.loads(body) if body else None


def main() -> int:
    parser = argparse.ArgumentParser(description='Switch TradeAgent :18080 environment baseUrl between host and local')
    parser.add_argument('--url', default='http://127.0.0.1:8767')
    parser.add_argument('--mode', choices=('host', 'local'), required=True)
    parser.add_argument('--env', dest='environment_id', default=None, help='只处理指定环境 ID')
    parser.add_argument('--actor', default='baseUrl-switch')
    parser.add_argument('--apply', action='store_true', help='写入变更；默认只预览')
    parser.add_argument('--force', action='store_true', help='standalone 下允许 local 模式')
    args = parser.parse_args()

    source, target = (LOCAL, HOST) if args.mode == 'host' else (HOST, LOCAL)
    health = api(args.url, '/api/health') or {}
    environments = api(args.url, '/api/environments') or []
    plan = []
    for env in environments:
        if args.environment_id and env.get('id') != args.environment_id:
            continue
        current = (env.get('baseUrl') or '').rstrip('/')
        if current == target:
            plan.append({'id': env['id'], 'name': env.get('name'), 'baseUrl': current, 'action': 'unchanged'})
        elif current == source and TARGET.search(current):
            plan.append({'id': env['id'], 'name': env.get('name'), 'baseUrl': target, 'action': 'update'})
        elif TARGET.search(current):
            plan.append({'id': env['id'], 'name': env.get('name'), 'baseUrl': current, 'action': 'skipped'})
    updates = [item for item in plan if item['action'] == 'update']
    print(json.dumps({'mode': args.mode, 'from': source, 'to': target, 'plan': plan}, ensure_ascii=False, indent=2))
    if not updates:
        print('没有需要切换的环境。', file=sys.stderr)
        return 0
    if not args.apply:
        print(f'DRY RUN: 预览 {len(updates)} 个环境；加 --apply 写入。', file=sys.stderr)
        return 0
    if args.mode == 'local' and health.get('mode') == 'standalone' and not args.force:
        print('REFUSED: standalone 容器内的 127.0.0.1 指向容器自身，无法访问宿主机 TradeAgent。\n'
              '确认已有其他网络路由后再加 --force。', file=sys.stderr)
        return 2
    by_id = {item['id']: item for item in environments}
    for item in updates:
        env = by_id[item['id']]
        payload = {'name': env['name'], 'baseUrl': target,
                   'variables': env.get('variables') or {}, 'actor': args.actor}
        if env.get('systemId'):
            payload['systemId'] = env['systemId']
        api(args.url, '/api/environments/' + env['id'], method='PUT', payload=payload)
        print(f"updated {env['id']} {env.get('name')} -> {target}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
