"""PR 合并门禁的纯规划模块：git diff → 受影响能力 → 受影响可执行用例。

规则（确定性、不依赖模型）：
- 变更文件命中某能力的配置路径（`modules.paths`：文件路径或目录前缀，如
  `services/orders/create.py` 或 `services/orders`）即该能力受影响；
- 依赖受影响能力的下游能力（`module.dependencies` 指向上游，传递闭包）一并受影响；
- 只选在用系统（未归档）里可自动执行的用例（http/postman/browser，且非 MANUAL/UNIT）；
- 归档系统、用例与变更无关时不进入门禁范围。
- 已隔离（flaky，`quarantined=True`）的用例不进入门禁执行，单独计入 `quarantinedCaseIds`。
"""
from __future__ import annotations

import re

from backend.gaps import case_executable

_DIFF_HEADER = re.compile(r'^diff --git a/(.+?) b/(.+)$')


def changed_files(diff_text):
    """从 `git diff` 文本解析发生变更的文件路径（重命名取新旧两侧，去重排序）。"""
    files = set()
    for line in (diff_text or '').splitlines():
        if not line.startswith('diff --git '):
            continue
        match = _DIFF_HEADER.match(line)
        if not match:
            continue
        for value in match.groups():
            value = value.strip()
            if value and value != '/dev/null':
                files.add(value)
    return sorted(files)


def _normalize_path(value):
    text = str(value or '').strip().replace('\\', '/')
    while text.startswith('./'):
        text = text[2:]
    return text.strip('/')


def match_modules(files, modules, active_system_ids):
    """返回被变更文件直接命中的能力及其命中的配置路径与文件。"""
    matched = []
    for module in modules:
        if module.get('systemId') not in active_system_ids:
            continue
        hit_paths, hit_files = [], []
        for raw in module.get('paths') or []:
            path = _normalize_path(raw)
            if not path:
                continue
            for file in files:
                if file == path or file.startswith(path + '/'):
                    if raw not in hit_paths:
                        hit_paths.append(raw)
                    if file not in hit_files:
                        hit_files.append(file)
        if hit_paths:
            matched.append({
                'moduleId': module['id'], 'moduleName': module.get('name') or '',
                'systemId': module.get('systemId'),
                'paths': hit_paths, 'files': sorted(hit_files),
            })
    matched.sort(key=lambda item: (item['moduleName'], item['moduleId']))
    return matched


def dependent_modules(direct_ids, modules, active_system_ids):
    """受影响能力的下游闭包：直接或间接依赖任一受影响能力的其他能力。"""
    affected = set(direct_ids)
    changed = True
    while changed:
        changed = False
        for module in modules:
            if module.get('systemId') not in active_system_ids or module['id'] in affected:
                continue
            if any(dependency in affected for dependency in module.get('dependencies') or []):
                affected.add(module['id'])
                changed = True
    return affected


def plan_gate(files, modules, cases, systems):
    """汇总门禁范围：命中能力、下游能力与受影响可执行用例 id。"""
    active_ids = {system['id'] for system in systems if not system.get('archived')}
    direct = match_modules(files, modules, active_ids)
    direct_ids = {item['moduleId'] for item in direct}
    affected_ids = dependent_modules(direct_ids, modules, active_ids)
    dependents = []
    for module in modules:
        if module.get('systemId') not in active_ids:
            continue
        if module['id'] in affected_ids and module['id'] not in direct_ids:
            dependents.append({
                'moduleId': module['id'], 'moduleName': module.get('name') or '',
                'systemId': module.get('systemId'),
                'via': sorted({dep for dep in module.get('dependencies') or [] if dep in affected_ids}),
            })
    dependents.sort(key=lambda item: (item['moduleName'], item['moduleId']))
    executable = [case for case in cases
                  if case.get('systemId') in active_ids
                  and case.get('moduleId') in affected_ids
                  and case_executable(case)]
    # flaky 隔离：已隔离用例不进入门禁执行，单独回报，避免不稳定用例拦合并。
    quarantined = [case for case in executable if case.get('quarantined')]
    return {
        'changedFiles': list(files), 'matchedModules': direct,
        'dependentModules': dependents, 'moduleIds': sorted(affected_ids),
        'caseIds': [case['id'] for case in executable if not case.get('quarantined')],
        'quarantinedCaseIds': [case['id'] for case in quarantined],
    }


def pick_environment(case_ids, cases, environments):
    """按受影响用例所属系统挑选唯一匹配环境；返回 (environmentId, candidates)。"""
    wanted = set(case_ids)
    systems = {case.get('systemId') for case in cases if case['id'] in wanted}
    candidates = [env for env in environments if env.get('systemId') in systems]
    if len(candidates) == 1:
        return candidates[0]['id'], candidates
    return None, candidates


def plan_release_gate(cases, systems, system_id=None):
    """发布前全量卡点（G6-4）：不看变更范围，圈定全部可自动执行用例。

    与 PR 门禁同口径：只取在用系统（未归档）、可自动执行（http/postman/browser
    且非 MANUAL/UNIT）的用例；已隔离（flaky）用例不进入执行，单独回报。
    systemId 指定时把范围收敛到该系统（发布单个服务时用）。
    """
    active_ids = {system['id'] for system in systems if not system.get('archived')}
    if system_id:
        active_ids &= {system_id}
    executable = [case for case in cases
                  if case.get('systemId') in active_ids and case_executable(case)]
    quarantined = [case for case in executable if case.get('quarantined')]
    return {
        'caseIds': [case['id'] for case in executable if not case.get('quarantined')],
        'quarantinedCaseIds': [case['id'] for case in quarantined],
    }
