"""Validate and prepare Postman imports without performing any database writes."""
import copy
import hashlib
import json
import re
import uuid
from urllib.parse import urlencode

from backend.schemas import CaseInput, EnvironmentInput, ScenarioInput

SCHEMAS = {
    'https://schema.getpostman.com/json/collection/v2.0.0/collection.json',
    'https://schema.getpostman.com/json/collection/v2.1.0/collection.json',
    'http://schema.getpostman.com/json/collection/v2.0.0/collection.json',
    'http://schema.getpostman.com/json/collection/v2.1.0/collection.json',
}
SENSITIVE = re.compile(r'token|secret|password|passwd|api.?key|authorization|credential', re.I)


def _collection_schema(version):
    """Validation-only definitions from schema.postman.com/json/collection/v2.x.

    Documentation annotations are omitted. Keeping the schema local avoids network
    access during import and does not execute untrusted collection scripts.
    """
    string, boolean, null = {'type': 'string'}, {'type': 'boolean'}, {'type': 'null'}
    number, integer = {'type': 'number'}, {'type': 'integer'}
    obj = lambda properties=None, required=(): {'type': 'object', 'properties': properties or {}, 'required': list(required)}
    arr = lambda items=None: dict(type='array', **({'items': items} if items is not None else {}))
    ref = lambda name: {'$ref': name}
    one = lambda *items: {'oneOf': list(items)}
    nullable_string = one(string, null)
    description = one(obj({'content': string, 'type': string, 'version': {}}), string, null)
    defs = {'description': description, 'protocol': obj()}
    defs['variable'] = dict(obj({'id': string, 'key': string, 'value': {},
                               'type': {'type': 'string', 'enum': ['string', 'boolean', 'any', 'number']},
                               'name': string, 'description': description, 'system': boolean, 'disabled': boolean}),
                            anyOf=[{'required': ['id']}, {'required': ['key']}])
    variables = arr(ref('variable'))
    defs['header'] = obj({'key': string, 'value': string, 'disabled': boolean, 'description': description}, ('key', 'value'))
    defs['url'] = one(obj({
        'raw': string, 'protocol': string, 'host': one(string, arr(string)),
        'path': one(string, arr(one(string, obj({'type': string, 'value': string})))),
        'port': string, 'hash': string, 'variable': variables,
        'query': arr(obj({'key': nullable_string, 'value': nullable_string, 'disabled': boolean, 'description': description})),
    }), string)
    defs['script'] = obj({'id': string, 'type': string, 'exec': one(arr(string), string), 'src': ref('url'), 'name': string})
    defs['event'] = obj({'id': string, 'listen': string, 'script': ref('script'), 'disabled': boolean}, ('listen',))
    events = arr(ref('event'))
    auth_types = ['apikey', 'awsv4', 'basic', 'bearer', 'digest', 'edgegrid', 'hawk', 'noauth', 'oauth1', 'oauth2', 'ntlm']
    auth_attribute = obj({'key': string, 'value': {}, 'type': string}, ('key',))
    auth_properties = {name: obj() if version == '2.0' else arr(auth_attribute) for name in auth_types if name != 'noauth'}
    auth_properties.update(type={'type': 'string', 'enum': auth_types}, noauth={})
    defs['auth'] = obj(auth_properties, ('type',))
    auth = one(null, ref('auth'))
    defs['certificate'] = obj({'name': string, 'matches': arr(string), 'key': obj({'src': {}}),
                               'cert': obj({'src': {}}), 'passphrase': string})
    defs['proxy'] = obj({'match': string, 'host': string, 'port': {'type': 'integer', 'minimum': 0},
                         'tunnel': boolean, 'disabled': boolean})
    parameter = {'key': string, 'value': string, 'disabled': boolean, 'description': description}
    form_text = dict(parameter, type={'type': 'string', 'enum': ['text']}, contentType=string)
    form_file = {'key': string, 'src': one(string, null, arr()), 'disabled': boolean,
                 'type': {'type': 'string', 'enum': ['file']}, 'contentType': string, 'description': description}
    form_field = {'type': 'object', 'anyOf': [obj(form_text, ('key',)), obj(form_file, ('key',))]}
    body = one(obj({
        'mode': {'enum': ['raw', 'urlencoded', 'formdata', 'file', 'graphql']}, 'raw': string,
        'urlencoded': arr(obj(parameter, ('key',))), 'formdata': arr(form_field),
        'file': obj({'src': nullable_string, 'content': string}), 'graphql': obj(), 'options': obj(), 'disabled': boolean,
    }), null)
    defs['request'] = one(obj({'url': ref('url'), 'auth': auth, 'proxy': ref('proxy'), 'certificate': ref('certificate'),
                               'method': string, 'description': description, 'header': one(arr(ref('header')), string), 'body': body}), string)
    defs['cookie'] = obj({'domain': string, 'expires': one(string, number), 'maxAge': string, 'hostOnly': boolean,
                         'httpOnly': boolean, 'name': string, 'path': string, 'secure': boolean, 'session': boolean,
                         'value': string, 'extensions': arr()}, ('domain', 'path'))
    defs['response'] = {'properties': {
        'id': string, 'originalRequest': ref('request'), 'responseTime': one(null, string, number),
        'timings': one(obj(), null), 'header': one(arr(one(ref('header'), string)), string, null),
        'cookie': arr(ref('cookie')), 'body': nullable_string, 'status': string, 'code': integer,
    }}
    defs['version'] = one(obj({'major': {'type': 'integer', 'minimum': 0}, 'minor': {'type': 'integer', 'minimum': 0},
                               'patch': {'type': 'integer', 'minimum': 0}, 'identifier': {'type': 'string', 'maxLength': 10},
                               'meta': {}}, ('major', 'minor', 'patch')), string)
    defs['info'] = obj({'name': string, '_postman_id': string, 'description': description,
                        'version': ref('version'), 'schema': string}, ('name', 'schema'))
    shared = {'name': string, 'description': description, 'variable': variables, 'event': events, 'protocolProfileBehavior': ref('protocol')}
    defs['item'] = obj(dict(shared, id=string, request=ref('request'), response=arr(ref('response'))), ('request',))
    defs['folder'] = obj(dict(shared, item=arr({'anyOf': [ref('item'), ref('folder')]}), auth=auth), ('item',))
    root = obj({'info': ref('info'), 'item': arr(one(ref('item'), ref('folder'))), 'auth': auth,
                'event': events, 'variable': variables, 'protocolProfileBehavior': ref('protocol')}, ('info', 'item'))
    return root, defs


