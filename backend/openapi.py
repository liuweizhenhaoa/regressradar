"""OpenAPI 3 / Swagger 2 import: parse documents and generate test-case skeletons.

Pure planning module — no database writes. Every generated assertion is a
skeleton marked 待校验 (pending human verification), never a confirmed contract.
"""
import hashlib
import json
import re
from urllib.parse import urlencode, urlsplit

MAX_DOC_BYTES = 10_000_000
MAX_OPERATIONS = 200
MAX_CASES = 500
MAX_MISSING_VARIANTS = 3
MAX_BOUNDARY_VARIANTS = 2
HTTP_METHODS = ('get', 'put', 'post', 'delete', 'patch', 'head', 'options')
PENDING_TAG = '断言待校验'
PENDING_NOTE = ('自动生成骨架：断言（状态码/必含字段）尚未经人工校验，'
                '执行结果仅代表接口连通与基础契约，不代表业务正确性已确认。')
VARIANT_LABELS = {'normal': '正常请求', 'missing': '必填缺失', 'boundary': '边界值', 'error': '常见错误码'}


class OpenApiError(ValueError):
    pass


def _check(condition, message):
    if not condition:
        raise OpenApiError(message)


def parse_document(text):
    """Accept JSON or YAML text and return the specification dict."""
    _check(isinstance(text, str) and text.strip(), '文档内容为空。')
    _check(len(text.encode('utf-8', errors='replace')) <= MAX_DOC_BYTES, '文档超过 10 MB，请拆分后导入。')
    doc = None
    try:
        doc = json.loads(text)
    except ValueError:
        try:
            import yaml
        except ImportError:
            raise OpenApiError('YAML 解析依赖未安装（PyYAML）；请改用 JSON 格式或联系管理员安装依赖。') from None
        try:
            doc = yaml.safe_load(text)
        except Exception:
            raise OpenApiError('文档不是有效的 JSON 或 YAML，请检查格式。') from None
    _check(isinstance(doc, dict), '文档必须是 JSON/YAML 对象。')
    return doc


def spec_type(doc):
    openapi = doc.get('openapi')
    if isinstance(openapi, str) and openapi.startswith('3.'):
        return 'openapi3'
    if str(doc.get('swagger', '')) == '2.0':
        return 'swagger2'
    raise OpenApiError('仅支持 OpenAPI 3.x（openapi: 3.x）或 Swagger 2.0（swagger: "2.0"）文档。')


def validate_url(url):
    _check(isinstance(url, str) and url.strip(), 'URL 不能为空。')
    parsed = urlsplit(url.strip())
    _check(parsed.scheme in ('http', 'https') and parsed.hostname and not parsed.username
           and not parsed.password and not parsed.fragment,
           'URL 必须是不含凭据的 http(s) 地址，例如 http://127.0.0.1:8080/v3/api-docs。')
    return url.strip()


async def fetch_document(url):
    import httpx
    url = validate_url(url)
    try:
        async with httpx.AsyncClient(timeout=15, trust_env=False, follow_redirects=False) as client:
            response = await client.get(url, headers={'Accept': 'application/json, application/yaml, text/yaml, */*'})
    except httpx.HTTPError:
        raise OpenApiError('无法访问该 URL（连接失败或超时）；请确认服务可达，或改用文件导入。') from None
    _check(response.status_code == 200, 'URL 返回 HTTP %s，未获取到文档；请确认地址指向 OpenAPI/Swagger 文档。' % response.status_code)
    _check(len(response.content) <= MAX_DOC_BYTES, '文档超过 10 MB，请拆分后导入。')
    return response.text


def _resolve_ref(doc, ref, seen):
    _check(isinstance(ref, str) and ref.startswith('#/'), '仅支持文档内部 $ref 引用：%r' % (ref,))
    _check(ref not in seen, 'schema $ref 存在循环引用：%s' % ref)
    node = doc
    for part in ref[2:].split('/'):
        part = part.replace('~1', '/').replace('~0', '~')
        _check(isinstance(node, dict) and part in node, '无法解析 $ref：%s' % ref)
        node = node[part]
    return _resolve_schema(doc, node, seen | {ref})


