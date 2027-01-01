"""主动复跑探测统计（G4-1）。

纯聚合模块，不访问数据库：对指定用例的 N 轮独立执行（retries=0）汇总
样本级通过率与结论。数据驱动用例每轮按组展开，每轮每组各计一次样本；
场景步骤不涉及（探测只针对单条用例）。

verdict 口径（样本 = 一轮里的一条执行结果，含数据驱动展开）：
- flaky：既有通过又有失败/错误——同样输入反复横跳，偶发问题实锤；
- failing：全部失败/错误——稳定失败，更像业务回归或用例本身坏了，不是 flaky；
- blocked：没有失败但有阻塞（环境/前置问题），结论不可用，先修环境；
- stable：全部通过（skipped 样本不参与判定，但单独计数）。
"""
from __future__ import annotations


def summarize_probe(probe, runs):
    """把探测记录与它的各轮执行聚合成报告。

    runs 为该探测的全部执行（任意顺序，内部按 createdAt 排序）；缺失/未完成
    的轮次计入 pendingRounds，不影响已完成样本的统计。返回字段与前端
    FlakyProbeReport 类型一致。
    """
    ordered = sorted(runs, key=lambda run: str(run.get('createdAt') or ''))
    rounds = []
    statuses = []
    for run in ordered:
        results = [result for result in run.get('results') or []
                   if result.get('caseId') == probe.get('caseId')]
        round_statuses = [result.get('status') for result in results]
        statuses.extend(round_statuses)
        if run.get('status') in ('queued', 'running'):
            outcome = run.get('status')
        elif run.get('status') == 'cancelled':
            outcome = 'cancelled'
        elif not results:
            outcome = 'error'
        elif any(status in ('failed', 'error') for status in round_statuses):
            outcome = 'failed'
        elif any(status == 'blocked' for status in round_statuses):
            outcome = 'blocked'
        elif all(status == 'skipped' for status in round_statuses):
            outcome = 'skipped'
        else:
            outcome = 'passed'
        rounds.append({'runId': run.get('id'), 'status': run.get('status'),
                       'finishedAt': run.get('finishedAt'), 'outcome': outcome,
                       'samples': len(results)})
    total = len(statuses)
    passed = statuses.count('passed')
    failed = sum(1 for status in statuses if status in ('failed', 'error'))
    blocked = statuses.count('blocked')
    skipped = statuses.count('skipped')
    pending = sum(1 for item in rounds if item['outcome'] in ('queued', 'running'))
    judged = passed + failed
    if passed and failed:
        verdict = 'flaky'
    elif failed:
        verdict = 'failing'
    elif blocked:
        verdict = 'blocked'
    elif passed:
        verdict = 'stable'
    else:
        verdict = 'pending' if pending else 'inconclusive'
    return {
        'probeId': probe.get('id'), 'name': probe.get('name'), 'caseId': probe.get('caseId'),
        'environmentId': probe.get('environmentId'), 'roundsPlanned': probe.get('rounds'),
        'roundsFinished': len(rounds) - pending, 'pendingRounds': pending,
        'samples': total, 'passed': passed, 'failed': failed, 'blocked': blocked, 'skipped': skipped,
        'passRate': round(passed / judged, 4) if judged else None,
        'verdict': verdict, 'rounds': rounds,
    }


VERDICT_MESSAGES = {
    'flaky': '同样输入反复横跳：建议隔离并排查偶发成因（超时 / 数据冲突 / 并发竞争）。',
    'failing': '每轮都失败：更像业务回归或用例本身失效，先按失败定位处理，不建议按 flaky 隔离。',
    'blocked': '存在阻塞样本（环境或前置未就绪）：先修复环境再重新探测。',
    'stable': '全部样本通过：本轮探测未见不稳定。',
    'pending': '仍有轮次在执行，完成后自动给出结论。',
    'inconclusive': '没有可用样本（取消 / 跳过 / 无结果）：请重新发起探测。',
}