"""Acceptance accounting for skeleton cases.

Cases imported from a Swagger skeleton carry the ``断言待校验`` tag. They are
useful for coverage, but must not silently inflate or deflate the acceptance
pass rate until an engineer calibrates their assertions. Calibration simply
removes the marker tag (or sets ``acceptanceBasis: true`` on the case).
"""

from backend.openapi import PENDING_TAG

SKELETON_TAGS = frozenset({PENDING_TAG, '骨架用例', 'skeleton', 'assertions-pending'})
_SKELETON_KEYS = {item.casefold() for item in SKELETON_TAGS}
SKELETON_LABEL = '骨架用例 · 不作为验收依据'


def is_skeleton(case):
    if not isinstance(case, dict):
        return False
    if case.get('acceptanceBasis') is True:
        return False
    if case.get('acceptanceBasis') is False or case.get('skeleton') is True:
        return True
    tags = case.get('tags') or []
    return any(str(tag).strip().casefold() in _SKELETON_KEYS for tag in tags)


def annotate(run):
    """Return ``run`` with acceptance stats; original results stay untouched.

    Raw ``stats`` also stay unchanged so historical counts and worker tests
    remain compatible; ``acceptanceStats`` is the acceptance-basis view.
    """
    cases = {case['id']: case for case in ((run.get('snapshot') or {}).get('cases') or [])}
    totals = {'total': 0, 'passed': 0, 'failed': 0, 'blocked': 0, 'skipped': 0}
    excluded = 0
    skeleton_ids = set()
    for result in run.get('results') or []:
        entries = result.get('steps') if 'steps' in result else [result]
        for entry in entries or []:
            case_id = entry.get('caseId')
            if case_id and is_skeleton(cases.get(case_id)):
                excluded += 1
                skeleton_ids.add(case_id)
                continue
            totals['total'] += 1
            status = entry.get('status')
            if status == 'passed':
                totals['passed'] += 1
            elif status in ('failed', 'error'):
                totals['failed'] += 1
            elif status == 'blocked':
                totals['blocked'] += 1
            elif status == 'skipped':
                totals['skipped'] += 1
    stats = dict(totals)
    stats['excluded'] = excluded
    stats['skeletonTotal'] = excluded
    stats['skeletonCaseIds'] = sorted(skeleton_ids)
    stats['passRate'] = round(totals['passed'] * 100 / totals['total'], 1) if totals['total'] else None
    raw = run.get('stats') or {}
    stats['rawTotal'] = raw.get('total', 0)
    stats['rawPassRate'] = round(raw.get('passed', 0) * 100 / raw['total'], 1) if raw.get('total') else None
    return dict(run, acceptanceStats=stats)