def _resolve_schema(doc, schema, seen=frozenset(), depth=0):
    """Inline local $ref and merge allOf; unknown shapes degrade to permissive object."""
    if depth > 30 or not isinstance(schema, dict):
        return {}
    if '$ref' in schema:
        return _resolve_ref(doc, schema['$ref'], seen)
    if isinstance(schema.get('allOf'), list):
        merged = {'type': 'object', 'properties': {}, 'required': []}
        for part in schema['allOf']:
            resolved = _resolve_schema(doc, part, seen, depth + 1)
            merged['properties'].update(resolved.get('properties') or {})
            merged['required'].extend(resolved.get('required') or [])
        for key in ('example', 'default', 'description'):
            if key in schema:
                merged[key] = schema[key]
        return merged
    result = dict(schema)
    if isinstance(result.get('properties'), dict):
        result['properties'] = {key: _resolve_schema(doc, value, seen, depth + 1)
                                for key, value in result['properties'].items()}
    if isinstance(result.get('items'), dict):
        result['items'] = _resolve_schema(doc, result['items'], seen, depth + 1)
    return result


def _json_content(contents):
    if not isinstance(contents, dict) or not contents:
        return None
    for key in contents:
        if key == 'application/json' or key.endswith('+json'):
            return contents[key]
    return next(iter(contents.values()))


def _operations(doc):
    kind = spec_type(doc)
    paths = doc.get('paths')
    _check(isinstance(paths, dict) and paths, '文档缺少 paths 或 paths 为空。')
    operations = []
    for path, item in paths.items():
        if not isinstance(path, str) or not path.startswith('/') or not isinstance(item, dict):
            continue
        shared = item.get('parameters') if isinstance(item.get('parameters'), list) else []
        for method in HTTP_METHODS:
            op = item.get(method)
            if not isinstance(op, dict):
                continue
            _check(len(operations) < MAX_OPERATIONS, '接口数超过 %d 上限，请拆分文档。' % MAX_OPERATIONS)
            parameters = []
            body_schema, body_required = None, False
            for param in shared + (op.get('parameters') or []):
                if isinstance(param, dict) and '$ref' in param:
                    param = _resolve_ref(doc, param['$ref'], frozenset())
                if not isinstance(param, dict) or not isinstance(param.get('name'), str):
                    continue
                location = param.get('in')
                if kind == 'swagger2' and location == 'body':
                    body_schema = _resolve_schema(doc, param.get('schema') or {})
                    body_required = bool(param.get('required'))
                    continue
                if kind == 'swagger2' and location == 'formData':
                    if body_schema is None:
                        body_schema = {'type': 'object', 'properties': {}, 'required': []}
                    body_schema.setdefault('properties', {})[param['name']] = _resolve_schema(doc, param)
                    if param.get('required'):
                        body_schema.setdefault('required', []).append(param['name'])
                    continue
                if location not in ('path', 'query', 'header'):
                    continue
                schema = _resolve_schema(doc, param.get('schema') or param)
                parameters.append({'name': param['name'], 'in': location,
                                   'required': bool(param.get('required')) or location == 'path',
                                   'schema': schema})
            if kind == 'openapi3':
                request_body = op.get('requestBody')
                if isinstance(request_body, dict) and '$ref' in request_body:
                    request_body = _resolve_ref(doc, request_body['$ref'], frozenset())
                if isinstance(request_body, dict):
                    content = _json_content(request_body.get('content'))
                    if isinstance(content, dict):
                        body_schema = _resolve_schema(doc, content.get('schema') or {})
                        body_required = bool(request_body.get('required'))
            responses = {}
            for code, response in (op.get('responses') or {}).items():
                if isinstance(response, dict) and '$ref' in response:
                    response = _resolve_ref(doc, response['$ref'], frozenset())
                if not isinstance(response, dict):
                    continue
                schema = response.get('schema') if kind == 'swagger2' else None
                if kind == 'openapi3':
                    content = _json_content(response.get('content'))
                    schema = content.get('schema') if isinstance(content, dict) else None
                responses[str(code)] = _resolve_schema(doc, schema or {})
            tags = op.get('tags') if isinstance(op.get('tags'), list) else []
            operations.append({'method': method.upper(), 'path': path,
                               'summary': str(op.get('summary') or op.get('operationId') or '').strip(),
                               'tags': [str(t) for t in tags if isinstance(t, str) and t.strip()],
                               'parameters': parameters, 'bodySchema': body_schema,
                               'bodyRequired': body_required, 'responses': responses})
    _check(operations, '文档中没有可导入的 HTTP 接口。')
    return operations


