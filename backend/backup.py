"""Online SQLite backup for local mode; standalone deployments use pg_dump instead."""
import sqlite3
from pathlib import Path


def backup_sqlite(source: Path, target: Path) -> dict:
    source, target = Path(source), Path(target)
    if not source.exists():
        raise ValueError('源数据库不存在：%s' % source)
    target.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(str(source))
    dst = sqlite3.connect(str(target))
    try:
        with dst:
            src.backup(dst)
        integrity = dst.execute('PRAGMA integrity_check').fetchone()[0]
        if integrity != 'ok':
            raise ValueError('备份完整性校验失败')
        counts = dict(dst.execute('SELECT kind, COUNT(*) FROM records GROUP BY kind'))
        counts['runs'] = dst.execute('SELECT COUNT(*) FROM jobs').fetchone()[0]
    finally:
        dst.close()
        src.close()
    return {'integrity': integrity, 'counts': counts}


def restore_sqlite(backup: Path, target: Path) -> dict:
    backup, target = Path(backup), Path(target)
    check = sqlite3.connect(str(backup))
    try:
        integrity = check.execute('PRAGMA integrity_check').fetchone()[0]
    finally:
        check.close()
    if integrity != 'ok':
        raise ValueError('备份文件完整性校验失败，拒绝恢复')
    target.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(str(backup))
    dst = sqlite3.connect(str(target))
    try:
        with dst:
            src.backup(dst)
    finally:
        dst.close()
        src.close()
    return {'integrity': integrity, 'restored': str(target)}