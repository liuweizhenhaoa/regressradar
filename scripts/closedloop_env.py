#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""闭环 R5 环境自检与引导（契约 closedloop-v1.4 §7.8，B4 收口）。

--check     四系统健康 + 拓扑只读审计 + /tmp 脆弱资产盘点；exit 0=ok / 1=degraded / 2=down。
--bootstrap 只启动缺失组件（docker start 已停容器 / 从保全源码恢复转发器 / 拉起 Check supervisor），
            绝不 kill/重启在跑服务；容器不存在时不自动重建，输出恢复指引。

恢复指引与拓扑事实：autotest/docs/closedloop-environment.md；
保全副本：closedloop-iteration/scripts/reference/mock-forward.py、reports/round-1/。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib import error, request

ROOT = Path(__file__).resolve().parents[1]
REFERENCE_DIR = Path(os.environ.get(
    'CLOSEDLOOP_REFERENCE_DIR', str(ROOT.parent / 'closedloop-iteration' / 'scripts' / 'reference')))
ENV_DOC = ROOT / 'docs' / 'closedloop-environment.md'
FORWARDER_WORKDIR = Path('/tmp/wb_round2')
TMP_ASSETS = [
    '/tmp/mock-clone-data/mock.jar',
    '/tmp/mock-clone-data/mockdb.mv.db',
    '/tmp/trade-hosts-clone',
    '/tmp/trade-jre/jdk-21.0.2',
    str(FORWARDER_WORKDIR / 'mock-forward.py'),
]
CONTAINERS = {'trade': 'trade18080', 'mock': 'trade-mock-clone', 'radar': 'regressradar-api-1'}


def http_json(url: str, timeout: float = 5.0):
    req = request.Request(url, headers={'Accept': 'application/json'})
    try:
        with request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode('utf-8', errors='replace')
            try:
                return True, json.loads(body) if body else {}
            except ValueError:
                return True, {'raw': body[:200]}
    except error.HTTPError as exc:
        return False, {'httpStatus': exc.code}
    except (error.URLError, OSError, TimeoutError) as exc:
        return False, {'error': str(getattr(exc, 'reason', exc))}


def health_targets(urls: dict):
    return [
        ('mock', urls['mock'] + '/api/ready', lambda b: b.get('status') == 'READY'),
        ('trade', urls['trade'] + '/actuator/health', lambda b: b.get('status') == 'UP'),
        ('check', urls['check'] + '/healthz', lambda b: b.get('ok') is True),
        ('radar', urls['radar'] + '/api/health', lambda b: b.get('status') == 'ok'),
    ]