def _sample(schema, depth=0):
    """Deterministic sample value from schema constraints; placeholders, not real data."""
    if depth > 12 or not isinstance(schema, dict):
        return 'sample'
    for key in ('example', 'default'):
        if key in schema and schema[key] is not None:
            return schema[key]
    if isinstance(schema.get('enum'), list) and schema['enum']:
        return schema['enum'][0]
    kind = schema.get('type')
    if kind == 'object' or (kind is None and isinstance(schema.get('properties'), dict)):
        properties = schema.get('properties') or {}
        return {key: _sample(value, depth + 1) for key, value in list(properties.items())[:30]}
    if kind == 'array':
        return [_sample(schema.get('items') or {}, depth + 1)]
    if kind in ('integer', 'number'):
        minimum, maximum = schema.get('minimum'), schema.get('maximum')
        # Prefer an interior value: a sample sitting exactly on a bound (e.g. 0 for
        # minimum 0) is often rejected by stricter server rules (@Positive), which
        # would contaminate missing-required variants with unrelated field errors.
        value = minimum + 1 if isinstance(minimum, (int, float)) else (1 if kind == 'integer' else 1.0)
        if isinstance(maximum, (int, float)) and value > maximum:
            value = maximum
        return int(value) if kind == 'integer' else float(value)
    if kind == 'boolean':
        return True
    fmt = schema.get('format')
    text = {'date-time': '2026-01-01T00:00:00Z', 'date': '2026-01-01',
            'uuid': '00000000-0000-4000-8000-000000000000', 'email': 'user@example.test',
            'byte': 'c2FtcGxl', 'uri': 'https://example.test', 'url': 'https://example.test'}.get(fmt, 'sample')
    max_length = schema.get('maxLength')
    if isinstance(max_length, int) and max_length >= 0:
        text = text[:max_length]
    min_length = schema.get('minLength')
    if isinstance(min_length, int) and len(text) < min_length:
        text = (text + 'x' * min_length)[:max(min_length, len(text))]
    return text


def _success_code(responses):
    for code in sorted(responses):
        if code.startswith('2') and code.isdigit():
            return int(code)
    return 200


AUTH_HEADER = re.compile(r'^(?:authorization|x-agent-auth)$', re.I)
ERROR_MODES = ('auto', 'spec', 'envelope')


def _client_error_code(responses):
    """Declared client-error status, else 400 for non-envelope contracts."""
    for preferred in ('400', '422'):
        if preferred in responses:
            return int(preferred)
    for code in sorted(responses):
        if code.startswith('4') and code.isdigit() and code not in ('401', '403', '404'):
            return int(code)
    return 400


def _declared_error_codes(operation):
    return {int(code) for code in operation['responses'] if code.isdigit() and int(code) >= 400}


def _success_schema(operation):
    return operation['responses'].get(str(_success_code(operation['responses']))) or {}


def _envelope_contract(operation):
    """200-only response whose body carries a business ``code`` field."""
    properties = _success_schema(operation).get('properties')
    return (not _declared_error_codes(operation) and isinstance(properties, dict)
            and 'code' in properties)


def _uses_envelope(operation, error_mode):
    return error_mode == 'envelope' or (error_mode == 'auto' and _envelope_contract(operation))


def _missing_error(operation, required, error_mode, error_code, auth_error_code, success_code=0):
    declared = _declared_error_codes(operation)
    if required['in'] == 'header' and AUTH_HEADER.match(required['name']) and 401 in declared:
        # Auth is enforced before validation and keeps its dedicated HTTP 401 handler.
        return 401, [{'type': 'status', 'expected': 401},
                     {'type': 'json', 'path': 'code', 'expected': auth_error_code}]
    success = _success_code(operation['responses'])
    if _uses_envelope(operation, error_mode):
        # A generic business code alone cannot prove the *target* field was rejected:
        # another invalid field (or a crash) yields the same code. Require the error
        # to mention the field, and never accept the success code as a valid outcome.
        # Header fields are exempt: auth/gateway layers reject them without echoing
        # the header name, so only the business-failure check applies there.
        assertions = [{'type': 'status', 'expected': success},
                      {'type': 'json', 'path': 'code', 'op': 'ne', 'expected': success_code}]
        if required['in'] != 'header':
            assertions.append({'type': 'contains', 'expected': required['name']})
        return success, assertions
    status = _client_error_code(operation['responses'])
    return status, [{'type': 'status', 'expected': status}]


