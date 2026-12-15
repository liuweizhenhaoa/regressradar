#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""闭环 R5 统一编排入口（契约 closedloop-v1.4 §7.4）。

一条命令：环境健康预检 → Mock 规则确保（造数）→ TradeAgent 四类场景交易驱动
→ Check 自动校验 → 汇总报告（通过项/差异明细/反馈提案路径）。
包装 run_trade_scenarios.py（§7.6，R2–R4 能力全复用），可选 --with-radar 追加
Radar smoke（同一逻辑批次，B5 Radar 段）。退出码 0=pass / 1=fail / 2=error。

示例：
    bash scripts/closedloop.sh                                   # 默认 all（S1–S4 共 9 子链）
    bash scripts/closedloop.sh --scenario S4 --s4-key pay-timeout  # 单场景一键重放
    bash scripts/closedloop.sh --with-radar --bootstrap
输出目录稳定：artifacts/closedloop/<batch>/（summary-<batch>.json/md 等）。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import closedloop_env  # noqa: E402
import radar_suite  # noqa: E402
import e2e_pipeline  # noqa: E402

CONTRACT = 'closedloop-v1.4'


def load_json(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def collect_diffs(report: dict) -> list:
    """汇总差异明细：recon diffs + 逐单预期不符 + 失败场景（链路 C 消费口径）。"""
    diffs = []
    check = report.get('check') or {}
    for diff in (check.get('recon') or {}).get('diffs') or []:
        diffs.append({'source': 'recon', 'key': (diff.get('key') or {}).get('order_no'),
                      'diffType': diff.get('diff_type'), 'detail': diff.get('detail')})
    expectations = check.get('expectations') or {}
    for row in expectations.get('rows') or []:
        if not row.get('ok'):
            diffs.append({'source': 'expectation', 'key': row.get('orderNo'),
                          'diffType': 'expectation_mismatch',
                          'detail': {'scenarioKey': row.get('scenarioKey'),
                                     'expected': row.get('expected'),
                                     'left': row.get('left'), 'right': row.get('right')}})
    for row in expectations.get('absent') or []:
        if not row.get('ok'):
            diffs.append({'source': 'expectation', 'key': row.get('orderNo'),
                          'diffType': 'expectation_absent',
                          'detail': {'scenarioKey': row.get('scenarioKey')}})
    for sc in report.get('scenarios') or []:
        if sc.get('verdict') != 'pass':
            failed = [c.get('label') for s in sc.get('steps') or []
                      for c in s.get('checks') or [] if not c.get('ok')]
            diffs.append({'source': 'scenario', 'key': sc.get('key'),
                          'diffType': 'scenario_failure',
                          'detail': {'verdict': sc.get('verdict'), 'error': sc.get('error'),
                                     'failedChecks': failed}})
    return diffs


def build_summary(args, batch: str, run_dir: Path, env_result, report, radar, rc: int) -> dict:
    report = report or {}
    check = report.get('check') or {}
    recon = check.get('recon') or {}
    expectations = check.get('expectations') or {}
    exp_failed = sum(1 for r in (expectations.get('rows') or []) + (expectations.get('absent') or [])
                     if not r.get('ok'))
    feedback = report.get('feedback')
    if feedback and not feedback.get('error'):
        feedback = {**feedback,
                    'applyHint': '.venv/bin/python scripts/feedback_loop.py --batch %s '
                                 '--report-dir %s --apply' % (batch, run_dir)}
    summary = {
        'contract': CONTRACT, 'batch': batch,
        'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
        'scenarioArg': args.scenario, 'runDir': str(run_dir),
        'env': ({'verdict': env_result['verdict'],
                 'systems': {k: v['healthy'] for k, v in env_result['systems'].items()}}
                if env_result else None),
        'scenarios': {
            'report': 'scenarios-%s.json' % batch,
            'exitCode': report.get('_scenarioExitCode', rc),
            'summary': report.get('summary'),
            'items': [{'key': sc.get('key'), 'verdict': sc.get('verdict'),
                       'orderNo': (sc.get('anchors') or {}).get('orderNo'),
                       'error': sc.get('error')} for sc in report.get('scenarios') or []],
        } if report else None,
        'check': {
            'report': 'check-%s.json' % batch,
            'verdict': (check.get('summary') or {}).get('verdict'),
            'reconRunId': recon.get('runId'), 'reconStatus': recon.get('status'),
            'leftRows': recon.get('leftRows'), 'rightRows': recon.get('rightRows'),
            'diffCount': recon.get('diffCount'),
            'orphanStatus': (check.get('orphan') or {}).get('status'),
            'expectationsFailed': exp_failed,
        } if check else None,
        'radar': radar,
        'diffs': collect_diffs(report),
        'feedback': feedback,
        'verdict': {0: 'pass', 1: 'fail'}.get(rc, 'error'),
        'exitCode': rc,
    }
    return summary


def render_markdown(s: dict) -> str:
    lines = ['# 闭环汇总 · %s' % s['batch'], '',
             '- 契约：%s | 结论：**%s**（exit=%s） | 生成：%s'
             % (s['contract'], s['verdict'].upper(), s['exitCode'], s['generatedAt']),
             '- 场景参数：%s | 输出目录：`%s`' % (s['scenarioArg'], s['runDir'])]
    if s.get('env'):
        lines.append('- 环境预检：%s（%s）' % (
            s['env']['verdict'],
            ', '.join('%s=%s' % (k, 'UP' if v else 'DOWN') for k, v in s['env']['systems'].items())))
    sc = s.get('scenarios')
    if sc:
        summ = sc.get('summary') or {}
        lines += ['', '## 场景（%s/%s pass）' % (summ.get('passed', 0), summ.get('total', 0)), '',
                  '| 场景 | 结论 | 订单号 | 错误 |', '|---|---|---|---|']
        for item in sc['items']:
            lines.append('| %s | %s | %s | %s |' % (
                item['key'], item['verdict'], item.get('orderNo') or '—', item.get('error') or '—'))
    ck = s.get('check')
    if ck:
        lines += ['', '## Check 校验：%s' % (ck.get('verdict') or '—'), '',
                  '- 批次对账 run %s：%s，rows %s/%s，diff=%s'
                  % (ck.get('reconRunId'), ck.get('reconStatus'), ck.get('leftRows'),
                     ck.get('rightRows'), ck.get('diffCount')),
                  '- 孤儿探针：%s | 逐单预期不符：%s' % (ck.get('orphanStatus'), ck.get('expectationsFailed'))]
    if s.get('radar'):
        r = s['radar']
        if r.get('error'):
            lines += ['', '## Radar：ERROR（%s：%s）' % (r.get('step'), r['error'])]
        else:
            lines += ['', '## Radar：%s（run %s，batchNo=%s，stats=%s）'
                      % (r.get('status'), r.get('runId'), r.get('batchNo'),
                         json.dumps(r.get('stats'), ensure_ascii=False))]
    if s.get('diffs'):
        lines += ['', '## 差异明细（%d）' % len(s['diffs']), '']
        for d in s['diffs']:
            lines.append('- [%s/%s] key=%s detail=%s'
                         % (d['source'], d['diffType'], d.get('key'),
                            json.dumps(d.get('detail'), ensure_ascii=False)))
    fb = s.get('feedback')
    if fb and not fb.get('error'):
        lines += ['', '## 反馈提案（只提案，未应用）', '',
                  '- 信封：%s' % fb.get('file'),
                  '- items=%s，rule_create 提案=%s' % (fb.get('items'), fb.get('ruleCreateProposals'))]
        for key, path in (fb.get('files') or {}).items():
            lines.append('- %s：%s' % (key, path))
        lines += ['', '应用（只增不改+探针双验证，需显式执行）：', '',
                  '```bash', 'cd %s' % ROOT, fb.get('applyHint', ''), '```']
    elif fb and fb.get('error'):
        lines += ['', '## 反馈生成失败：%s' % fb['error']]
    lines += ['', '## 复跑', '', '```bash', 'cd %s' % ROOT,
              'bash scripts/closedloop.sh --scenario %s   # 新批次重放（勿复用本批次：行数护栏按单次预期）'
              % s['scenarioArg'],
              '# 对本批次补校验（不重放交易）：',
              '.venv/bin/python scripts/check_trade_batch.py --batch %s' % s['batch'],
              '```', '']
    return '\n'.join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description='闭环 R5 统一编排入口（契约 closedloop-v1.4 §7.4）')
    parser.add_argument('--scenario', default='all', choices=['all', 'S1', 'S2', 'S3', 'S4'])
    parser.add_argument('--s4-key', default=None, help='只跑 S4 的单个场景键（透传 §7.6）')
    parser.add_argument('--batch', default=None, help='逻辑批次（缺省 make_batch 生成）')
    parser.add_argument('--with-radar', action='store_true', help='追加 Radar smoke（同一逻辑批次，B5）')
    parser.add_argument('--bootstrap', action='store_true', help='预检前引导恢复缺失组件（§7.8）')
    parser.add_argument('--skip-env-check', action='store_true', help='跳过环境预检')
    parser.add_argument('--skip-check', action='store_true', help='跳过 Check 自动校验（透传）')
    parser.add_argument('--skip-feedback', action='store_true', help='跳过失败自动反馈提案（透传）')
    parser.add_argument('--skip-seed', action='store_true', help='跳过 mock 规则确保（透传）')
    parser.add_argument('--out-root', default=str(ROOT / 'artifacts' / 'closedloop'))
    parser.add_argument('--trade-url', default='http://127.0.0.1:18080')
    parser.add_argument('--mock-url', default='http://127.0.0.1:8081')
    parser.add_argument('--check-url', default='http://127.0.0.1:8000')
    parser.add_argument('--radar-url', default='http://127.0.0.1:8767')
    parser.add_argument('--radar-env', default=None)
    parser.add_argument('--timeout', type=int, default=600)
    parser.add_argument('--secret', default=os.environ.get('TRADE_CALLBACK_SECRET', 'container-callback-secret'))
    args = parser.parse_args()

    batch = args.batch or radar_suite.make_batch('local')
    run_dir = Path(args.out_root) / batch
    run_dir.mkdir(parents=True, exist_ok=True)
    urls = {'mock': args.mock_url, 'trade': args.trade_url,
            'check': args.check_url, 'radar': args.radar_url}
    print('[closedloop] batch=%s scenario=%s runDir=%s' % (batch, args.scenario, run_dir))

    # 1. 环境预检（§7.8）
    env_result = None
    if not args.skip_env_check:
        if args.bootstrap:
            outcome = closedloop_env.bootstrap(urls)
            for action in outcome['actions']:
                print('[bootstrap] %s' % json.dumps(action, ensure_ascii=False))
            if not outcome['actions']:
                print('[bootstrap] 全部组件在跑，无恢复动作（幂等 no-op）')
            env_result = outcome['check']
        else:
            env_result = closedloop_env.check(urls)
        (run_dir / 'env-check.json').write_text(json.dumps(env_result, ensure_ascii=False, indent=2))
        closedloop_env.print_summary(env_result)
        if env_result['verdict'] == 'down':
            summary = build_summary(args, batch, run_dir, env_result, None, None, 2)
            write_summary(summary, run_dir, batch)
            print('[closedloop] 环境 down，未执行场景（exit=2）')
            return 2

    # 2. 场景驱动（§7.6 包装：造数/交易/Check/反馈已集成）
    cmd = [sys.executable, str(HERE / 'run_trade_scenarios.py'),
           '--batch', batch, '--report-dir', str(run_dir), '--scenario', args.scenario,
           '--trade-url', args.trade_url, '--mock-url', args.mock_url, '--check-url', args.check_url,
           '--timeout', str(args.timeout), '--secret', args.secret]
    if args.s4_key:
        cmd += ['--s4-key', args.s4_key]
    for flag in ('skip_check', 'skip_feedback', 'skip_seed'):
        if getattr(args, flag):
            cmd.append('--' + flag.replace('_', '-'))
    log_path = run_dir / 'run.stdout'
    with open(log_path, 'w') as log:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for line in proc.stdout:
            sys.stdout.write(line)
            log.write(line)
        rc = proc.wait()
    report = load_json(run_dir / ('scenarios-%s.json' % batch))
    if report is not None:
        report['_scenarioExitCode'] = rc

    # 3. 可选 Radar 段（同一逻辑批次，B5 Radar 段）
    radar = None
    if args.with_radar:
        if rc != 0:
            print('[radar] 场景退出码=%s，跳过 Radar 段' % rc)
        else:
            ns = SimpleNamespace(radar_url=args.radar_url, trade_url=args.trade_url,
                                 radar_env=args.radar_env, timeout=args.timeout)
            try:
                provision = e2e_pipeline.provision_anchors(ns, batch)
                chain = e2e_pipeline.radar_chain(ns, batch)
                radar = {'runId': chain.get('run_id'), 'batchNo': chain.get('batch'),
                         'status': chain.get('status'), 'stats': chain.get('stats'),
                         'provision': provision}
                print('[radar] run=%s status=%s batchNo=%s stats=%s'
                      % (radar.get('runId'), radar.get('status'), radar.get('batchNo'),
                         json.dumps(radar.get('stats'))))
            except e2e_pipeline.PipelineFailure as exc:
                radar = {'error': str(exc), 'step': exc.step, 'context': exc.context}
                rc = 1 if exc.step == 'radar' else 2
                print('[radar] %s 失败: %s' % (exc.step, exc), file=sys.stderr)
            (run_dir / ('radar-%s.json' % batch)).write_text(
                json.dumps(radar, ensure_ascii=False, indent=2))

    # 4. 汇总报告（无论成败必产出）
    summary = build_summary(args, batch, run_dir, env_result, report, radar, rc)
    write_summary(summary, run_dir, batch)
    print('[closedloop] verdict=%s exit=%s summary=%s'
          % (summary['verdict'], rc, run_dir / ('summary-%s.md' % batch)))
    return rc


def write_summary(summary: dict, run_dir: Path, batch: str):
    json_path = run_dir / ('summary-%s.json' % batch)
    md_path = run_dir / ('summary-%s.md' % batch)
    json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    md_path.write_text(render_markdown(summary))
    latest = {'batch': batch, 'runDir': str(run_dir), 'summaryJson': str(json_path),
              'summaryMd': str(md_path), 'verdict': summary['verdict'],
              'exitCode': summary['exitCode'], 'generatedAt': summary['generatedAt']}
    (run_dir.parent / 'latest.json').write_text(json.dumps(latest, ensure_ascii=False, indent=2))
    print('[out] summary_json=%s' % json_path)
    print('[out] summary_md=%s' % md_path)


if __name__ == '__main__':
    sys.exit(main())