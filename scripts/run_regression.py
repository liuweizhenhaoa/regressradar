"""运行 RegressRadar 分层回归套件（smoke / full）。

smoke：约 10 条核心交易链路（带 smoke 标签，缺失时自动补齐）。
full ：当前未归档系统的全部可自动执行用例；MANUAL / UNIT / manual 永不执行。
        默认不执行场景，传 --with-scenarios 才加入未归档系统的场景。

示例：
    .venv/bin/python scripts/run_regression.py --suite smoke
    .venv/bin/python scripts/run_regression.py --suite full --with-scenarios
    .venv/bin/python scripts/run_regression.py --suite smoke --batch E2E-local-20261211-001
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import radar_suite


def provision_smoke_data(base_url: str, trade_url: str) -> None:
    """Create fresh TradeAgent orders/refunds before a smoke run.

    Smoke cases carry fixed anchors inside their request bodies. Reusing those
    anchors makes the second run fail with 40901 (for example closing an already
    CLOSED order), so each smoke run provisions a fresh chain through the real
    TradeAgent API and rewrites the case requests.
    """
    script = Path(__file__).with_name('provision_tradeagent_data.py')
    print(f'provision=fresh TradeAgent anchors via {script.name}')
    completed = subprocess.run([sys.executable, str(script), '--base-url', base_url,
                                '--trade-url', trade_url], check=False)
    if completed.returncode:
        raise SystemExit(f'TradeAgent 造数失败（exit {completed.returncode}）；'
                         '请确认 TradeAgent 可用，或显式传 --no-provision 跳过。')


def main() -> int:
    parser = argparse.ArgumentParser(description='Run RegressRadar smoke/full regression suites')
    parser.add_argument('--url', default='http://127.0.0.1:8767')
    parser.add_argument('--suite', choices=('smoke', 'full'), default='smoke')
    parser.add_argument('--env', dest='environment_id', default=None,
                        help='环境 ID；默认选择与所选用例系统匹配的环境')
    parser.add_argument('--batch', default=None,
                        help='逻辑批次号；默认 E2E-{env}-{yyyyMMdd}-{HHMMSS}')
    parser.add_argument('--batch-env', default='local', help='默认批次号里的环境标识')
    parser.add_argument('--name', default=None)
    parser.add_argument('--parallel', type=int, default=1, choices=range(1, 9), metavar='1-8')
    parser.add_argument('--retries', type=int, default=0, choices=range(0, 3), metavar='0-2')
    parser.add_argument('--fail-fast', action='store_true')
    parser.add_argument('--with-scenarios', action='store_true', help='full 套件同时执行场景')
    parser.add_argument('--timeout', type=float, default=600, help='等待运行结束的秒数')
    parser.add_argument('--dry-run', action='store_true', help='只打印选择结果，不创建运行')
    parser.add_argument('--trade-url', default='http://127.0.0.1:18080',
                        help='TradeAgent 基址；smoke 运行前用它自造新锚点')
    parser.add_argument('--no-provision', action='store_true',
                        help='跳过 smoke 运行前的 TradeAgent 造数（仅调试用；可能因历史单号失败）')
    args = parser.parse_args()

    batch = args.batch or radar_suite.make_batch(args.batch_env)
    if args.suite == 'smoke' and not args.dry_run and not args.no_provision:
        provision_smoke_data(args.url, args.trade_url)
    case_ids, scenario_ids = radar_suite.select_cases(args.url, args.suite, args.with_scenarios,
                                                      ensure_tags=not args.dry_run)
    environment_id = radar_suite.choose_environment(args.url, case_ids, scenario_ids, args.environment_id)
    name = args.name or f'{args.suite.upper()} 回归 · {batch}'

    print(f'suite={args.suite} cases={len(case_ids)} scenarios={len(scenario_ids)} env={environment_id}')
    print(f'batch={batch}')
    if args.dry_run:
        print('caseIds=' + ','.join(case_ids))
        if scenario_ids:
            print('scenarioIds=' + ','.join(scenario_ids))
        return 0

    run = radar_suite.create_run(args.url, name=name, environment_id=environment_id,
                                 case_ids=case_ids, scenario_ids=scenario_ids, batch_no=batch,
                                 parallel=args.parallel, retries=args.retries, fail_fast=args.fail_fast)
    print('RUN_ID=' + str(run.get('id')))
    final = radar_suite.wait_run(args.url, run['id'], timeout=args.timeout)
    print(radar_suite.summarize(final))
    if final.get('status') != 'passed':
        failures = [item for item in final.get('results') or [] if item.get('status') != 'passed']
        for item in failures[:10]:
            print(f"FAILED {item.get('caseId') or item.get('scenarioId') or item.get('id')} "
                  f"status={item.get('status')} reason={item.get('error') or ''}")
        if len(failures) > 10:
            print(f'... 另有 {len(failures) - 10} 个失败/阻塞项，请在运行详情查看。')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
