"""Backup / restore the local SQLite workspace. Stop the service before --restore.

Standalone (PostgreSQL) deployments: pg_dump / pg_restore the compose db volume instead.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.backup import backup_sqlite, restore_sqlite


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir', default='.data')
    parser.add_argument('--output', default='')
    parser.add_argument('--restore', default='', help='备份文件路径；恢复前请先停止服务')
    args = parser.parse_args()
    database = Path(args.data_dir) / 'radar.db'
    try:
        if args.restore:
            summary = restore_sqlite(Path(args.restore), database)
        else:
            output = Path(args.output) if args.output else Path('backups') / ('radar-' + __import__('datetime').datetime.now().strftime('%Y%m%d-%H%M%S') + '.db')
            summary = backup_sqlite(database, output)
            summary['output'] = str(output)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())