"""场景 / 流程覆盖统计（G5-1，含 G5-5 步骤级汇总）。

纯聚合模块，不访问数据库：
- 场景维度：窗口内每次场景执行按整体结论计一次（任一 failed/error→failed；
  有 blocked→blocked；全 passed→passed），与能力覆盖同口径；
- 步骤维度：场景内每一步（按 caseId）是否被执行、通过 / 失败 / 阻塞 / 跳过，
  以及最近一次状态——回答「场景跑过但某步从未真正执行」的盲区；
- 从未执行的场景单独标记 neverExecuted，步骤全部未执行；
- 已删除场景的历史执行不进入统计（以当前场景资产为准），
  场景里引用已删除用例的步骤仍保留占位（标题回退 id），便于发现资产缺口。
"""
from __future__ import annotations


def _outcome(statuses):
    """一组步骤状态 → 场景整体结论（与 worker 场景判定同口径）。

    error/failed → failed；blocked → blocked；全部 skipped → skipped；
    其余（含 passed+skipped 混合）→ passed；空步骤 → failed。
    """
    if any(status in ('failed', 'error') for status in statuses):
        return 'failed'
    if 'blocked' in statuses:
        return 'blocked'
    if statuses and all(status == 'skipped' for status in statuses):
        return 'skipped'
    if statuses:
        return 'passed'
    return 'failed'


def scenario_coverage(scenarios, runs, cases=None):
    """聚合场景与步骤覆盖。runs 须为窗口内已完成执行（任意顺序，内部按 finishedAt 排序）。

    返回 {scenarioId: {runs, passed, failed, blocked, lastRunAt, lastStatus, lastRunId,
    neverExecuted, steps: [{caseId, title, executed, passed, failed, blocked, skipped,
    lastStatus}]}}。cases 提供标题解析（缺省回退 caseId）。
    """
    titles = {case['id']: case.get('title') or case['id'] for case in (cases or [])}
    ordered = sorted(runs, key=lambda run: str(run.get('finishedAt') or ''))
    stats = {}
    for scenario in scenarios:
        steps = []
        for step in scenario.get('steps') or []:
            case_id = step.get('caseId')
            steps.append({'caseId': case_id, 'title': titles.get(case_id, case_id),
                          'executed': 0, 'passed': 0, 'failed': 0, 'blocked': 0, 'skipped': 0,
                          'lastStatus': None})
        stats[scenario['id']] = {'runs': 0, 'passed': 0, 'failed': 0, 'blocked': 0, 'skipped': 0,
                                 'lastRunAt': None, 'lastStatus': None, 'lastRunId': None,
                                 'neverExecuted': True, 'steps': steps}
    for run in ordered:
        for result in run.get('results') or []:
            scenario_id = result.get('scenarioId')
            item = stats.get(scenario_id)
            if item is None:
                continue
            entries = result.get('steps') if 'steps' in result else []
            outcome = _outcome([entry.get('status') for entry in entries])
            item['runs'] += 1
            item[outcome] += 1
            item['lastRunAt'] = run.get('finishedAt')
            item['lastStatus'] = outcome
            item['lastRunId'] = run.get('id')
            item['neverExecuted'] = False
            # 步骤按 caseId 对齐当前场景定义；同一用例在场景里出现多次时合并计数。
            by_case = {}
            for step in item['steps']:
                by_case.setdefault(step['caseId'], []).append(step)
            for entry in entries:
                for step in by_case.get(entry.get('caseId')) or []:
                    status = entry.get('status')
                    step['executed'] += 1
                    if status in ('failed', 'error'):
                        step['failed'] += 1
                    elif status in ('passed', 'blocked', 'skipped'):
                        step[status] += 1
                    step['lastStatus'] = status
    return stats


def scenario_coverage_summary(stats):
    """看板概览：场景总数 / 窗口执行过 / 最近通过 / 从未执行 / 步骤从未执行数。"""
    items = list(stats.values())
    return {
        'total': len(items),
        'executed': sum(1 for item in items if not item['neverExecuted']),
        'verified': sum(1 for item in items if item['lastStatus'] == 'passed'),
        'neverExecuted': sum(1 for item in items if item['neverExecuted']),
        'unexecutedSteps': sum(1 for item in items for step in item['steps'] if step['executed'] == 0),
    }