"""Response-schema aware assertion suggestions.

Two evidence sources are merged (declared contract wins over observed behaviour):

1. OpenAPI declared success-response schema (stored with the imported document), which
   carries required fields, types, enums and boundary constraints (minimum/maximum/pattern).
2. Observed JSON responses from recent executions of the same case, from which a schema
   is inferred: a field present (and non-null) in every sample is treated as required,
   a unanimous type becomes a type assertion, a small stable value set becomes an enum.

Every suggestion still points at ``source=run:<runId>`` — suggestions describe current
behaviour, not a confirmed contract. Pure planning module: no database writes.
"""
import json
import re
from datetime import datetime
from urllib.parse import urlsplit

MAX_SAMPLES = 8
MAX_TOTAL = 18
MAX_REQUIRED = 5
MAX_TYPE = 5
MAX_ENUM = 2
MAX_BOUNDARY = 4
MAX_ENUM_VALUES = 10
MAX_OBSERVED_ENUM_VALUES = 4
SKIP_FIELDS = {'code', 'message', 'msg'}

GROUP_LABELS = {
    'status': ('状态码', 'HTTP 响应状态码与最近一次执行一致'),
    'businessCode': ('业务码', '统一响应包装中的业务 code 与最近一次执行一致'),
    'required': ('必填字段', '响应中必须存在且不为 null 的字段'),
    'type': ('字段类型', '字段的 JSON 类型保持稳定'),
    'enum': ('枚举取值', '字段取值落在已知集合内'),
    'boundary': ('边界约束', '数值下界/上界或字符串格式约束'),
}


def _json_type(value):
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'boolean'
    if isinstance(value, int):
        return 'integer'
    if isinstance(value, float):
        return 'integer' if value.is_integer() else 'number'
    if isinstance(value, str):
        return 'string'
    if isinstance(value, list):
        return 'array'
    if isinstance(value, dict):
        return 'object'
    return 'unknown'


def _same_json(left, right):
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_same_json(a, b) for a, b in zip(left, right))
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_same_json(left[key], right[key]) for key in left)
    return type(left) is type(right) and left == right


def _distinct(values):
    result = []
    for value in values:
        if not any(_same_json(value, seen) for seen in result):
            result.append(value)
    return result


def _observed_node(values, depth=0):
    """Summarise observed values into a light schema node (no $ref, JSON-friendly)."""
    kinds = {_json_type(value) for value in values}
    types = sorted(kind for kind in kinds if kind != 'null')
    node = {'types': types, 'nullable': 'null' in kinds, 'samples': len(values)}
    scalars = [value for value in values if value is not None]
    if types and all(kind in ('integer', 'number') for kind in types) and scalars:
        node['min'] = min(scalars)
        node['max'] = max(scalars)
    if scalars and all(not isinstance(value, (dict, list)) for value in scalars) and len(types) <= 1:
        node['values'] = _distinct(scalars)[:MAX_OBSERVED_ENUM_VALUES + 1]
    if depth >= 3:
        return node
    if 'object' in types:
        objects = [value for value in values if isinstance(value, dict)]
        keys = []
        for value in objects:
            for key in value:
                if key not in keys:
                    keys.append(key)
        node['properties'] = {key: _observed_node([value[key] for value in objects if key in value], depth + 1)
                              for key in keys[:30]}
        node['required'] = [key for key in keys[:30]
                            if all(key in value and value[key] is not None for value in objects)]
    if 'array' in types:
        arrays = [value for value in values if isinstance(value, list)]
        items = [item for value in arrays for item in value]
        node['alwaysNonEmpty'] = all(bool(value) for value in arrays)
        if items:
            node['items'] = _observed_node(items[:30], depth + 1)
    return node


def _declared_type(schema):
    if not isinstance(schema, dict):
        return None
    kind = schema.get('type')
    if isinstance(kind, list):
        non_null = [k for k in kind if k != 'null']
        kind = non_null[0] if len(non_null) == 1 else None
    if kind == 'number' and schema.get('format') in ('int32', 'int64'):
        return 'integer'
    if kind in ('string', 'integer', 'number', 'boolean', 'array', 'object'):
        return kind
    return None


