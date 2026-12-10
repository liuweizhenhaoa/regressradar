#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
python3 - <<'PY'
import os
import secrets
from pathlib import Path
p = Path('.env')
if not p.exists():
    fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as f:
        f.write('POSTGRES_PASSWORD=' + secrets.token_hex(24) + '\nRADAR_PORT=8767\n')
    print('Created .env with a generated database password (not displayed).')
else:
    print('Existing .env preserved.')
PY
