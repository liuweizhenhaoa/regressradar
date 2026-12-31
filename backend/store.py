import copy
import fcntl
import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone

from cryptography.fernet import Fernet
from sqlalchemy import Column, Float, Integer, MetaData, String, Table, Text, create_engine, delete, event, func, insert, select, update


def timestamp():
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, config):
        self.config = config
        config.data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor = os.open(str(config.data_dir / '.startup.lock'), os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(descriptor, 'w') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            self._initialize(config)

    def _initialize(self, config):
        key_path = config.data_dir / 'secret.key'
        key = os.getenv('RADAR_SECRET_KEY', '').encode()
        if not key:
            try:
                fd = os.open(str(key_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                key = key_path.read_bytes()
            else:
                key = Fernet.generate_key()
                with os.fdopen(fd, 'wb') as handle:
                    handle.write(key)
                    handle.flush()
                    os.fsync(handle.fileno())
        self.cipher = Fernet(key)
        sqlite = config.database_url.startswith('sqlite')
        self.engine = create_engine(config.database_url, connect_args={'check_same_thread': False, 'timeout': 30} if sqlite else {}, pool_pre_ping=True)
        if sqlite:
            @event.listens_for(self.engine, 'connect')
            def configure(connection, _):
                connection.execute('PRAGMA journal_mode=WAL')
                connection.execute('PRAGMA foreign_keys=ON')
        self.meta = MetaData()
        self.records = Table('records', self.meta, Column('kind', String(40), primary_key=True), Column('id', String(80), primary_key=True), Column('payload', Text, nullable=False))
        self.jobs = Table('jobs', self.meta, Column('id', String(80), primary_key=True), Column('status', String(20), nullable=False), Column('payload', Text, nullable=False), Column('created', Float, nullable=False), Column('heartbeat', Float), Column('owner', String(80)), Column('cancel', Integer, nullable=False, default=0))
        self.meta.create_all(self.engine)
        self.lock = threading.RLock()

    def _encode(self, data):
        return self.cipher.encrypt(json.dumps(data, ensure_ascii=False).encode()).decode()

    def _decode(self, value):
        return json.loads(self.cipher.decrypt(value.encode()))

    def list(self, kind):
        with self.engine.connect() as conn:
            return [self._decode(row[0]) for row in conn.execute(select(self.records.c.payload).where(self.records.c.kind == kind))]

    def get(self, kind, identifier):
        with self.engine.connect() as conn:
            value = conn.execute(select(self.records.c.payload).where(self.records.c.kind == kind, self.records.c.id == identifier)).scalar_one_or_none()
        return self._decode(value) if value else None

    def put(self, kind, data):
        value = copy.deepcopy(data)
        value.setdefault('id', uuid.uuid4().hex)
        value.setdefault('createdAt', timestamp())
        value['updatedAt'] = timestamp()
        with self.lock, self.engine.begin() as conn:
            statement = update(self.records).where(self.records.c.kind == kind, self.records.c.id == value['id']).values(payload=self._encode(value))
            if not conn.execute(statement).rowcount:
                conn.execute(insert(self.records).values(kind=kind, id=value['id'], payload=self._encode(value)))
        return value

    def delete(self, kind, identifier):
        with self.engine.begin() as conn:
            return bool(conn.execute(delete(self.records).where(self.records.c.kind == kind, self.records.c.id == identifier)).rowcount)

    def job_counts(self):
        """按状态统计执行任务数量（自监控 / 队列概览使用，不解密任务正文）。"""
        with self.engine.connect() as conn:
            rows = conn.execute(select(self.jobs.c.status, func.count()).group_by(self.jobs.c.status)).all()
        return {status: count for status, count in rows}

    def create_run(self, payload):
        run = copy.deepcopy(payload)
        run.update(id=uuid.uuid4().hex, status='queued', createdAt=timestamp(), startedAt=None, finishedAt=None, results=[], logs=['任务已进入持久化队列'], stats={'total': 0, 'passed': 0, 'failed': 0, 'blocked': 0, 'skipped': 0}, cancelRequested=False)
        with self.engine.begin() as conn:
            conn.execute(insert(self.jobs).values(id=run['id'], status='queued', payload=self._encode(run), created=time.time(), cancel=0))
        return run

    def _job_value(self, row):
        if row is None:
            return None
        run = self._decode(row.payload)
        run['status'] = row.status
        run['cancelRequested'] = bool(row.cancel)
        return run

    def get_run(self, identifier):
        with self.engine.connect() as conn:
            return self._job_value(conn.execute(select(self.jobs).where(self.jobs.c.id == identifier)).first())

    def list_runs(self):
        with self.engine.connect() as conn:
            return [self._job_value(row) for row in conn.execute(select(self.jobs).order_by(self.jobs.c.created.desc()))]

    def iter_runs(self, statuses=None):
        """Stream runs newest-first; the SQL status filter keeps unmatched payloads encrypted."""
        filters = () if statuses is None else (self.jobs.c.status.in_(statuses),)
        statement = select(self.jobs).where(*filters).order_by(self.jobs.c.created.desc(), self.jobs.c.id.desc())
        with self.engine.connect() as conn:
            with conn.execute(statement.execution_options(yield_per=20)) as rows:
                for row in rows:
                    yield self._job_value(row)

    def latest_runs_for_changes(self, change_ids):
        """Scan encrypted associations once, retaining only each requested latest run."""
        remaining = set(change_ids)
        latest = {}
        if not remaining:
            return latest
        statement = select(self.jobs).order_by(self.jobs.c.created.desc(), self.jobs.c.id.desc())
        with self.engine.connect() as conn:
            with conn.execute(statement.execution_options(yield_per=20)) as rows:
                for row in rows:
                    run = self._job_value(row)
                    change_id = run.get('changeId')
                    if change_id in remaining:
                        latest[change_id] = run
                        remaining.remove(change_id)
                        if not remaining:
                            break
        return latest

    def list_runs_page(self, limit=20, offset=0, status=None, q='', batch=None, search_name=None):
        """Encrypted name/batch search must scan; unfiltered pages decrypt only the SQL page."""
        query = q.strip().casefold()
        batch_key = (batch or '').strip().casefold()
        filters = () if status is None else (self.jobs.c.status == status,)
        statement = select(self.jobs).where(*filters).order_by(self.jobs.c.created.desc(), self.jobs.c.id.desc())
        with self.engine.connect() as conn:
            active_total = conn.execute(select(func.count()).select_from(self.jobs).where(
                self.jobs.c.status.in_(('queued', 'running')))).scalar_one()
            if not query and not batch_key:
                total = conn.execute(select(func.count()).select_from(self.jobs).where(*filters)).scalar_one()
                items = [] if offset >= total else [self._job_value(row) for row in conn.execute(
                    statement.limit(limit).offset(offset))]
            else:
                items, total = [], 0
                with conn.execute(statement.execution_options(yield_per=20)) as rows:
                    for partition in rows.partitions():
                        for row in partition:
                            run = self._job_value(row)
                            name = search_name(run) if search_name else run.get('name', '')
                            batch_no = str(run.get('batchNo') or '')
                            if batch_key and batch_no.casefold() != batch_key:
                                continue
                            if query and not (query in name.casefold() or query in run['id'].casefold()
                                              or query in batch_no.casefold()):
                                continue
                            if total >= offset and len(items) < limit:
                                items.append(run)
                            total += 1
        return {'items': items, 'total': total, 'limit': limit, 'offset': offset, 'activeTotal': active_total}

    def claim_run(self, owner):
        with self.lock, self.engine.begin() as conn:
            identifier = conn.execute(select(self.jobs.c.id).where(self.jobs.c.status == 'queued', self.jobs.c.cancel == 0).order_by(self.jobs.c.created).limit(1)).scalar_one_or_none()
            if identifier is None:
                return None
            result = conn.execute(update(self.jobs).where(self.jobs.c.id == identifier, self.jobs.c.status == 'queued', self.jobs.c.cancel == 0).values(status='running', owner=owner, heartbeat=time.time()))
            if result.rowcount != 1:
                return None
            row = conn.execute(select(self.jobs).where(self.jobs.c.id == identifier)).first()
            run = self._job_value(row)
            run['startedAt'] = timestamp()
            run['logs'].append('执行器已领取任务')
            conn.execute(update(self.jobs).where(self.jobs.c.id == identifier).values(payload=self._encode(run)))
            return run

    def update_run(self, run):
        with self.engine.begin() as conn:
            return conn.execute(update(self.jobs).where(self.jobs.c.id == run['id'], self.jobs.c.status == 'running').values(status=run['status'], payload=self._encode(run), heartbeat=time.time())).rowcount == 1

    def cancel_run(self, identifier):
        with self.lock, self.engine.begin() as conn:
            row = conn.execute(select(self.jobs).where(self.jobs.c.id == identifier)).first()
            if row is None:
                return None
            run = self._job_value(row)
            if row.status not in ('queued', 'running'):
                return run
            if row.status == 'queued':
                run.update(cancelRequested=True, status='cancelled', finishedAt=timestamp())
                run['logs'].append('用户请求取消任务')
                conn.execute(update(self.jobs).where(self.jobs.c.id == identifier, self.jobs.c.status == 'queued').values(cancel=1, status='cancelled', payload=self._encode(run)))
            # A worker may have claimed or saved progress since the read; only signal it.
            conn.execute(update(self.jobs).where(self.jobs.c.id == identifier, self.jobs.c.status == 'running').values(cancel=1))
        return self.get_run(identifier)

    def is_cancelled(self, identifier):
        with self.engine.connect() as conn:
            return bool(conn.execute(select(self.jobs.c.cancel).where(self.jobs.c.id == identifier)).scalar_one_or_none())

    def delete_run(self, identifier):
        with self.engine.begin() as conn:
            return bool(conn.execute(delete(self.jobs).where(
                self.jobs.c.id == identifier,
                self.jobs.c.status.not_in(('queued', 'running')))).rowcount)

    def heartbeat(self, identifier):
        with self.engine.begin() as conn:
            conn.execute(update(self.jobs).where(self.jobs.c.id == identifier, self.jobs.c.status == 'running').values(heartbeat=time.time()))

    def recover_stale(self, seconds=120):
        with self.lock, self.engine.begin() as conn:
            rows = conn.execute(select(self.jobs).where(self.jobs.c.status == 'running', self.jobs.c.heartbeat < time.time() - seconds)).all()
            for row in rows:
                run = self._job_value(row)
                run.update(status='error', finishedAt=timestamp(), error='执行器连接中断；为避免重复写入目标系统，未自动重放请求')
                run['logs'].append(run['error'])
                conn.execute(update(self.jobs).where(self.jobs.c.id == row.id, self.jobs.c.status == 'running', self.jobs.c.heartbeat == row.heartbeat).values(status='error', payload=self._encode(run)))
        return len(rows)

    def close(self):
        self.engine.dispose()