def _declared_nullable(schema):
    if not isinstance(schema, dict):
        return False
    if schema.get('nullable') is True:
        return True
    kind = schema.get('type')
    if isinstance(kind, list) and 'null' in kind:
        return True
    for branch in ('anyOf', 'oneOf'):
        if isinstance(schema.get(branch), list):
            names = [_declared_type(part) for part in schema[branch] if isinstance(part, dict)]
            if 'null' in [part.get('type') for part in schema[branch] if isinstance(part, dict)]:
                return True
            if any(name is None for name in names) and len(schema[branch]) == 2:
                return True
    return False


def _field_candidates(observed, declared):
    """Candidate top-level and data.* JSON paths in a stable, readable order.

    Returns ``{path: {'observed': node, 'declared': schema}}``.
    """
    fields = {}

    def add(path, node, schema):
        if path.split('.')[-1].split('[')[0].lower() in SKIP_FIELDS:
            return
        if node is None and schema is None:
            return
        fields[path] = {'observed': node, 'declared': schema if isinstance(schema, dict) else {}}

    declared_props = declared.get('properties') if isinstance(declared, dict) else {}
    declared_props = declared_props if isinstance(declared_props, dict) else {}
    for key, node in (observed.get('properties') or {}).items():
        if key == 'data':
            continue
        add(key, node, declared_props.get(key))
    data_node = (observed.get('properties') or {}).get('data')
    data_schema = declared_props.get('data') if isinstance(declared_props.get('data'), dict) else {}
    if isinstance(data_node, dict):
        if 'object' in data_node.get('types', []):
            props = data_node.get('properties') or {}
            nested_declared = data_schema.get('properties') if isinstance(data_schema.get('properties'), dict) else {}
            for key, node in props.items():
                add('data.' + key, node, nested_declared.get(key))
        elif 'array' in data_node.get('types', []) and data_node.get('alwaysNonEmpty'):
            items = data_node.get('items') or {}
            if 'object' in items.get('types', []):
                item_schema = data_schema.get('items') if isinstance(data_schema.get('items'), dict) else {}
                nested_declared = item_schema.get('properties') if isinstance(item_schema.get('properties'), dict) else {}
                for key, node in (items.get('properties') or {}).items():
                    add('data[0].' + key, node, nested_declared.get(key))
    # Declared-only fields (absent from every sample) still deserve a required/exists draft.
    for key, schema in declared_props.items():
        path = key if key != 'data' else None
        if path and path not in fields and key.lower() not in SKIP_FIELDS:
            add(path, None, schema)
    if isinstance(data_schema, dict):
        nested_declared = data_schema.get('properties')
        if isinstance(nested_declared, dict):
            for key, schema in nested_declared.items():
                path = 'data.' + key
                if path not in fields:
                    add(path, None, schema)
    return fields