POSTMAN_SCHEMAS = {version: _collection_schema(version) for version in ('2.0', '2.1')}


def _schema_valid(value, schema, definitions, depth=0):
    """Evaluate the Draft-4 validation keywords used by the pinned Postman schemas."""
    if depth > 100:
        return False
    if '$ref' in schema:
        return _schema_valid(value, definitions[schema['$ref']], definitions, depth + 1)
    types = {'object': isinstance(value, dict), 'array': isinstance(value, list), 'string': isinstance(value, str),
             'boolean': isinstance(value, bool), 'null': value is None, 'integer': type(value) is int,
             'number': type(value) in (int, float)}
    if 'type' in schema and not types[schema['type']]:
        return False
    if 'enum' in schema and value not in schema['enum']:
        return False
    for keyword in ('oneOf', 'anyOf'):
        if keyword in schema:
            matches = sum(_schema_valid(value, option, definitions, depth + 1) for option in schema[keyword])
            if (keyword == 'oneOf' and matches != 1) or (keyword == 'anyOf' and matches == 0):
                return False
    if isinstance(value, dict):
        if any(key not in value for key in schema.get('required', [])):
            return False
        if any(not _schema_valid(value[key], field, definitions, depth + 1)
               for key, field in schema.get('properties', {}).items() if key in value):
            return False
    if isinstance(value, list) and 'items' in schema:
        if any(not _schema_valid(item, schema['items'], definitions, depth + 1) for item in value):
            return False
    if 'minimum' in schema and type(value) in (int, float) and value < schema['minimum']:
        return False
    if 'maxLength' in schema and isinstance(value, str) and len(value) > schema['maxLength']:
        return False
    return True


def _check(condition, message='Invalid Postman collection structure'):
    if not condition:
        raise ValueError(message)


def _string(value):
    return isinstance(value, str)