def _probe_error(operation, error_mode, path_error_code, success_code=0):
    success = _success_code(operation['responses'])
    if _uses_envelope(operation, error_mode):
        return success, [{'type': 'status', 'expected': success},
                         {'type': 'json', 'path': 'code', 'op': 'ne', 'expected': success_code}]
    if 404 in _declared_error_codes(operation):
        return 404, [{'type': 'status', 'expected': 404}]
    status = _client_error_code(operation['responses'])
    return status, [{'type': 'status', 'expected': status}]


def _path_params(operation):
    return [p for p in operation['parameters'] if p['in'] == 'path']


def _required_inputs(operation):
    """Required query/header params plus top-level required body fields."""
    inputs = [{'name': p['name'], 'in': p['in'], 'schema': p['schema']}
              for p in operation['parameters'] if p['in'] in ('query', 'header') and p['required']]
    body = operation.get('bodySchema') or {}
    for name in body.get('required') or []:
        if isinstance(name, str) and name in (body.get('properties') or {}):
            inputs.append({'name': name, 'in': 'body', 'schema': body['properties'][name]})
    return inputs


def _constraint(schema):
    if not isinstance(schema, dict):
        return None
    for key, delta in (('maximum', 1), ('minimum', -1), ('maxLength', 1), ('minLength', -1)):
        bound = schema.get(key)
        if isinstance(bound, (int, float)):
            return key, bound, delta
    return None


def _boundary_value(schema, constraint):
    key, bound, delta = constraint
    if key in ('maximum', 'minimum'):
        value = bound + delta
        return int(value) if schema.get('type') == 'integer' or float(value).is_integer() else value
    if key == 'maxLength':
        return 'x' * int(bound + 1)
    return 'x' * max(int(bound) - 1, 0)


def _request_for(operation, body, query, path_values, headers):
    path = operation['path']
    for name, value in path_values.items():
        path = path.replace('{%s}' % name, str(value))
    url = '{{baseUrl}}' + path + ('?' + urlencode(query) if query else '')
    request_headers = dict(headers)
    payload = ''
    if body is not None:
        payload = json.dumps(body, ensure_ascii=False)
        request_headers.setdefault('Content-Type', 'application/json')
    return {'method': operation['method'], 'url': url, 'headers': request_headers, 'body': payload, 'timeout': 30}


def _normal_inputs(operation):
    body = _sample(operation['bodySchema']) if operation.get('bodySchema') is not None else None
    if body is not None and not isinstance(body, dict):
        body = {'value': body}
    query = {p['name']: _sample(p['schema']) for p in operation['parameters']
             if p['in'] == 'query' and p['required']}
    headers = {p['name']: str(_sample(p['schema'])) for p in operation['parameters']
               if p['in'] == 'header' and p['required']}
    path_values = {p['name']: _sample(p['schema']) for p in _path_params(operation)}
    return body, query, path_values, headers


def _case_skeleton(operation, key, variant, title_suffix, request, status, response_fields=(), assertions=None):
    if assertions is None:
        assertions = [{'type': 'status', 'expected': status}]
        assertions.extend({'type': 'contains', 'expected': '"%s"' % field} for field in response_fields)
    label = VARIANT_LABELS[variant]
    return {'key': key, 'variant': variant, 'method': operation['method'], 'path': operation['path'],
            'title': '%s · %s' % (operation['summary'] or '%s %s' % (operation['method'], operation['path']), title_suffix),
            'priority': 'P1' if variant == 'normal' else 'P2',
            'request': request, 'assertions': assertions,
            'steps': '%s %s（%s）' % (operation['method'], operation['path'], label),
            'expected': PENDING_NOTE}


