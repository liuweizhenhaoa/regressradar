"""闭环 R3：TradeAgent→Check 自动校验器（契约 closedloop-v1.2 §7.7）。

交易执行后自动把批次送入 Check 校验，全部经 Check 现有公开 API（不改引擎/规则/数据集）：
  1. 批次对账：case 3 dry-run，params.batch_no 收窄 SQL + params.min_rows 显式覆盖
     全量护栏（现有能力 runner._min_rows_override，B10 零代码改动解决）；
  2. 批次孤儿探针：case 4 dry-run（orphan 模式 0 行即健康）；
  3. 逐单场景预期比对：数据集 preview 取两侧行，按场景冻结语义比对
     payment_amount/refund_amount/payment_status（下单与场景预期比对 + 资金/退款一致性）。

run 标记 X-Check-Environment/X-Check-Batch=batch（B14 贯通），幂等键 <batch>-CHECK-BATCH /
-CHECK-ORPHAN。输出机器可读 check-<batch>.json（含 canonical v0.3 report 与 diffs[]，
即 R4 反馈信封的输入）。退出码：0 pass / 1 fail / 2 error，与 Check 三态对齐。

用法（独立对既有批次补校验）：
    .venv/bin/python scripts/check_trade_batch.py --batch E2E-local-… \
        [--expect-file artifacts/scenarios-<batch>.json] [--min-rows N] \
        [--check-url http://127.0.0.1:8000] [--report-dir DIR]
集成：run_trade_scenarios.py 场景完成后自动调用 verify_batch()（§7.6 第 5 步）。
"""
from __future__ import annotations

import argparse
import http.cookiejar
import json
import sys
import time
from pathlib import Path
from urllib import error, parse, request

CONTRACT = 'closedloop-v1.2'
AMOUNT = 179.8
TOLERANCE = 0.01

# 逐单预期（契约 §7.7 冻结表；与 run_trade_scenarios 金额常量一致）。
# present=False：未支付即关单，无支付/退款单，不进批次对账行集。
EXPECT_BY_KEY = {
    'S1': {'present': True, 'payment_amount': AMOUNT, 'refund_amount': 0.0, 'payment_status': 'SUCCESS'},
    'S2.close': {'present': False},
    'S2.payclose': {'present': True, 'payment_amount': AMOUNT, 'refund_amount': 0.0, 'payment_status': 'SUCCESS'},
    'S2.refund': {'present': True, 'payment_amount': AMOUNT, 'refund_amount': AMOUNT, 'payment_status': 'SUCCESS'},
    'S3': {'present': True, 'payment_amount': AMOUNT, 'refund_amount': AMOUNT, 'payment_status': 'SUCCESS'},
}
S4_EXPECT_ROW = {'present': True, 'payment_amount': 0.0, 'refund_amount': 0.0, 'payment_status': 'FAILED'}


def expect_for_key(key):
    if key in EXPECT_BY_KEY:
        return EXPECT_BY_KEY[key]
    if key.startswith('S4.'):
        return S4_EXPECT_ROW
    return None


