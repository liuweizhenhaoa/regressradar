"""FastAPI application boundary: validation, provider hooks, snapshots and safe serialization."""
import asyncio
import copy
import hashlib
import json
import uuid
import re
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import ValidationError
from sqlalchemy import delete, insert, select, update
from starlette.staticfiles import StaticFiles

from backend.analysis import AnalysisError, analyze
from backend.acceptance import annotate as annotate_acceptance, is_skeleton
from backend.config import Config
from backend.enterprise import EnterpriseAdapter
from backend.gitdiff import GitDiffError, read_diff
from backend.openapi import (OpenApiError, PENDING_TAG, VARIANT_LABELS, build_plan,
                             fetch_document, parse_document)
from backend.postman import prepare_import
from backend.report import is_scope_metadata
from backend.case_import import CaseImportError, parse_cases
from backend.schemas import (AnalyzeInput, CalibrationBatchInput, CaseImportInput, CaseInput, CleanupInput, ENTITY_SCHEMAS,
                             EnvironmentBulkUpdateInput, EnvironmentInput, GitDiffInput, OpenApiImportInput,
                             PostmanImportInput, PruneInput, QuickRequestInput, RunInput, ScenarioInput,
                             SECRET_REFERENCE, SettingsInput, SystemInput, sensitive_browser_step)
from backend.maintenance import apply_plan, build_plan as plan_cleanup
from backend.store import Store, timestamp
from backend.version import RELEASE, VERSION

ROOT = Path(__file__).resolve().parent.parent
SENSITIVE_KEY = re.compile(r'^(?!(?:secretKeys|hasKey)$).*(?:token|secret|password|passwd|api[-_]?key|authorization|cookie|credential|^auth$).*$', re.I)
DEFAULT_AI = {'enabled': False, 'baseUrl': '', 'model': '', 'apiKey': ''}


MASK = '[REDACTED]'
IDENTIFIER_FIELDS = {'id', 'systemId', 'domainId', 'moduleId', 'collectionId', 'itemId', 'caseId', 'scenarioId',
                     'changeId', 'environmentId', 'caseIds', 'scenarioIds', 'dependencies', 'modules',
                     'impactedModuleIds', 'impactedSystemIds', 'secretKeys'}
DATA_FIELDS = {'request', 'response', 'variables', 'secrets', 'headers', 'body', 'browserSteps', 'auth'}
AUTH_FIELDS = {
    'bearer': {'token'}, 'basic': {'username', 'password'}, 'apikey': {'value'},
    'digest': {'username', 'password'}, 'ntlm': {'username', 'password'},
    'awsv4': {'accesskey', 'secretkey', 'sessiontoken'},
    'oauth1': {'consumerkey', 'consumersecret', 'token', 'tokensecret'},
    'oauth2': {'accesstoken', 'refreshtoken', 'clientid', 'clientsecret', 'username', 'password'},
    'hawk': {'authid', 'authkey'}, 'edgegrid': {'accesstoken', 'clienttoken', 'clientsecret'}, 'noauth': set(),
}


def _auth_slots(value):
    """Return credential slots in v2.0/v2.1 auth, never descriptor key/type metadata."""
    if not isinstance(value, dict) or not isinstance(value.get('type'), str) or value['type'] not in AUTH_FIELDS:
        return None
    slots = []
    for kind, fields in AUTH_FIELDS.items():
        attributes = value.get(kind)
        if isinstance(attributes, list):
            for entry in attributes:
                if (isinstance(entry, dict) and 'value' in entry
                        and (str(entry.get('key', '')).lower() in fields
                             or SENSITIVE_KEY.match(str(entry.get('key', ''))) or entry.get('type') == 'secret')):
                    slots.append((entry, 'value'))
        elif isinstance(attributes, dict):
            slots.extend((attributes, key) for key in attributes if key.lower() in fields or SENSITIVE_KEY.match(key))
    slots.extend((value, key) for key in value if key not in AUTH_FIELDS and key != 'type' and SENSITIVE_KEY.match(key))
    return slots


def _private_field(parent, key, private):
    return (private or bool(SENSITIVE_KEY.match(key)) or
            (key == 'value' and (bool(SENSITIVE_KEY.match(str(parent.get('key', ''))))
                                or sensitive_browser_step(parent))))


def _safe_reference(value):
    return bool(SECRET_REFERENCE.fullmatch(re.sub(r'(?i)^(Bearer|Basic)\s*', '', value.strip())))


def _json_container(value):
    if value.lstrip().startswith(('{', '[')):
        try:
            parsed = json.loads(value)
            if isinstance(parsed, (dict, list)):
                return parsed
        except (ValueError, RecursionError):
            pass
    return None


def _secret_values(value, private=False, auth_descriptor=False):
    found = set()
    auth = _auth_slots(value) if auth_descriptor else None
    if auth is not None:
        for container, key in auth:
            found.update(_secret_values(container[key], True))
    elif isinstance(value, dict):
        for key, child in value.items():
            found.update(_secret_values(child, _private_field(value, key, private), auth_descriptor=key == 'auth'))
    elif isinstance(value, (list, tuple)):
        for child in value:
            found.update(_secret_values(child, private))
    elif isinstance(value, str) and value:
        if private and not _safe_reference(value):
            # A mixed literal/template is not a safe reference. Collect its literal
            # portions too, without treating placeholder names as secret values.
            for fragment in re.split(SECRET_REFERENCE.pattern, value):
                fragment = re.sub(r'(?i)^(Bearer|Basic)\s+', '', fragment)
                if fragment and fragment != MASK:
                    found.add(fragment)
        else:
            parsed = _json_container(value)
            if parsed is not None:
                found.update(_secret_values(parsed))
    return found


def _redact(value, secrets, private=False, structural=True, auth_descriptor=False):
    auth = _auth_slots(value) if auth_descriptor else None
    if auth is not None:
        result = copy.deepcopy(value)
        for container, key in _auth_slots(result):
            container[key] = _redact(container[key], secrets, True, False)
        return result
    if isinstance(value, dict):
        result = {}
        for key, child in value.items():
            if (structural and key == 'snapshot') or is_scope_metadata(key, child):
                continue
            child_private = _private_field(value, key, private)
            if structural and key in IDENTIFIER_FIELDS and not child_private:
                result[key] = copy.deepcopy(child)
            else:
                result[key] = _redact(child, secrets, child_private, structural and key not in DATA_FIELDS,
                                      auth_descriptor=key == 'auth')
        return result
    if isinstance(value, (list, tuple)):
        return [_redact(child, secrets, private, structural) for child in value]
    if isinstance(value, str):
        if private:
            return value if not value or _safe_reference(value) else MASK
        parsed = _json_container(value)
        if parsed is not None:
            safe = _redact(parsed, secrets, structural=False)
            return value if safe == parsed else json.dumps(safe, ensure_ascii=False)
        # References are syntax, not credentials; substitutions must not alter them.
        def scrub(text):
            for secret in sorted(secrets, key=len, reverse=True):
                if secret:
                    text = text.replace(secret, MASK)
            text = re.sub(r'(?i)\b(Bearer|Basic)\s+[A-Za-z0-9+/_.=~-]+', r'\1 [REDACTED]', text)
            return re.sub(r'''(?i)((?:["']?(?:api[_-]?key|password|passwd|access[_-]?token|refresh[_-]?token|client[_-]?secret)["']?)\s*[:=]\s*["']?)[^\s,;"'&}]+''', r'\1[REDACTED]', text)
        parts = re.split('(' + SECRET_REFERENCE.pattern + ')', value)
        return ''.join(part if index % 2 else scrub(part) for index, part in enumerate(parts))
    return value


def _entity_data(payload):
    """Serialize an entity while preserving an explicit null assertion expectation.

    ``exclude_none=True`` would drop ``{"expected": null}``, making a real
    ``payUrl: null`` assertion indistinguishable from a missing expectation.
    """
    data = payload.model_dump(exclude_none=True)
    assertions = getattr(payload, 'assertions', None)
    if assertions is not None:
        data['assertions'] = []
        for assertion in assertions:
            item = assertion.model_dump(exclude_none=True)
            item['expected'] = assertion.expected
            data['assertions'].append(item)
    return data


def _calibration_snapshot_data(snapshot):
    """快照序列化保留显式 null 期望（与 _entity_data 同口径），避免 expected:null 断言失真。"""
    data = snapshot.model_dump(exclude_none=True)
    data['assertions'] = []
    for assertion in snapshot.assertions:
        item = assertion.model_dump(exclude_none=True)
        item['expected'] = assertion.expected
        data['assertions'].append(item)
    return data


def _norm_calibration_assertion(assertion):
    return (assertion.get('type'), assertion.get('path'),
            json.dumps(assertion.get('expected'), sort_keys=True, ensure_ascii=False),
            assertion.get('op', 'eq'), assertion.get('source'))


def _calibration_matches(case, after):
    """撤销前的冲突检测：现值断言/标签与批内 after 快照一致才允许恢复，避免覆盖他人后续改动。"""
    current = [_norm_calibration_assertion(a) for a in case.get('assertions') or []]
    target = [_norm_calibration_assertion(a) for a in after.get('assertions') or []]
    return current == target and (case.get('tags') or []) == (after.get('tags') or [])


def _sorted_calibration_batches(store):
    return sorted(store.list('calibrationBatches'), key=lambda r: r.get('createdAt', ''), reverse=True)


def _restore_masks(value, original=None, public=None):
    """PUT: unchanged masks retain; literals/references replace; removed keys delete.

    Only the same field can supply a retained value. Ambiguous edits to masked
    text or reordered masked steps must use fresh values/references instead.
    """
    if isinstance(value, dict):
        original = original if isinstance(original, dict) else {}
        public = public if isinstance(public, dict) else {}
        if any(value.get(key) != original.get(key) for key in ('caseId', 'action', 'selector') if key in value):
            original, public = {}, {}
        return {key: _restore_masks(child, original.get(key), public.get(key)) for key, child in value.items()}
    if isinstance(value, list):
        original = original if isinstance(original, list) else []
        public = public if isinstance(public, list) else []
        return [_restore_masks(child, original[index] if index < len(original) else None,
                               public[index] if index < len(public) else None) for index, child in enumerate(value)]
    if isinstance(value, str) and MASK in value:
        if value == public and original is not None:
            return copy.deepcopy(original)
        parsed = _json_container(value)
        if parsed is not None and isinstance(original, str) and isinstance(public, str):
            return json.dumps(_restore_masks(parsed, _json_container(original), _json_container(public)), ensure_ascii=False)
        raise HTTPException(400, 'A mask can only retain its original field; replace it with a value or {{secret}} reference, or remove the field')
    return value


