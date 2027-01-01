"""轻量 JSON Schema 校验子集（纯函数）：契约级 schema 断言的执行内核。

支持的键：type（字符串或数组）、required、properties、items、enum、minimum、
maximum、minLength、maxLength、minItems、maxItems、pattern、additionalProperties
（仅支持布尔 false）。未知关键字忽略（子集语义），但 schema 本身必须是对象且
深度 / 规模有上限，防止构造恶意文档拖垮执行线程。
"""
import json
import re

MAX_DEPTH = 20
MAX_VIOLATIONS = 50
TYPE_NAMES = ('string', 'integer', 'number', 'boolean', 'array', 'object', 'null')
ALLOWED_KEYS = {'type', 'required', 'properties', 'items', 'enum', 'minimum', 'maximum',
                'minLength', 'maxLength', 'minItems', 'maxItems', 'pattern',
                'additionalProperties', 'nullable'}
TYPE_LABELS = {'string': '字符串', 'integer': '整数', 'number': '数字', 'boolean': '布尔',
               'array': '数组', 'object': '对象', 'null': 'null'}


def json_kind(value):
    if value is None:
        return 'null'
    if isinstance(value, bool):
        return 'boolean'
    if isinstance(value, int):
        return 'integer'
    if isinstance(value, float):
        return 'number'
    if isinstance(value, str):
        return 'string'
    if isinstance(value, list):
        return 'array'
    if isinstance(value, dict):
        return 'object'
    return type(value).__name__


def type_matches(value, expected):
    if isinstance(expected, list):
        return any(type_matches(value, item) for item in expected)
    kind = json_kind(value)
    if expected == 'number':
        return kind in ('integer', 'number')
    if expected == 'integer':
        return kind == 'integer'
    return kind == expected


def check_schema_spec(schema, depth=0):
    """schema 本身的健全性检查：必须是对象、只用子集关键字、深度有限。

    返回 None 或中文错误消息；不合格的 schema 让断言失败（告警），不静默通过。
    """
    if depth > MAX_DEPTH:
        return 'schema 嵌套超过 %d 层' % MAX_DEPTH
    if not isinstance(schema, dict):
        return 'schema 必须是 JSON 对象'
    unknown = set(schema) - ALLOWED_KEYS - {'$ref', 'title', 'description', 'example'}
    if unknown:
        return 'schema 使用了不支持的关键字：%s（本执行器支持 type/required/properties/items/enum/数值与长度边界等核心子集）' % '、'.join(sorted(unknown)[:5])
    types = schema.get('type')
    if types is not None:
        names = types if isinstance(types, list) else [types]
        for name in names:
            if name not in TYPE_NAMES:
                return 'schema type 只支持 %s' % '/'.join(TYPE_NAMES)
    properties = schema.get('properties')
    if properties is not None:
        if not isinstance(properties, dict):
            return 'schema properties 必须是对象'
        for name, sub in properties.items():
            problem = check_schema_spec(sub, depth + 1)
            if problem:
                return problem
    if schema.get('items') is not None:
        problem = check_schema_spec(schema['items'], depth + 1)
        if problem:
            return problem
    return None


def _append(violations, path, message):
    if len(violations) < MAX_VIOLATIONS:
        violations.append('%s：%s' % (path, message))


def validate_schema(instance, schema, path='$', depth=0, strict=True):
    """校验实例是否符合 schema 子集，返回全部违反点（路径 + 中文原因）。"""
    violations = []
    if strict:
        problem = check_schema_spec(schema)
        if problem:
            return [problem]
    if depth > MAX_DEPTH:
        return violations
    if not isinstance(schema, dict):
        return violations
    types = schema.get('type')
    if types is not None:
        names = types if isinstance(types, list) else [types]
        if schema.get('nullable') and instance is None:
            pass
        elif not any(type_matches(instance, name) for name in names):
            wanted = ' 或 '.join(TYPE_LABELS.get(name, name) for name in names)
            _append(violations, path, '期望类型 %s，实际 %s（%r）' % (
                wanted, TYPE_LABELS.get(json_kind(instance), json_kind(instance)), instance))
            return violations  # 类型不符时不再比对其子结构。
    enum = schema.get('enum')
    if enum is not None:
        if not any(json.dumps(instance, sort_keys=True, ensure_ascii=False) ==
                   json.dumps(item, sort_keys=True, ensure_ascii=False) for item in enum):
            _append(violations, path, '取值 %r 不在枚举 %s 内' % (
                instance, json.dumps(enum, ensure_ascii=False)[:200]))
    if isinstance(instance, str):
        min_length, max_length = schema.get('minLength'), schema.get('maxLength')
        if isinstance(min_length, int) and len(instance) < min_length:
            _append(violations, path, '长度 %d 小于最小长度 %d' % (len(instance), min_length))
        if isinstance(max_length, int) and len(instance) > max_length:
            _append(violations, path, '长度 %d 超过最大长度 %d' % (len(instance), max_length))
        pattern = schema.get('pattern')
        if isinstance(pattern, str):
            try:
                if re.search(pattern, instance) is None:
                    _append(violations, path, '不匹配模式 /%s/' % pattern)
            except re.error:
                _append(violations, path, 'schema pattern 不是有效正则')
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        minimum, maximum = schema.get('minimum'), schema.get('maximum')
        if isinstance(minimum, (int, float)) and instance < minimum:
            _append(violations, path, '%s 小于最小值 %s' % (instance, minimum))
        if isinstance(maximum, (int, float)) and instance > maximum:
            _append(violations, path, '%s 大于最大值 %s' % (instance, maximum))
    if isinstance(instance, list):
        items_schema = schema.get('items')
        min_items, max_items = schema.get('minItems'), schema.get('maxItems')
        if isinstance(min_items, int) and len(instance) < min_items:
            _append(violations, path, '元素数 %d 小于 minItems %d' % (len(instance), min_items))
        if isinstance(max_items, int) and len(instance) > max_items:
            _append(violations, path, '元素数 %d 超过 maxItems %d' % (len(instance), max_items))
        if isinstance(items_schema, dict):
            for index, item in enumerate(instance[:MAX_VIOLATIONS]):
                violations.extend(validate_schema(item, items_schema, '%s[%d]' % (path, index),
                                                  depth + 1, strict=False))
    if isinstance(instance, dict):
        properties = schema.get('properties') or {}
        for name in schema.get('required') or []:
            if name not in instance:
                _append(violations, path, '缺少必填字段 %s' % name)
        for name, value in instance.items():
            child = properties.get(name)
            if isinstance(child, dict):
                violations.extend(validate_schema(value, child, '%s.%s' % (path, name),
                                                  depth + 1, strict=False))
            elif schema.get('additionalProperties') is False and name not in properties:
                _append(violations, path, '出现契约外字段 %s（additionalProperties=false）' % name)
    return violations


def summarize(violations, limit=5):
    """失败摘要用：逐条列出违反点（超限合并计数）。"""
    shown = violations[:limit]
    extra = len(violations) - len(shown)
    text = '；'.join(shown)
    return text + ('（另有 %d 处未列出）' % extra if extra > 0 else '')


def dumps_example(schema):
    """给编辑器提示用：把 schema 压成一行 JSON 展示。"""
    try:
        return json.dumps(schema, ensure_ascii=False, separators=(',', ':'))
    except (TypeError, ValueError):
        return ''
