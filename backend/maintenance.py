"""Workspace maintenance: detect and remove acceptance-test leftovers.

The acceptance suites create assets with a `radar-verify-*` prefix. A residue
system is removable only when no real asset, change or historical run points at
it. Runs themselves are never deleted: execution history stays auditable.
"""
from urllib.parse import urlsplit

DEFAULT_RESIDUE_PREFIX = 'radar-verify-'
KIND_ORDER = ('cases', 'scenarios', 'collections', 'modules', 'domains',
              'openapiDocs', 'environments', 'systems')
KIND_LABELS = {
    'systems': '系统', 'domains': '域', 'modules': '能力', 'cases': '用例',
    'scenarios': '场景', 'environments': '环境', 'collections': 'Postman 集合',
    'openapiDocs': 'OpenAPI 文档',
}


def _host(value):
    try:
        return (urlsplit(value or '').hostname or '').lower()
    except ValueError:
        return ''


def _label(kind, record):
    return (record.get('name') or record.get('title') or record.get('code')
            or record.get('id'))


def _is_residue_system(system, prefix):
    return str(system.get('code') or '').casefold().startswith(prefix)


def build_plan(store, prefix=DEFAULT_RESIDUE_PREFIX):
    """Return what a cleanup would delete, grouped by kind, plus blocked items."""
    prefix = prefix.strip().casefold()
    systems = store.list('systems')
    residue_systems = [system for system in systems if _is_residue_system(system, prefix)]
    residue_ids = {system['id'] for system in residue_systems}

    domains = store.list('domains')
    modules = store.list('modules')
    cases = store.list('cases')
    scenarios = store.list('scenarios')
    environments = store.list('environments')
    collections = store.list('collections')
    openapi_docs = store.list('openapiDocs')
    changes = store.list('changes')

    residue_domains = {record['id']: record for record in domains if record.get('systemId') in residue_ids}
    residue_modules = {record['id']: record for record in modules if record.get('systemId') in residue_ids}
    residue_cases = {record['id']: record for record in cases if record.get('systemId') in residue_ids}
    residue_scenarios = {record['id']: record for record in scenarios if record.get('systemId') in residue_ids}
    residue_environments = {record['id']: record for record in environments
                            if record.get('systemId') in residue_ids
                            or _host(record.get('baseUrl')).startswith(prefix)}
    residue_openapi = {record['id']: record for record in openapi_docs if record.get('systemId') in residue_ids}

    blocked = []

    def block(kind, identifier, name, reason):
        blocked.append({'kind': kind, 'id': identifier, 'name': name, 'reason': reason})

    # Systems that must stay because a real system depends on them.
    blocked_systems = set()
    for system in systems:
        if system['id'] in residue_ids:
            continue
        for dependency in system.get('dependencies', []):
            if dependency in residue_ids:
                blocked_systems.add(dependency)
                block('systems', dependency, _label('systems', residue_systems_by_id(residue_systems, dependency)),
                      '被真实系统「%s」依赖' % _label('systems', system))

    # Real scenarios, cases, capabilities and changes can point at residue objects.
    for scenario in scenarios:
        if scenario['id'] in residue_scenarios:
            continue
        for step in scenario.get('steps', []):
            owner = residue_cases.get(step.get('caseId'))
            if owner:
                blocked_systems.add(owner['systemId'])
                block('cases', owner['id'], _label('cases', owner), '被真实场景「%s」引用' % _label('scenarios', scenario))

    for case in cases:
        if case['id'] in residue_cases:
            continue
        owner = residue_modules.get(case.get('moduleId'))
        if owner:
            blocked_systems.add(owner['systemId'])
            block('modules', owner['id'], _label('modules', owner), '被真实用例「%s」引用' % _label('cases', case))

    for module in modules:
        if module['id'] in residue_modules:
            continue
        for dependency in module.get('dependencies', []):
            owner = residue_modules.get(dependency)
            if owner:
                blocked_systems.add(owner['systemId'])
                block('modules', owner['id'], _label('modules', owner), '被真实能力「%s」依赖' % _label('modules', module))
        owner = residue_domains.get(module.get('domainId'))
        if owner:
            blocked_systems.add(owner['systemId'])
            block('domains', owner['id'], _label('domains', owner), '被真实能力「%s」引用' % _label('modules', module))

    for change in changes:
        for module_id in change.get('modules', []):
            owner = residue_modules.get(module_id)
            if owner:
                blocked_systems.add(owner['systemId'])
                block('modules', module_id, _label('modules', owner), '被真实变更「%s」引用' % _label('changes', change))

    # Historical runs are evidence, not residue. Keep anything they reference.
    blocked_ids = set()
    for run in store.list_runs():
        run_name = run.get('name') or run.get('id')
        environment = residue_environments.get(run.get('environmentId'))
        if environment:
            blocked_ids.add(environment['id'])
            block('environments', environment['id'], _label('environments', environment), '被执行记录「%s」引用' % run_name)
        referenced_cases = set(run.get('caseIds') or [])
        referenced_scenarios = set(run.get('scenarioIds') or [])
        snapshot = run.get('snapshot') or {}
        referenced_cases.update(case.get('id') for case in snapshot.get('cases', []) if case.get('id'))
        referenced_scenarios.update(scenario.get('id') for scenario in snapshot.get('scenarios', []) if scenario.get('id'))
        for identifier in referenced_cases & set(residue_cases):
            owner = residue_cases[identifier]
            blocked_systems.add(owner['systemId'])
            blocked_ids.add(identifier)
            block('cases', identifier, _label('cases', owner), '被执行记录「%s」引用' % run_name)
        for identifier in referenced_scenarios & set(residue_scenarios):
            owner = residue_scenarios[identifier]
            if owner.get('systemId'):
                blocked_systems.add(owner['systemId'])
            blocked_ids.add(identifier)
            block('scenarios', identifier, _label('scenarios', owner), '被执行记录「%s」引用' % run_name)

    # Start from every residue asset, then remove anything blocked directly or by
    # its parent system. A retained child also retains its parent system.
    deletable = {
        'systems': {identifier for identifier in residue_ids if identifier not in blocked_systems},
        'domains': set(residue_domains) - blocked_ids,
        'modules': set(residue_modules) - blocked_ids,
        'cases': set(residue_cases) - blocked_ids,
        'scenarios': set(residue_scenarios) - blocked_ids,
        'openapiDocs': set(residue_openapi) - blocked_ids,
        'environments': set(residue_environments) - blocked_ids,
    }
    # A candidate child under a blocked system is not deletable either.
    for kind in ('domains', 'modules', 'cases', 'scenarios', 'openapiDocs'):
        deletable[kind] = {identifier for identifier in deletable[kind]
                           if _system_of(kind, identifier, residue_domains, residue_modules,
                                         residue_cases, residue_scenarios, residue_openapi) in deletable['systems']}
    # Any retained child under a residue system retains that system.
    for kind in ('domains', 'modules', 'cases', 'scenarios', 'openapiDocs'):
        candidates = {'domains': residue_domains, 'modules': residue_modules, 'cases': residue_cases,
                      'scenarios': residue_scenarios, 'openapiDocs': residue_openapi}[kind]
        for identifier, record in candidates.items():
            if identifier not in deletable[kind] and record.get('systemId') in deletable['systems']:
                deletable['systems'].discard(record['systemId'])
                block('systems', record['systemId'],
                      _label('systems', residue_systems_by_id(residue_systems, record['systemId'])),
                      '系统内仍有被真实资产引用的对象')
    # Collapse again after systems were retained.
    for kind in ('domains', 'modules', 'cases', 'scenarios', 'openapiDocs'):
        deletable[kind] = {identifier for identifier in deletable[kind]
                           if _system_of(kind, identifier, residue_domains, residue_modules,
                                         residue_cases, residue_scenarios, residue_openapi) in deletable['systems']}

    # Environments tied to a retained residue system stay with it.
    for identifier, record in residue_environments.items():
        system_id = record.get('systemId')
        if identifier in deletable['environments'] and system_id in residue_ids and system_id not in deletable['systems']:
            deletable['environments'].discard(identifier)

    # Collections are shared storage; keep any collection still used by a case
    # that will survive this cleanup.
    deletable['collections'] = set()
    surviving_collection_ids = {record.get('collectionId') for record in cases
                                if record.get('collectionId') and record['id'] not in deletable['cases']}
    candidate_collection_ids = {record.get('collectionId') for record in residue_cases.values() if record.get('collectionId')}
    for collection in collections:
        if collection['id'] in candidate_collection_ids and collection['id'] not in surviving_collection_ids:
            deletable['collections'].add(collection['id'])

    source = {'systems': {s['id']: s for s in residue_systems}, 'domains': residue_domains,
              'modules': residue_modules, 'cases': residue_cases, 'scenarios': residue_scenarios,
              'environments': residue_environments, 'collections': {c['id']: c for c in collections},
              'openapiDocs': residue_openapi}
    objects = {}
    counts = {}
    for kind in KIND_ORDER:
        objects[kind] = [{'id': record['id'], 'name': _label(kind, record),
                          'detail': record.get('code') or record.get('baseUrl')
                          or record.get('description') or record.get('systemId') or ''}
                         for identifier, record in source[kind].items() if identifier in deletable[kind]]
        counts[kind] = len(objects[kind])

    return {'prefix': prefix,
            'counts': counts,
            'total': sum(counts.values()),
            'objects': objects,
            'blocked': _dedupe_blocked(blocked),
            'remaining': {'systems': len(systems) - counts['systems'],
                          'environments': len(environments) - counts['environments']}}


def residue_systems_by_id(systems, identifier):
    return next((system for system in systems if system['id'] == identifier), {'id': identifier, 'name': identifier})


def _system_of(kind, identifier, domains, modules, cases, scenarios, openapi):
    source = {'domains': domains, 'modules': modules, 'cases': cases,
              'scenarios': scenarios, 'openapiDocs': openapi}[kind]
    return (source.get(identifier) or {}).get('systemId')


def _dedupe_blocked(items):
    seen = set()
    result = []
    for item in items:
        key = (item['kind'], item['id'])
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def apply_plan(store, prefix=DEFAULT_RESIDUE_PREFIX):
    plan = build_plan(store, prefix)
    deleted = {}
    for kind in KIND_ORDER:
        deleted[kind] = 0
        for item in plan['objects'][kind]:
            if store.delete(kind, item['id']):
                deleted[kind] += 1
    return {'deleted': deleted, 'total': sum(deleted.values()),
            'remaining': {'systems': plan['remaining']['systems'],
                          'environments': plan['remaining']['environments']},
            'blocked': plan['blocked']}
