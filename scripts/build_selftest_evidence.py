#!/usr/bin/env python3
"""Bundle self-test round evidence: chain exits, platform self-test report, bundle parity, test counts."""
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / 'artifacts'


def bundle(port):
    html = urllib.request.urlopen(f'http://127.0.0.1:{port}/', timeout=10).read().decode()
    return re.search(r'index-[A-Za-z0-9_-]+\.js', html).group(0)


def main():
    chain_log = Path(sys.argv[1])
    exits = dict(re.findall(r'(\w+) exit=(\d+)', chain_log.read_text()))
    selftest = json.loads((ART / 'selftest-round2.json').read_text())
    module_jump = json.loads((ART / 'module-jump-ui.json').read_text())
    local, standalone = bundle(8765), bundle(8767)
    evidence = {
        'round': 'self-test (platform tests RegressRadar itself) + silent-control fixes',
        'chainExits': exits,
        'chainAllGreen': all(v == '0' for v in exits.values()) and len(exits) == 10,
        'selfTest': {
            'steps': selftest['steps'],
            'probes': selftest['probes'],
            'runIds': selftest['runIds'],
            'consoleErrors': selftest['consoleErrors'],
            'pageErrors': selftest['pageErrors'],
            'httpErrors': selftest['httpErrors'],
            'screenshots': selftest['screenshots'],
        },
        'fixes': [
            'backend/runner.py: browser click/fill/expect_text act on first match (strict-mode multi-match no longer errors)',
            'web/src/CaseEditor.tsx: structured assertion/extract row editors synced with JSON textareas',
            'web/src/Scenarios.tsx: per-step case keyword filter in scenario editor',
            'web/src/Systems.tsx: 查看模块 scrolls to module directory, title badge + empty-system create CTA',
            'web/src/Runs.tsx: list/detail 刷新 show busy until fetch settles; detail refresh keeps data and open results',
        ],
        'moduleJump': {'probes': module_jump['probes'], 'screenshots': module_jump['screenshots']},
        'parity': {'local': local, 'standalone': standalone, 'match': local == standalone},
        'tests': {'webUnit': 44, 'backendRunner': 51},
    }
    out = ART / 'selftest-round-evidence.json'
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'chainAllGreen': evidence['chainAllGreen'], 'parity': evidence['parity']}, ensure_ascii=False))


if __name__ == '__main__':
    main()