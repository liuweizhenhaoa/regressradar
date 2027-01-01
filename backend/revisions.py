"""用例变更历史：字段级 diff + 断言放松检测，旁挂 caseRevisions 记录。

只做确定性判断，不做语义猜测：删除断言、schema 必填字段减少、json 比较算子变弱、
边界放宽、轮询窗口缩短等可明确判定的情况标记 assertionRelaxed=True，供人工复核。
"""
from __future__ import annotations

import json

IGNORED = {'id', 'createdAt', 'updatedAt', 'actor'}
VALUE_LIMIT = 500
MAX_REVISIONS_PER_CASE = 100


def brief(value):
    if value is None or value == '' or value == [] or value == {}:
        return '（空）'
    try:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        text = str(value)
    return text[:VALUE_LIMIT] + ('…' if len(text) > VALUE_LIMIT else '')


def diff_cases(existing, data):
    """返回字段级变更列表 [{field, before, after}]，忽略服务端时间戳与 id。"""
    keys = sorted((set(existing or {}) | set(data or {})) - IGNORED)
    changes = []
    for key in keys:
        before = (existing or {}).get(key)
        after = (data or {}).get(key)
        if before == after:
            continue
        changes.append({'field': key, 'before': brief(before), 'after': brief(after)})
    return changes


def _assertion_key(item):
    return (item.get('type', ''), item.get('path', ''), item.get('op', 'eq'), item.get('connection', ''))


def _weaker_op(before, after):
    if before == after:
        return False
    if before == 'eq' and after in ('ne', 'exists', 'in'):
        return True
    if before == 'exists' and after == 'ne':
        return False
    if before == 'gte' and after in ('lte', 'exists', 'in', 'ne'):
        return True
    if before == 'lte' and after in ('gte', 'exists', 'in', 'ne'):
        return True
    if before in ('type', 'matches', 'in') and after in ('exists', 'ne'):
        return True
    return False


def _relaxation_reasons(before_assertions, after_assertions):
    reasons = []
    before = list(before_assertions or [])
    after = list(after_assertions or [])
    if len(after) < len(before):
        reasons.append('断言条数从 %d 条减为 %d 条' % (len(before), len(after)))
    pool = list(after)
    for item in before:
        key = _assertion_key(item)
        match = next((candidate for candidate in pool if _assertion_key(candidate) == key), None)
        if match is None:
            reasons.append('删除断言 %s' % (key[0] + (': ' + key[1] if key[1] else '')))
            continue
        pool.remove(match)
        kind = key[0]
        if kind in ('json', 'sql'):
            if _weaker_op(key[2], match.get('op', 'eq')):
                reasons.append('断言 %s 比较操作符由 %s 放宽为 %s' % (key[1] or kind, key[2], match.get('op', 'eq')))
            if key[2] == 'exists' and item.get('expected') is True and match.get('expected') is False:
                reasons.append('断言 %s 存在性要求由「必须存在」放宽为「必须缺失」' % (key[1] or kind))
            if key[2] == 'in':
                old, new = item.get('expected') or [], match.get('expected') or []
                if isinstance(old, list) and isinstance(new, list) and len(new) > len(old):
                    reasons.append('断言 %s 枚举集合扩大（%d → %d 个取值）' % (key[1] or kind, len(old), len(new)))
            if key[2] == 'gte' and isinstance(item.get('expected'), (int, float)) and isinstance(match.get('expected'), (int, float)):
                if match['expected'] < item['expected']:
                    reasons.append('断言 %s 下界由 %s 降为 %s' % (key[1] or kind, item['expected'], match['expected']))
            if key[2] == 'lte' and isinstance(item.get('expected'), (int, float)) and isinstance(match.get('expected'), (int, float)):
                if match['expected'] > item['expected']:
                    reasons.append('断言 %s 上界由 %s 升为 %s' % (key[1] or kind, item['expected'], match['expected']))
        if kind == 'schema':
            old_req = set(((item.get('schema') or {}).get('required') or []))
            new_req = set(((match.get('schema') or {}).get('required') or []))
            if old_req - new_req:
                reasons.append('契约断言必填字段减少：%s' % '、'.join(sorted(old_req - new_req)))
            old_props = set(((item.get('schema') or {}).get('properties') or {}))
            new_props = set(((match.get('schema') or {}).get('properties') or {}))
            if old_props - new_props:
                reasons.append('契约断言字段校验减少：%s' % '、'.join(sorted(old_props - new_props)))
        if kind == 'eventually':
            old_poll = item.get('poll') or {}
            new_poll = match.get('poll') or {}
            if isinstance(new_poll.get('maxSeconds'), (int, float)) and isinstance(old_poll.get('maxSeconds'), (int, float)):
                if new_poll['maxSeconds'] < old_poll['maxSeconds']:
                    reasons.append('轮询窗口由 %s 秒缩短为 %s 秒' % (old_poll['maxSeconds'], new_poll['maxSeconds']))
            if len(match.get('assertions') or []) < len(item.get('assertions') or []):
                reasons.append('轮询子断言由 %d 条减为 %d 条' % (len(item.get('assertions') or []), len(match.get('assertions') or [])))
    return reasons[:10]


def build_revision(existing, data, actor, action='update'):
    changes = diff_cases(existing, data)
    if not changes:
        return None
    reasons = _relaxation_reasons((existing or {}).get('assertions'), (data or {}).get('assertions')) if action == 'update' else []
    return {
        'caseId': (data or {}).get('id') or (existing or {}).get('id'),
        'caseTitle': (data or {}).get('title') or (existing or {}).get('title') or '',
        'action': action, 'actor': actor,
        'changes': changes,
        'assertionRelaxed': bool(reasons),
        'relaxationReasons': reasons,
    }


def save_revision(store, revision):
    if not revision:
        return None
    record = store.put('caseRevisions', revision)
    history = sorted((item for item in store.list('caseRevisions')
                      if item.get('caseId') == revision['caseId']),
                     key=lambda item: str(item.get('createdAt') or ''), reverse=True)
    for stale in history[MAX_REVISIONS_PER_CASE:]:
        store.delete('caseRevisions', stale['id'])
    return record