def build_plan(doc, source='file', error_mode='auto', error_code=40000, path_error_code=50000, auth_error_code=40100,
               success_code=0):
    """Return a fully validated import plan; assertions are skeletons marked 待校验.

    ``error_mode`` picks negative-case expectations: ``auto`` follows the document
    (200-only envelope contracts become HTTP 200 + body ``code``), ``spec`` keeps
    the legacy 400 fallback, ``envelope`` forces HTTP 200 + ``code``.
    Envelope negatives assert ``code != success_code`` plus the target field name in
    the error body, so a success response or an unrelated validation failure can
    never pass a missing-required case. ``error_code``/``path_error_code`` are kept
    for API compatibility; envelope assertions no longer pin a specific error code.
    """
    _check(error_mode in ERROR_MODES, 'error_mode 仅支持 auto / spec / envelope。')
    for name, value in (('error_code', error_code), ('path_error_code', path_error_code), ('auth_error_code', auth_error_code)):
        _check(isinstance(value, int) and 1 <= value <= 99999, '%s 必须是 1-99999 的整数。' % name)
    _check(isinstance(success_code, int) and 0 <= success_code <= 99999, 'success_code 必须是 0-99999 的整数。')
    kind = spec_type(doc)
    info = doc.get('info') if isinstance(doc.get('info'), dict) else {}
    name = str(info.get('title') or '').strip() or '未命名 API 文档'
    operations = _operations(doc)
    source_tag = 'swagger:' + name
    cases, capabilities, warnings = [], {}, []
    for operation in operations:
        if len(cases) >= MAX_CASES:
            warnings.append('用例数达到 %d 上限，其余接口未生成用例；请拆分文档分批导入。' % MAX_CASES)
            break
        capability = (operation['tags'][0] if operation['tags'] else
                      next((seg for seg in operation['path'].split('/') if seg and not seg.startswith('{')), '默认能力'))[:100]
        base = '%s:%s' % (operation['method'], operation['path'])
        body, query, path_values, headers = _normal_inputs(operation)
        success = _success_code(operation['responses'])
        response_schema = operation['responses'].get(str(success)) or {}
        response_fields = [f for f in (response_schema.get('required') or []) if isinstance(f, str)][:5]
        normal = _case_skeleton(operation, base + ':normal', 'normal', '正常请求',
                                _request_for(operation, body, query, path_values, headers), success, response_fields)
        if _uses_envelope(operation, error_mode):
            # HTTP 200 alone cannot prove business success under a unified envelope.
            normal['assertions'].insert(1, {'type': 'json', 'path': 'code', 'expected': success_code})
        normal['capability'] = capability
        cases.append(normal)
        entry = capabilities.setdefault(capability, {'name': capability, 'caseCount': 0, 'normalCount': 0})
        entry['caseCount'] += 1
        entry['normalCount'] += 1
        for required in _required_inputs(operation)[:MAX_MISSING_VARIANTS]:
            if len(cases) >= MAX_CASES:
                break
            missing_body = dict(body) if isinstance(body, dict) else body
            missing_query, missing_headers = dict(query), dict(headers)
            if required['in'] == 'body' and isinstance(missing_body, dict):
                missing_body.pop(required['name'], None)
            elif required['in'] == 'query':
                missing_query.pop(required['name'], None)
            else:
                missing_headers.pop(required['name'], None)
            status, missing_assertions = _missing_error(operation, required, error_mode, error_code, auth_error_code, success_code)
            case = _case_skeleton(operation, '%s:missing:%s:%s' % (base, required['in'], required['name']),
                                  'missing', '缺少必填 %s' % required['name'],
                                  _request_for(operation, missing_body, missing_query, path_values, missing_headers),
                                  status, assertions=missing_assertions)
            case['capability'] = capability
            cases.append(case)
            entry['caseCount'] += 1
        boundary_targets = [(p['name'], 'query', p['schema']) for p in operation['parameters']
                            if p['in'] == 'query' and _constraint(p['schema'])]
        if isinstance(body, dict):
            body_schema = operation.get('bodySchema') or {}
            boundary_targets.extend((name, 'body', schema) for name, schema in (body_schema.get('properties') or {}).items()
                                    if name in body and _constraint(schema))
        for field_name, location, schema in boundary_targets[:MAX_BOUNDARY_VARIANTS]:
            if len(cases) >= MAX_CASES:
                break
            constraint = _constraint(schema)
            value = _boundary_value(schema, constraint)
            bound_body = dict(body) if isinstance(body, dict) else body
            bound_query = dict(query)
            if location == 'body' and isinstance(bound_body, dict):
                bound_body[field_name] = value
            else:
                bound_query[field_name] = value
            status, boundary_assertions = _missing_error(operation, {'name': field_name, 'in': location}, error_mode, error_code, auth_error_code, success_code)
            case = _case_skeleton(operation, '%s:boundary:%s:%s' % (base, location, field_name),
                                  'boundary', '边界值 %s 超出 %s=%s' % (field_name, constraint[0], constraint[1]),
                                  _request_for(operation, bound_body, bound_query, path_values, headers),
                                  status, assertions=boundary_assertions)
            case['capability'] = capability
            cases.append(case)
            entry['caseCount'] += 1
        if _path_params(operation) and operation['method'].lower() in ('get', 'put', 'delete', 'patch') and len(cases) < MAX_CASES:
            probe_values = dict(path_values)
            probe_values[_path_params(operation)[-1]['name']] = 'radar-nonexistent-404'
            status, probe_assertions = _probe_error(operation, error_mode, path_error_code, success_code)
            case = _case_skeleton(operation, base + ':error:404', 'error', '不存在的资源（404 探测）',
                                  _request_for(operation, body, query, probe_values, headers), status,
                                  assertions=probe_assertions)
            case['capability'] = capability
            cases.append(case)
            entry['caseCount'] += 1
    _check(cases, '没有生成任何用例。')
    slug = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-') or 'openapi-system'
    base_url = ''
    if kind == 'openapi3':
        servers = doc.get('servers')
        if isinstance(servers, list) and servers and isinstance(servers[0], dict):
            base_url = str(servers[0].get('url') or '')
    else:
        host = doc.get('host')
        if isinstance(host, str) and host:
            schemes = doc.get('schemes') if isinstance(doc.get('schemes'), list) else ['https']
            base_url = '%s://%s%s' % (schemes[0] if schemes else 'https', host, doc.get('basePath') or '')
    if base_url and not base_url.startswith(('http://', 'https://')):
        warnings.append('文档 servers 地址是相对路径（%s），未生成导入环境；请在环境管理中配置 baseUrl。' % base_url)
        base_url = ''
    if not any(op.get('bodySchema') is not None for op in operations) and any(op['method'] in ('POST', 'PUT', 'PATCH') for op in operations):
        warnings.append('部分写接口未声明 JSON 请求体 schema，正常请求用例可能缺少请求体；请人工补充。')
    if any(_uses_envelope(op, error_mode) for op in operations):
        warnings.append('检测到统一响应包装（HTTP 200 + 业务 code）：正常请求断言 code=%s，负向用例断言 code≠%s 且报错须提及目标字段（请求头字段除外）。'
                        '成功码与报错格式是约定假设（标记待校验），请实测确认；服务端未校验必填或崩溃时负向用例会如实失败。' % (success_code, success_code))
    resource_ops = sorted({'%s %s' % (op['method'], op['path']) for op in operations if _path_params(op)})
    if resource_ops:
        shown = '、'.join(resource_ops[:6]) + (' 等' if len(resource_ops) > 6 else '')
        warnings.append('%d 个接口的路径参数指向需预先存在的资源（%s）：正常请求用例使用占位样例，'
                        '需先通过 API 造前置数据并替换实值才能真实通过。' % (len(resource_ops), shown))
    signed_ops = sorted({'%s %s' % (op['method'], op['path']) for op in operations
                         if isinstance(op.get('bodySchema'), dict)
                         and 'signature' in (op['bodySchema'].get('properties') or {})})
    if signed_ops:
        warnings.append('检测到签名字段（%s）：有效签名须按服务端算法计算。可在环境变量存签名原文'
                        '（可引用 {{$timestamp}}/{{$uuid}}），请求中用 {{$sha256(变量名)}} 按次生成签名。' % '、'.join(signed_ops[:4]))
    warnings.append('所有断言均为生成骨架（标记「%s」），请执行后按真实响应人工校验。' % PENDING_TAG)
    # 存档每个接口的成功响应 schema：断言建议优先按声明契约给出必填/类型/枚举/边界。
    schemas = [{'method': op['method'], 'path': op['path'], 'schema': _success_schema(op)}
               for op in operations if isinstance(_success_schema(op).get('properties'), dict)]
    # 存档全部声明接口（含未生成用例的）：覆盖看板据此对照「哪些接口至今没有用例」。
    operation_index = [{'method': op['method'], 'path': op['path'], 'summary': op.get('summary') or '',
                        'capability': (op['tags'][0] if op['tags'] else
                                       next((seg for seg in op['path'].split('/')
                                             if seg and not seg.startswith('{')), '默认能力'))[:100]}
                       for op in operations]
    return {'name': name, 'specType': kind, 'source': source, 'sourceTag': source_tag,
            'fingerprint': hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False).encode()).hexdigest(),
            'system': {'name': name[:500], 'code': slug[:100]},
            'operationCount': len(operations), 'caseCount': len(cases),
            'capabilities': sorted(capabilities.values(), key=lambda c: c['name']),
            'cases': cases, 'schemas': schemas, 'operations': operation_index,
            'environment': {'name': (name + ' · 导入环境')[:500], 'baseUrl': base_url} if base_url else None,
            'warnings': warnings}