class CheckClient:
    """Check API 会话：cookie + CSRF（免登录模式 /api/auth/me 直接取 token）。"""

    def __init__(self, base):
        self.base = base.rstrip('/')
        self.opener = request.build_opener(request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        status, me = self.call('GET', '/api/auth/me')
        if status != 200:
            raise RuntimeError('Check auth/me 失败: %s %s' % (status, me))
        if me.get('auth_enabled') and not me.get('username'):
            raise RuntimeError('Check 启用了登录但当前会话未认证')
        self.csrf = me.get('csrf_token') or ''

    def call(self, method, path, payload=None, headers=None, timeout=120):
        data = json.dumps(payload).encode() if payload is not None else None
        req = request.Request(self.base + path, data=data, method=method,
                              headers={'Content-Type': 'application/json', 'Accept': 'application/json',
                                       **(headers or {})})
        try:
            with self.opener.open(req, timeout=timeout) as resp:
                status, raw = resp.status, resp.read().decode()
        except error.HTTPError as exc:
            status, raw = exc.code, exc.read().decode()
        try:
            parsed = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            parsed = {'_raw': raw[:500]}
        return status, parsed

    def write_headers(self, batch, idem_suffix, scenario_key):
        return {'X-CSRF-Token': self.csrf, 'X-Check-Environment': batch, 'X-Check-Batch': batch,
                'X-Scenario-Key': scenario_key, 'Idempotency-Key': '%s-%s' % (batch, idem_suffix)}


def derive_expectations(scenario_report):
    """从场景报告推导逐单预期：[{scenarioKey, orderNo, expected}]（含 absent 项）。"""
    rows = []
    for result in scenario_report.get('scenarios') or []:
        spec = expect_for_key(result.get('key'))
        order_no = (result.get('anchors') or {}).get('orderNo')
        if spec is None or not order_no:
            continue
        rows.append({'scenarioKey': result['key'], 'orderNo': str(order_no), 'expected': spec})
    return rows


def _row_values(row):
    return {'payment_amount': float(row.get('payment_amount') or 0),
            'refund_amount': float(row.get('refund_amount') or 0),
            'payment_status': row.get('payment_status')}


def _values_match(actual, expected):
    return (abs(actual['payment_amount'] - expected['payment_amount']) <= TOLERANCE
            and abs(actual['refund_amount'] - expected['refund_amount']) <= TOLERANCE
            and actual['payment_status'] == expected['payment_status'])


def verify_batch(check_url, batch, expectations=None, min_rows=None, case_id=3, orphan_case_id=4,
                 scenario_key='closedloop-trade-batch'):
    """执行批次对账+孤儿探针+逐单预期比对，返回机器可读结果 dict（不抛业务异常）。

    expectations：derive_expectations() 产物；None 时跳过逐单比对。
    min_rows：显式预期行数；缺省=预期行集中 present 的数量（无预期时 1）。
    """
    present = [e for e in (expectations or []) if e['expected'].get('present')]
    absent = [e for e in (expectations or []) if not e['expected'].get('present')]
    expected_rows = min_rows if min_rows is not None else (len(present) if expectations else 1)
    result = {'contract': CONTRACT, 'batch': batch, 'generatedAt': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
              'checkUrl': check_url, 'caseId': case_id, 'orphanCaseId': orphan_case_id,
              'recon': None, 'orphan': None,
              'expectations': {'source': None, 'rows': [], 'absent': []},
              'summary': {'verdict': 'pass', 'checks': 0, 'failed': 0}}

    def record(ok):
        result['summary']['checks'] += 1
        if not ok:
            result['summary']['failed'] += 1
            if result['summary']['verdict'] == 'pass':
                result['summary']['verdict'] = 'fail'

    try:
        client = CheckClient(check_url)
    except Exception as exc:
        result['summary']['verdict'] = 'error'
        result['error'] = 'Check 会话失败: %s: %s' % (type(exc).__name__, exc)
        return result

    try:
        # 1) 批次对账（case 3）：params.batch_no 收窄 + params.min_rows 显式覆盖护栏
        headers = client.write_headers(batch, 'CHECK-BATCH', scenario_key)
        status, run = client.call('POST', '/api/cases/%s/dry-run' % case_id,
                                  {'params': {'batch_no': batch, 'min_rows': expected_rows}}, headers)
        run = run or {}
        recon = {'runId': run.get('id'), 'runUid': run.get('run_uid'), 'status': run.get('status'),
                 'batchNo': run.get('batch_no'), 'environment': run.get('environment'),
                 'leftRows': run.get('left_rows'), 'rightRows': run.get('right_rows'),
                 'diffCount': run.get('diff_count'), 'minRowsExpected': expected_rows,
                 'durationMs': run.get('duration_ms'), 'errorKind': run.get('error_kind'),
                 'httpStatus': status, 'report': None, 'diffs': None}
        result['recon'] = recon
        ok = (status == 200 and run.get('status') == 'pass' and run.get('batch_no') == batch
              and (run.get('diff_count') or 0) == 0
              and (run.get('left_rows') or 0) >= expected_rows
              and (run.get('right_rows') or 0) >= expected_rows)
        if expectations is not None:
            ok = ok and run.get('left_rows') == expected_rows and run.get('right_rows') == expected_rows
        record(ok)
        if run.get('id'):
            _, recon['report'] = client.call('GET', '/api/runs/%s/report' % run['id'])
            _, detail = client.call('GET', '/api/runs/%s' % run['id'])
            recon['diffs'] = (detail or {}).get('diffs') or []
        # 2) 批次孤儿探针（case 4，orphan 0 行即健康）
        headers = client.write_headers(batch, 'CHECK-ORPHAN', scenario_key)
        status, run4 = client.call('POST', '/api/cases/%s/dry-run' % orphan_case_id,
                                   {'params': {'batch_no': batch}}, headers)
        run4 = run4 or {}
        result['orphan'] = {'runId': run4.get('id'), 'runUid': run4.get('run_uid'),
                            'status': run4.get('status'), 'batchNo': run4.get('batch_no'),
                            'leftRows': run4.get('left_rows'), 'rightRows': run4.get('right_rows'),
                            'diffCount': run4.get('diff_count'), 'httpStatus': status}
        record(status == 200 and run4.get('status') == 'pass' and (run4.get('diff_count') or 0) == 0)
        # 3) 逐单场景预期比对（数据集 preview，两侧都比对）
        if expectations is not None:
            result['expectations']['source'] = 'derived'
            _, case = client.call('GET', '/api/cases/%s' % case_id)
            left_id, right_id = (case or {}).get('left_dataset_id'), (case or {}).get('right_dataset_id')
            params = parse.quote(json.dumps({'batch_no': batch}))
            sides = {}
            for side, ds_id in (('left', left_id), ('right', right_id)):
                status, preview = client.call(
                    'GET', '/api/datasets/%s/preview?limit=500&params=%s' % (ds_id, params))
                if status != 200:
                    raise RuntimeError('数据集 %s preview 失败: %s %s' % (ds_id, status, preview))
                sides[side] = {str(r.get('order_no')): r for r in (preview or {}).get('rows') or []}
            for entry in present:
                order_no, expected = entry['orderNo'], entry['expected']
                left = sides['left'].get(order_no)
                right = sides['right'].get(order_no)
                lv = _row_values(left) if left else None
                rv = _row_values(right) if right else None
                ok = bool(lv and rv and _values_match(lv, expected) and _values_match(rv, expected))
                result['expectations']['rows'].append(
                    {'scenarioKey': entry['scenarioKey'], 'orderNo': order_no,
                     'expected': {k: expected[k] for k in ('payment_amount', 'refund_amount', 'payment_status')},
                     'left': lv, 'right': rv, 'ok': ok})
                record(ok)
            for entry in absent:
                order_no = entry['orderNo']
                ok = order_no not in sides['left'] and order_no not in sides['right']
                result['expectations']['absent'].append(
                    {'scenarioKey': entry['scenarioKey'], 'orderNo': order_no, 'ok': ok})
                record(ok)
    except Exception as exc:
        result['summary']['verdict'] = 'error'
        result['error'] = '%s: %s' % (type(exc).__name__, exc)
    return result


def main():
    parser = argparse.ArgumentParser(description='闭环 R3 批次自动校验（契约 closedloop-v1.2 §7.7）')
    parser.add_argument('--batch', required=True, help='逻辑批次（与 X-Trade-Batch 同值）')
    parser.add_argument('--expect-file', default=None, help='场景报告 scenarios-<batch>.json（推导逐单预期）')
    parser.add_argument('--check-url', default='http://127.0.0.1:8000')
    parser.add_argument('--case', type=int, default=3)
    parser.add_argument('--orphan-case', type=int, default=4)
    parser.add_argument('--min-rows', type=int, default=None, help='显式预期行数（缺省按预期推导，无预期时 1）')
    parser.add_argument('--report-dir', default=str(Path(__file__).resolve().parent.parent / 'artifacts'))
    args = parser.parse_args()

    expectations = None
    if args.expect_file:
        scenario_report = json.loads(Path(args.expect_file).read_text())
        expectations = derive_expectations(scenario_report)
        if not expectations:
            print('[warn] expect-file 未推导出任何预期（场景报告为空？）', file=sys.stderr)
    result = verify_batch(args.check_url, args.batch, expectations=expectations,
                          min_rows=args.min_rows, case_id=args.case, orphan_case_id=args.orphan_case)
    if args.expect_file:
        result['expectations']['source'] = args.expect_file
    out_dir = Path(args.report_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / ('check-%s.json' % args.batch)
    out_file.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    recon = result.get('recon') or {}
    print('[recon] run=%s status=%s rows=%s/%s diff=%s min_rows=%s'
          % (recon.get('runId'), recon.get('status'), recon.get('leftRows'), recon.get('rightRows'),
             recon.get('diffCount'), recon.get('minRowsExpected')))
    orphan = result.get('orphan') or {}
    print('[orphan] run=%s status=%s rows=%s/%s' % (orphan.get('runId'), orphan.get('status'),
                                                    orphan.get('leftRows'), orphan.get('rightRows')))
    for row in result['expectations']['rows']:
        print('[expect] %s order=%s %s' % (row['scenarioKey'], row['orderNo'], 'OK' if row['ok'] else 'MISMATCH'))
    for row in result['expectations']['absent']:
        print('[absent] %s order=%s %s' % (row['scenarioKey'], row['orderNo'], 'OK' if row['ok'] else 'UNEXPECTED'))
    print('[report] %s' % out_file)
    print('[summary] %s' % json.dumps(result['summary'], ensure_ascii=False))
    if result.get('error'):
        print('[error] %s' % result['error'], file=sys.stderr)
    return {'pass': 0, 'fail': 1, 'error': 2}[result['summary']['verdict']]


if __name__ == '__main__':
    sys.exit(main())