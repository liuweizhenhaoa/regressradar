"""测试套件（冒烟集 / 回归集 / 定时巡检）的纯规划逻辑与巡检触发。

套件只是一组用例、场景与执行参数（并行度、重试、失败即停、执行环境）的命名组合；
执行时仍走与普通回归相同的不可变快照，因此套件不会改变历史执行的含义。

定时巡检：套件 schedule.enabled 且上次触发时间距今超过 intervalMinutes 即到期。
运行痕迹写在套件记录的 patrol 字段（lastTriggeredAt / lastRunId / lastError），
该字段不属于创建/更新契约，由服务端维护，更新套件时保留。

动态筛选集（selection）：按标签 / 责任人 / 优先级 / 能力模块圈定用例，每次执行
（手动与定时巡检共用 build_suite_run）实时解析成快照；规则本身不存展开结果，
新增符合条件的用例自动纳入，不再需要手工维护勾选清单。
"""
from datetime import datetime, timedelta, timezone

PURPOSE_LABELS = {'smoke': '冒烟集', 'regression': '回归集', 'patrol': '定时巡检'}
PURPOSE_HINTS = {
    'smoke': '合并前必跑的少量核心用例，要求分钟级反馈。',
    'regression': '发版前的完整回归集合，允许更长执行时间。',
    'patrol': '按固定间隔自动触发的巡检集合，未开启定时时等同于手动套件。',
}
MIN_INTERVAL_MINUTES = 5
MAX_INTERVAL_MINUTES = 1440


def _now(now=None):
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _when(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def interval_minutes(suite):
    raw = ((suite or {}).get('schedule') or {}).get('intervalMinutes')
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = 60
    return max(MIN_INTERVAL_MINUTES, min(MAX_INTERVAL_MINUTES, value))


def patrol_enabled(suite):
    schedule = (suite or {}).get('schedule') or {}
    return bool(schedule.get('enabled'))


def patrol_due_at(suite, now=None):
    """下次应触发时间；未开启定时返回 None。从未触发过则视为立即到期。"""
    if not patrol_enabled(suite):
        return None
    last = _when((suite.get('patrol') or {}).get('lastTriggeredAt'))
    if last is None:
        return _now(now)
    return last + timedelta(minutes=interval_minutes(suite))


def patrol_due(suite, now=None):
    when = patrol_due_at(suite, now)
    return when is not None and when <= _now(now)


def selection_active(selection):
    """动态筛选是否生效：开启且至少设置了一个条件（空条件视为未配置）。"""
    selection = selection or {}
    if not selection.get('enabled'):
        return False
    return bool(selection.get('tags') or (selection.get('owner') or '').strip()
                or selection.get('priorities') or selection.get('moduleIds'))


def match_selection(case, selection, system_id=None):
    """单条用例是否命中筛选规则。各维度之间取交集；标签任一命中即可（OR）。

    系统范围以套件的 systemId 为准（与固定勾选同一约束）；责任人精确匹配，
    优先级 / 能力模块为多选集合。case 缺失字段按空值处理，不抛错。
    """
    case = case or {}
    selection = selection or {}
    if system_id and case.get('systemId') != system_id:
        return False
    tags = selection.get('tags') or []
    if tags and not set(tags) & set(case.get('tags') or []):
        return False
    owner = (selection.get('owner') or '').strip()
    if owner and (case.get('owner') or '').strip() != owner:
        return False
    priorities = selection.get('priorities') or []
    if priorities and case.get('priority') not in priorities:
        return False
    module_ids = selection.get('moduleIds') or []
    if module_ids and case.get('moduleId') not in module_ids:
        return False
    return True


def resolve_selection(cases, suite):
    """把套件筛选规则解析成当前命中的用例 id 列表（保持用例库顺序，去重）。

    cases 传入 store.list('cases')；未开启或空条件的规则返回空列表。
    """
    selection = (suite or {}).get('selection') or {}
    if not selection_active(selection):
        return []
    system_id = (suite or {}).get('systemId')
    matched = [case['id'] for case in cases or []
               if case.get('id') and match_selection(case, selection, system_id)]
    return list(dict.fromkeys(matched))


def due_suites(suites, now=None):
    return [suite for suite in suites or [] if patrol_due(suite, now)]


def patrol_status(suite, now=None):
    """套件定时巡检的只读摘要，供列表与测试断言使用。"""
    enabled = patrol_enabled(suite)
    due_at = patrol_due_at(suite, now)
    return {
        'enabled': enabled,
        'intervalMinutes': interval_minutes(suite),
        'due': bool(enabled and due_at is not None and due_at <= _now(now)),
        'nextRunAt': due_at.isoformat() if due_at is not None else None,
        'lastTriggeredAt': (suite.get('patrol') or {}).get('lastTriggeredAt'),
        'lastRunId': (suite.get('patrol') or {}).get('lastRunId'),
        'lastError': (suite.get('patrol') or {}).get('lastError'),
    }


def mark_triggered(suite, run=None, now=None, error=None):
    """返回写入了本次巡检痕迹的套件副本（不改原对象）。

    触发失败也记录 lastTriggeredAt：坏套件按同一间隔重试而不是每轮扫描都重试，
    错误留在 lastError 供页面提示，人工修复后下一周期照常触发。
    """
    patrol = dict(suite.get('patrol') or {})
    patrol['lastTriggeredAt'] = _now(now).isoformat()
    if error is None:
        patrol['lastRunId'] = (run or {}).get('id')
        patrol.pop('lastError', None)
    else:
        patrol.pop('lastRunId', None)
        patrol['lastError'] = str(error)[:300]
    updated = dict(suite)
    updated['patrol'] = patrol
    return updated


def trigger_due(store, create=None, now=None):
    """扫描到期的定时巡检套件并触发执行；返回本次触发的套件与执行记录。

    create(suite) 由调用方提供（负责创建执行快照），让本模块保持纯规划与存储解耦。
    """
    triggered = []
    if create is None:
        return triggered
    for suite in due_suites(store.list('suites'), now):
        try:
            run = create(suite)
        except Exception as error:  # noqa: BLE001 - 巡检循环不能被单个坏套件打断
            store.put('suites', mark_triggered(suite, now=now, error=error))
            triggered.append({'suiteId': suite['id'], 'suiteName': suite.get('name', ''), 'runId': None,
                              'error': str(error)[:300]})
            continue
        store.put('suites', mark_triggered(suite, run, now=now))
        triggered.append({'suiteId': suite['id'], 'suiteName': suite.get('name', ''), 'runId': run.get('id')})
    return triggered