def build_suggestions(samples, declared_schema=None, source='run:'):
    """Build schema-aware assertion suggestions.

    ``samples`` is a list of parsed JSON bodies (newest first) for the case, or an empty
    list when the response body is not JSON. Returns ``(suggestions, groups, meta)``.
    """
    suggestions = []
    groups = []

    def add(group, assertion, reason):
        if len(suggestions) >= MAX_TOTAL:
            return
        assertion = dict(assertion)
        assertion['source'] = source
        index = len(suggestions)
        suggestions.append(assertion)
        bucket = next((g for g in groups if g['key'] == group), None)
        if bucket is None:
            bucket = {'key': group, 'label': GROUP_LABELS[group][0], 'items': []}
            groups.append(bucket)
        bucket['items'].append({'index': index, 'reason': reason})

    json_samples = [body for body in samples if isinstance(body, (dict, list))]
    observed = _observed_node(json_samples) if json_samples else {}
    declared = declared_schema if isinstance(declared_schema, dict) and declared_schema.get('properties') else {}
    sample_count = len(json_samples)
    fields = _field_candidates(observed, declared) if json_samples or declared else {}

    # 1. 必填字段：声明契约优先，其次「最近多次响应均存在且非 null」。
    required_paths = []
    if declared:
        declared_props = declared.get('properties') or {}
        for name in declared.get('required') or []:
            if isinstance(name, str) and name not in SKIP_FIELDS and name not in ('data',):
                required_paths.append((name, 'OpenAPI 声明为必填字段'))
        data_schema = declared_props.get('data') if isinstance(declared_props.get('data'), dict) else {}
        for name in data_schema.get('required') or []:
            path = 'data.' + str(name)
            if isinstance(name, str) and path not in SKIP_FIELDS and not _declared_nullable((data_schema.get('properties') or {}).get(name)):
                required_paths.append((path, 'OpenAPI 声明为必填字段'))
        item_schema = data_schema.get('items') if isinstance(data_schema.get('items'), dict) else {}
        for name in item_schema.get('required') or []:
            path = 'data[0].' + str(name)
            if isinstance(name, str) and path not in SKIP_FIELDS and not _declared_nullable((item_schema.get('properties') or {}).get(name)):
                required_paths.append((path, 'OpenAPI 声明为必填字段'))
    if sample_count >= 2:
        for path, meta in fields.items():
            node, schema = meta['observed'], meta['declared']
            if not node or _declared_nullable(schema) or path.startswith('data[0].'):
                continue
            if node.get('samples') == sample_count and not node.get('nullable'):
                required_paths.append((path, '最近 %d 次响应均返回该字段且不为 null' % sample_count))
    elif sample_count == 1:
        # 单样本（如从一次失败样本生成草稿）：样本里出现且不为 null 的字段给 exists 建议，
        # 标注「单样本，请核对是否必填」，由人工校准确认。
        for path, meta in fields.items():
            node, schema = meta['observed'], meta['declared']
            if not node or _declared_nullable(schema) or path.startswith('data[0].'):
                continue
            if not node.get('nullable') and node.get('types'):
                required_paths.append((path, '响应样本包含该字段且不为 null（单样本，请核对是否必填）'))
    seen_required = set()
    for path, reason in required_paths:
        if len([g for g in groups if g['key'] == 'required' for _ in g['items']]) >= MAX_REQUIRED:
            break
        if path in seen_required:
            continue
        seen_required.add(path)
        add('required', {'type': 'json', 'path': path, 'op': 'exists', 'expected': True}, reason)

    # 2. 字段类型：声明类型优先，其次观测类型一致。
    type_added = 0
    for path, meta in fields.items():
        if type_added >= MAX_TYPE:
            break
        node, schema = meta['observed'], meta['declared']
        declared_type = _declared_type(schema)
        observed_types = node.get('types') if node else []
        expected = None
        reason = ''
        if declared_type:
            expected, reason = declared_type, 'OpenAPI 声明类型为 %s' % declared_type
        elif len(observed_types) == 1:
            expected = observed_types[0]
            reason = '最近 %d 次响应该字段均为 %s' % (sample_count, expected)
        if not expected:
            continue
        add('type', {'type': 'json', 'path': path, 'op': 'type', 'expected': expected}, reason)
        type_added += 1

    # 3. 枚举取值：声明 enum 优先，其次观测到 2~4 个稳定标量取值。
    enum_added = 0
    for path, meta in fields.items():
        if enum_added >= MAX_ENUM:
            break
        node, schema = meta['observed'], meta['declared']
        declared_enum = schema.get('enum') if isinstance(schema, dict) else None
        if isinstance(declared_enum, list) and 1 <= len(declared_enum) <= MAX_ENUM_VALUES:
            add('enum', {'type': 'json', 'path': path, 'op': 'in', 'expected': declared_enum},
                'OpenAPI 声明枚举取值（%d 个）' % len(declared_enum))
            enum_added += 1
            continue
        values = node.get('values') if node else None
        dynamic_field = path.split('.')[-1].split('[')[0].lower() in {
            'id', 'ids', 'no', 'number', 'name', 'time', 'timestamp', 'date', 'datetime', 'batch',
            'batchno', 'trace', 'traceid', 'token', 'uuid', 'key', 'url', 'path', 'msg', 'message'}
        # 枚举只在取值确实重复出现时建议（去重后取值数少于样本数、且 2~4 个），
        # 避免把流水号 / 唯一 ID 这类每次都变的字段误报成枚举。
        if (not dynamic_field and sample_count >= 2 and values and 2 <= len(values) <= MAX_OBSERVED_ENUM_VALUES
                and len(values) < sample_count
                and node.get('samples') == sample_count and not node.get('nullable')):
            add('enum', {'type': 'json', 'path': path, 'op': 'in', 'expected': values},
                '最近 %d 次响应出现过 %d 个取值' % (sample_count, len(values)))
            enum_added += 1

    # 4. 边界约束：来自 OpenAPI 声明（minimum / maximum / pattern）。
    boundary_added = 0
    for path, meta in fields.items():
        if boundary_added >= MAX_BOUNDARY:
            break
        schema = meta['declared']
        if not isinstance(schema, dict):
            continue
        minimum, maximum = schema.get('minimum'), schema.get('maximum')
        if isinstance(minimum, (int, float)) and not isinstance(minimum, bool):
            add('boundary', {'type': 'json', 'path': path, 'op': 'gte', 'expected': minimum},
                'OpenAPI 声明最小值 %s' % minimum)
            boundary_added += 1
        if boundary_added < MAX_BOUNDARY and isinstance(maximum, (int, float)) and not isinstance(maximum, bool):
            add('boundary', {'type': 'json', 'path': path, 'op': 'lte', 'expected': maximum},
                'OpenAPI 声明最大值 %s' % maximum)
            boundary_added += 1
        pattern = schema.get('pattern')
        if boundary_added < MAX_BOUNDARY and isinstance(pattern, str) and pattern:
            try:
                re.compile(pattern)
            except re.error:
                pattern = None
            if pattern:
                add('boundary', {'type': 'json', 'path': path, 'op': 'matches', 'expected': pattern},
                    'OpenAPI 声明格式模式 %s' % pattern)
                boundary_added += 1

    meta = {'samples': sample_count, 'schemaSource': 'openapi+observed' if declared else ('observed' if json_samples else 'none'),
            'declaredFields': sorted(declared.get('properties', {}).keys()) if declared else []}
    return suggestions, groups, meta