def _pairs(values, name, require_value=False):
    _check(isinstance(values, list), 'Invalid Postman ' + name)
    for entry in values:
        _check(isinstance(entry, dict) and (_string(entry.get('key')) or (name == 'query' and entry.get('key') is None)), 'Invalid Postman ' + name)
        if require_value or 'value' in entry:
            _check(_string(entry.get('value')) or (name == 'query' and entry.get('value') is None), 'Invalid Postman ' + name)
        if 'disabled' in entry:
            _check(isinstance(entry['disabled'], bool))


def _url(value):
    if _string(value):
        _check(bool(value.strip()), 'Request URL cannot be empty')
        return value
    _check(isinstance(value, dict), 'Invalid Postman request URL')
    for key in ('raw', 'protocol', 'port', 'hash'):
        if key in value:
            _check(_string(value[key]), 'Invalid Postman URL component')
    for key in ('host', 'path'):
        if key in value:
            _check(_string(value[key]) or (isinstance(value[key], list) and all(_string(p) or (key == 'path' and isinstance(p, dict) and _string(p.get('value'))) for p in value[key])), 'Invalid Postman URL component')
    if 'query' in value:
        _pairs(value['query'], 'query')
    if 'variable' in value:
        _variables(value['variable'])
    if value.get('raw'):
        return value['raw']
    host = value.get('host', '')
    host = '.'.join(host) if isinstance(host, list) else host
    path = value.get('path', '')
    path = '/'.join(p if isinstance(p, str) else p['value'] for p in path) if isinstance(path, list) else path
    result = (value.get('protocol', 'https') + '://' + host if host else '')
    if value.get('port'):
        result += ':' + value['port']
    result += '/' + path.lstrip('/') if path else ''
    _check(bool(result), 'Request URL cannot be empty')
    query = [(p.get('key') or '', p.get('value') or '') for p in value.get('query', []) if not p.get('disabled')]
    return result + ('?' + urlencode(query) if query else '')


def _variables(values):
    _check(isinstance(values, list), 'Invalid Postman variables')
    for item in values:
        _check(isinstance(item, dict) and (_string(item.get('key')) or _string(item.get('id'))), 'Invalid Postman variable')
        if 'type' in item:
            _check(item['type'] in ('string', 'boolean', 'any', 'number'), 'Invalid Postman variable type')
        if 'disabled' in item:
            _check(isinstance(item['disabled'], bool), 'Invalid Postman variable disabled flag')
        if 'description' in item:
            _description(item['description'])


def _description(value):
    _check(value is None or _string(value) or isinstance(value, dict), 'Invalid Postman description')
    if isinstance(value, dict):
        for key in ('content', 'type'):
            if key in value:
                _check(_string(value[key]), 'Invalid Postman description field')


def _shared(node):
    for key in ('id', '_postman_id'):
        if key in node:
            _check(_string(node[key]), 'Invalid Postman identifier')
    if 'protocolProfileBehavior' in node:
        _check(isinstance(node['protocolProfileBehavior'], dict), 'Invalid Postman protocol profile')
    if 'description' in node:
        _description(node['description'])
    if 'variable' in node:
        _variables(node['variable'])
    if node.get('auth') is not None:
        auth = node['auth']
        _check(isinstance(auth, dict) and auth.get('type') in ('apikey', 'awsv4', 'basic', 'bearer', 'digest', 'edgegrid', 'hawk', 'noauth', 'ntlm', 'oauth1', 'oauth2'), 'Invalid Postman authentication')
        for key, value in auth.items():
            if key not in ('type', 'noauth'):
                _check(isinstance(value, (list, dict)), 'Invalid Postman authentication attributes')
                if isinstance(value, list):
                    _check(all(isinstance(attr, dict) and _string(attr.get('key')) for attr in value))
    if 'event' in node:
        _check(isinstance(node['event'], list), 'Invalid Postman events')
        for event in node['event']:
            _check(isinstance(event, dict) and _string(event.get('listen')), 'Invalid Postman event')
            if 'disabled' in event:
                _check(isinstance(event['disabled'], bool), 'Invalid Postman event disabled flag')
            script = event.get('script', {})
            _check(isinstance(script, dict), 'Invalid Postman script')
            if 'exec' in script:
                _check(_string(script['exec']) or (isinstance(script['exec'], list) and all(_string(line) for line in script['exec'])), 'Invalid Postman script source')
            if 'type' in script:
                _check(_string(script['type']))
            if 'src' in script:
                _url(script['src'])


