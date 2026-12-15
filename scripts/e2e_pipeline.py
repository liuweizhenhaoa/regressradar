"""四系统端到端链路：mock 规则 -> TradeAgent 下单/支付/退款 -> check 对账 -> Radar smoke。

失败即停，并输出步骤、HTTP 状态/响应片段、订单号、批次号与运行 ID。
本脚本只调用各系统公开 API，不改 mock/check/TradeAgent 源码。

示例：
    scripts/e2e.sh
    scripts/e2e.sh --batch E2E-local-20261211-001
    scripts/e2e.sh --skip-check --skip-radar     # 只验证 mock + TradeAgent
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib import error, request

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import radar_suite  # noqa: E402
import provision_tradeagent_data as provision  # noqa: E402
import check_trade_batch  # noqa: E402  R3 批次自动校验（契约 closedloop-v1.2 §7.7）
from provision_tradeagent_data import Trade  # noqa: E402

REQUIRED_MOCK_PATHS = {'/pay', '/refund', '/query', '/close'}


class PipelineFailure(RuntimeError):
    def __init__(self, step: str, message: str, **context):
        super().__init__(message)
        self.step = step
        self.context = context


class BatchedTrade(Trade):
    """给 TradeAgent 的每次调用注入统一逻辑批次号。"""

    def __init__(self, base: str, secret: str, batch: str):
        super().__init__(base, secret)
        self.batch = batch

    def call(self, method, path, body=None, headers=None):
        return super().call(method, path, body, {**(headers or {}), 'X-Trade-Batch': self.batch})


def http_json(opener, method: str, url: str, payload=None, headers=None, timeout: float = 60):
    data = json.dumps(payload).encode('utf-8') if payload is not None else None
    req = request.Request(url, data=data, method=method,
                          headers={'Content-Type': 'application/json', 'Accept': 'application/json',
                                   **(headers or {})})
    try:
        with opener.open(req, timeout=timeout) as response:
            body = response.read().decode('utf-8')
            return response.status, json.loads(body) if body else None
    except error.HTTPError as exc:
        body = exc.read().decode('utf-8', errors='replace')
        raise PipelineFailure('http', f'{method} {url} -> HTTP {exc.code}', url=url, status=exc.code,
                              response=body[:800]) from exc
    except error.URLError as exc:
        raise PipelineFailure('http', f'{method} {url} -> {exc.reason}', url=url) from exc


def check_health(opener, args) -> dict:
    targets = [
        ('mock', args.mock_url + '/api/ready', lambda body: body.get('status') == 'READY'),
        ('tradeagent', args.trade_url + '/actuator/health', lambda body: body.get('status') == 'UP'),
    ]
    if not args.skip_check:
        targets.append(('check', args.check_url + '/healthz', lambda body: body.get('ok') is True))
    if not args.skip_radar:
        targets.append(('radar', args.radar_url + '/api/health', lambda body: body.get('status') == 'ok'))
    seen = {}
    for name, url, accept in targets:
        _, body = http_json(opener, 'GET', url, timeout=10)
        if not accept(body or {}):
            raise PipelineFailure('health', f'{name} 健康检查未通过', url=url, response=body)
        seen[name] = body
    return seen


def check_mock_rules(opener, args) -> dict:
    _, projects = http_json(opener, 'GET', args.mock_url + '/api/projects')
    projects = projects or []
    project = next((item for item in projects if str(item.get('id')) == str(args.mock_project)), None)
    if project is None:
        project = next((item for item in projects if item.get('code') == 'DEMO'), None)
    if project is None and projects:
        project = projects[0]
    if project is None:
        raise PipelineFailure('mock', 'mock 没有可用项目')
    _, rules = http_json(opener, 'GET', f"{args.mock_url}/api/projects/{project['id']}/http-rules")
    enabled = {(item.get('method') or 'GET').upper() + ' ' + (item.get('path') or ''): item
               for item in rules or [] if item.get('enabled')}
    missing = [item for item in REQUIRED_MOCK_PATHS if 'POST ' + item not in enabled]
    if missing:
        raise PipelineFailure('mock', 'mock 核心规则未启用', project=project.get('name'),
                              missing=missing, enabled=sorted(enabled))
    return {'project': project.get('name'), 'rules': sorted(REQUIRED_MOCK_PATHS)}


def trade_chain(args, batch: str) -> dict:
    # TradeAgent 按 SKU 累计库存；每轮使用独立 SKU，避免 40910。
    sku = 'SKU-E2E-' + batch.replace('-', '')[-16:]
    provision.ITEM = {**provision.ITEM, 'skuId': sku, 'productId': 'SPU-' + sku,
                      'skuName': 'E2E 联调商品', 'productName': 'E2E 联调商品'}
    trade = BatchedTrade(args.trade_url, os.environ.get('TRADE_CALLBACK_SECRET', 'container-callback-secret'), batch)
    try:
        anchor = trade.new_order('E2E', pay=True)
        refund_no = trade.refund_apply(anchor)
        trade.call('GET', '/api/refund/%s' % refund_no)
    except Exception as exc:
        raise PipelineFailure('tradeagent', str(exc), calls=trade.calls, sku=sku) from exc
    return {
        'skuId': sku,
        'orderNo': anchor.get('orderNo'),
        'itemOrderNo': anchor.get('itemOrderNo'),
        'paymentOrderNo': anchor.get('paymentOrderNo'),
        'refundNo': refund_no,
        'calls': trade.calls,
    }


def check_chain(opener, args, batch: str) -> dict:
    _, auth = http_json(opener, 'GET', args.check_url + '/api/auth/me')
    token = (auth or {}).get('csrf_token')
    if auth and auth.get('auth_enabled') and not auth.get('username'):
        raise PipelineFailure('check', 'check 平台启用了登录，但当前请求未认证；请先在浏览器登录或注入会话。')
    # 全量对账只传 X-Check-Environment（环境标记）。**不得携带 X-Check-Batch**：
    # 当前构建 _bind_requested_batch 会把该头注入两侧 SQL 参数收窄数据（R3 run 83 实测：
    # 全量 run 被收窄到 1 行，min_rows=123 护栏必 fail）。批次标记+收窄由下方独立批次对账 run 承担。
    headers = {'X-CSRF-Token': token or '', 'X-Check-Environment': batch,
               'Idempotency-Key': batch + '-CHECK'}
    status, run = http_json(opener, 'POST', f'{args.check_url}/api/cases/{args.check_case}/dry-run',
                            payload={}, headers=headers, timeout=120)
    if (run or {}).get('status') != 'pass':
        raise PipelineFailure('check', '对账未通过', http_status=status, run=run)
    full = {key: run.get(key) for key in
            ('id', 'status', 'conclusion', 'batch_no', 'left_rows', 'right_rows', 'diff_count', 'duration_ms')}
    # R3：批次对账（case 3 + params.batch_no + min_rows=1，e2e 主链路批次恰 1 个已付主订单）
    # + 批次孤儿探针（case 4）。复用 check_trade_batch（契约 §7.7），失败即停。
    batch_check = check_trade_batch.verify_batch(args.check_url, batch, min_rows=1,
                                                 case_id=args.check_case,
                                                 scenario_key='closedloop-e2e-batch')
    if batch_check['summary']['verdict'] != 'pass':
        raise PipelineFailure('check', '批次对账/孤儿探针未通过', batch_check=batch_check)
    return {'full': full, 'batch': batch_check}


def provision_anchors(args, batch: str) -> dict:
    """为 Radar smoke 的一次性状态用例准备新锚点；每轮 E2E 前执行。"""
    sku = 'SKU-E2E-' + batch.replace('-', '')[-16:]
    command = [sys.executable, str(HERE / 'provision_tradeagent_data.py'),
               '--base-url', args.radar_url, '--trade-url', args.trade_url, '--sku', sku]
    result = subprocess.run(command, capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        raise PipelineFailure('provision', 'TradeAgent 锚点造数失败',
                              command=' '.join(command), stdout=result.stdout[-800:],
                              stderr=result.stderr[-800:])
    try:
        data = json.loads(result.stdout)
    except ValueError:
        data = {'stdout': result.stdout[-800:]}
    return {'sku': sku, 'updated': data.get('updated'), 'tradeCalls': data.get('tradeCalls'),
            'skipped': data.get('skipped')}


def radar_chain(args, batch: str) -> dict:
    case_ids, scenario_ids = radar_suite.select_cases(args.radar_url, 'smoke')
    environment_id = radar_suite.choose_environment(args.radar_url, case_ids, scenario_ids, args.radar_env)
    run = radar_suite.create_run(args.radar_url, name=f'E2E 核心链路 · {batch}',
                                 environment_id=environment_id, case_ids=case_ids,
                                 scenario_ids=scenario_ids, batch_no=batch)
    final = radar_suite.wait_run(args.radar_url, run['id'], timeout=args.timeout)
    if final.get('status') != 'passed':
        raise PipelineFailure('radar', 'smoke 运行未通过', run_id=final.get('id'),
                              batch=final.get('batchNo'), stats=final.get('stats'),
                              failures=[{'name': item.get('name'), 'status': item.get('status'),
                                         'error': item.get('error')}
                                        for item in final.get('results') or [] if item.get('status') != 'passed'][:10])
    return {'run_id': final.get('id'), 'status': final.get('status'),
            'batch': final.get('batchNo'), 'stats': final.get('stats')}


def main() -> int:
    parser = argparse.ArgumentParser(description='Four-system E2E pipeline')
    parser.add_argument('--mock-url', default=os.environ.get('MOCK_URL', 'http://127.0.0.1:8081'))
    parser.add_argument('--check-url', default=os.environ.get('CHECK_URL', 'http://127.0.0.1:8000'))
    parser.add_argument('--trade-url', default=os.environ.get('TRADEAGENT_PROD_BASE_URL', 'http://127.0.0.1:18080'))
    parser.add_argument('--radar-url', default=os.environ.get('RADAR_URL', 'http://127.0.0.1:8767'))
    parser.add_argument('--radar-env', default=None)
    parser.add_argument('--mock-project', default='6')
    parser.add_argument('--check-case', type=int, default=3)
    parser.add_argument('--batch', default=None)
    parser.add_argument('--batch-env', default='local')
    parser.add_argument('--timeout', type=float, default=600)
    parser.add_argument('--skip-check', action='store_true')
    parser.add_argument('--skip-radar', action='store_true')
    parser.add_argument('--no-provision', action='store_true',
                        help='不重建 Radar smoke 锚点（仅适用于刚造过数、确认锚点未消耗的场景）')
    args = parser.parse_args()

    batch = args.batch or radar_suite.make_batch(args.batch_env)
    jar = http.cookiejar.CookieJar()
    opener = request.build_opener(request.HTTPCookieProcessor(jar))
    context = {'batch': batch, 'started_at': time.strftime('%Y-%m-%dT%H:%M:%S')}
    step = 'health'
    try:
        print(f'[1/6] health · batch={batch}')
        context['health'] = {name: body.get('status') or body.get('ok') for name, body in check_health(opener, args).items()}
        print('[2/6] mock rules')
        context['mock'] = check_mock_rules(opener, args)
        print('[3/6] TradeAgent quote/create/pay/refund')
        context['trade'] = trade_chain(args, batch)
        print(f"     order={context['trade']['orderNo']} payment={context['trade']['paymentOrderNo']} "
              f"refund={context['trade']['refundNo']}")
        if not args.skip_check:
            step = 'check'
            print(f'[4/6] check case {args.check_case} dry-run')
            context['check'] = check_chain(opener, args, batch)
            full = context['check']['full']
            brecon = context['check']['batch']['recon']
            print(f"     check_run={full['id']} status={full['status']} "
                  f"diff={full['diff_count']} batch={full.get('batch_no')}")
            print(f"     batch_recon_run={brecon['runId']} status={brecon['status']} "
                  f"rows={brecon['leftRows']}/{brecon['rightRows']} diff={brecon['diffCount']} "
                  f"orphan={context['check']['batch']['orphan']['status']}")
        else:
            print('[4/6] check skipped')
        if not args.skip_radar:
            step = 'radar'
            if args.no_provision:
                print('[5/6] provision skipped')
            else:
                print('[5/6] provision TradeAgent anchors for Radar smoke')
                context['provision'] = provision_anchors(args, batch)
                print(f"     sku={context['provision']['sku']} updated={context['provision']['updated']}")
            print('[6/6] Radar smoke')
            context['radar'] = radar_chain(args, batch)
            print(f"     {radar_suite.summarize({'id': context['radar']['run_id'], 'batchNo': batch, **context['radar']})}")
        else:
            print('[5/6] provision skipped')
            print('[6/6] Radar skipped')
    except PipelineFailure as exc:
        payload = {'result': 'FAILED', 'step': exc.step, 'error': str(exc), **context, 'failure': exc.context}
        print(json.dumps(payload, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 - 顶层失败必须输出定位信息
        payload = {'result': 'FAILED', 'step': step, 'error': f'{type(exc).__name__}: {exc}', **context}
        print(json.dumps(payload, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1
    print('E2E PASSED')
    print(json.dumps(context, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