def load_declared_schema(store, case):
    """Find the OpenAPI success-response schema declared for this case's endpoint."""
    system_id = case.get('systemId')
    request = case.get('request') or {}
    method = str(request.get('method') or 'GET').upper()
    path = _request_path(request.get('url') or '')
    if not path:
        return None
    for doc in store.list('openapiDocs'):
        if system_id not in (doc.get('systemIds') or []) or not isinstance(doc.get('schemas'), list):
            continue
        for entry in doc['schemas']:
            if not isinstance(entry, dict) or str(entry.get('method') or '').upper() != method:
                continue
            if _path_matches(str(entry.get('path') or ''), path):
                schema = entry.get('schema')
                return schema if isinstance(schema, dict) else None
    return None


def _request_path(url):
    url = url.strip()
    if not url:
        return ''
    if url.startswith('{{baseUrl}}'):
        url = url[len('{{baseUrl}}'):]
    elif '://' in url:
        url = urlsplit(url).path
    url = url.split('?', 1)[0].split('#', 1)[0]
    url = re.sub(r'\{\{[^{}]*\}\}', 'x', url)
    if not url.startswith('/'):
        url = '/' + url
    return url.rstrip('/') or '/'


def _path_matches(template, path):
    regex = '^' + re.escape(template.rstrip('/') or '/') + '$'
    regex = re.sub(r'\\\{[^{}]+\\\}', '[^/]+', regex)
    return re.match(regex, path.rstrip('/') or '/') is not None


def parse_body(body):
    if not isinstance(body, str) or not body:
        return None
    try:
        return json.loads(body)
    except (TypeError, ValueError):
        return None


def collect_responses(store, case_id, limit=MAX_SAMPLES):
    """Recent responses for a case (across direct results and scenario steps), newest first.

    Deduplicated by (runId, status, body) so a run that reports the same step twice does
    not overweight the inferred schema.
    """
    entries, seen = [], set()
    for run in store.iter_runs(statuses=('passed', 'failed', 'error')):
        try:
            when = datetime.fromisoformat(run.get('finishedAt'))
        except (TypeError, ValueError):
            continue
        for result in run.get('results') or []:
            items = result.get('steps') if 'steps' in result else [result]
            for entry in items or []:
                if entry.get('caseId') != case_id:
                    continue
                response = entry.get('response')
                if not isinstance(response, dict) or 'status' not in response:
                    continue
                key = (run.get('id'), response.get('status'), response.get('body'))
                if key in seen:
                    continue
                seen.add(key)
                entries.append((when, run, response))
    entries.sort(key=lambda item: item[0], reverse=True)
    return entries[:limit]