def _request(request):
    if _string(request):
        return {'method': 'GET', 'url': _url(request), 'headers': {}, 'body': '', 'timeout': 30}
    _check(isinstance(request, dict), 'Invalid Postman request')
    _check(_string(request.get('method')) and bool(request['method'].strip()), 'Postman request method is required')
    _shared(request)
    url = _url(request.get('url'))
    headers = request.get('header', [])
    if isinstance(headers, str):
        # Postman v2 permits a raw header string; reject malformed lines.
        _check(all(':' in line for line in headers.splitlines() if line.strip()), 'Invalid Postman headers')
        headers = [{'key': line.split(':', 1)[0].strip(), 'value': line.split(':', 1)[1].strip()} for line in headers.splitlines() if line.strip()]
    _pairs(headers, 'headers', require_value=True)
    body = request.get('body')
    _check(body is None or isinstance(body, dict), 'Invalid Postman body')
    body = body or {}
    if body:
        if 'disabled' in body:
            _check(isinstance(body['disabled'], bool), 'Invalid Postman body disabled flag')
        _check(body.get('mode') in ('raw', 'urlencoded', 'formdata', 'file', 'graphql'), 'Invalid Postman body mode')
        if 'raw' in body:
            _check(_string(body['raw']), 'Invalid Postman raw body')
        for mode in ('urlencoded', 'formdata'):
            if mode in body:
                _pairs(body[mode], mode)
                for field in body[mode]:
                    if 'src' in field:
                        src = field['src']
                        _check(src is None or _string(src) or (isinstance(src, list) and all(_string(v) for v in src)))
        if 'file' in body:
            _check(isinstance(body['file'], dict), 'Invalid Postman file body')
        if 'graphql' in body:
            _check(isinstance(body['graphql'], dict), 'Invalid Postman GraphQL body')
    return {'method': request['method'].upper(), 'url': url,
            'headers': {h['key']: h['value'] for h in headers if not h.get('disabled')},
            'body': body.get('raw', ''), 'timeout': 30}


