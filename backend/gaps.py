"""接口覆盖率缺口：哪些接口至今没有用例、只有待校准骨架、从未执行或最近未通过。

纯规划/聚合模块，不访问数据库：
- 接口来源优先取已导入的 OpenAPI 文档（导入时存档 method + path 全量 operation）；
  没有文档或文档未收录的接口，按现有用例的请求方法 + 路径模板（动态段归一为 {}）补齐，
  保证没导入文档的系统也能看到「有用例但从未执行/最近未通过」的缺口。
- 用例与文档接口的匹配规则：方法相同、路径段数相同，文档里字面段必须与用例路径一致，
  {param} 模板段接受任意值；多个候选时取字面段匹配最多的一个。
- 缺口分级：
  no-case         文档声明了接口，但系统内没有任何用例
  not-executable  有用例，但都是手工/不可自动执行用例（自动化方式不支持或类型为 MANUAL/UNIT）
  skeleton-only   可自动执行的用例都还没校准（断言待校验骨架）
  not-executed    有已校准可执行用例，但历史执行记录里从未跑过
  failing         最近一次执行未通过（failed/error/blocked）
  ok              最近一次执行通过（不算缺口）
只读聚合，不修改任何数据，也不改变验收口径。
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from backend.acceptance import is_skeleton

GAP_ORDER = ('no-case', 'not-executable', 'skeleton-only', 'not-executed', 'failing', 'ok')
GAP_LABELS = {
    'no-case': '至今无用例',
    'not-executable': '仅手工/不可执行用例',
    'skeleton-only': '仅骨架待校准',
    'not-executed': '从未执行',
    'failing': '最近未通过',
    'ok': '已覆盖',
}
EXECUTABLE_AUTOMATIONS = ('http', 'postman', 'browser')
NON_EXECUTABLE_TYPES = ('MANUAL', 'UNIT')
MAX_GAPS = 500

_DYNAMIC_SEGMENT = re.compile(
    r'^(\{\{.*\}\}|\{.*\}|:[^/]+|\d+|[0-9a-fA-F]{8}-[0-9a-fA-F-]{27,}|[0-9a-fA-F]{16,})$'
)


def _segments(path):
    return [segment for segment in str(path or '').strip('/').split('/') if segment]


def request_path(case):
    """取用例请求路径：去掉 {{baseUrl}} 模板、协议与主机、查询串与片段。"""
    request = case.get('request') if isinstance(case.get('request'), dict) else {}
    url = str(request.get('url') or '').strip()
    if not url:
        return ''
    url = re.sub(r'^\{\{[^}]+\}\}', '', url)
    if url.startswith(('http://', 'https://')):
        after = url.split('://', 1)[1]
        slash = after.find('/')
        path = after[slash:] if slash >= 0 else '/'
    else:
        path = url
    path = path.split('?', 1)[0].split('#', 1)[0]
    if not path.startswith('/'):
        path = '/' + path
    path = re.sub(r'/+', '/', path)
    if len(path) > 1 and path.endswith('/'):
        path = path[:-1]
    return path


def request_method(case):
    request = case.get('request') if isinstance(case.get('request'), dict) else {}
    return str(request.get('method') or '').upper()


def path_template(path):
    """把用例路径中的动态段归一为 {}，用于无用例文档时的接口归类。"""
    segments = ['{}' if _DYNAMIC_SEGMENT.match(seg) else seg for seg in _segments(path)]
    return '/' + '/'.join(segments)


def case_executable(case):
    """与平台执行口径一致：自动化方式支持且不是手工/单元测试类型。"""
    if str(case.get('automation') or '').lower() not in EXECUTABLE_AUTOMATIONS:
        return False
    if str(case.get('type') or '').upper() in NON_EXECUTABLE_TYPES:
        return False
    if str(case.get('automation') or '').lower() == 'http' and not request_path(case):
        return False
    return True


def match_operation(method, path, operations):
    """在候选 operation 里找最匹配 method + path 的一个；返回 operation 或 None。"""
    method = str(method or '').upper()
    segments = _segments(path)
    best, best_score = None, -1
    for operation in operations:
        if str(operation.get('method') or '').upper() != method:
            continue
        template = _segments(operation.get('path'))
        if len(template) != len(segments):
            continue
        score, matched = 0, True
        for expected, actual in zip(template, segments):
            if expected.startswith('{') and expected.endswith('}'):
                continue
            if expected != actual:
                matched = False
                break
            score += 1
        if matched and score > best_score:
            best, best_score = operation, score
    return best


def _parse_time(value):
    try:
        when = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when


def _doc_operations(doc):
    operations = doc.get('operations')
    if isinstance(operations, list) and operations:
        return [item for item in operations if isinstance(item, dict) and item.get('method') and item.get('path')]
    # 兼容本次升级前导入的文档：没有 operations 时退回到存档的成功响应 schema。
    return [{'method': item['method'], 'path': item['path'], 'summary': '', 'capability': ''}
            for item in (doc.get('schemas') or [])
            if isinstance(item, dict) and item.get('method') and item.get('path')]


def build_gaps(docs, cases, systems, modules, last_status=None):
    """聚合接口与能力缺口。last_status: {caseId: {'status': str, 'at': str}}。"""
    last_status = last_status or {}
    active_systems = [system for system in systems if not system.get('archived')]
    active_ids = {system['id'] for system in active_systems}
    system_names = {system['id']: system.get('name') or '' for system in active_systems}
    module_names = {module['id']: module.get('name') or '' for module in modules}

    interfaces = {}

    def add_interface(key, payload):
        if key not in interfaces:
            interfaces[key] = payload
        return interfaces[key]

    for doc in docs:
        for system_id in doc.get('systemIds') or []:
            if system_id not in active_ids:
                continue
            for operation in _doc_operations(doc):
                method = str(operation['method']).upper()
                key = '%s|%s|%s' % (system_id, method, operation['path'])
                add_interface(key, {
                    'id': key, 'systemId': system_id, 'systemName': system_names.get(system_id, ''),
                    'method': method, 'path': operation['path'],
                    'summary': str(operation.get('summary') or ''),
                    'capability': str(operation.get('capability') or module_names.get(operation.get('moduleId'), '')),
                    'source': 'openapi', 'docName': doc.get('name') or '',
                    'caseIds': [],
                })

    by_system = {}
    for case in cases:
        if case.get('systemId') in active_ids:
            by_system.setdefault(case['systemId'], []).append(case)

    for system_id, system_cases in by_system.items():
        declared = [item for item in interfaces.values()
                    if item['systemId'] == system_id and item['source'] == 'openapi']
        for case in system_cases:
            method = request_method(case)
            path = request_path(case)
            if not method or not path:
                continue
            operation = match_operation(method, path, declared)
            if operation is not None:
                key = operation['id']
            else:
                template = path_template(path)
                key = '%s|%s|%s' % (system_id, method, template)
                module = next((m for m in modules if m['id'] == case.get('moduleId')), None)
                add_interface(key, {
                    'id': key, 'systemId': system_id, 'systemName': system_names.get(system_id, ''),
                    'method': method, 'path': template, 'summary': '',
                    'capability': (module or {}).get('name') or '',
                    'source': 'case', 'docName': '', 'caseIds': [],
                })
            interfaces[key]['caseIds'].append(case['id'])

    case_index = {case['id']: case for case in cases if case.get('systemId') in active_ids}
    items = []
    for interface in interfaces.values():
        matched = [case_index.get(case_id) for case_id in interface['caseIds']]
        matched = [case for case in matched if case]
        executable = [case for case in matched if case_executable(case)]
        calibrated = [case for case in executable if not is_skeleton(case)]
        pending = [case for case in executable if is_skeleton(case)]
        statuses = []
        for case in calibrated:
            record = last_status.get(case['id'])
            if isinstance(record, dict) and record.get('status'):
                statuses.append(record)
            elif isinstance(record, str):
                statuses.append({'status': record})
        statuses.sort(key=lambda record: str(record.get('at') or ''))
        latest = statuses[-1] if statuses else None
        if not matched:
            gap = 'no-case'
        elif not executable:
            gap = 'not-executable'
        elif not calibrated:
            gap = 'skeleton-only'
        elif not statuses:
            gap = 'not-executed'
        elif any(record.get('status') != 'passed' for record in statuses):
            gap = 'failing'
        else:
            gap = 'ok'
        item = {key: interface[key] for key in ('id', 'systemId', 'systemName', 'method', 'path', 'summary',
                                                'capability', 'source', 'docName')}
        item.update({
            'caseCount': len(matched), 'skeletonCount': len(pending), 'executableCount': len(calibrated),
            'lastStatus': recent_status(statuses), 'lastRunAt': latest.get('at') if latest else None,
            'gap': gap,
        })
        if interface['caseIds']:
            item['caseIds'] = interface['caseIds'][:20]
        items.append(item)

    counts = {gap: 0 for gap in GAP_ORDER}
    for item in items:
        counts[item['gap']] += 1
    totals = len(items)

    systems_out = []
    for system in active_systems:
        own = [item for item in items if item['systemId'] == system['id']]
        if not own:
            continue
        systems_out.append({
            'systemId': system['id'], 'systemName': system.get('name') or '',
            'total': len(own),
            'covered': sum(1 for item in own if item['gap'] == 'ok'),
            'noCase': sum(1 for item in own if item['gap'] == 'no-case'),
            'notExecutable': sum(1 for item in own if item['gap'] == 'not-executable'),
            'skeletonOnly': sum(1 for item in own if item['gap'] == 'skeleton-only'),
            'notExecuted': sum(1 for item in own if item['gap'] == 'not-executed'),
            'failing': sum(1 for item in own if item['gap'] == 'failing'),
            'docCount': len({item['docName'] for item in own if item['source'] == 'openapi'}),
        })
    systems_out.sort(key=lambda row: (row['systemName'], row['systemId']))

    gaps = [item for item in items if item['gap'] != 'ok']
    gaps.sort(key=lambda item: (GAP_ORDER.index(item['gap']), item['systemName'], item['path'], item['method']))
    truncated = len(gaps) > MAX_GAPS
    gaps = gaps[:MAX_GAPS]

    case_by_module = {}
    for case in cases:
        if case.get('systemId') in active_ids and case.get('moduleId'):
            case_by_module.setdefault(case['moduleId'], []).append(case)
    capability_gaps = []
    for module in modules:
        if module.get('systemId') not in active_ids:
            continue
        own = case_by_module.get(module['id'], [])
        executable = [case for case in own if case_executable(case)]
        calibrated = [case for case in executable if not is_skeleton(case)]
        if calibrated:
            continue
        reason = 'no-case' if not own else ('no-executable' if not executable else 'skeleton-only')
        capability_gaps.append({
            'moduleId': module['id'], 'moduleName': module.get('name') or '',
            'systemId': module.get('systemId'), 'systemName': system_names.get(module.get('systemId'), ''),
            'caseCount': len(own), 'executableCount': len(calibrated), 'gap': reason,
        })
    capability_gaps.sort(key=lambda item: (item['systemName'], item['moduleName']))
    capability_counts = {
        'total': len([m for m in modules if m.get('systemId') in active_ids]),
        'noCase': sum(1 for item in capability_gaps if item['gap'] == 'no-case'),
        'noExecutable': sum(1 for item in capability_gaps if item['gap'] == 'no-executable'),
        'skeletonOnly': sum(1 for item in capability_gaps if item['gap'] == 'skeleton-only'),
    }

    return {
        'summary': {
            'total': totals, 'covered': counts['ok'],
            'noCase': counts['no-case'], 'notExecutable': counts['not-executable'],
            'skeletonOnly': counts['skeleton-only'], 'notExecuted': counts['not-executed'],
            'failing': counts['failing'],
            'gaps': totals - counts['ok'], 'truncated': truncated,
            'capabilityTotal': capability_counts['total'],
            'capabilityNoCase': capability_counts['noCase'],
            'capabilityNoExecutable': capability_counts['noExecutable'],
            'capabilitySkeletonOnly': capability_counts['skeletonOnly'],
        },
        'systems': systems_out,
        'gaps': gaps,
        'capabilityGaps': capability_gaps,
    }


def recent_status(statuses):
    """按执行时间排序后的状态集合：任一未通过即非 passed，用于接口级最近结论。"""
    if not statuses:
        return None
    if any(record.get('status') != 'passed' for record in statuses):
        bad = [record.get('status') for record in statuses if record.get('status') != 'passed']
        return bad[-1]
    return 'passed'
