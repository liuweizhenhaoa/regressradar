import csv
import io
import json

from pydantic import ValidationError

from backend.schemas import CaseInput


class CaseImportError(ValueError):
    """Only fixed messages and allowlisted field names are safe for the API."""


CSV_FIELDS = ('title', 'module', 'type', 'priority', 'duration', 'steps', 'expected')
HEADER_ALIASES = {
    'title': 'title', '标题': 'title', 'module': 'module', 'moduleid': 'module', '模块': 'module', '能力': 'module', 'capability': 'module', 'capabilityid': 'module',
    'type': 'type', '类型': 'type', 'priority': 'priority', 'pri': 'priority', '优先级': 'priority',
    'duration': 'duration', '耗时': 'duration', 'steps': 'steps', '步骤': 'steps',
    'expected': 'expected', 'expect': 'expected', '预期': 'expected',
}
JSON_FIELDS = set(CSV_FIELDS) | {'moduleId', 'pri', 'expect', 'request', 'tags', 'assertions', 'extract'}
SAFE_FIELDS = JSON_FIELDS | {'systemId', 'automation', 'method', 'url', 'headers', 'body', 'timeout', 'path', 'name'}


def schema_error(number, error):
    # Locations may include arbitrary dictionary keys; never serialize those, input,
    # ctx or Pydantic's message (validators may echo credentials).
    location = error.errors(include_input=False, include_context=False)[0]['loc']
    fields = []
    for part in location:
        if isinstance(part, int):
            fields.append(str(part + 1))
        elif part in SAFE_FIELDS:
            fields.append(part)
        else:
            break
    return CaseImportError('第 %d 条用例：字段 %s 无效' % (number, '.'.join(fields) or '用例'))


def _csv_rows(text):
    try:
        entries = [entry for entry in csv.reader(io.StringIO(text, newline=''), strict=True) if any(value.strip() for value in entry)]
    except csv.Error:
        raise CaseImportError('CSV 格式无效：请检查引号、分隔符和换行') from None
    if not entries:
        return []
    first = entries[0]
    headers = [HEADER_ALIASES.get(value.strip().lower()) for value in first]
    # Legacy positional input is unambiguous only with exactly seven columns and
    # explicit valid type/priority. Never guess a short or malformed header.
    legacy = (not any(headers) and len(first) == 7 and first[2] in ('API', 'UI', 'UNIT', 'E2E', 'MANUAL')
              and first[3] in ('P0', 'P1', 'P2'))
    if legacy:
        headers = list(CSV_FIELDS)
    else:
        if not any(headers):
            raise CaseImportError('CSV 表头无效：必须包含 title（标题）')
        if any(not value.strip() for value in first):
            raise CaseImportError('CSV 表头包含空字段')
        if None in headers:
            raise CaseImportError('CSV 表头包含未知字段')
        if len(set(headers)) != len(headers):
            raise CaseImportError('CSV 表头包含重复字段')
        if 'title' not in headers:
            raise CaseImportError('CSV 表头必须包含 title（标题）')
        entries = entries[1:]
    rows = []
    for number, entry in enumerate(entries, 1):
        if len(entry) != len(headers):
            raise CaseImportError('第 %d 条用例：CSV 列数与表头不一致' % number)
        rows.append(dict(zip(headers, entry)))
    return rows


def parse_cases(text, system_id, modules):
    text = text.strip().lstrip('\ufeff').strip()
    if not text or len(text.encode()) > 2_000_000:
        raise CaseImportError('导入内容为空或超过 2 MB')
    if text.startswith(('[', '{')):
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            raise CaseImportError('JSON 格式无效') from None
        rows = data.get('cases') if isinstance(data, dict) else data
    else:
        rows = _csv_rows(text)
    if not isinstance(rows, list) or not 1 <= len(rows) <= 200:
        raise CaseImportError('需要 1–200 条用例的 JSON 数组、{cases:[…]} 或 CSV')
    output = []
    for number, row in enumerate(rows, 1):
        if not isinstance(row, dict) or not isinstance(row.get('title'), str) or not row['title'].strip():
            raise CaseImportError('第 %d 条用例：缺少 title（标题）' % number)
        if set(row) - JSON_FIELDS:
            raise CaseImportError('第 %d 条用例：包含未知字段' % number)
        for primary, alias in (('moduleId', 'module'), ('priority', 'pri'), ('expected', 'expect')):
            if primary in row and alias in row:
                raise CaseImportError('第 %d 条用例：字段 %s 重复' % (number, primary))
        module_key = row.get('moduleId', row.get('module'))
        if module_key is not None and not isinstance(module_key, str):
            raise CaseImportError('第 %d 条用例：字段 module 必须为文本' % number)
        matches = [module for module in modules if module['systemId'] == system_id and module_key in (module['id'], module['name'])]
        if module_key and len(matches) != 1:
            raise CaseImportError('第 %d 条用例：字段 module 必须唯一匹配所选系统的能力名称或 ID' % number)
        steps = row.get('steps', '')
        if isinstance(steps, list) and all(isinstance(step, str) for step in steps):
            steps = '\n'.join(steps)
        request = row.get('request')
        automation = 'http' if isinstance(request, dict) and request.get('url') else 'manual'
        case_type = row.get('type', 'API')
        priority = row.get('priority', row.get('pri', 'P1'))
        case = {'title': row['title'].strip(), 'systemId': system_id, 'type': 'API' if case_type == '' else case_type,
                'priority': 'P1' if priority == '' else priority, 'automation': automation,
                'steps': steps, 'expected': row.get('expected', row.get('expect', '')), 'tags': row.get('tags', []),
                'assertions': row.get('assertions', []), 'extract': row.get('extract', [])}
        if matches:
            case['moduleId'] = matches[0]['id']
        if 'request' in row:
            case['request'] = request
        try:
            output.append(CaseInput.model_validate(case).model_dump(exclude_none=True))
        except ValidationError as error:
            raise schema_error(number, error) from None
    return output