def docker_state(name: str):
    """只读：容器状态（missing/running/exited/...）。"""
    try:
        proc = subprocess.run(['docker', 'inspect', '-f', '{{.State.Status}}', name],
                              capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 'unknown(%s)' % exc
    if proc.returncode != 0:
        return 'missing'
    return proc.stdout.strip() or 'unknown'


def docker_ip(name: str, network: str = 'trade-e2e'):
    proc = subprocess.run(
        ['docker', 'inspect', '-f', '{{(index .NetworkSettings.Networks "%s").IPAddress}}' % network, name],
        capture_output=True, text=True, timeout=15)
    ip = proc.stdout.strip() if proc.returncode == 0 else ''
    return ip or None


def pgrep(pattern: str):
    proc = subprocess.run(['pgrep', '-f', pattern], capture_output=True, text=True, timeout=10)
    return [int(p) for p in proc.stdout.split()] if proc.returncode == 0 else []


def port_listening(port: int, host: str = '127.0.0.1') -> bool:
    import socket
    try:
        with socket.create_connection((host, port), timeout=3):
            return True
    except OSError:
        return False


def check(urls: dict) -> dict:
    """健康 + 拓扑只读审计。verdict: ok / degraded / down。"""
    systems = {}
    for name, url, accept in health_targets(urls):
        ok, body = http_json(url)
        healthy = bool(ok and accept(body or {}))
        systems[name] = {'healthy': healthy, 'url': url,
                         'detail': body if healthy else (body or {})}
    containers = {role: {'name': cname, 'state': docker_state(cname)}
                  for role, cname in CONTAINERS.items()}
    forwarder_pids = pgrep('mock-forward.py')
    supervisor_pids = pgrep('launchd_supervisor.sh')
    assets = {path: Path(path).exists() for path in TMP_ASSETS}
    missing_assets = [p for p, present in assets.items() if not present]
    down = [name for name, info in systems.items() if not info['healthy']]
    if down:
        verdict = 'down'
    elif missing_assets:
        verdict = 'degraded'
    else:
        verdict = 'ok'
    hints = []
    if down:
        hints.append('不健康系统：%s。先尝试 --bootstrap（只启动缺失组件）；'
                     '容器不存在时按 %s 恢复指引重建。' % (','.join(down), ENV_DOC))
    if missing_assets:
        hints.append('/tmp 脆弱资产缺失：%s。服务当前健康不受影响，但宿主重启后不可自动恢复；'
                     '保全副本与重建步骤见 %s。' % (','.join(missing_assets), ENV_DOC))
    return {'contract': 'closedloop-v1.4', 'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
            'verdict': verdict, 'systems': systems,
            'topology': {'containers': containers,
                         'forwarder': {'pids': forwarder_pids, 'port8081Listening': port_listening(8081)},
                         'checkSupervisor': {'pids': supervisor_pids}},
            'assets': assets, 'missingAssets': missing_assets, 'recoveryHints': hints}


def wait_healthy(url: str, accept, seconds: float = 60.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        ok, body = http_json(url)
        if ok and accept(body or {}):
            return True
        time.sleep(2)
    return False


def start_forwarder(actions: list):
    """从保全源码恢复宿主 8081 转发器；目标 IP 动态解析（不硬编码）。"""
    reference = REFERENCE_DIR / 'mock-forward.py'
    if not reference.exists():
        actions.append({'action': 'forwarder', 'ok': False,
                        'error': '保全源码缺失：%s（无法恢复，见环境文档）' % reference})
        return
    ip = docker_ip(CONTAINERS['mock'])
    if not ip:
        actions.append({'action': 'forwarder', 'ok': False,
                        'error': '无法解析 trade-mock-clone 的 trade-e2e IP（容器不存在？）'})
        return
    FORWARDER_WORKDIR.mkdir(parents=True, exist_ok=True)
    target = FORWARDER_WORKDIR / 'mock-forward.py'
    if not target.exists():
        shutil.copyfile(reference, target)
    log = open('/tmp/mock-forward-bootstrap.log', 'ab')
    env = {**os.environ, 'FORWARD_TARGET_HOST': ip, 'FORWARD_TARGET_PORT': '8081',
           'FORWARD_LISTEN_HOST': '0.0.0.0', 'FORWARD_LISTEN_PORT': '8081'}
    proc = subprocess.Popen([sys.executable or 'python3', str(target)], env=env,
                            stdout=log, stderr=log, cwd=str(FORWARDER_WORKDIR),
                            start_new_session=True)
    actions.append({'action': 'forwarder', 'ok': True, 'pid': proc.pid, 'target': ip,
                    'source': str(reference), 'log': '/tmp/mock-forward-bootstrap.log'})


def bootstrap(urls: dict) -> dict:
    """只启动缺失组件；全在跑时为幂等 no-op。返回 {actions, check}。"""
    actions = []
    before = check(urls)
    accepts = {name: accept for name, _, accept in health_targets(urls)}

    def ensure_container(role: str):
        info = before['topology']['containers'][role]
        name = info['name']
        if info['state'] == 'running':
            return
        if info['state'] == 'missing':
            actions.append({'action': 'docker-start', 'container': name, 'ok': False,
                            'error': '容器不存在，不自动重建；恢复指引见 %s' % ENV_DOC})
            return
        proc = subprocess.run(['docker', 'start', name], capture_output=True, text=True, timeout=120)
        actions.append({'action': 'docker-start', 'container': name,
                        'ok': proc.returncode == 0, 'stderr': proc.stderr.strip()[:300]})

    for role in ('mock', 'trade', 'radar'):
        if not before['systems'][role]['healthy']:
            ensure_container(role)
    # mock 健康依赖宿主转发器：容器在跑但 mock 不健康且 8081 未监听 → 恢复转发器
    if not before['systems']['mock']['healthy'] and not port_listening(8081):
        if before['topology']['containers']['mock']['state'] in ('running', 'restarting'):
            start_forwarder(actions)
    if not before['systems']['check']['healthy']:
        if before['topology']['checkSupervisor']['pids']:
            actions.append({'action': 'check-supervisor', 'ok': True,
                            'note': 'supervisor 在跑，等待其自愈重启 worker（~2s）'})
        else:
            script = ROOT.parent / 'check-platform' / 'scripts' / 'launchd_supervisor.sh'
            if script.exists():
                log = open('/tmp/check-bootstrap.log', 'ab')
                proc = subprocess.Popen(['/bin/sh', str(script)], stdout=log, stderr=log,
                                        cwd=str(script.parents[1]), start_new_session=True)
                actions.append({'action': 'check-supervisor', 'ok': True, 'pid': proc.pid,
                                'script': str(script), 'log': '/tmp/check-bootstrap.log'})
            else:
                actions.append({'action': 'check-supervisor', 'ok': False,
                                'error': 'supervisor 脚本缺失：%s' % script})
    # 等待恢复生效（只对执行过动作的系统复检）
    touched = {a.get('container') for a in actions if a['action'] == 'docker-start' and a['ok']}
    role_by_name = {v: k for k, v in CONTAINERS.items()}
    for name in touched:
        role = role_by_name.get(name)
        if role:
            url = dict((n, u) for n, u, _ in health_targets(urls))[role]
            wait_healthy(url, accepts[role], seconds=90)
    if any(a['action'] == 'forwarder' and a['ok'] for a in actions):
        wait_healthy(urls['mock'] + '/api/ready', accepts['mock'], seconds=30)
    if any(a['action'] == 'check-supervisor' and a['ok'] for a in actions):
        wait_healthy(urls['check'] + '/healthz', accepts['check'], seconds=30)
    after = check(urls)
    return {'actions': actions, 'before': before['verdict'], 'check': after}


def print_summary(result: dict):
    print('[env] verdict=%s' % result['verdict'])
    for name, info in result['systems'].items():
        print('  %-6s %s %s' % (name, 'UP  ' if info['healthy'] else 'DOWN', info['url']))
    for role, info in result['topology']['containers'].items():
        print('  container %-18s %s' % (info['name'], info['state']))
    print('  forwarder pids=%s port8081=%s | check supervisor pids=%s'
          % (result['topology']['forwarder']['pids'],
             result['topology']['forwarder']['port8081Listening'],
             result['topology']['checkSupervisor']['pids']))
    if result['missingAssets']:
        print('  [WARN] /tmp 资产缺失: %s' % ', '.join(result['missingAssets']))
    for hint in result['recoveryHints']:
        print('  [hint] %s' % hint)


def main() -> int:
    parser = argparse.ArgumentParser(description='闭环 R5 环境自检与引导（契约 closedloop-v1.4 §7.8）')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--check', action='store_true', help='健康+拓扑审计（默认）')
    mode.add_argument('--bootstrap', action='store_true', help='只启动缺失组件后复检（绝不重启在跑服务）')
    parser.add_argument('--json', dest='json_file', default=None, help='审计结果 JSON 输出路径')
    parser.add_argument('--mock-url', default='http://127.0.0.1:8081')
    parser.add_argument('--trade-url', default='http://127.0.0.1:18080')
    parser.add_argument('--check-url', default='http://127.0.0.1:8000')
    parser.add_argument('--radar-url', default='http://127.0.0.1:8767')
    args = parser.parse_args()
    urls = {'mock': args.mock_url, 'trade': args.trade_url,
            'check': args.check_url, 'radar': args.radar_url}
    if args.bootstrap:
        outcome = bootstrap(urls)
        for action in outcome['actions']:
            print('[bootstrap] %s' % json.dumps(action, ensure_ascii=False))
        if not outcome['actions']:
            print('[bootstrap] 全部组件在跑，无恢复动作（幂等 no-op）')
        result = outcome['check']
        result['bootstrap'] = {'actions': outcome['actions'], 'before': outcome['before']}
    else:
        result = check(urls)
    print_summary(result)
    if args.json_file:
        path = Path(args.json_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2))
        print('[out] %s' % path)
    return {'ok': 0, 'degraded': 1, 'down': 2}[result['verdict']]


if __name__ == '__main__':
    sys.exit(main())