def _ai_settings(store):
    record = store.get('settings', 'ai') or {}
    return dict(DEFAULT_AI, **{key: record[key] for key in DEFAULT_AI if key in record})


def _analysis_inputs(store, change_id):
    # Capture every analysis input before awaiting a provider. Revisions are part
    # of the digest, so edits (including identical settings saves) invalidate it.
    return {'change': _required(store, 'changes', change_id, 404),
            **{kind: store.list(kind) for kind in ('modules', 'cases', 'scenarios', 'systems')},
            'settings': _ai_settings(store), 'settingsRevision': store.get('settings', 'ai'),
            'analysisRevision': 'rules-and-provider-context-r4-v1'}


def _analysis_fingerprint(inputs):
    return hashlib.sha256(json.dumps(inputs, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def _save_analysis_if_current(store, identifier, token, result):
    # Compare-and-swap the persisted request token and result in one transaction.
    # An in-memory lock alone cannot protect deployments with multiple API workers.
    records = store.records
    pending = (records.c.kind == 'analysis_requests', records.c.id == identifier)
    saved = dict(result, id=identifier, createdAt=timestamp(), updatedAt=timestamp())
    with store.engine.begin() as connection:
        encoded = connection.execute(select(records.c.payload).where(*pending)).scalar_one_or_none()
        if not encoded or store._decode(encoded).get('token') != token:
            return None
        claimed = connection.execute(delete(records).where(*pending, records.c.payload == encoded))
        if claimed.rowcount != 1:
            return None
        statement = update(records).where(records.c.kind == 'analyses', records.c.id == identifier).values(payload=store._encode(saved))
        if not connection.execute(statement).rowcount:
            connection.execute(insert(records).values(kind='analyses', id=identifier, payload=store._encode(saved)))
    return saved


def _public_analysis(store, record, fingerprint):
    if not record:
        return None
    result = _redact({**{key: record[key] for key in ('provider', 'recommendations', 'scenarioIds', 'impactedModuleIds', 'risks', 'summary')},
                      'fileMatches': record.get('fileMatches', [])}, _known_secrets(store))
    result.update(analyzedAt=record.get('analyzedAt', record.get('updatedAt')),
                  sourceFingerprint=record.get('sourceFingerprint'),
                  stale=not record.get('sourceFingerprint') or record['sourceFingerprint'] != fingerprint)
    return result


def _change_validations(store, changes):
    """Derive read-only validation from a bounded, single scan of associated runs.

    Source edits require fresh analysis; reanalysis alone cannot upgrade an old
    execution. The latest associated run wins, including failures and manual runs.
    """
    if not changes:
        return {}
    context = _analysis_inputs(store, changes[0]['id'])
    analyses = {record['id']: record for record in store.list('analyses')}
    latest = store.latest_runs_for_changes({change['id'] for change in changes})
    validations = {}
    for change in changes:
        identifier = change['id']
        run = latest.get(identifier)
        analysis = analyses.get(identifier)
        fingerprint = _analysis_fingerprint(dict(context, change=change))
        status = _change_validation_status(store, analysis, fingerprint, run)
        validations[identifier] = {'status': status, **({'lastRunId': run['id']} if run else {})}
    return validations


def _change_validation_status(store, analysis, fingerprint, run):
    if not analysis:
        return 'unanalysed'
    if analysis.get('sourceFingerprint') != fingerprint:
        return 'stale'
    execution_analysis = (run or {}).get('analysis') or {}
    if (not run or execution_analysis.get('sourceFingerprint') != fingerprint
            or execution_analysis.get('stale')):
        return 'unrun'
    # Environments and Postman collections are execution inputs, not analysis
    # inputs. Their source edits must also invalidate a historical green result.
    if _configuration_changes(store, run):
        return 'stale'
    if run.get('status') in ('queued', 'running'):
        return 'running'
    if run.get('status') in ('failed', 'error', 'cancelled'):
        return 'failed'
    if run.get('status') == 'passed' and run.get('finishedAt'):
        selected_scenarios = set(run.get('scenarioIds') or [])
        covered_cases = set(run.get('caseIds') or [])
        for scenario in (run.get('snapshot') or {}).get('scenarios', []):
            if scenario['id'] in selected_scenarios:
                covered_cases.update(step['caseId'] for step in scenario.get('steps', []))
        required_cases = {item['caseId'] for item in analysis.get('recommendations', [])}
        if (covered_cases and required_cases <= covered_cases
                and set(analysis.get('scenarioIds') or []) <= selected_scenarios):
            return 'passed'
    return 'unrun'


def _public_settings(store):
    settings = _ai_settings(store)
    return {'ai': {key: settings[key] for key in ('enabled', 'baseUrl', 'model')} | {'hasKey': bool(settings['apiKey'])}}


def _known_secrets(store, extra=None):
    values = _secret_values(_ai_settings(store))
    for kind in ('environments', 'cases', 'collections', 'scenarios'):
        for record in store.list(kind):
            values.update(_secret_values(record))
    if extra is not None:
        values.update(_secret_values(extra))
    return values


def _public(store, value, kind=None, secrets=None):
    known = (_known_secrets(store) if secrets is None else secrets) | _secret_values(value)
    if kind == 'environments':
        value = dict(value, secretKeys=sorted(value.get('secrets', {})))
        value.pop('secrets', None)  # Environment secrets retain their write-only API.
    return _redact(value, known)


def _public_list(store, values, kind=None, secrets=None):
    known = _known_secrets(store) if secrets is None else secrets
    return [_public(store, value, kind, known) for value in values]


RUN_SUMMARY_FIELDS = ('id', 'name', 'status', 'environmentId', 'changeId', 'batchNo', 'createdAt',
                      'startedAt', 'finishedAt', 'stats', 'acceptanceStats', 'cancelRequested')


def _run_snapshot_secrets(run):
    """Collect historical credentials from a run's immutable execution snapshot.

    Response bodies and logs can be megabytes of data and cannot influence the
    user-entered run name, so avoid JSON-parsing them while scanning run history.
    """
    return _secret_values((run or {}).get('snapshot') or {})


def _redacted_run_name(run, secrets):
    return _redact(run.get('name', ''), secrets | _run_snapshot_secrets(run))


def _run_summaries(store, runs, secrets=None):
    known = _known_secrets(store) if secrets is None else secrets
    summaries = []
    for run in runs:
        annotated = annotate_acceptance(run)
        summary = {key: annotated.get(key) for key in RUN_SUMMARY_FIELDS}
        # Old snapshot credentials may occur in the run name. Redact only the
        # projected summary fields with secrets from the full snapshot instead of
        # deep-copying and redacting the complete results/logs payload.
        summaries.append(_redact(summary, known | _run_snapshot_secrets(annotated)))
    return summaries


def _required(store, kind, identifier, status=400):
    value = store.get(kind, identifier) if identifier else None
    if value is None:
        raise HTTPException(status, 'Referenced {} entity does not exist'.format(kind))
    return value


def _run(store, identifier):
    value = store.get_run(identifier)
    if value is None:
        raise HTTPException(404, 'Run not found')
    return value


def _case_capability_index(store, run):
    index = {}
    for case in (run.get('snapshot') or {}).get('cases', []):
        module = store.get('modules', case['moduleId']) if case.get('moduleId') else None
        system = store.get('systems', module['systemId']) if module and module.get('systemId') else None
        index[case['id']] = {'moduleId': case.get('moduleId'),
                             'capability': module['name'] if module else None,
                             'system': system['name'] if system else None,
                             'skeleton': is_skeleton(case)}
    return index


def _configuration_changes(store, run):
    """Compare private source values, exposing only fixed category labels.

    Missing legacy snapshot sections are unverifiable, not evidence of equality.
    Entity save timestamps are not execution configuration; nested data is intact.
    """
    snapshot = run.get('snapshot') or {}
    changes = []

    def configuration(record):
        if not isinstance(record, dict):
            return None
        return {key: value for key, value in record.items() if key not in ('createdAt', 'updatedAt')}

    required_cases = set(run.get('caseIds') or [])
    required_cases.update(step['caseId'] for scenario in snapshot.get('scenarios') or []
                          for step in scenario.get('steps', []))
    for kind, required, label in (('cases', required_cases, '用例配置'),
                                  ('scenarios', set(run.get('scenarioIds') or []), '场景配置')):
        records = snapshot.get(kind)
        if (not isinstance(records, list)
                or not required <= {record.get('id') for record in records}
                or any(configuration(record) != configuration(store.get(kind, record.get('id'))) for record in records)):
            changes.append(label)
    environment = snapshot.get('environment')
    if (not isinstance(environment, dict) or not environment
            or configuration(environment) != configuration(store.get('environments', run.get('environmentId')))):
        changes.append('环境配置')
    collections = snapshot.get('collections')
    required_collections = {case['collectionId'] for case in snapshot.get('cases') or [] if case.get('collectionId')}
    if (not isinstance(collections, dict) or not required_collections <= collections.keys()
            or any(value != (store.get('collections', identifier) or {}).get('collection')
                   for identifier, value in collections.items())):
        changes.append('Postman 集合')
    return changes


def _leaf_exists(collection, identifier):
    for item in collection.get('item', []):
        if 'item' in item and _leaf_exists(item, identifier):
            return True
        if 'request' in item and item.get('id') == identifier:
            return True
    return False


def _default_domain(store, system_id):
    for domain in store.list('domains'):
        if domain.get('systemId') == system_id:
            return domain
    return store.put('domains', {'name': '核心域', 'systemId': system_id,
                                 'description': '默认域：可重命名，或按业务拆分出更多域。'})


def _assign_import_capabilities(store, plan, system_id):
    # 导入用例必须挂能力：按 collection 末级文件夹复用/创建能力，无文件夹归入以 collection 命名的能力。
    capabilities = {}
    for module in store.list('modules'):
        if module.get('systemId') == system_id:
            capabilities.setdefault(module['name'], []).append(module)
    names = [value['tags'][-1] if value.get('tags') else plan['name'] for value in plan['cases']]
    # Validate every requested name before creating even the first missing capability/domain.
    for name in names:
        if len(capabilities.get(name, [])) > 1:
            raise HTTPException(400, '当前系统存在多个同名能力“{}”，无法自动映射；请明确选择能力（moduleId）后重新导入。'.format(name))
    for value, name in zip(plan['cases'], names):
        matches = capabilities.get(name, [])
        if not matches:
            module = store.put('modules', {'name': name, 'systemId': system_id,
                                           'domainId': _default_domain(store, system_id)['id'],
                                           'paths': [], 'dependencies': []})
            matches = capabilities[name] = [module]
        value['moduleId'] = matches[0]['id']


def _openapi_target_system(store, plan, system_id):
    """Resolve the import target: explicit system, name/code match, or create-new."""
    if system_id:
        return _required(store, 'systems', system_id), False
    for system in store.list('systems'):
        if (system['name'].casefold() == plan['system']['name'].casefold()
                or system['code'].casefold() == plan['system']['code'].casefold()):
            return system, False
    return None, True


def _openapi_asset_id(plan, system_id, suffix):
    return uuid.uuid5(uuid.NAMESPACE_URL, 'regressradar-openapi:%s:%s:%s' % (plan['fingerprint'], system_id, suffix)).hex


def _migrate_capability_hierarchy(store):
    # Pre-hierarchy workspaces keep every asset: each system gains a default domain
    # and each capability (module) is filed under it until the user reorganizes.
    for system in store.list('systems'):
        domain = _default_domain(store, system['id'])
        for module in store.list('modules'):
            if module.get('systemId') != system['id']:
                continue
            current = store.get('domains', module.get('domainId') or '')
            if not current or current.get('systemId') != system['id']:
                store.put('modules', dict(module, domainId=domain['id']))


def _validate_references(store, kind, data, existing=None):
    identifier = data.get('id')
    if kind == 'systems':
        if any(s['code'].casefold() == data['code'].casefold() and s['id'] != identifier for s in store.list('systems')):
            raise HTTPException(409, 'System code must be unique')
        for dependency in data['dependencies']:
            if dependency == identifier:
                raise HTTPException(400, 'An entity cannot depend on itself')
            _required(store, 'systems', dependency)
    if kind in ('modules', 'cases', 'domains') or (kind == 'scenarios' and data.get('systemId')):
        _required(store, 'systems', data['systemId'])
    if kind == 'domains':
        if existing and data['systemId'] != existing['systemId']:
            if any(m.get('domainId') == identifier for m in store.list('modules')):
                raise HTTPException(409, 'Domain is referenced by capabilities in its current system')
    if kind == 'modules':
        for dependency in data['dependencies']:
            if dependency == identifier:
                raise HTTPException(400, 'An entity cannot depend on itself')
            _required(store, 'modules', dependency)
        if existing and data['systemId'] != existing['systemId']:
            if any(c.get('moduleId') == identifier for c in store.list('cases')):
                raise HTTPException(409, 'Module is referenced by cases in its current system')
        if data.get('domainId'):
            domain = _required(store, 'domains', data['domainId'])
            if domain['systemId'] != data['systemId']:
                raise HTTPException(400, 'Domain must belong to the selected system')
    if kind == 'environments' and data.get('systemId'):
        _required(store, 'systems', data['systemId'])
    if kind == 'cases':
        if data.get('moduleId'):
            module = _required(store, 'modules', data['moduleId'])
            if module['systemId'] != data['systemId']:
                raise HTTPException(400, 'Module must belong to the selected system')
        if data.get('collectionId'):
            collection = _required(store, 'collections', data['collectionId'])
            if not _leaf_exists(collection['collection'], data.get('itemId')):
                raise HTTPException(400, 'Referenced Postman item does not exist')
        if data['automation'] == 'postman' and not (data.get('collectionId') and data.get('itemId')):
            raise HTTPException(400, 'Postman automation requires an imported collection and item')
    if kind == 'scenarios':
        for step in data['steps']:
            _required(store, 'cases', step['caseId'])
    if kind == 'changes':
        for module_id in data['modules']:
            _required(store, 'modules', module_id)


def _is_used(store, kind, identifier):
    if kind == 'systems':
        return (any(x.get('systemId') == identifier for child in ('domains', 'modules', 'cases', 'scenarios') for x in store.list(child))
                or any(identifier in x.get('dependencies', []) for x in store.list('systems')))
    if kind == 'domains':
        return any(m.get('domainId') == identifier for m in store.list('modules'))
    if kind == 'modules':
        return (any(x.get('moduleId') == identifier for x in store.list('cases'))
                or any(identifier in x.get('modules', []) for x in store.list('changes'))
                or any(identifier in x.get('dependencies', []) for x in store.list('modules')))
    if kind == 'cases' and any(step['caseId'] == identifier for scenario in store.list('scenarios') for step in scenario['steps']):
        return True
    for run in store.list_runs():
        if kind == 'environments' and run.get('environmentId') == identifier:
            return True
        if kind == 'changes' and run.get('changeId') == identifier:
            return True
        if kind == 'scenarios' and identifier in run.get('scenarioIds', []):
            return True
        if kind == 'cases' and (identifier in run.get('caseIds', []) or any(c['id'] == identifier for c in run.get('snapshot', {}).get('cases', []))):
            return True
    return False


def _trusted_host(request, allowed_hosts):
    hosts = request.headers.getlist('host')
    if len(hosts) != 1 or not re.fullmatch(r'(?:\[[0-9a-fA-F:.]+\]|[a-zA-Z0-9.-]+)(?::[0-9]{1,5})?', hosts[0]):
        return False
    try:
        parsed = urlsplit('//' + hosts[0])
        # Access port to reject malformed authorities, including invalid ports.
        parsed.port
        return (not parsed.username and not parsed.password and not parsed.path
                and not parsed.query and not parsed.fragment and parsed.hostname is not None
                and parsed.hostname.lower().rstrip('.') in allowed_hosts)
    except ValueError:
        return False


def _same_origin(request):
    origin = request.headers.get('origin')
    if request.headers.get('sec-fetch-site') == 'cross-site':
        return False
    if origin is None:
        return True  # CLI/worker clients have no browser Origin header.
    try:
        parsed = urlsplit(origin)
        target = urlsplit(str(request.base_url))
        return (not parsed.username and not parsed.password and not parsed.query and not parsed.fragment
                and parsed.path in ('', '/') and parsed.scheme in ('http', 'https')
                and (parsed.scheme, parsed.hostname, parsed.port or (443 if parsed.scheme == 'https' else 80))
                == (target.scheme, target.hostname, target.port or (443 if target.scheme == 'https' else 80)))
    except ValueError:
        return False


def _validate_environment_secrets(environment):
    if 'baseUrl' in (environment.get('secrets') or {}):
        raise HTTPException(400, 'baseUrl is reserved and cannot be an environment secret')


def _operator(request, payload_actor=None):
    """Best-effort operator label for the change log; never an auth decision."""
    value = (request.headers.get('x-radar-actor') or payload_actor or '').strip()
    return value[:100] or '未记录操作人'


def _environment_changed_fields(existing, data):
    fields = []
    for key in ('name', 'systemId', 'baseUrl'):
        if key in data and data.get(key) != existing.get(key):
            fields.append(key)
    for prefix, field in (('variables', 'variables'), ('secrets', 'secrets')):
        before = existing.get(field) or {}
        after = data.get(field) or {}
        for key in sorted(set(before) | set(after)):
            if before.get(key) != after.get(key):
                fields.append('%s.%s' % (prefix, key))
    return fields


def _append_environment_log(existing, data, actor, action):
    changes = _environment_changed_fields(existing, data)
    if not changes:
        return existing.get('changeLog') or []
    log = list(existing.get('changeLog') or [])
    log.append({'at': timestamp(), 'actor': actor, 'action': action, 'fields': changes})
    return log[-30:]


def _copy_label(store, kind, value, field='name'):
    """Unique human-readable name for a cloned record; never used as an identifier."""
    value = (value or '').strip()[:480] or '未命名'
    existing = {str(record.get(field) or '') for record in store.list(kind)}
    candidate = value + '（副本）'
    if candidate not in existing:
        return candidate
    index = 2
    while '%s（副本%d）' % (value, index) in existing:
        index += 1
    return '%s（副本%d）' % (value, index)


def _snapshot_payload(store, payload):
    data = payload.model_dump()
    if data.get('changeId'):
        _required(store, 'changes', data['changeId'])
    environment = _required(store, 'environments', data['environmentId'])
    _validate_environment_secrets(environment)
    data['caseIds'] = list(dict.fromkeys(data['caseIds']))
    data['scenarioIds'] = list(dict.fromkeys(data['scenarioIds']))
    scenarios = [_required(store, 'scenarios', identifier) for identifier in data['scenarioIds']]
    ids = list(dict.fromkeys(data['caseIds'] + [step['caseId'] for scenario in scenarios for step in scenario['steps']]))
    if not ids:
        raise HTTPException(400, 'Select at least one case or a nonempty scenario')
    cases = [_required(store, 'cases', identifier) for identifier in ids]
    scope_systems = {c.get('systemId') for c in cases} | {s.get('systemId') for s in scenarios if s.get('systemId')}
    if environment.get('systemId') and environment['systemId'] not in scope_systems:
        owner = store.get('systems', environment['systemId']) or {}
        names = '、'.join(sorted({(store.get('systems', sid) or {}).get('name', sid) for sid in scope_systems if sid}))
        raise HTTPException(400, f'所选环境归属系统「{owner.get("name", environment["systemId"])}」，'
                                 f'与本次回归范围涉及的系统（{names or "无"}）不匹配。请改用对应系统的环境或共享环境。')
    collections = {}
    for case in cases:
        if case.get('collectionId'):
            record = _required(store, 'collections', case['collectionId'])
            collections[record['id']] = record['collection']
    data['snapshot'] = {'cases': cases, 'scenarios': scenarios, 'environment': environment, 'collections': collections}
    if data.get('changeId'):
        analysis = store.get('analyses', data['changeId'])
        if analysis:
            data['analysis'] = {key: value for key, value in analysis.items() if key not in ('id', 'createdAt', 'updatedAt')}
            data['analysis']['stale'] = analysis.get('sourceFingerprint') != _analysis_fingerprint(_analysis_inputs(store, data['changeId']))
    return data


def _retry_payload(run):
    if run.get('status') in ('queued', 'running'):
        raise HTTPException(409, 'Wait for the run to finish before retrying')
    snapshot = copy.deepcopy(run.get('snapshot'))
    if not snapshot:
        raise HTTPException(409, 'The original run snapshot is unavailable')
    failed_cases, failed_scenarios = set(), set()
    for result in run.get('results', []):
        if result.get('status') in ('failed', 'error'):
            if result.get('scenarioId'):
                failed_scenarios.add(result['scenarioId'])
            elif result.get('caseId'):
                failed_cases.add(result['caseId'])
    # Scenario results carry scenarioId; do not infer failure from a standalone
    # case that also happens to be used by an otherwise successful scenario.
    if not failed_cases and not failed_scenarios and run.get('status') == 'error':
        failed_cases.update(run.get('caseIds', []))
        failed_scenarios.update(run.get('scenarioIds', []))
    case_ids = [identifier for identifier in run.get('caseIds', []) if identifier in failed_cases]
    scenarios = [scenario for scenario in snapshot['scenarios'] if scenario['id'] in failed_scenarios]
    needed = set(case_ids) | {step['caseId'] for scenario in scenarios for step in scenario['steps']}
    if not needed:
        raise HTTPException(400, 'No failed or errored cases to retry')
    snapshot['scenarios'] = scenarios
    snapshot['cases'] = [case for case in snapshot['cases'] if case['id'] in needed]
    collections = {case.get('collectionId') for case in snapshot['cases']}
    snapshot['collections'] = {key: value for key, value in snapshot.get('collections', {}).items() if key in collections}
    return {'name': run['name'] + ' (retry)', 'changeId': run.get('changeId'), 'environmentId': run['environmentId'],
            'caseIds': case_ids, 'scenarioIds': [scenario['id'] for scenario in scenarios],
            'parallel': run.get('parallel', 1), 'retries': run.get('retries', 0), 'failFast': run.get('failFast', False),
            'snapshot': snapshot, **({'analysis': copy.deepcopy(run['analysis'])} if run.get('analysis') else {})}


def create_app(config: Optional[Config] = None, enterprise: Optional[EnterpriseAdapter] = None) -> FastAPI:
    config = config or Config.from_env()

    @asynccontextmanager
    async def lifespan(application):
        store = Store(config)
        _migrate_capability_hierarchy(store)
        application.state.store = store
        application.state.mutation_lock = asyncio.Lock()
        task = None
        stop = asyncio.Event()
        try:
            if config.run_worker:
                from backend.worker import run_loop
                task = asyncio.create_task(run_loop(store, stop))
            yield
        finally:
            stop.set()
            try:
                if task:
                    await task
            finally:
                store.close()

    application = FastAPI(title='Regression Radar', lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    application.state.config = config
    application.state.enterprise = enterprise

    @application.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        # Pydantic's default response includes input values, potentially including credentials.
        safe_hints = {'Value error, ' + hint: hint for hint in (
            'Sensitive browser fills require a {{secret}} reference',
            'baseUrl is reserved and cannot be an environment secret',
            'UNIT / MANUAL 尚不支持自动执行，请选择手动验证。',
            '代码路径不能是 URL：请填代码文件路径或前缀（如 services/orders/create.py 或 src/orders/），变更分析按代码路径匹配，URL 无法命中。',
            '请提供文档内容（text）或文档 URL 之一，且只能提供一个。',
            '只有 JSON 断言支持 ne（不等于）比较。',
            '耗时断言的 expected 必须是 [最小毫秒, 最大毫秒] 且最小值不大于最大值。',
        )}
        return JSONResponse(status_code=422, content={'detail': [
            {'loc': list(item['loc']), 'type': item['type'],
             'msg': safe_hints.get(item['msg'], 'Invalid field value')}
            for item in error.errors()]})

    @application.middleware('http')
    async def security_boundary(request, call_next):
        response = None
        actor = None
        is_api = request.scope['path'] == '/api' or request.scope['path'].startswith('/api/')
        if not _trusted_host(request, config.allowed_hosts):
            response = JSONResponse(status_code=400, content={'detail': 'Untrusted Host header'})
        if response is None and is_api and request.method not in ('GET', 'HEAD', 'OPTIONS') and not _same_origin(request):
            response = JSONResponse(status_code=403, content={'detail': 'Cross-origin mutations are not allowed'})
        if is_api and enterprise is not None and response is None:
            try:
                actor = await enterprise.authenticate(request)
                if actor is None:
                    response = JSONResponse(status_code=401, content={'detail': 'Company identity is required'})
                elif not await enterprise.authorize(actor, request.method.lower(), request.url.path):
                    response = JSONResponse(status_code=403, content={'detail': 'Company authorization denied'})
            except Exception:
                response = JSONResponse(status_code=503, content={'detail': 'Company identity provider is unavailable'})
        if response is None:
            response = await call_next(request)
        if is_api and enterprise is not None:
            try:
                # Do not include actor objects, headers, query strings, request/response bodies.
                await enterprise.audit({'action': request.method.lower(), 'resource': request.url.path,
                                        'authenticated': actor is not None, 'status': response.status_code})
            except Exception:
                response = JSONResponse(status_code=503, content={'detail': 'Company audit provider is unavailable'})
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=()'
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        if is_api:
            response.headers['Cache-Control'] = 'no-store'
        return response

    @application.get('/api/health')
    async def health():
        return {'status': 'ok', 'mode': config.mode, 'worker': config.run_worker}

    @application.get('/api/version')
    async def version():
        return {'version': VERSION, 'release': RELEASE, 'mode': config.mode}

    @application.get('/api/bootstrap')
    async def bootstrap(request: Request):
        store = request.app.state.store
        status = 'connected' if enterprise is not None else 'reserved'
        secrets = _known_secrets(store)
        page = store.list_runs_page(limit=5)
        data = {'mode': config.mode, 'database': config.database_kind,
                'version': {'version': VERSION, 'release': RELEASE},
                'enterprise': {'identity': status, 'authorization': status, 'audit': status},
                'settings': _public_settings(store), 'runs': _run_summaries(store, page['items'], secrets=secrets),
                'runCounts': {'total': page['total'], 'active': page['activeTotal']}}
        for kind in ENTITY_SCHEMAS:
            records = store.list(kind)
            data[kind] = _public_list(store, records, kind, secrets)
            if kind == 'changes':
                validations = _change_validations(store, records)
                for change in data[kind]:
                    change['validation'] = validations[change['id']]
        return data

    @application.get('/api/settings')
    async def settings(request: Request):
        return _public_settings(request.app.state.store)

    @application.put('/api/settings')
    async def update_settings(payload: SettingsInput, request: Request):
        store = request.app.state.store
        async with request.app.state.mutation_lock:
            existing = _ai_settings(store)
            data = _restore_masks(payload.ai.model_dump(exclude_none=True), existing, _redact(existing, _known_secrets(store)))
            data['apiKey'] = data.get('apiKey', existing['apiKey'])
            if data['enabled'] and not (data['baseUrl'] and data['model'].strip() and data['apiKey']):
                raise HTTPException(400, 'Enabled AI requires a baseUrl, model and API key')
            store.put('settings', dict(data, id='ai'))
        return _public_settings(store)

    @application.post('/api/import/cases')
    async def import_cases(payload: CaseImportInput, request: Request):
        store = request.app.state.store
        async with request.app.state.mutation_lock:
            _required(store, 'systems', payload.systemId)
            try:
                rows = parse_cases(payload.text, payload.systemId, store.list('modules'))
                cases = []
                for number, row in enumerate(rows, 1):
                    try:
                        case = _restore_masks(row)
                        _validate_references(store, 'cases', case)
                    except HTTPException:
                        raise CaseImportError('第 %d 条用例：引用或脱敏占位字段无效' % number) from None
                    cases.append(case)
            except CaseImportError as error:
                raise HTTPException(400, '导入失败：' + str(error)) from None
            except (ValueError, ValidationError, TypeError, RecursionError):
                raise HTTPException(400, '导入失败：请检查 JSON/CSV 格式、能力归属和用例字段；最多 200 条') from None
            saved = [store.put('cases', case) for case in cases]
        return {'count': len(saved), 'cases': _public_list(store, saved),
                'warnings': ['仅含文本步骤的用例保存为手工用例；配置真实请求后才能自动执行。']}

    @application.post('/api/import/postman')
    async def import_postman(payload: PostmanImportInput, request: Request):
        store = request.app.state.store
        async with request.app.state.mutation_lock:
            _required(store, 'systems', payload.systemId)
            if payload.moduleId and _required(store, 'modules', payload.moduleId)['systemId'] != payload.systemId:
                raise HTTPException(400, 'Module must belong to the selected system')
            try:
                plan = _restore_masks(prepare_import(payload.collection, payload.systemId, payload.moduleId, payload.environment))
            except (ValueError, ValidationError, TypeError, RecursionError):
                raise HTTPException(400, 'Invalid Postman v2.x collection or environment; maximum 200 requests') from None
            # All records have already been validated, including the final leaf and optional environment.
            # 指纹是纯内容哈希、collectionId 由内容派生：只拦截同系统重复导入，跨系统复用同一 Collection 属合法场景。
            existing = next((e for e in store.list('collections') if e.get('fingerprint') == plan['fingerprint']), None)
            if existing and payload.systemId in existing.get('systemIds', []):
                raise HTTPException(409, '检测到相同内容的 Collection 已导入过当前系统，本次导入已跳过，未生成重复用例与场景。如需重新导入，请先删除旧导入资产。')
            if not payload.moduleId:
                _assign_import_capabilities(store, plan, payload.systemId)
            store.put('collections', {'id': plan['collectionId'], 'name': plan['name'], 'collection': plan['collection'],
                                      'fingerprint': plan['fingerprint'],
                                      'systemIds': sorted(set((existing or {}).get('systemIds', []) + [payload.systemId]))})
            cases = [store.put('cases', value) for value in plan['cases']]
            scenario = store.put('scenarios', plan['scenario'])
            if plan['environment'] is not None:
                store.put('environments', plan['environment'])
        return {'collectionId': plan['collectionId'], 'cases': _public_list(store, cases),
                'count': len(cases), 'warnings': plan['warnings'], 'scenarioId': scenario['id']}

    async def _openapi_plan(payload):
        try:
            if payload.url:
                text, source = await fetch_document(payload.url), 'url'
            else:
                text, source = payload.text, 'file'
            return build_plan(parse_document(text), source, payload.errorMode, payload.errorCode,
                              payload.pathErrorCode, payload.authErrorCode, payload.successCode)
        except OpenApiError as error:
            raise HTTPException(400, '导入失败：' + str(error)) from None

    @application.post('/api/import/openapi/preview')
    async def preview_openapi(payload: OpenApiImportInput, request: Request):
        store = request.app.state.store
        plan = await _openapi_plan(payload)
        system, will_create = _openapi_target_system(store, plan, payload.systemId)
        return {'name': plan['name'], 'specType': plan['specType'], 'source': plan['source'],
                'sourceTag': plan['sourceTag'], 'fingerprint': plan['fingerprint'],
                'operationCount': plan['operationCount'], 'caseCount': plan['caseCount'],
                'capabilities': plan['capabilities'], 'environment': plan['environment'], 'warnings': plan['warnings'],
                'system': {**plan['system'], 'existingId': system['id'] if system else None,
                           'existingName': system['name'] if system else None, 'willCreate': will_create},
                'cases': [{key: case[key] for key in ('key', 'title', 'capability', 'variant', 'method', 'path', 'priority', 'assertions')}
                          for case in plan['cases']]}

    @application.post('/api/import/openapi')
    async def import_openapi(payload: OpenApiImportInput, request: Request):
        store = request.app.state.store
        plan = await _openapi_plan(payload)
        async with request.app.state.mutation_lock:
            system, will_create = _openapi_target_system(store, plan, payload.systemId)
            existing = next((e for e in store.list('openapiDocs') if e.get('fingerprint') == plan['fingerprint']), None)
            if existing and system and system['id'] in existing.get('systemIds', []):
                raise HTTPException(409, '检测到相同内容的 OpenAPI 文档已导入过当前系统，本次导入已跳过，未生成重复资产。如需重新导入，请先删除旧导入资产。')
            selected = plan['cases']
            if payload.keys is not None:
                known = {case['key'] for case in plan['cases']}
                unknown = [key for key in payload.keys if key not in known]
                if unknown:
                    raise HTTPException(400, '勾选的用例不存在于当前文档预览：%s；请重新解析预览。' % '、'.join(unknown[:3]))
                wanted = set(payload.keys)
                selected = [case for case in plan['cases'] if case['key'] in wanted]
                if not selected:
                    raise HTTPException(400, '请至少勾选一条用例再导入。')
            if will_create:
                system = store.put('systems', SystemInput(name=plan['system']['name'], code=plan['system']['code'],
                                                          description='由 OpenAPI/Swagger 文档导入创建（%s）。' % plan['sourceTag']).model_dump(exclude_none=True))
            system_id = system['id']
            domain_id = _default_domain(store, system_id)['id']
            capabilities = {}
            for module in store.list('modules'):
                if module.get('systemId') == system_id:
                    capabilities.setdefault(module['name'], []).append(module)
            wanted_capabilities = sorted({case['capability'] for case in selected})
            for name in wanted_capabilities:
                if len(capabilities.get(name, [])) > 1:
                    raise HTTPException(400, '当前系统存在多个同名能力“{}”，无法自动映射；请清理重名能力后重新导入。'.format(name))
            capability_ids = {}
            for name in wanted_capabilities:
                matches = capabilities.get(name, [])
                if not matches:
                    matches = [store.put('modules', {'name': name, 'systemId': system_id, 'domainId': domain_id,
                                                     'paths': [], 'dependencies': []})]
                capability_ids[name] = matches[0]['id']
            saved = []
            for case in selected:
                data = CaseInput(id=_openapi_asset_id(plan, system_id, case['key']), title=case['title'][:500],
                                 systemId=system_id, moduleId=capability_ids[case['capability']], type='API',
                                 priority=case['priority'], tags=[plan['sourceTag'], PENDING_TAG, VARIANT_LABELS[case['variant']]],
                                 steps=case['steps'], expected=case['expected'], automation='http',
                                 request=case['request'], assertions=case['assertions']).model_dump(exclude_none=True)
                saved.append(store.put('cases', data))
            scenario_ids = []
            for name in wanted_capabilities:
                normals = [record for case, record in zip(selected, saved)
                           if case['capability'] == name and case['variant'] == 'normal']
                if not normals:
                    continue
                scenario = store.put('scenarios', ScenarioInput(
                    id=_openapi_asset_id(plan, system_id, 'scenario:' + name), name=('%s · 冒烟' % name)[:500],
                    systemId=system_id, description='OpenAPI 导入生成的冒烟场景（来源 %s）；断言为待校验骨架。' % plan['sourceTag'],
                    steps=[{'caseId': record['id']} for record in normals]).model_dump(exclude_none=True))
                scenario_ids.append(scenario['id'])
            environment_id, warnings = None, list(plan['warnings'])
            if plan['environment']:
                try:
                    environment = EnvironmentInput(id=_openapi_asset_id(plan, system_id, 'environment'),
                                                   name=plan['environment']['name'], systemId=system_id,
                                                   baseUrl=plan['environment']['baseUrl'])
                    environment_id = store.put('environments', environment.model_dump(exclude_none=True, exclude={'deleteSecretKeys'}))['id']
                except ValidationError:
                    warnings.append('文档 servers 地址无效，未生成导入环境；请在环境管理中手动配置 baseUrl。')
            store.put('openapiDocs', {'id': plan['fingerprint'][:64], 'name': plan['name'], 'fingerprint': plan['fingerprint'],
                                      'specType': plan['specType'], 'source': plan['source'], 'sourceTag': plan['sourceTag'],
                                      'operationCount': plan['operationCount'],
                                      'systemIds': sorted(set((existing or {}).get('systemIds', []) + [system_id]))})
        return {'systemId': system_id, 'count': len(saved), 'capabilityCount': len(capability_ids),
                'scenarioIds': scenario_ids, 'environmentId': environment_id, 'sourceTag': plan['sourceTag'],
                'warnings': warnings, 'cases': _public_list(store, saved)}

    @application.post('/api/git/diff')
    async def git_diff(payload: GitDiffInput):
        # 只读 git 操作放到线程池，避免阻塞事件循环；错误统一转为 400 供前端展示。
        try:
            return await asyncio.to_thread(read_diff, payload.repoPath, payload.baseRef,
                                           payload.headRef, payload.maxBytes)
        except GitDiffError as error:
            raise HTTPException(400, str(error)) from None

    @application.get('/api/changes/{identifier}/analysis')
    async def get_analysis(identifier: str, request: Request):
        store = request.app.state.store
        async with request.app.state.mutation_lock:
            fingerprint = _analysis_fingerprint(_analysis_inputs(store, identifier))
            return _public_analysis(store, store.get('analyses', identifier), fingerprint)

    @application.post('/api/analyze')
    async def analyze_change(payload: AnalyzeInput, request: Request):
        store = request.app.state.store
        async with request.app.state.mutation_lock:
            inputs = _analysis_inputs(store, payload.changeId)
            fingerprint = _analysis_fingerprint(inputs)
            secrets = _known_secrets(store)
            # Latest-started request wins, even across API workers.
            token = uuid.uuid4().hex
            store.put('analysis_requests', {'id': payload.changeId, 'token': token})
        try:
            result = await analyze(_redact(inputs['change'], secrets), _redact(inputs['modules'], secrets),
                                   _redact(inputs['cases'], secrets), _redact(inputs['scenarios'], secrets), inputs['settings'],
                                   systems=_redact(inputs['systems'], secrets))
        except AnalysisError as error:
            raise HTTPException(502, str(error)) from None
        async with request.app.state.mutation_lock:
            current = _analysis_fingerprint(_analysis_inputs(store, payload.changeId))
            safe_result = _redact(result, secrets | _known_secrets(store))
            saved = _save_analysis_if_current(store, payload.changeId, token,
                                              dict(safe_result, sourceFingerprint=fingerprint, analyzedAt=timestamp()))
            if saved is None:
                raise HTTPException(409, '已有更新的分析请求，本次旧结果未保存，请读取最新分析。')
            if current != fingerprint:
                # Persist the historical result, but do not return recommendations
                # to POST consumers that automatically select the suggested scope.
                raise HTTPException(409, '分析期间输入已更新，结果已过期且未自动选择；请重新读取或重新分析。')
            return _public_analysis(store, saved, current)

    @application.get('/api/runs')
    async def runs(request: Request, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
                   status: Optional[Literal['queued', 'running', 'passed', 'failed', 'error', 'cancelled']] = None,
                   q: str = '', batch: str = ''):
        store = request.app.state.store
        secrets = _known_secrets(store)
        page = store.list_runs_page(limit=limit, offset=offset, status=status, q=q, batch=batch,
                                    search_name=lambda run: _redacted_run_name(run, secrets))
        page['items'] = _run_summaries(store, page['items'], secrets=secrets)
        return page

    @application.post('/api/runs/prune')
    async def prune_runs(payload: PruneInput, request: Request):
        store = request.app.state.store
        async with request.app.state.mutation_lock:
            cutoff = datetime.now(timezone.utc) - timedelta(days=payload.olderThanDays)
            deleted = 0
            for run in store.list_runs():
                if run.get('status') in ('queued', 'running'):
                    continue
                stamp = run.get('finishedAt') or run.get('createdAt')
                try:
                    when = datetime.fromisoformat(stamp)
                except (TypeError, ValueError):
                    continue
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
                if when < cutoff and store.delete_run(run['id']):
                    deleted += 1
            return {'deleted': deleted}

    @application.get('/api/coverage')
    async def coverage(request: Request, days: int = Query(7, ge=1, le=90), environmentId: Optional[str] = None):
        store = request.app.state.store
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        cases = {c['id']: c for c in store.list('cases')}
        window = []
        for run in store.iter_runs(statuses=('passed', 'failed', 'error')):
            if environmentId is not None and run.get('environmentId') != environmentId:
                continue
            try:
                when = datetime.fromisoformat(run.get('finishedAt'))
            except (TypeError, ValueError):
                continue
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            if when >= cutoff:
                window.append((when, run))
        window.sort(key=lambda item: item[0])
        stats = {}
        for _, run in window:
            snapshot = run.get('snapshot') or {}
            # An empty/partial snapshot is authoritative; only legacy runs fall back.
            run_cases = {c['id']: c for c in snapshot['cases'] or []} if 'cases' in snapshot else cases
            touched = {}
            for result in run.get('results') or []:
                entries = result.get('steps') if 'steps' in result else [result]
                for entry in entries or []:
                    case = run_cases.get(entry.get('caseId'))
                    module_id = case.get('moduleId') if case else None
                    if module_id:
                        touched.setdefault(module_id, []).append(entry.get('status'))
            for module_id, outcomes in touched.items():
                status = ('failed' if any(outcome in ('failed', 'error') for outcome in outcomes)
                          else 'blocked' if 'blocked' in outcomes
                          else 'passed' if all(outcome == 'passed' for outcome in outcomes) else 'failed')
                item = stats.setdefault(module_id, {'runs': 0, 'passed': 0, 'failed': 0, 'blocked': 0,
                                                    'lastRunAt': None, 'lastStatus': None})
                item['runs'] += 1
                item[status] += 1
                item['lastRunAt'] = run.get('finishedAt')
                item['lastStatus'] = status
        return {'days': days, 'environmentId': environmentId, 'since': cutoff.isoformat(),
                'runCount': len(window), 'capabilities': stats}

    @application.get('/api/cases/last-run')
    async def case_last_run(request: Request):
        store = request.app.state.store
        cases = {c['id'] for c in store.list('cases')}
        items = {}
        latest = {}
        for run in store.iter_runs(statuses=('passed', 'failed', 'error')):
            try:
                when = datetime.fromisoformat(run.get('finishedAt'))
            except (TypeError, ValueError):
                continue
            for result in run.get('results') or []:
                entries = result.get('steps') if 'steps' in result else [result]
                for entry in entries or []:
                    case_id = entry.get('caseId')
                    if case_id in cases and (case_id not in latest or when > latest[case_id]):
                        latest[case_id] = when
                        items[case_id] = {'runId': run['id'], 'runName': run.get('name', ''),
                                          'status': entry.get('status'), 'at': run.get('finishedAt')}
        return {'items': items}

    @application.get('/api/cases/stability')
    async def case_stability(request: Request, limit: int = 10, days: Optional[int] = None):
        """按最近 N 次已完成执行聚合用例稳定性：通过率、通过/失败翻转与 flaky 标记。

        只统计 passed/failed/error/blocked 的用例级结果（场景步骤按用例展开，
        同一 run 内重复出现按最后一条计）；skipped/cancelled 不参与。
        flips 为按时间排序后通过与非通过之间的切换次数；flips>=2 记为 flaky
        （失败后又能通过，说明失败未必是业务回归）。只读统计，不改任何数据。

        契约漂移降权：翻转的失败侧带 contractHint（执行器诊断为环境契约切换，
        如链路追踪开关双契约）时，该次翻转计入 contractFlips 而不计入 flips——
        环境契约切换不是业务反复横跳，不应把用例误标 flaky。通过率与执行次数
        等原始统计不受降权影响；无降权时响应不带 contractFlips，契约保持原样。

        可选 days（钳制 1–365）：改为按时间窗聚合窗口内全部已完成执行（忽略 limit），
        响应带 windowDays 而不带 limit；窗口按 finishedAt（缺失退回 createdAt）
        与当前 UTC 时间比较，把「当下稳不稳」与更早的历史翻转分开。
        """
        store = request.app.state.store
        window = max(2, min(50, limit))
        window_days = max(1, min(365, days)) if days is not None else None
        cutoff = datetime.now(timezone.utc) - timedelta(days=window_days) if window_days is not None else None
        cases = {c['id'] for c in store.list('cases')}
        history = {}
        considered = 0
        for run in store.iter_runs(statuses=('passed', 'failed', 'error')):
            stamp = run.get('finishedAt')
            if window_days is not None and not stamp:
                stamp = run.get('createdAt')
            try:
                when = datetime.fromisoformat(stamp)
            except (TypeError, ValueError):
                continue
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            if cutoff is not None and when < cutoff:
                continue
            considered += 1
            per_run = {}
            for result in run.get('results') or []:
                entries = result.get('steps') if 'steps' in result else [result]
                for entry in entries or []:
                    case_id = entry.get('caseId')
                    status = entry.get('status')
                    if case_id in cases and status in ('passed', 'failed', 'error', 'blocked'):
                        per_run[case_id] = (status, bool(entry.get('contractHint')))
            for case_id, (status, drift) in per_run.items():
                history.setdefault(case_id, []).append((when, status, run['id'], drift))
            if cutoff is None and considered >= window:
                break
        items = {}
        for case_id, records in history.items():
            records.sort(key=lambda item: item[0])
            statuses = [status for _, status, _, _ in records]
            total = len(statuses)
            passed = statuses.count('passed')
            flips = 0
            contract_flips = 0
            for before, after in zip(records, records[1:]):
                if (before[1] == 'passed') == (after[1] == 'passed'):
                    continue
                # 失败侧带契约漂移诊断 ⇒ 环境契约切换所致翻转，降权不计入 flaky。
                drift = before[3] if before[1] != 'passed' else after[3]
                if drift:
                    contract_flips += 1
                else:
                    flips += 1
            item = {'executions': total, 'passed': passed, 'failed': total - passed,
                    'passRate': round(passed / total, 4), 'flips': flips, 'flaky': flips >= 2,
                    'recent': statuses[-10:][::-1], 'lastStatus': statuses[-1],
                    'lastRunId': records[-1][2]}
            if contract_flips:
                item['contractFlips'] = contract_flips
            items[case_id] = item
        if window_days is None:
            return {'limit': window, 'runsConsidered': considered, 'items': items}
        return {'windowDays': window_days, 'runsConsidered': considered, 'items': items}

    @application.get('/api/cases/{identifier}/assertion-suggestions')
    async def case_assertion_suggestions(identifier: str, request: Request):
        """按该用例最近一次带响应的执行生成断言建议（状态码 + 信封业务码）。

        建议取自实际响应，代表「当前行为」而非确认契约；每条带 source=run:<runId>
        来源标记，应用后仍需人工核对，再按需移除「断言待校验」标签。
        """
        store = request.app.state.store
        case = _required(store, 'cases', identifier, 404)
        latest = None
        for run in store.iter_runs(statuses=('passed', 'failed', 'error')):
            try:
                when = datetime.fromisoformat(run.get('finishedAt'))
            except (TypeError, ValueError):
                continue
            for result in run.get('results') or []:
                entries = result.get('steps') if 'steps' in result else [result]
                for entry in entries or []:
                    if entry.get('caseId') != case['id']:
                        continue
                    response = entry.get('response')
                    if not isinstance(response, dict) or 'status' not in response:
                        continue
                    if latest is None or when > latest[0]:
                        latest = (when, run, response)
        if latest is None:
            raise HTTPException(404, '该用例尚无带响应的执行记录，请先执行一次再获取断言建议。')
        _, run, response = latest
        source = 'run:{}'.format(run['id'])
        suggestions = [{'type': 'status', 'expected': response['status'], 'op': 'eq', 'source': source}]
        business_code = None
        try:
            data = json.loads(response.get('body') or '')
        except (TypeError, ValueError):
            data = None
        if isinstance(data, dict) and 'code' in data:
            business_code = data['code']
            suggestions.append({'type': 'json', 'path': 'code', 'expected': business_code, 'op': 'eq', 'source': source})
        return {'caseId': case['id'], 'runId': run['id'], 'runName': run.get('name', ''),
                'executedAt': run.get('finishedAt'), 'responseStatus': response['status'],
                'businessCode': business_code, 'suggestions': suggestions,
                'note': '建议取自最近一次执行的实际响应，代表当前行为而非确认契约；请人工核对后保存，并按需移除「断言待校验」标签。'}

    # 批量校准记录：落库持久化撤销快照（刷新后仍可一键回滚）。保留最近 20 条，
    # 只允许撤销最近一次；更早记录仅供查看。撤销逐条做冲突检测，校准后被改过的用例跳过不覆盖。
    @application.post('/api/calibration-batches')
    async def create_calibration_batch(payload: CalibrationBatchInput, request: Request):
        store = request.app.state.store
        async with request.app.state.mutation_lock:
            for item in payload.items:
                _required(store, 'cases', item.caseId, 404)
            record = {'id': uuid.uuid4().hex, 'createdAt': timestamp(),
                      'operator': _operator(request, payload.actor), 'status': 'active',
                      'items': [{'caseId': item.caseId, 'title': item.title,
                                 **({'runId': item.runId} if item.runId else {}),
                                 'before': _calibration_snapshot_data(item.before),
                                 'after': _calibration_snapshot_data(item.after)}
                                for item in payload.items]}
            store.put('calibrationBatches', record)
            for stale in _sorted_calibration_batches(store)[20:]:
                store.delete('calibrationBatches', stale['id'])
            return record

    @application.get('/api/calibration-batches')
    async def list_calibration_batches(request: Request):
        return _sorted_calibration_batches(request.app.state.store)

    @application.get('/api/calibration-batches/latest')
    async def latest_calibration_batch(request: Request):
        records = _sorted_calibration_batches(request.app.state.store)
        if not records:
            raise HTTPException(404, '暂无批量校准记录。')
        return records[0]

    @application.post('/api/calibration-batches/{identifier}/undo')
    async def undo_calibration_batch(identifier: str, request: Request):
        store = request.app.state.store
        async with request.app.state.mutation_lock:
            batch = _required(store, 'calibrationBatches', identifier, 404)
            records = _sorted_calibration_batches(store)
            if records and records[0]['id'] != identifier:
                raise HTTPException(409, '只能撤销最近一次批量校准；更早的记录仅供查看。')
            if batch.get('status') != 'active':
                raise HTTPException(409, '该批校准已撤销过，不能重复撤销。')
            restored = 0
            skipped = []
            for item in batch.get('items') or []:
                case = store.get('cases', item['caseId'])
                if case is None:
                    skipped.append({'caseId': item['caseId'], 'title': item['title'], 'reason': '用例已删除，无法恢复'})
                    continue
                if not _calibration_matches(case, item.get('after') or {}):
                    skipped.append({'caseId': item['caseId'], 'title': item['title'],
                                    'reason': '校准后已被修改，为避免覆盖他人改动已跳过'})
                    continue
                data = copy.deepcopy(case)
                data['assertions'] = copy.deepcopy((item.get('before') or {}).get('assertions') or [])
                data['tags'] = list((item.get('before') or {}).get('tags') or [])
                data['updatedAt'] = timestamp()
                store.put('cases', data)
                restored += 1
            batch['status'] = 'undone'
            batch['undoneAt'] = timestamp()
            batch['undoSummary'] = {'restored': restored, 'skipped': skipped}
            store.put('calibrationBatches', batch)
            return {'id': identifier, 'restored': restored, 'skipped': skipped, 'undoneAt': batch['undoneAt']}

    @application.post('/api/runs')
    async def create_run(payload: RunInput, request: Request):
        store = request.app.state.store
        async with request.app.state.mutation_lock:
            run = store.create_run(_snapshot_payload(store, payload))
        return _public(store, run)

    @application.get('/api/runs/{identifier}')
    async def get_run(identifier: str, request: Request):
        from backend.report import capability_summary
        store = request.app.state.store
        raw = _run(store, identifier)
        annotated = annotate_acceptance(raw)
        public = _public(store, annotated)
        public['capabilitySummary'] = capability_summary(public.get('results', []), _case_capability_index(store, raw))
        public['configurationChanges'] = _configuration_changes(store, raw)
        # 重试预检需要原快照地址：只暴露 baseUrl 最小投影，快照子树本身仍不对外。
        snapshot_env = (raw.get('snapshot') or {}).get('environment') or {}
        public['retryEnvironment'] = {'baseUrl': snapshot_env.get('baseUrl') or ''}
        return public

    @application.get('/api/runs/{identifier}/diff')
    async def run_diff(identifier: str, request: Request, against: Optional[str] = None):
        """回归差异：与最近一次更早的已完成执行（或 against 指定）按用例对比状态迁移。"""
        store = request.app.state.store
        target = _run(store, identifier)
        finished = ('passed', 'failed', 'error')
        if target.get('status') not in finished:
            raise HTTPException(409, '当前任务尚未结束或已取消，请等执行结束后再对比。')

        def stamp(run):
            try:
                return datetime.fromisoformat(run.get('createdAt') or '')
            except (TypeError, ValueError):
                return None

        if against:
            base = _run(store, against)
            if base['id'] == target['id']:
                raise HTTPException(400, '不能与自身对比，请选择另一次执行。')
            if base.get('status') not in finished:
                raise HTTPException(409, '对比基准任务尚未结束或已取消，请选择已完成的执行。')
        else:
            base = None
            target_stamp = stamp(target)
            if target_stamp is not None:
                # iter_runs 按创建时间倒序：首个早于当前任务的已完成执行即最近基线。
                for candidate in store.iter_runs(statuses=finished):
                    if candidate['id'] == target['id']:
                        continue
                    candidate_stamp = stamp(candidate)
                    if candidate_stamp is not None and candidate_stamp < target_stamp:
                        base = candidate
                        break

        def entries(run):
            # 先脱敏再取错误文本，避免密钥值进入差异条目。
            public = _public(store, run)
            found = {}
            for result in public.get('results') or []:
                steps = result.get('steps') if 'steps' in result else [result]
                for entry in steps or []:
                    # 跳过/取消不参与迁移分类；同一用例多次出现时以最后一次执行为准。
                    if entry.get('caseId') and entry.get('status') in ('passed', 'failed', 'error', 'blocked'):
                        found[entry['caseId']] = entry
            return found

        target_entries = entries(target)
        base_entries = entries(base) if base else {}
        bad = ('failed', 'error', 'blocked')

        def assertion_key(assertion):
            # 同名断言可能多条（如多个 contains），用「名称 + 期望值」配对。
            return (assertion.get('name') or '', json.dumps(assertion.get('expected'), sort_keys=True, ensure_ascii=False))

        def assertion_changes(base_entry, target_entry):
            """断言级差异：翻转 / 新增 / 移除；只比较配对用例，结果已脱敏。"""
            base_map = {assertion_key(a): a for a in (base_entry or {}).get('assertions') or []}
            target_map = {assertion_key(a): a for a in (target_entry or {}).get('assertions') or []}
            changes = []
            for key, target_assertion in target_map.items():
                base_assertion = base_map.get(key)
                target_passed = bool(target_assertion.get('passed'))
                if base_assertion is None:
                    changes.append({'kind': 'added', 'name': target_assertion.get('name'),
                                    'expected': target_assertion.get('expected'),
                                    'basePassed': None, 'targetPassed': target_passed,
                                    'message': target_assertion.get('message') or target_assertion.get('error')})
                elif bool(base_assertion.get('passed')) != target_passed:
                    changes.append({'kind': 'flipped', 'name': target_assertion.get('name'),
                                    'expected': target_assertion.get('expected'),
                                    'basePassed': bool(base_assertion.get('passed')), 'targetPassed': target_passed,
                                    'message': target_assertion.get('message') or target_assertion.get('error')})
            for key, base_assertion in base_map.items():
                if key not in target_map:
                    changes.append({'kind': 'removed', 'name': base_assertion.get('name'),
                                    'expected': base_assertion.get('expected'),
                                    'basePassed': bool(base_assertion.get('passed')), 'targetPassed': None,
                                    'message': base_assertion.get('message') or base_assertion.get('error')})
            return changes

        def describe(entry, base_status, target_status, base_entry=None):
            failure = next((a for a in entry.get('assertions') or [] if not a.get('passed')), None)
            return {'caseId': entry.get('caseId'), 'name': entry.get('name') or entry.get('caseId'),
                    'baseStatus': base_status, 'targetStatus': target_status,
                    'error': entry.get('error') or ((failure.get('error') or failure.get('message')) if failure else None),
                    'contractHint': entry.get('contractHint'),
                    'assertionChanges': assertion_changes(base_entry, entry) if base_entry is not None else []}

        newly_failed, newly_passed, still_failed, added, removed = [], [], [], [], []
        for case_id, entry in target_entries.items():
            previous = base_entries.get(case_id)
            if previous is None:
                if base is not None:
                    added.append(describe(entry, None, entry['status']))
                continue
            if previous['status'] == 'passed' and entry['status'] in bad:
                newly_failed.append(describe(entry, previous['status'], entry['status'], previous))
            elif previous['status'] in bad and entry['status'] == 'passed':
                newly_passed.append(describe(entry, previous['status'], entry['status'], previous))
            elif previous['status'] in bad and entry['status'] in bad:
                still_failed.append(describe(entry, previous['status'], entry['status'], previous))
        if base is not None:
            for case_id, entry in base_entries.items():
                if case_id not in target_entries:
                    removed.append(describe(entry, entry['status'], None))

        secrets = _known_secrets(store)

        def meta(run):
            return {'id': run['id'], 'name': _redacted_run_name(run, secrets), 'status': run.get('status'),
                    'finishedAt': run.get('finishedAt')}

        return {'target': meta(target), 'base': meta(base) if base else None,
                'newlyFailed': newly_failed, 'newlyPassed': newly_passed, 'stillFailed': still_failed,
                'added': added, 'removed': removed,
                'comparedCases': len(set(target_entries) & set(base_entries)) if base else 0,
                'note': None if base else '没有更早的已完成任务可对比。'}

    @application.post('/api/runs/{identifier}/cancel')
    async def cancel_run(identifier: str, request: Request):
        store = request.app.state.store
        run = store.cancel_run(identifier)
        if run is None:
            raise HTTPException(404, 'Run not found')
        return _public(store, run)

    @application.post('/api/runs/{identifier}/retry')
    async def retry_run(identifier: str, request: Request):
        store = request.app.state.store
        async with request.app.state.mutation_lock:
            run = store.create_run(_retry_payload(_run(store, identifier)))
        return _public(store, run)

    @application.get('/api/runs/{identifier}/report')
    async def report(identifier: str, request: Request, format: Literal['html', 'md', 'json'] = 'html'):
        from backend.report import render_report
        store = request.app.state.store
        raw = _run(store, identifier)
        run = _public(store, annotate_acceptance(raw))
        environment = store.get('environments', run.get('environmentId')) if run.get('environmentId') else None
        change = store.get('changes', run.get('changeId')) if run.get('changeId') else None
        run = dict(run, environmentName=environment['name'] if environment else None,
                   changeTitle=change['title'] if change else None)
        return Response(render_report(run, format, case_index=_case_capability_index(store, raw)), media_type={'html': 'text/html', 'md': 'text/markdown', 'json': 'application/json'}[format],
                        headers={'Content-Disposition': 'attachment; filename="run-report.{}"'.format(format)})

    @application.post('/api/quick-requests')
    async def quick_request(payload: QuickRequestInput, request: Request):
        store = request.app.state.store
        environment = _required(store, 'environments', payload.environmentId, 404)
        _validate_environment_secrets(environment)
        from backend.runner import execute_case
        request_data = payload.model_dump(exclude={'environmentId'}, exclude_none=True)
        case = {'id': 'quick-request', 'title': '快速请求', 'type': 'API', 'automation': 'http',
                'request': request_data, 'assertions': [], 'extract': []}
        result = await execute_case(case, environment)
        public = _public(store, result, secrets=_known_secrets(store))
        response = public.get('response') or {}
        return {'executionStatus': public.get('status'),
                'httpStatus': response.get('status'),
                'durationMs': public.get('durationMs', 0),
                'request': {'method': (public.get('request') or {}).get('method'),
                            'url': (public.get('request') or {}).get('url')},
                'response': {'status': response.get('status'),
                             'headers': response.get('headers') or {},
                             'body': response.get('body') or ''} if response else None,
                'assertions': public.get('assertions') or [],
                'logs': public.get('logs') or [],
                'error': public.get('error')}

    @application.post('/api/environments/bulk-update')
    async def bulk_update_environments(payload: EnvironmentBulkUpdateInput, request: Request):
        store = request.app.state.store
        actor = _operator(request, payload.actor)
        selected = set(payload.environmentIds)

        def rewrite(base_url):
            if payload.match not in (base_url or ''):
                return None
            return base_url.replace(payload.match, payload.replace)

        def validate(base_url):
            if any(character.isspace() for character in base_url or ''):
                return False
            try:
                parsed = urlsplit(base_url or '')
                parsed.port
            except ValueError:
                return False
            return (parsed.scheme in ('http', 'https') and bool(parsed.hostname)
                    and not parsed.username and not parsed.password
                    and bool(re.fullmatch(r'[A-Za-z0-9._-]+|\[?[0-9A-Fa-f:.]+\]?', parsed.hostname)))

        items, invalid = [], []
        for environment in store.list('environments'):
            if selected and environment['id'] not in selected:
                continue
            updated = rewrite(environment.get('baseUrl', ''))
            if updated is None:
                continue
            entry = {'id': environment['id'], 'name': environment.get('name') or environment['id'],
                     'from': environment.get('baseUrl', ''), 'to': updated}
            if validate(updated):
                items.append(entry)
            else:
                invalid.append(dict(entry, reason='替换后的地址不是合法的 HTTP(S) URL，已跳过'))
        warning = None
        if config.mode == 'standalone' and re.search(r'\b(?:localhost|127\.0\.0\.1)\b', payload.replace):
            warning = ('独立容器内 127.0.0.1 / localhost 指向容器自身，不能访问宿主机服务；'
                       'macOS Docker 请保留 host.docker.internal，Linux 可用 host-gateway 映射。')
        if not payload.apply:
            return {'apply': False, 'count': len(items), 'items': items, 'invalid': invalid,
                    'warning': warning, 'actor': actor}
        applied = 0
        async with request.app.state.mutation_lock:
            for entry in items:
                current = store.get('environments', entry['id'])
                if not current:
                    continue
                updated = rewrite(current.get('baseUrl', ''))
                if updated is None or not validate(updated):
                    continue
                current['baseUrl'] = updated
                log = list(current.get('changeLog') or [])
                log.append({'at': timestamp(), 'actor': actor, 'action': 'bulk-base-url',
                            'fields': ['baseUrl']})
                current['changeLog'] = log[-30:]
                store.put('environments', current)
                applied += 1
        return {'apply': True, 'count': len(items), 'applied': applied, 'items': items,
                'invalid': invalid, 'warning': warning, 'actor': actor}

    @application.post('/api/environments/{identifier}/probe')
    async def probe_environment(identifier: str, request: Request):
        """环境连通性一键测试：只读探测 baseUrl，不发送任何密钥与业务数据。

        任何 HTTP 响应（含 401/404/5xx）都说明网络可达；连接失败/超时才判不可达。
        结果摘要持久化到环境记录的 probe 字段供界面回显，不写变更日志。
        可选 body {"baseUrl": ...} 覆盖探测目标（供历史执行快照的预检对准原地址）；
        覆盖时只探测、不持久化摘要，避免把快照地址的连通状态写进环境当前记录。
        """
        store = request.app.state.store
        environment = _required(store, 'environments', identifier, 404)
        override = None
        try:
            body = await request.json()
        except ValueError:
            body = None
        if isinstance(body, dict) and 'baseUrl' in body:
            override = str(body.get('baseUrl') or '').strip()
            parts = urlsplit(override)
            if parts.scheme not in ('http', 'https') or not parts.hostname:
                raise HTTPException(422, '覆盖地址不是合法的 HTTP(S) URL：请检查协议头与主机名后重试。')
        base = override if override is not None else (environment.get('baseUrl') or '').strip()
        checked_at = timestamp()
        if not base:
            result = {'ok': False, 'status': None, 'latencyMs': None, 'at': checked_at,
                      'message': '未配置基础地址：请先编辑环境填写 baseUrl（例如 http://host.docker.internal:18080），再测试连接。'}
        elif urlsplit(base).scheme not in ('http', 'https') or not urlsplit(base).hostname:
            result = {'ok': False, 'status': None, 'latencyMs': None, 'at': checked_at,
                      'message': '基础地址不是合法的 HTTP(S) URL：请检查协议头与主机名后重试。'}
        else:
            import time

            import httpx
            started = time.monotonic()
            try:
                async with httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False) as client:
                    response = await client.get(base)
                latency = round((time.monotonic() - started) * 1000)
                result = {'ok': True, 'status': response.status_code, 'latencyMs': latency, 'at': checked_at,
                          'message': '目标可达：HTTP {}（{} ms）。任何 HTTP 响应都说明网络连通；401/404 等属业务状态码，不影响连通性判定。'.format(
                              response.status_code, latency)}
            except httpx.HTTPError as exc:
                latency = round((time.monotonic() - started) * 1000)
                hint = ''
                if config.mode == 'standalone' and re.search(r'\b(?:localhost|127\.0\.0\.1)\b', base):
                    hint = ('独立容器内 127.0.0.1 / localhost 指向容器自身，不能访问宿主机服务；'
                            'macOS Docker 请改用 host.docker.internal。')
                result = {'ok': False, 'status': None, 'latencyMs': latency, 'at': checked_at,
                          'message': '无法连通目标地址（{}）：请确认目标服务已启动、端口正确、容器网络可达。{}'.format(
                              type(exc).__name__, hint)}
        result['baseUrl'] = base
        if override is None:
            async with request.app.state.mutation_lock:
                current = store.get('environments', identifier)
                if current is not None:
                    current['probe'] = {key: result[key] for key in ('ok', 'status', 'latencyMs', 'at')}
                    store.put('environments', current)
        return result

    @application.post('/api/maintenance/cleanup')
    async def cleanup_residue(payload: CleanupInput, request: Request):
        store = request.app.state.store
        if not payload.apply:
            return plan_cleanup(store, payload.prefix)
        async with request.app.state.mutation_lock:
            return apply_plan(store, payload.prefix)

    def register_entities(kind, schema):
        async def list_entities(request: Request):
            store = request.app.state.store
            values = store.list(kind)
            # Archived systems stay retrievable by id and remain in bootstrap for
            # name resolution, but disappear from the default system list.
            if kind == 'systems' and request.query_params.get('includeArchived', '').lower() not in ('1', 'true', 'yes'):
                values = [value for value in values if not value.get('archived')]
            return _public_list(store, values, kind)

        async def get_entity(identifier: str, request: Request):
            store = request.app.state.store
            raw = _required(store, kind, identifier, 404)
            public = _public(store, raw, kind)
            if kind == 'changes':
                public['validation'] = _change_validations(store, [raw])[identifier]
            return public

        async def create_entity(payload: schema, request: Request):
            store = request.app.state.store
            data = _restore_masks(_entity_data(payload))
            actor = _operator(request, data.pop('actor', None))
            async with request.app.state.mutation_lock:
                if data.get('id') and store.get(kind, data['id']):
                    raise HTTPException(409, 'Entity ID already exists')
                data.pop('createdAt', None)
                data.pop('updatedAt', None)
                if kind == 'modules' and not data.get('domainId'):
                    data['domainId'] = _default_domain(store, data['systemId'])['id']
                _validate_references(store, kind, data)
                if kind == 'environments':
                    data.setdefault('secrets', {})
                    for key in data.pop('deleteSecretKeys', []):
                        data['secrets'].pop(key, None)
                    _validate_environment_secrets(data)
                    data['changeLog'] = _append_environment_log({}, data, actor, 'create')
                result = store.put(kind, data)
                if kind == 'systems':
                    _default_domain(store, result['id'])
            return _public(store, result, kind)

        async def update_entity(identifier: str, payload: schema, request: Request):
            store = request.app.state.store
            async with request.app.state.mutation_lock:
                existing = _required(store, kind, identifier, 404)
                if payload.id is not None and payload.id != identifier:
                    raise HTTPException(400, 'Body ID does not match URL ID')
                data = _entity_data(payload)
                actor = _operator(request, data.pop('actor', None))
                # Omission of an entire credential-bearing editor retains it. Inside
                # a supplied editor, deleting a key explicitly removes that field.
                for field in {'cases': ('request', 'browserSteps'), 'scenarios': ('steps',),
                              'environments': ('variables',)}.get(kind, ()):
                    if field not in payload.model_fields_set and field in existing:
                        data[field] = copy.deepcopy(existing[field])
                data = _restore_masks(data, existing, _redact(existing, _known_secrets(store)))
                data.update(id=identifier, createdAt=existing['createdAt'])
                if kind == 'modules' and not data.get('domainId'):
                    data['domainId'] = existing.get('domainId') or _default_domain(store, data['systemId'])['id']
                _validate_references(store, kind, data, existing)
                if kind == 'environments':
                    data['secrets'] = dict(existing.get('secrets', {}), **(data.get('secrets') or {}))
                    for key in data.pop('deleteSecretKeys', []):
                        data['secrets'].pop(key, None)
                    _validate_environment_secrets(data)
                    data['changeLog'] = _append_environment_log(existing, data, actor, 'update')
                    # 连通性摘要只对该 baseUrl 有效：地址未变则保留，变了即失效丢弃。
                    if existing.get('probe') and data.get('baseUrl') == existing.get('baseUrl'):
                        data['probe'] = existing['probe']
                result = store.put(kind, data)
            return _public(store, result, kind)

        async def delete_entity(identifier: str, request: Request):
            store = request.app.state.store
            async with request.app.state.mutation_lock:
                _required(store, kind, identifier, 404)
                if _is_used(store, kind, identifier):
                    raise HTTPException(409, 'Entity is still referenced and cannot be deleted')
                store.delete(kind, identifier)
            return {'ok': True}

        async def clone_entity(identifier: str, request: Request):
            store = request.app.state.store
            async with request.app.state.mutation_lock:
                source = _required(store, kind, identifier, 404)
                actor = _operator(request)
                data = copy.deepcopy(source)
                data.pop('id', None)
                data.pop('createdAt', None)
                data.pop('updatedAt', None)
                if kind == 'cases':
                    data['title'] = _copy_label(store, kind, source.get('title'), 'title')
                else:
                    data['name'] = _copy_label(store, kind, source.get('name'), 'name')
                if kind == 'environments':
                    # Credential values are never duplicated: the copy keeps the
                    # address and plain variables, but starts without stored secrets.
                    data['secrets'] = {}
                    data.pop('secretKeys', None)
                    data['changeLog'] = _append_environment_log({}, data, actor, 'clone')
                _validate_references(store, kind, data)
                result = store.put(kind, data)
            return _public(store, result, kind)

        path = '/api/' + kind
        application.add_api_route(path, list_entities, methods=['GET'], name='list_' + kind)
        application.add_api_route(path, create_entity, methods=['POST'], name='create_' + kind)
        application.add_api_route(path + '/{identifier}', get_entity, methods=['GET'], name='get_' + kind)
        application.add_api_route(path + '/{identifier}', update_entity, methods=['PUT'], name='update_' + kind)
        application.add_api_route(path + '/{identifier}', delete_entity, methods=['DELETE'], name='delete_' + kind)
        if kind in ('cases', 'scenarios', 'environments'):
            application.add_api_route(path + '/{identifier}/clone', clone_entity, methods=['POST'], name='clone_' + kind)

    for kind, schema in ENTITY_SCHEMAS.items():
        register_entities(kind, schema)

    examples = ROOT / 'examples'
    if examples.is_dir():
        application.mount('/examples', StaticFiles(directory=str(examples)), name='examples')

    @application.get('/{path:path}')
    async def frontend(path: str):
        if path == 'api' or path.startswith('api/') or path == 'examples' or path.startswith('examples/'):
            raise HTTPException(404, 'Not found')
        dist = (ROOT / 'web' / 'dist').resolve()
        candidate = (dist / path).resolve()
        if not candidate.is_relative_to(dist):
            raise HTTPException(404, 'Not found')
        if candidate.is_file():
            return FileResponse(candidate)
        index = dist / 'index.html'
        if index.is_file():
            return FileResponse(index)
        raise HTTPException(404, 'Frontend build is not available')

    return application


app = create_app()
