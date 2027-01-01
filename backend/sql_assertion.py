"""只读数据库断言（sql）：API 调完后查库验证落库结果。

连接配置放在环境密钥中，键名 ``db.<连接名>``（如 ``db.demo``），支持：
- ``sqlite:///相对或绝对路径.db``：路径必须落在服务 data_dir 内，以只读 URI 打开；
- ``postgresql://user:pass@host:port/db``：只读事务 + statement_timeout；
- JSON 对象 ``{"driver": "sqlite"|"postgresql", "path"|"dsn": ...}``。

SQL 只允许单条 SELECT / WITH 查询，禁止写语句、多语句与注释；返回行数、列数、
单元格长度与执行时长均有上限。错误消息不回显连接串与凭据。
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit

MAX_ROWS = 100
MAX_COLUMNS = 20
MAX_CELL = 500
MAX_SQL_LENGTH = 2000
QUERY_TIMEOUT = 5.0

_SELECT_START = re.compile(r'^\s*(SELECT|WITH)\b', re.IGNORECASE)
_FORBIDDEN = re.compile(
    r'\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|REPLACE|ATTACH|DETACH|PRAGMA|'
    r'GRANT|REVOKE|COPY|CALL|EXEC|EXECUTE|DO|LOCK|SET|VACUUM|REINDEX|INTO|OUTFILE|'
    r'LOAD_EXTENSION|PG_SLEEP|SLEEP|BENCHMARK)\b',
    re.IGNORECASE,
)
_CONNECTION_NAME = re.compile(r'^db\.[A-Za-z0-9_-]{1,60}$')


def validate_sql(text):
    """只读白名单校验；返回中文错误原因，合法时返回空串。"""
    sql = (text or '').strip()
    if not sql:
        return '数据库断言缺少 SELECT 查询语句。'
    if len(sql) > MAX_SQL_LENGTH:
        return '数据库断言的 SQL 不能超过 %d 字符。' % MAX_SQL_LENGTH
    if '--' in sql or '/*' in sql or '*/' in sql:
        return '数据库断言不允许 SQL 注释，请直接写单条 SELECT 语句。'
    if ';' in sql:
        return '数据库断言只允许单条 SELECT 语句，不能带分号或多语句。'
    if not _SELECT_START.match(sql):
        return '数据库断言只允许只读 SELECT（或 WITH ... SELECT）查询。'
    if _FORBIDDEN.search(sql):
        return '数据库断言包含不允许的关键字，仅支持只读 SELECT 查询。'
    return ''


def connection_key(name):
    """将连接名规范化为环境密钥键名 db.<name>；允许写 demo 或 db.demo。"""
    raw = (name or '').strip()
    key = raw if raw.startswith('db.') else 'db.' + raw
    if not _CONNECTION_NAME.match(key):
        return ''
    return key


def parse_connection(value, data_dir):
    """解析连接配置；返回 (driver, params)。非法配置抛 ValueError（不含凭据原文）。"""
    if not value:
        raise ValueError('环境密钥中未配置数据库连接（键名 db.<连接名>）。')
    raw = value.strip()
    if '://' in raw and not raw.startswith(('sqlite:///', 'postgres://', 'postgresql://')):
        raise ValueError('数据库连接仅支持 sqlite 或 postgresql。')
    driver, target = 'sqlite', raw
    if raw.startswith('{'):
        try:
            obj = json.loads(raw)
        except ValueError:
            raise ValueError('数据库连接 JSON 格式无效。') from None
        if not isinstance(obj, dict):
            raise ValueError('数据库连接配置必须是 JSON 对象或连接 URL。')
        driver = str(obj.get('driver') or 'sqlite').lower()
        target = str(obj.get('path') if driver == 'sqlite' else obj.get('dsn') or '')
    elif raw.startswith(('postgres://', 'postgresql://')):
        driver, target = 'postgresql', raw
    elif raw.startswith('sqlite:///'):
        driver, target = 'sqlite', raw[len('sqlite:///'):]
    if driver == 'sqlite':
        base = Path(data_dir).resolve()
        path = Path(unquote(target)).expanduser()
        if not path.is_absolute():
            path = base / path
        path = path.resolve()
        try:
            path.relative_to(base)
        except ValueError:
            raise ValueError('SQLite 数据库文件必须位于服务数据目录内。') from None
        return 'sqlite', {'path': path}
    if driver == 'postgresql':
        parsed = urlsplit(target)
        if parsed.scheme not in ('postgresql', 'postgres') or not parsed.hostname:
            raise ValueError('PostgreSQL 连接串无效，应为 postgresql://... 格式。')
        # 禁止把语句超时之类的执行参数通过 URL 注入。
        if 'options' in dict(parse_qsl(parsed.query)):
            raise ValueError('PostgreSQL 连接串不允许 options 参数。')
        return 'postgresql', {'dsn': target}
    raise ValueError('数据库连接仅支持 sqlite 或 postgresql。')


def _sqlite_query(path, sql):
    import sqlite3
    uri = 'file:%s?mode=ro' % str(path).replace('%', '%25').replace('?', '%3F').replace('#', '%23')
    conn = sqlite3.connect(uri, uri=True, timeout=QUERY_TIMEOUT)
    try:
        conn.execute('PRAGMA query_only=ON')
        deadline = time.monotonic() + QUERY_TIMEOUT

        def progress():
            return 1 if time.monotonic() > deadline else 0

        conn.set_progress_handler(progress, 1000)
        cursor = conn.execute(sql)
        columns = [str(item[0]) for item in (cursor.description or [])][:MAX_COLUMNS]
        rows = [list(row[:MAX_COLUMNS]) for row in cursor.fetchmany(MAX_ROWS)]
        return columns, rows
    finally:
        conn.close()


def _postgres_query(dsn, sql):
    try:
        import psycopg
    except ImportError:
        raise ValueError('服务端未安装 psycopg，无法执行 PostgreSQL 断言。') from None
    with psycopg.connect(dsn, connect_timeout=int(QUERY_TIMEOUT), autocommit=True) as conn:
        conn.execute('SET statement_timeout = %s', (int(QUERY_TIMEOUT * 1000),))
        conn.execute('SET TRANSACTION READ ONLY')
        with conn.cursor() as cursor:
            cursor.execute(sql)
            columns = [str(item.name) for item in (cursor.description or [])][:MAX_COLUMNS]
            rows = [list(row[:MAX_COLUMNS]) for row in cursor.fetchmany(MAX_ROWS)]
            return columns, rows


def _pick(columns, rows, path):
    if not rows:
        return None
    key = (path or '').strip()
    if not key or key == '0':
        return rows[0][0]
    if key.isdigit():
        index = int(key)
        if index >= MAX_COLUMNS:
            raise ValueError('数据库断言的列序号超出上限（0-%d）。' % (MAX_COLUMNS - 1))
        return rows[0][index] if index < len(rows[0]) else None
    if key not in columns:
        raise ValueError('查询结果的列中找不到「%s」；可用列：%s。' % (key, '、'.join(columns)))
    return rows[0][columns.index(key)]


def query_value(assertion, scope, environment, data_dir):
    """执行只读查询并按 path（列名或列序号）取首行的目标值；实际值不超过 MAX_CELL。"""
    sql = scope.get('_sql_text') or ''
    problem = validate_sql(sql)
    if problem:
        raise ValueError(problem)
    connection = assertion.get('connection') or ''
    key = connection_key(connection)
    if not key:
        raise ValueError('数据库断言需要配置连接名（字母、数字、下划线或连字符，最多 60 字符）。')
    secrets = (environment or {}).get('secrets') or {}
    if key not in secrets:
        raise ValueError('环境密钥中缺少数据库连接「%s」，请先在环境的密钥配置中添加。' % key)
    driver, params = parse_connection(secrets[key], data_dir)
    started = time.monotonic()
    try:
        columns, rows = _sqlite_query(params['path'], sql) if driver == 'sqlite' else _postgres_query(params['dsn'], sql)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('数据库查询失败：%s' % type(exc).__name__) from None
    if not rows:
        raise ValueError('数据库查询未返回任何数据行，无法断言。')
    value = _pick(columns, rows, assertion.get('path'))
    if isinstance(value, (bytes, bytearray)):
        value = value.decode('utf-8', errors='replace')
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    if isinstance(value, str) and len(value) > MAX_CELL:
        value = value[:MAX_CELL] + '…'
    return value, {'columns': columns, 'rowCount': len(rows), 'elapsedMs': round((time.monotonic() - started) * 1000, 2)}