def prepare_import(collection, system_id, module_id=None, environment=None):
    """Return a fully validated import plan; keep the original untouched, including scripts/auth."""
    _check(isinstance(collection, dict))
    _check(len(json.dumps(collection)) <= 10000000, 'Postman collection exceeds 10 MB')
    info = collection.get('info')
    _check(isinstance(info, dict) and _string(info.get('name')) and bool(info['name'].strip()), 'Postman collection info.name is required')
    _check(_string(info.get('schema')) and info['schema'] in SCHEMAS, 'Only Postman collection schema v2.0/v2.1 is supported')
    schema, definitions = POSTMAN_SCHEMAS['2.0' if '/v2.0.0/' in info['schema'] else '2.1']
    _check(_schema_valid(collection, schema, definitions), 'Collection does not conform to its Postman v2.x schema')
    _shared(info)
    if 'version' in info:
        version = info['version']
        _check(_string(version) or isinstance(version, dict), 'Invalid Postman version')
        if isinstance(version, dict):
            for key in ('major', 'minor', 'patch'):
                if key in version:
                    _check(type(version[key]) is int and version[key] >= 0, 'Invalid Postman version component')
            if 'identifier' in version:
                _check(_string(version['identifier']), 'Invalid Postman version identifier')
    _shared(collection)
    saved = copy.deepcopy(collection)
    collection_id = uuid.uuid4().hex
    cases = []

    def walk(items, folders, depth=0):
        _check(isinstance(items, list), 'Postman item must be an array')
        _check(depth <= 30, 'Postman folders are nested too deeply')
        for item in items:
            _check(isinstance(item, dict) and _string(item.get('name')) and bool(item['name'].strip()), 'Every Postman item needs a name')
            _shared(item)
            if 'item' in item:
                _check('request' not in item, 'Postman item cannot be both a folder and request')
                walk(item['item'], folders + [item['name']], depth + 1)
                continue
            _check('request' in item, 'Postman leaf item must contain a request')
            request = _request(item['request'])
            if 'response' in item:
                _check(isinstance(item['response'], list), 'Invalid Postman response examples')
                for response in item['response']:
                    _check(isinstance(response, dict), 'Invalid Postman response example')
                    _shared(response)
                    for key in ('name', 'status'):
                        if key in response:
                            _check(_string(response[key]), 'Invalid Postman response field')
                    if 'code' in response:
                        _check(type(response['code']) is int, 'Invalid Postman response status code')
                    if response.get('header') is not None and not _string(response['header']):
                        _pairs(response['header'], 'response headers', require_value=True)
                    if 'originalRequest' in response:
                        _request(response['originalRequest'])
                    if 'body' in response:
                        _check(response['body'] is None or _string(response['body']))
            _check(len(cases) < 200, 'Postman collections are limited to 200 requests')
            item['id'] = uuid.uuid4().hex
            case = CaseInput(id=uuid.uuid4().hex, title=item['name'], systemId=system_id, moduleId=module_id,
                             type='API', priority='P1', tags=folders, automation='postman', request=request,
                             collectionId=collection_id, itemId=item['id']).model_dump(exclude_none=True)
            cases.append(case)
    walk(saved.get('item'), [])
    _check(bool(cases), 'Postman collection must contain at least one request')
    scenario = ScenarioInput(id=uuid.uuid4().hex, name=info['name'], systemId=system_id,
                             description='Imported Postman collection in original request order.',
                             steps=[{'caseId': case['id']} for case in cases]).model_dump(exclude_none=True)
    imported_environment = None
    warnings = []
    if environment is not None:
        _check(isinstance(environment, dict) and isinstance(environment.get('values'), list), 'Invalid Postman environment')
        variables, secrets = {}, {}
        for value in environment['values']:
            _check(isinstance(value, dict) and _string(value.get('key')) and bool(value['key']), 'Invalid Postman environment variable')
            _check(isinstance(value.get('enabled', True), bool), 'Invalid environment enabled flag')
            if not value.get('enabled', True):
                continue
            raw = value.get('value', '')
            _check(isinstance(raw, (str, int, float, bool)) or raw is None, 'Invalid environment variable value')
            if isinstance(raw, bool):
                text = 'true' if raw else 'false'
            else:
                text = '' if raw is None else str(raw)
            sensitive = value.get('type') == 'secret' or SENSITIVE.search(value['key'])
            (secrets if sensitive else variables)[value['key']] = text
        if secrets:
            warnings.append('Sensitive environment variables belong in secrets and were imported there.')
        imported_environment = EnvironmentInput(name=environment.get('name') or info['name'] + ' environment',
                                                baseUrl=variables.get('baseUrl', variables.get('base_url', '')),
                                                variables=variables, secrets=secrets).model_dump(exclude_none=True, exclude={'deleteSecretKeys'})
    referenced = set(re.findall(r'{{\s*([\w.-]+)\s*}}', json.dumps(saved, ensure_ascii=False)))
    provided = set()
    if imported_environment is not None:
        provided |= set(imported_environment.get('variables', {})) | set(imported_environment.get('secrets', {}))
    for value in saved.get('variable') or []:
        if isinstance(value, dict) and _string(value.get('key')) and not value.get('disabled'):
            provided.add(value['key'])
    scripted = set(re.findall(r'pm\.(?:environment|variables|collectionVariables|globals)\.set\(\s*[\'"]([\w.-]+)[\'"]',
                              '\n'.join(_script_text(saved))))
    missing = sorted(referenced - provided - scripted)
    if missing:
        warnings.append('用例引用了未提供的变量：%s；请导入 Environment 或在环境管理中配置后再执行。' % '、'.join(missing))
    return {'collectionId': collection_id, 'name': info['name'], 'collection': saved, 'cases': cases,
            'scenario': scenario, 'environment': imported_environment, 'warnings': warnings,
            'fingerprint': hashlib.sha256(json.dumps(collection, sort_keys=True, ensure_ascii=False).encode()).hexdigest()}


def _script_text(node):
    parts = []
    if isinstance(node, dict):
        for event in node.get('event') or []:
            if isinstance(event, dict):
                exec_lines = (event.get('script') or {}).get('exec')
                if isinstance(exec_lines, list):
                    parts.extend(line for line in exec_lines if isinstance(line, str))
                elif isinstance(exec_lines, str):
                    parts.append(exec_lines)
        for key, value in node.items():
            if key != 'event':
                parts.extend(_script_text(value))
    elif isinstance(node, list):
        for value in node:
            parts.extend(_script_text(value))
    return parts
