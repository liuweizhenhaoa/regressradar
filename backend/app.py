"""FastAPI application boundary: validation, provider hooks, snapshots and safe serialization."""
import asyncio
import copy
import hashlib
import json
import time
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
from backend.assertion_suggest import build_suggestions, collect_responses, load_declared_schema, parse_body
from backend.acceptance import annotate as annotate_acceptance, is_skeleton
from backend.config import Config
from backend.enterprise import EnterpriseAdapter
from backend.gitdiff import GitDiffError, read_diff
from backend.openapi import (OpenApiError, PENDING_TAG, VARIANT_LABELS, build_plan,
                             fetch_document, parse_document)
from backend.postman import prepare_import
from backend.report import is_scope_metadata
from backend.case_import import CaseImportError, parse_cases
from backend.schemas import (AnalyzeInput, CalibrationBatchInput, CaseDraftFromFailureInput, CaseImportInput, CaseInput, CiGateInput, CleanupInput, DefectChannelInput, DefectCreateInput, ENTITY_SCHEMAS,
                             EnvironmentBulkUpdateInput, EnvironmentInput, GitDiffInput, OpenApiImportInput,
                             PostmanImportInput, PruneInput, QuickRequestInput, RunInput, ScenarioInput,
                             QuarantineInput, RetryRunInput, ReportSubscriptionInput, SECRET_REFERENCE, SettingsInput,
                             SmtpSettingsInput, SuiteRunInput, SystemInput, TrafficDraftInput, sensitive_browser_step)
from backend.examples import apply_demo_project, create_demo_order, delete_demo_order, demo_async_order, demo_order
from backend.maintenance import apply_plan, build_plan as plan_cleanup
from backend.store import Store, timestamp
from backend.version import RELEASE, VERSION

ROOT = Path(__file__).resolve().parent.parent
SENSITIVE_KEY = re.compile(r'^(?!(?:secretKeys|hasKey)$).*(?:token|secret|password|passwd|api[-_]?key|authorization|cookie|credential|^auth$).*$', re.I)
DEFAULT_AI = {'enabled': False, 'baseUrl': '', 'model': '', 'apiKey': ''}


MASK = '[REDACTED]'
IDENTIFIER_FIELDS = {'id', 'systemId', 'domainId', 'moduleId', 'collectionId', 'itemId', 'caseId', 'scenarioId',
                     'changeId', 'environmentId', 'suiteId', 'probeId', 'caseIds', 'scenarioIds', 'dependencies', 'modules',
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


RUN_SUMMARY_FIELDS = ('id', 'name', 'status', 'environmentId', 'changeId', 'suiteId', 'probeId', 'batchNo', 'createdAt',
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
        # 套件来源 suiteId / 探测来源 probeId 只在执行确由对应入口发起时出现，普通执行摘要字段集合保持不变。
        summary = {key: annotated.get(key) for key in RUN_SUMMARY_FIELDS
                   if key not in ('suiteId', 'probeId') or annotated.get(key) is not None}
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
    if kind == 'suites':
        if data.get('systemId'):
            _required(store, 'systems', data['systemId'])
        if data.get('environmentId'):
            _required(store, 'environments', data['environmentId'])
        for case_id in data['caseIds']:
            case = _required(store, 'cases', case_id)
            if data.get('systemId') and case.get('systemId') != data['systemId']:
                raise HTTPException(400, '套件里的用例必须属于所选系统')
        for scenario_id in data['scenarioIds']:
            scenario = _required(store, 'scenarios', scenario_id)
            if data.get('systemId') and scenario.get('systemId') and scenario['systemId'] != data['systemId']:
                raise HTTPException(400, '套件里的回归场景必须属于所选系统')
        selection = data.get('selection') or {}
        if selection.get('enabled'):
            for module_id in selection.get('moduleIds') or []:
                module = _required(store, 'modules', module_id)
                if data.get('systemId') and module.get('systemId') != data['systemId']:
                    raise HTTPException(400, '动态筛选的能力模块必须属于所选系统')
            from backend.suites import resolve_selection
            if not data['caseIds'] and not data['scenarioIds'] and not resolve_selection(store.list('cases'), data):
                raise HTTPException(400, '动态筛选当前没有命中任何用例：请调整标签、责任人、优先级或能力模块条件。')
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
        _validate_datasets(data.get('datasets') or [])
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
    if kind == 'flakyProbes':
        from backend.gaps import case_executable
        case = _required(store, 'cases', data['caseId'])
        environment = _required(store, 'environments', data['environmentId'])
        if not case_executable(case):
            raise HTTPException(400, '该用例不可自动执行（手工 / 待校准骨架），无法复跑探测。')
        if environment.get('systemId') and case.get('systemId') and environment['systemId'] != case['systemId']:
            raise HTTPException(400, '所选环境归属其他系统，与探测用例不匹配：请改用对应系统的环境或共享环境。')


DATASET_COLUMN = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')


def _validate_datasets(rows):
    """数据驱动入参校验：每组至少一列，列名必须是合法变量名。"""
    seen = set()
    for index, row in enumerate(rows):
        values = row.get('values') or {}
        if not values:
            raise HTTPException(400, '数据集第 %d 组至少需要一列取值（列名即变量名，如 orderId=1001）。' % (index + 1))
        for key in values:
            if not DATASET_COLUMN.fullmatch(str(key)):
                raise HTTPException(400, '数据集列名「%s」只能使用字母、数字和下划线，且以字母或下划线开头。' % key)
        labels = tuple(sorted(values.items()))
        if labels in seen:
            raise HTTPException(400, '数据集第 %d 组与前面的组取值完全相同，请删除重复组。' % (index + 1))
        seen.add(labels)


def _is_used(store, kind, identifier):
    if kind == 'systems':
        return (any(x.get('systemId') == identifier for child in ('domains', 'modules', 'cases', 'scenarios', 'suites') for x in store.list(child))
                or any(identifier in x.get('dependencies', []) for x in store.list('systems')))
    if kind == 'domains':
        return any(m.get('domainId') == identifier for m in store.list('modules'))
    if kind == 'modules':
        if any(x.get('moduleId') == identifier for x in store.list('cases')):
            return True
        if any(identifier in x.get('modules', []) for x in store.list('changes')):
            return True
        if any(identifier in x.get('dependencies', []) for x in store.list('modules')):
            return True
        # 动态筛选集按能力模块圈定用例：被引用中的筛选规则同样保护模块不被删除。
        if any(identifier in ((suite.get('selection') or {}).get('moduleIds') or [])
               for suite in store.list('suites') if (suite.get('selection') or {}).get('enabled')):
            return True
    if kind == 'cases' and any(step['caseId'] == identifier for scenario in store.list('scenarios') for step in scenario['steps']):
        return True
    if kind == 'cases' and any(identifier in suite.get('caseIds', []) for suite in store.list('suites')):
        return True
    if kind == 'cases' and any(probe.get('caseId') == identifier for probe in store.list('flakyProbes')):
        return True
    if kind == 'environments' and any(probe.get('environmentId') == identifier for probe in store.list('flakyProbes')):
        return True
    if kind == 'scenarios' and any(identifier in suite.get('scenarioIds', []) for suite in store.list('suites')):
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


def build_suite_run(store, suite, overrides=None, batch_no=None):
    """为套件创建一次执行（含不可变快照）：手动执行与定时巡检共用同一路径。

    快照里只保存当前仍存在的用例/场景；已被删除的引用会被跳过，全空时报错。
    动态筛选集（selection）在每次执行时实时解析成命中用例并入快照，固定勾选
    与筛选命中取并集去重；历史执行仍是不可变快照，规则变化不影响已落库的执行。
    """
    from backend.suites import PURPOSE_LABELS, resolve_selection
    overrides = overrides or {}
    environment_id = overrides.get('environmentId') or suite.get('environmentId')
    if not environment_id:
        raise HTTPException(400, '套件「%s」尚未绑定执行环境，请先在套件设置里选择环境。' % suite.get('name', ''))
    fixed_ids = [case_id for case_id in suite.get('caseIds', []) if store.get('cases', case_id)]
    selected_ids = resolve_selection(store.list('cases'), suite)
    case_ids = list(dict.fromkeys(fixed_ids + selected_ids))
    scenario_ids = [scenario_id for scenario_id in suite.get('scenarioIds', []) if store.get('scenarios', scenario_id)]
    if not case_ids and not scenario_ids:
        raise HTTPException(400, '套件「%s」里的用例或场景已被删除，或动态筛选未命中任何用例，请重新维护套件后再执行。' % suite.get('name', ''))
    label = PURPOSE_LABELS.get(suite.get('purpose', 'smoke'), '套件')
    payload = RunInput(
        name=overrides.get('name') or ('%s · %s' % (label, suite.get('name', ''))),
        environmentId=environment_id,
        caseIds=case_ids, scenarioIds=scenario_ids,
        parallel=overrides.get('parallel') if overrides.get('parallel') is not None else suite.get('parallel', 2),
        retries=overrides.get('retries') if overrides.get('retries') is not None else suite.get('retries', 0),
        failFast=overrides.get('failFast') if overrides.get('failFast') is not None else suite.get('failFast', False),
        batchNo=overrides.get('batchNo') or batch_no,
        suiteId=suite.get('id'),
    )
    return store.create_run(_snapshot_payload(store, payload))


def _resolve_schema_assertions(store, cases):
    """契约断言解析：docId + operationKey 指向 OpenAPI 导入存档的成功响应 schema，
    在快照时内嵌为 assertion['schema']，保证快照不可变且重跑行为一致。

    只给 operationKey 不给 docId 时在全部文档中找唯一匹配，多文档命中同名接口
    或找不到都报 400，绝不静默放行。
    """
    docs_cache = {}
    for case in cases:
        for assertion in case.get('assertions') or []:
            if assertion.get('type') != 'schema' or isinstance(assertion.get('schema'), dict):
                continue
            doc_id, key = assertion.get('docId'), assertion.get('operationKey')
            if doc_id:
                if doc_id not in docs_cache:
                    docs_cache[doc_id] = store.get('openapiDocs', doc_id) or {}
                doc = docs_cache[doc_id]
                if not doc:
                    raise HTTPException(400, '契约断言引用的 OpenAPI 文档不存在或已删除（docId=%s），请重新选择接口。' % doc_id)
                matches = [item for item in doc.get('schemas') or []
                           if '%s %s' % (item.get('method'), item.get('path')) == (key or '')]
                if not matches:
                    raise HTTPException(400, '文档「%s」中没有接口 %s 的成功响应 schema，请重新选择接口。' % (doc.get('name', doc_id), key or ''))
            else:
                matches = []
                for doc in store.list('openapiDocs'):
                    for item in doc.get('schemas') or []:
                        if '%s %s' % (item.get('method'), item.get('path')) == (key or ''):
                            matches.append((doc.get('name', doc['id']), item['schema']))
                if len(matches) != 1:
                    if not matches:
                        raise HTTPException(400, '契约断言未找到接口 %s 的响应 schema：请提供内嵌 schema，或填写已导入文档的 docId 与 operationKey。' % (key or ''))
                    raise HTTPException(400, '接口 %s 在 %d 个文档中都有 schema，请指定 docId 消除歧义。' % (key, len(matches)))
            assertion['schema'] = copy.deepcopy(matches[0][1] if isinstance(matches[0], tuple) else matches[0]['schema'])


def _snapshot_payload(store, payload):
    data = payload.model_dump()
    if data.get('changeId'):
        _required(store, 'changes', data['changeId'])
    if data.get('suiteId'):
        _required(store, 'suites', data['suiteId'])
    if data.get('probeId'):
        _required(store, 'flakyProbes', data['probeId'])
    environment = _required(store, 'environments', data['environmentId'])
    _validate_environment_secrets(environment)
    data['caseIds'] = list(dict.fromkeys(data['caseIds']))
    data['scenarioIds'] = list(dict.fromkeys(data['scenarioIds']))
    scenarios = [_required(store, 'scenarios', identifier) for identifier in data['scenarioIds']]
    ids = list(dict.fromkeys(data['caseIds'] + [step['caseId'] for scenario in scenarios for step in scenario['steps']]))
    if not ids:
        raise HTTPException(400, 'Select at least one case or a nonempty scenario')
    cases = [copy.deepcopy(_required(store, 'cases', identifier)) for identifier in ids]
    _resolve_schema_assertions(store, cases)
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


def _retry_payload(run, result_ids=None):
    if run.get('status') in ('queued', 'running'):
        raise HTTPException(409, 'Wait for the run to finish before retrying')
    snapshot = copy.deepcopy(run.get('snapshot'))
    if not snapshot:
        raise HTTPException(409, 'The original run snapshot is unavailable')
    if result_ids is not None:
        # 失败归因的批量重跑：只重跑指定结果（须是本次执行里 failed/error 的条目）。
        wanted = list(dict.fromkeys(result_ids or []))
        rerunnable = {result['id']: result for result in run.get('results', [])
                      if result.get('status') in ('failed', 'error')}
        unknown = [identifier for identifier in wanted if identifier not in rerunnable]
        if unknown:
            raise HTTPException(400, '选择的结果不存在或不是失败项，无法重跑：%s；请刷新归因结果后再试。' % '、'.join(unknown[:3]))
        if not wanted:
            raise HTTPException(400, '请至少选择一个失败事件或失败结果再重跑。')
        failed_cases = {rerunnable[identifier].get('caseId') for identifier in wanted if rerunnable[identifier].get('caseId')}
        failed_scenarios = {rerunnable[identifier].get('scenarioId') for identifier in wanted if rerunnable[identifier].get('scenarioId')}
    else:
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
            '只有 JSON 断言支持 ne（不等于）比较及 exists/type/in/gte/lte/matches 操作符；数据库断言同样支持。',
            'exists 断言的 expected 必须是 true 或 false。',
            'type 断言的 expected 必须是 string / integer / number / boolean / array / object / null 之一。',
            'in 断言的 expected 必须是 1-50 个取值的数组（枚举集合）。',
            'gte 断言的 expected 必须是数字（边界值）。',
            'lte 断言的 expected 必须是数字（边界值）。',
            'matches 断言的 expected 必须是有效的正则表达式字符串（1-500 字符）。',
            '耗时断言的 expected 必须是 [最小毫秒, 最大毫秒] 且最小值不大于最大值。',
            '轮询断言必须配置 poll（maxSeconds 最长等待秒数与 intervalSeconds 轮询间隔秒数）。',
            '轮询断言必须包含 1-20 条子断言（在 poll.assertions 里）。',
            '轮询断言不支持嵌套轮询断言。',
            '轮询断言的子断言暂不支持契约断言，请使用状态码 / JSON / 包含文本断言。',
            '轮询断言本身不带 expected；期望值写在子断言里。',
            '轮询断言的子断言缺少 expected 期望值。',
            '契约断言需要内嵌 schema（JSON Schema 对象），或同时提供 docId 与 operationKey 指向已导入的 OpenAPI 接口。',
            '契约断言 schema 无效：本执行器只支持 type / required / properties / items / enum / minimum / maximum / '
            'minLength / maxLength / minItems / maxItems / pattern / additionalProperties=false 等核心子集，请检查关键字拼写与嵌套层次。',
            '契约断言不带 expected；约束写在 schema 里。',
            '前置造数 / 后置清理仅支持 HTTP 执行方式。',
            '轮询断言（eventually）仅支持 HTTP 执行方式。',
            '数据库断言（sql）仅支持 HTTP 执行方式。',
            '数据库断言缺少 SELECT 查询语句。',
            '数据库断言的 SQL 不能超过 2000 字符。',
            '数据库断言不允许 SQL 注释，请直接写单条 SELECT 语句。',
            '数据库断言只允许单条 SELECT 语句，不能带分号或多语句。',
            '数据库断言只允许只读 SELECT（或 WITH ... SELECT）查询。',
            '数据库断言包含不允许的关键字，仅支持只读 SELECT 查询。',
            '数据库断言需要配置连接名（如 demo，对应环境密钥 db.demo；只允许字母、数字、下划线或连字符，最多 60 字符）。',
            '请提供 changedFiles（变更文件列表），或同时提供 repoPath 与 baseRef 由服务端读取 git diff。',
            '套件至少需要选择一条用例或一个回归场景。',
            '套件至少需要选择一条用例、一个回归场景，或开启带条件的动态筛选。',
            '动态筛选已开启但未设置任何条件：请至少填写标签、责任人、优先级或能力模块之一。',
            '请提供录制内容：text（JSON 文本）或 records（请求/响应数组）。',
            '推送地址格式无效，必须是 http:// 或 https:// 开头的 URL。',
            '推送地址必须是 http:// 或 https:// 开头的 URL，且不能内嵌账号密码。',
            '推送地址不能带查询串或片段，请只填到接收推送的接口路径。',
            '邮件地址格式无效，请填写收件人邮箱（如 qa@example.com）。',
            '推送方式仅支持 webhook 或 email。',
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

    @application.get('/api/demo/orders/{order_id}')
    async def demo_order_detail(order_id: str):
        """内置演示接口：给示例项目提供无需外部依赖的真实执行目标。"""
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,40}', order_id):
            raise HTTPException(400, '订单号只能包含字母、数字、下划线或短横线。')
        status, body = demo_order(order_id)
        return JSONResponse(status_code=status, content=body)

    @application.post('/api/demo/orders')
    async def demo_order_create(request: Request):
        try:
            payload = await request.json()
        except Exception:  # noqa: BLE001 - 非 JSON 请求体按空对象处理，由演示校验返回 400
            payload = None
        status, body = create_demo_order(payload)
        return JSONResponse(status_code=status, content=body)

    @application.delete('/api/demo/orders/{order_id}')
    async def demo_order_delete(order_id: str):
        """内置演示接口：删除订单回执（无状态），供前置造数 / 后置清理用例闭环。"""
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,40}', order_id):
            raise HTTPException(400, '订单号只能包含字母、数字、下划线或短横线。')
        status, body = delete_demo_order(order_id)
        return JSONResponse(status_code=status, content=body)

    @application.get('/api/demo/orders-async/{order_id}')
    async def demo_async_order_detail(order_id: str):
        """内置演示异步接口：创建后数秒才到达终态，供轮询断言（eventually）验证。"""
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,40}', order_id):
            raise HTTPException(400, '订单号只能包含字母、数字、下划线或短横线。')
        status, body = demo_async_order(order_id)
        return JSONResponse(status_code=status, content=body)

    @application.post('/api/examples/demo')
    async def load_demo_example(request: Request):
        """一键载入示例项目（商城订单）：系统/域/能力/环境/用例/场景/套件。"""
        store = request.app.state.store
        base_url = 'http://127.0.0.1:%d' % config.port
        async with request.app.state.mutation_lock:
            try:
                return apply_demo_project(store, base_url, config.data_dir)
            except ValueError as error:
                raise HTTPException(409, str(error))

    @application.get('/api/version')
    async def version():
        return {'version': VERSION, 'release': RELEASE, 'mode': config.mode}

    @application.get('/api/selfcheck')
    async def selfcheck(request: Request):
        """自监控：数据库读写、执行队列、定时巡检到期与执行器状态的一屏摘要（只读）。"""
        from backend.suites import patrol_status
        store = request.app.state.store
        now = datetime.now(timezone.utc)
        counts = store.job_counts()
        suites = store.list('suites')
        enabled = [suite for suite in suites if patrol_status(suite, now)['enabled']]
        due = [suite.get('name', suite.get('id')) for suite in enabled if patrol_status(suite, now)['due']]
        queued = counts.get('queued', 0)
        running = counts.get('running', 0)
        completed = sum(counts.get(status, 0) for status in ('passed', 'failed', 'error', 'cancelled'))
        warnings = []
        if queued and not config.run_worker:
            warnings.append('队列里有 %d 个待执行任务，但当前进程未启用执行器（RADAR_WORKER=0），任务不会自动开始。' % queued)
        if due:
            warnings.append('有 %d 个定时巡检套件已到期，等待执行器下一轮扫描触发：%s。' % (len(due), '、'.join(due[:3])))
        return {
            'status': 'ok',
            'checkedAt': now.isoformat(),
            'version': {'version': VERSION, 'release': RELEASE},
            'mode': config.mode,
            'worker': config.run_worker,
            'database': {'kind': config.database_kind, 'ok': True},
            'queue': {'queued': queued, 'running': running, 'completed': completed, 'total': sum(counts.values())},
            'patrol': {'suites': len(suites), 'enabled': len(enabled), 'due': len(due), 'dueNames': due[:5]},
            'warnings': warnings,
        }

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
                                      'operationCount': plan['operationCount'], 'schemas': plan.get('schemas', []),
                                      'operations': plan.get('operations', []),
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

    @application.post('/api/ci/gate')
    async def ci_gate(payload: CiGateInput, request: Request):
        """门禁：scope=change 按 git 变更匹配受影响用例（PR 合并门禁）；
        scope=release 发布前全量卡点（G6-4），跑全部在用系统可执行用例。两者共用执行与判定路径。"""
        from backend.gate import changed_files, pick_environment, plan_gate, plan_release_gate
        store = request.app.state.store
        systems = store.list('systems')
        modules = store.list('modules')
        cases = store.list('cases')
        if payload.scope == 'release':
            if payload.systemId:
                _required(store, 'systems', payload.systemId)
            plan = plan_release_gate(cases, systems, payload.systemId)
            plan.update({'changedFiles': [], 'matchedModules': [], 'dependentModules': [], 'moduleIds': []})
            system_name = next((s.get('name') or payload.systemId for s in systems if s['id'] == payload.systemId), '') if payload.systemId else ''
            diff = {'repoPath': None, 'fileCount': 0,
                    'range': '发布全量 · %s' % system_name if system_name else '发布全量 · 全部在用系统'}
        else:
            if payload.changedFiles is not None:
                # 调用方（CLI / CI runner）已在本地算好变更文件：服务端无需 git，也不访问仓库。
                cleaned = []
                for file in payload.changedFiles:
                    value = file.strip().replace('\\', '/')
                    while value.startswith('./'):
                        value = value[2:]
                    if value:
                        cleaned.append(value)
                files = sorted(set(cleaned))
                diff = {'repoPath': payload.repoPath or None, 'fileCount': len(files),
                        'range': (('%s...%s' % (payload.baseRef, payload.headRef or '工作区')) if payload.baseRef
                                  else '调用方提供的变更文件')}
            else:
                try:
                    diff = await asyncio.to_thread(read_diff, payload.repoPath, payload.baseRef, payload.headRef)
                except GitDiffError as error:
                    raise HTTPException(400, str(error)) from None
                files = changed_files(diff.get('diff', ''))
            plan = plan_gate(files, modules, cases, systems)
        base = {
            'scope': payload.scope,
            'repoPath': diff.get('repoPath'), 'range': diff.get('range'),
            'changedFiles': plan['changedFiles'], 'fileCount': diff.get('fileCount', 0),
            'matchedModules': plan['matchedModules'], 'dependentModules': plan['dependentModules'],
            'caseCount': len(plan['caseIds']), 'caseIds': plan['caseIds'],
            'quarantinedCount': len(plan['quarantinedCaseIds']),
            'quarantinedCaseIds': plan['quarantinedCaseIds'],
            'run': None, 'gateId': None,
        }
        quarantine_note = ''
        if plan['quarantinedCaseIds']:
            names = [next((c.get('title') or c['id'] for c in cases if c['id'] == q), q)
                     for q in plan['quarantinedCaseIds'][:3]]
            quarantine_note = ('另有 %d 条已隔离（flaky）用例未纳入本次门禁：%s%s。'
                               % (len(plan['quarantinedCaseIds']), '、'.join(names),
                                  ' 等' if len(plan['quarantinedCaseIds']) > 3 else ''))
        if not plan['caseIds']:
            if plan['quarantinedCaseIds']:
                return {**base, 'decision': 'pass', 'reason': 'quarantined-only',
                        'message': ('受影响的 %d 条用例均已隔离（flaky），未执行即放行；建议先解除隔离或复跑确认后再合并。'
                                    % len(plan['quarantinedCaseIds'])),
                        'environmentId': None}
            if payload.scope == 'release':
                reason, message = 'no-executable-cases', '范围内没有可自动执行的用例，发布卡点未执行即放行；请先补齐自动化用例再依赖该卡点。'
            else:
                reason = 'no-affected-cases' if plan['changedFiles'] else 'no-changes'
                message = ('变更文件未匹配到任何可自动执行的用例，门禁放行。' if plan['changedFiles']
                           else '变更范围内没有文件改动，门禁放行。')
            return {**base, 'decision': 'pass', 'reason': reason, 'message': message, 'environmentId': None}
        environment_id = payload.environmentId
        if environment_id:
            _required(store, 'environments', environment_id)
        else:
            environment_id, candidates = pick_environment(plan['caseIds'], cases, store.list('environments'))
            if environment_id is None:
                if not candidates:
                    raise HTTPException(400, '受影响用例没有匹配的环境，请用 environmentId 指定执行环境。')
                names = '、'.join(str(item.get('name') or item['id']) for item in candidates[:5])
                raise HTTPException(400, '受影响用例匹配到多个环境（%s%s），请用 environmentId 指定。'
                                    % (names, ' 等' if len(candidates) > 5 else ''))
        if payload.dryRun:
            return {**base, 'decision': 'planned', 'reason': 'dry-run', 'environmentId': environment_id,
                    'message': ('演练模式：未创建执行，仅返回受影响范围与将使用的环境。' + quarantine_note)}
        stamp = datetime.now(timezone.utc)
        default_name = ('发布卡点 · 全量回归' if payload.scope == 'release'
                        else 'PR 门禁 · %s...%s' % (payload.baseRef, payload.headRef or '工作区'))
        run_input = RunInput(
            name=(payload.name or default_name)[:500],
            environmentId=environment_id, caseIds=plan['caseIds'], parallel=payload.parallel,
            retries=payload.retries, failFast=payload.failFast,
            batchNo=payload.batchNo or (('REL-' if payload.scope == 'release' else 'CI-') + stamp.strftime('%Y%m%d-%H%M%S')))
        async with request.app.state.mutation_lock:
            run = store.create_run(_snapshot_payload(store, run_input))
        run_id = run['id']
        decision, reason, message = 'pending', 'not-waited', '已创建执行但未等待结果；请用 runId 查询，或调大 waitSeconds 重新发起。'
        if payload.waitSeconds > 0:
            deadline = time.monotonic() + payload.waitSeconds
            while True:
                current = _run(store, run_id)
                if current.get('status') in ('passed', 'failed', 'error', 'cancelled'):
                    break
                if time.monotonic() >= deadline:
                    break
                await asyncio.sleep(0.5)
            final = _run(store, run_id)
            status = final.get('status')
            subject = '全量用例' if payload.scope == 'release' else '受影响用例'
            if status == 'passed':
                decision, reason, message = 'pass', status, '%s全部通过，门禁放行。' % subject
            elif status in ('failed', 'error', 'cancelled'):
                decision, reason, message = 'fail', status, '%s未全部通过，门禁拦截；请查看执行详情定位失败用例。' % subject
            else:
                decision, reason, message = 'timeout', 'still-running', '等待执行结束超时，任务仍在后台运行；可用 runId 继续查询结果。'
        final = _run(store, run_id)
        status = final.get('status')
        message = message + (quarantine_note if decision == 'pass' else '')
        record = {'id': uuid.uuid4().hex, 'createdAt': timestamp(), 'scope': payload.scope,
                  'repoPath': diff.get('repoPath'),
                  'range': diff.get('range'), 'baseRef': payload.baseRef, 'headRef': payload.headRef,
                  'changedFiles': plan['changedFiles'], 'matchedModules': plan['matchedModules'],
                  'dependentModules': plan['dependentModules'], 'caseIds': plan['caseIds'],
                  'quarantinedCaseIds': plan['quarantinedCaseIds'],
                  'environmentId': environment_id, 'runId': run_id, 'batchNo': run.get('batchNo'),
                  'decision': decision, 'reason': reason, 'message': message,
                  'runStatus': status, 'finishedAt': final.get('finishedAt'),
                  'stats': final.get('stats') or {}}
        async with request.app.state.mutation_lock:
            saved = store.put('ciGates', record)
        public = _public(store, annotate_acceptance(final))
        return {
            **base, 'gateId': saved['id'], 'environmentId': environment_id,
            'decision': decision, 'reason': reason, 'message': message,
            'run': {'id': public['id'], 'name': public.get('name'), 'status': public.get('status'),
                    'batchNo': public.get('batchNo'), 'finishedAt': public.get('finishedAt'),
                    'stats': public.get('stats') or {},
                    'acceptanceStats': public.get('acceptanceStats')},
        }

    @application.get('/api/ci/gates')
    async def ci_gates(request: Request, limit: int = Query(20, ge=1, le=100)):
        store = request.app.state.store
        records = store.list('ciGates')
        records.sort(key=lambda item: str(item.get('createdAt') or ''), reverse=True)
        return {'limit': limit, 'total': len(records), 'items': records[:limit]}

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

    @application.get('/api/coverage/scenarios')
    async def coverage_scenarios(request: Request, days: int = Query(7, ge=1, le=90),
                                 systemId: Optional[str] = None, environmentId: Optional[str] = None):
        """场景 / 流程覆盖（G5-1，含 G5-5 步骤级汇总）：窗口内场景执行结论与每步通过情况。"""
        from backend.scenario_coverage import scenario_coverage, scenario_coverage_summary
        store = request.app.state.store
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        scenarios = store.list('scenarios')
        if systemId:
            scenarios = [s for s in scenarios if s.get('systemId') == systemId]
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
                window.append(run)
        stats = scenario_coverage(scenarios, window, store.list('cases'))
        return {'days': days, 'systemId': systemId, 'environmentId': environmentId,
                'since': cutoff.isoformat(), 'runCount': len(window),
                'summary': scenario_coverage_summary(stats), 'scenarios': stats}

    @application.get('/api/coverage/requirements')
    async def coverage_requirements(request: Request, systemId: Optional[str] = None,
                                    q: Optional[str] = None):
        """需求 / 单据覆盖矩阵：按用例 requirementKey 汇总最近执行状态与覆盖缺口。"""
        store = request.app.state.store
        cases = store.list('cases')
        if systemId:
            cases = [case for case in cases if case.get('systemId') == systemId]
        last = _case_last_status(store)
        groups = {}
        unassigned = 0
        for case in cases:
            key = (case.get('requirementKey') or '').strip()
            if not key:
                unassigned += 1
                continue
            if q and q.lower() not in key.lower():
                continue
            status = last.get(case['id'], {}).get('status')
            group = groups.setdefault(key, {'requirementKey': key, 'caseCount': 0, 'passed': 0,
                                            'failed': 0, 'blocked': 0, 'unexecuted': 0,
                                            'coverageRate': 0, 'cases': []})
            group['caseCount'] += 1
            if status in ('passed', 'failed', 'error', 'blocked'):
                group['failed' if status == 'error' else status] += 1
            else:
                group['unexecuted'] += 1
            group['cases'].append({'caseId': case['id'], 'title': case.get('title', ''),
                                   'priority': case.get('priority') or 'P1',
                                   'status': status or 'unexecuted',
                                   'lastRunAt': last.get(case['id'], {}).get('at')})
        items = sorted(groups.values(), key=lambda group: (-group['failed'], -group['unexecuted'], group['requirementKey']))
        for group in items:
            group['coverageRate'] = round((group['caseCount'] - group['unexecuted']) / group['caseCount'], 4)
            group['cases'].sort(key=lambda item: (item['status'] == 'passed', item['priority'], item['title']))
        return {'total': len(items), 'unassignedCount': unassigned, 'items': items,
                'systemId': systemId, 'q': q or ''}

    def _case_last_status(store):
        """每个用例最近一次已结束执行的状态与时间（含阻塞），供接口覆盖缺口判定。"""
        latest = {}
        found = {}
        for run in store.iter_runs(statuses=('passed', 'failed', 'error')):
            try:
                when = datetime.fromisoformat(run.get('finishedAt'))
            except (TypeError, ValueError):
                continue
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            for result in run.get('results') or []:
                entries = result.get('steps') if 'steps' in result else [result]
                for entry in entries or []:
                    case_id = entry.get('caseId')
                    status = entry.get('status')
                    if not case_id or status not in ('passed', 'failed', 'error', 'blocked'):
                        continue
                    if case_id not in latest or when >= latest[case_id]:
                        latest[case_id] = when
                        found[case_id] = {'status': status, 'at': run.get('finishedAt')}
        return found

    @application.get('/api/coverage/gaps')
    async def coverage_gaps(request: Request, systemId: Optional[str] = None):
        """接口覆盖率缺口：OpenAPI 声明的接口 + 系统现有用例路径对照，列出无用例/仅骨架/未执行/最近未通过。"""
        from backend.gaps import build_gaps
        store = request.app.state.store
        systems = store.list('systems')
        modules = store.list('modules')
        cases = store.list('cases')
        docs = store.list('openapiDocs')
        if systemId:
            systems = [system for system in systems if system['id'] == systemId]
            modules = [module for module in modules if module.get('systemId') == systemId]
            cases = [case for case in cases if case.get('systemId') == systemId]
            docs = [doc for doc in docs if systemId in (doc.get('systemIds') or [])]
        payload = build_gaps(docs, cases, systems, modules, _case_last_status(store))
        return {'generatedAt': timestamp(), **payload}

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

        重试通过口径打通：结果 flaky=True（本次执行内失败后重试通过，worker 标记）
        计为 retryPasses，同样是不稳定信号——flaky = flips>=2 或 retryPasses>0。
        跨执行翻转看不见「一次执行内先败后过」，两套口径在此统一进稳定性摘要；
        无重试通过时响应不带 retryPasses，契约保持原样。

        可选 days（钳制 1–365）：改为按时间窗聚合窗口内全部已完成执行（忽略 limit），
        响应带 windowDays 而不带 limit；窗口按 finishedAt（缺失退回 createdAt）
        与当前 UTC 时间比较，把「当下稳不稳」与更早的历史翻转分开。
        """
        store = request.app.state.store
        from backend.attribution import is_environment_failure
        window = max(2, min(50, limit))
        window_days = max(1, min(365, days)) if days is not None else None
        cutoff = datetime.now(timezone.utc) - timedelta(days=window_days) if window_days is not None else None
        cases = {c['id']: c for c in store.list('cases')}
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
                        drift = bool(entry.get('contractHint')) or (
                            status in ('failed', 'error') and is_environment_failure(entry))
                        retry_pass = status == 'passed' and bool(entry.get('flaky'))
                        per_run[case_id] = (status, drift, retry_pass)
            for case_id, (status, drift, retry_pass) in per_run.items():
                history.setdefault(case_id, []).append((when, status, run['id'], drift, retry_pass))
            if cutoff is None and considered >= window:
                break
        items = {}
        for case_id, records in history.items():
            records.sort(key=lambda item: item[0])
            statuses = [status for _, status, _, _, _ in records]
            total = len(statuses)
            passed = statuses.count('passed')
            retry_passes = sum(1 for record in records if record[4])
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
                    'passRate': round(passed / total, 4), 'flips': flips,
                    'flaky': flips >= 2 or retry_passes > 0,
                    'recent': statuses[-10:][::-1], 'lastStatus': statuses[-1],
                    'lastRunId': records[-1][2]}
            if contract_flips:
                item['contractFlips'] = contract_flips
            if retry_passes:
                item['retryPasses'] = retry_passes
            item['quarantined'] = bool(cases.get(case_id, {}).get('quarantined'))
            items[case_id] = item
        if window_days is None:
            return {'limit': window, 'runsConsidered': considered, 'items': items}
        return {'windowDays': window_days, 'runsConsidered': considered, 'items': items}

    @application.post('/api/cases/{identifier}/quarantine')
    async def quarantine_case(identifier: str, payload: QuarantineInput, request: Request):
        """flaky 隔离开关：隔离后用例不再进入 PR 门禁（套件与手动执行不受影响）。

        隔离记录 quarantinedAt 与可选原因 quarantineNote；解除时一并清除，
        便于 UI 区分「从未隔离」与「已解除隔离」。
        """
        store = request.app.state.store
        case = _required(store, 'cases', identifier, 404)
        async with request.app.state.mutation_lock:
            record = {**case, 'quarantined': payload.quarantined}
            if payload.quarantined:
                record['quarantinedAt'] = timestamp()
                if payload.note:
                    record['quarantineNote'] = payload.note
            else:
                record.pop('quarantinedAt', None)
                record.pop('quarantineNote', None)
            saved = store.put('cases', record)
        return _public(store, saved)

    @application.post('/api/flakyProbes/{identifier}/run')
    async def run_flaky_probe(identifier: str, request: Request):
        """发起主动复跑探测（G4-1）：为每轮创建独立执行（retries=0，串行），立即返回。

        判定不依赖历史翻转：同样输入重复 N 轮，既有通过又有失败即 flaky。
        数据驱动用例每轮按组展开；worker 逐轮执行，报告端点随执行进度实时汇总。
        """
        store = request.app.state.store
        probe = _required(store, 'flakyProbes', identifier, 404)
        from backend.gaps import case_executable
        case = _required(store, 'cases', probe['caseId'])
        if not case_executable(case):
            raise HTTPException(400, '该用例已不可自动执行（被改为手工或骨架），无法复跑探测。')
        environment = _required(store, 'environments', probe['environmentId'])
        if environment.get('systemId') and case.get('systemId') and environment['systemId'] != case['systemId']:
            raise HTTPException(400, '所选环境归属其他系统，与探测用例不匹配：请改用对应系统的环境或共享环境。')
        stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')
        runs = []
        async with request.app.state.mutation_lock:
            for index in range(probe['rounds']):
                payload = RunInput(
                    name='复跑探测 · %s · 第 %d/%d 轮' % (case.get('title') or case['id'], index + 1, probe['rounds']),
                    environmentId=probe['environmentId'], caseIds=[case['id']],
                    parallel=1, retries=0, failFast=False,
                    batchNo='PROBE-%s-%02d' % (stamp, index + 1), probeId=probe['id'])
                runs.append(store.create_run(_snapshot_payload(store, payload)))
        return {'probeId': probe['id'], 'rounds': len(runs),
                'runs': [{'id': run['id'], 'name': run['name'], 'status': run['status']} for run in runs]}

    @application.get('/api/flakyProbes/{identifier}/report')
    async def flaky_probe_report(identifier: str, request: Request):
        """探测报告：聚合该探测的全部轮次执行，给出样本级通过率与结论（只读）。"""
        store = request.app.state.store
        probe = _required(store, 'flakyProbes', identifier, 404)
        from backend.flaky_probe import VERDICT_MESSAGES, summarize_probe
        runs = [run for run in store.iter_runs() if run.get('probeId') == identifier]
        report = summarize_probe(probe, runs)
        report['message'] = VERDICT_MESSAGES.get(report['verdict'], '')
        return report

    @application.get('/api/cases/attention')
    async def case_attention(request: Request, staleDays: int = Query(14, ge=1, le=365)):
        """用例责任人视角的待办：过期待校准的骨架用例、断言过弱用例与校准进度。"""
        from backend.assertion_strength import score_assertions
        store = request.app.state.store
        cases = store.list('cases')
        now = datetime.now(timezone.utc)
        overdue = []
        skeleton_total = 0
        for case in cases:
            if not is_skeleton(case):
                continue
            skeleton_total += 1
            created = case.get('createdAt') or case.get('updatedAt')
            try:
                when = datetime.fromisoformat(created)
            except (TypeError, ValueError):
                continue
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            age_days = (now - when).days
            if age_days >= staleDays:
                overdue.append({'caseId': case['id'], 'title': case.get('title', ''),
                                'owner': (case.get('owner') or '').strip(),
                                'systemId': case.get('systemId'), 'moduleId': case.get('moduleId'),
                                'ageDays': age_days, 'createdAt': created})
        overdue.sort(key=lambda item: (-item['ageDays'], item['title']))
        weak = []
        for case in cases:
            if is_skeleton(case):
                continue
            strength = score_assertions(case.get('assertions'))
            if strength['weak']:
                weak.append({'caseId': case['id'], 'title': case.get('title', ''),
                             'owner': (case.get('owner') or '').strip(),
                             'systemId': case.get('systemId'), 'moduleId': case.get('moduleId'),
                             'priority': case.get('priority') or 'P1',
                             'score': strength['score'], 'summary': strength['summary'],
                             'reasons': strength['reasons']})
        weak.sort(key=lambda item: (item['priority'] != 'P0', item['priority'], item['title']))
        total = len(cases)
        return {'staleDays': staleDays, 'total': total, 'skeletonTotal': skeleton_total,
                'calibratedTotal': total - skeleton_total,
                'calibrationProgress': round((total - skeleton_total) / total, 4) if total else None,
                'overdueCount': len(overdue), 'overdue': overdue,
                'weakCount': len(weak), 'weakAssertions': weak,
                'ownerless': sum(1 for case in cases if not (case.get('owner') or '').strip()),
                'maxOverdueDays': overdue[0]['ageDays'] if overdue else 0}

    @application.get('/api/metrics/trends')
    async def metrics_trends(request: Request, days: int = Query(30, ge=1, le=365)):
        """按天聚合的通过率趋势与用例校准进度（只读统计，不改验收口径）。"""
        store = request.app.state.store
        now = datetime.now(timezone.utc)
        today = now.date()
        since_day = today - timedelta(days=days - 1)
        buckets = {}
        runs_considered = 0
        for run in store.iter_runs(statuses=('passed', 'failed', 'error')):
            try:
                finished = datetime.fromisoformat(run.get('finishedAt'))
            except (TypeError, ValueError):
                continue
            if finished.tzinfo is None:
                finished = finished.replace(tzinfo=timezone.utc)
            day = finished.astimezone(timezone.utc).date()
            if day < since_day or day > today:
                continue
            runs_considered += 1
            bucket = buckets.setdefault(day, {'total': 0, 'passed': 0, 'failed': 0, 'error': 0, 'blocked': 0})
            for result in run.get('results') or []:
                entries = result.get('steps') if 'steps' in result else [result]
                for entry in entries or []:
                    status = entry.get('status')
                    if status == 'skipped' or status not in ('passed', 'failed', 'error', 'blocked'):
                        continue
                    bucket['total'] += 1
                    bucket[status] += 1
        points = []
        for offset in range(days):
            day = since_day + timedelta(days=offset)
            bucket = buckets.get(day, {'total': 0, 'passed': 0, 'failed': 0, 'error': 0, 'blocked': 0})
            points.append({'date': day.isoformat(), **bucket,
                           'passRate': round(bucket['passed'] / bucket['total'], 4) if bucket['total'] else None})
        cases = store.list('cases')
        skeleton_total = sum(1 for case in cases if is_skeleton(case))
        calibrated_total = len(cases) - skeleton_total
        batches = _sorted_calibration_batches(store)
        daily_calibrated = {}
        batches_in_window = 0
        for batch in batches:
            try:
                created = datetime.fromisoformat(batch.get('createdAt'))
            except (TypeError, ValueError):
                continue
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            day = created.astimezone(timezone.utc).date()
            if day < since_day or day > today:
                continue
            batches_in_window += 1
            if batch.get('status') == 'active':
                daily_calibrated[day] = daily_calibrated.get(day, 0) + len(batch.get('items') or [])
        running = 0
        for point in points:
            running += daily_calibrated.get(datetime.fromisoformat(point['date']).date(), 0)
            point['calibratedInWindow'] = running
        return {'days': days, 'since': since_day.isoformat(), 'runsConsidered': runs_considered, 'points': points,
                'calibration': {'total': len(cases), 'skeleton': skeleton_total, 'calibrated': calibrated_total,
                                'progress': round(calibrated_total / len(cases), 4) if cases else None,
                                'batches': len(batches), 'batchesInWindow': batches_in_window,
                                'calibratedInWindow': running}}

    @application.get('/api/cases/{identifier}/revisions')
    async def case_revisions(identifier: str, request: Request, limit: int = Query(30, ge=1, le=100)):
        """用例变更历史：字段级改动与断言放松标记，按时间倒序。"""
        store = request.app.state.store
        _required(store, 'cases', identifier, 404)
        items = [item for item in store.list('caseRevisions') if item.get('caseId') == identifier]
        items.sort(key=lambda item: str(item.get('createdAt') or ''), reverse=True)
        relaxed = sum(1 for item in items if item.get('assertionRelaxed'))
        return {'caseId': identifier, 'total': len(items), 'relaxedCount': relaxed,
                'items': [_public(store, item) for item in items[:limit]]}

    @application.get('/api/cases/{identifier}/assertion-suggestions')
    async def case_assertion_suggestions(identifier: str, request: Request):
        """按该用例最近一次带响应的执行 + 响应 schema 生成结构化断言建议。

        建议分五类：状态码、信封业务码、必填字段（exists）、字段类型（type）、
        枚举取值（in）、边界约束（gte/lte/matches）。schema 优先取 OpenAPI 声明，
        其次由最近多次响应的实测样本推断。每条带 source=run:<runId> 来源标记，
        代表「当前行为」而非确认契约；应用后仍需人工核对，再按需移除「断言待校验」标签。
        """
        store = request.app.state.store
        case = _required(store, 'cases', identifier, 404)
        # 契约级 schema 断言与逐字段建议互斥：已有 schema 断言时不再堆逐字段建议，
        # 返回原样建议列表（仅含 schema 断言），避免「按建议应用」把契约断言清掉。
        if any(item.get('type') == 'schema' for item in case.get('assertions') or []):
            kept = [item for item in case.get('assertions') or [] if item.get('type') == 'schema']
            return {'caseId': case['id'], 'runId': None, 'runName': '', 'executedAt': None,
                    'responseStatus': None, 'businessCode': None, 'suggestions': kept, 'groups': [],
                    'schemaSource': 'declared', 'samples': 0,
                    'note': '该用例已配置契约级 schema 断言：响应结构由契约整体校验，逐字段建议不再生成，'
                            '避免同一处约束重复维护。应用建议只会保留契约断言，不会覆盖为逐字段断言。'}
        history = collect_responses(store, case['id'])
        if not history:
            raise HTTPException(404, '该用例尚无带响应的执行记录，请先执行一次再获取断言建议。')
        _, run, response = history[0]
        source = 'run:{}'.format(run['id'])
        suggestions = [{'type': 'status', 'expected': response['status'], 'op': 'eq', 'source': source}]
        groups = [{'key': 'status', 'label': '状态码',
                   'items': [{'index': 0, 'reason': '最近一次执行的实际 HTTP 状态码'}]}]
        data = parse_body(response.get('body'))
        business_code = None
        if isinstance(data, dict) and 'code' in data:
            business_code = data['code']
            suggestions.append({'type': 'json', 'path': 'code', 'expected': business_code, 'op': 'eq', 'source': source})
            groups.append({'key': 'businessCode', 'label': '业务码',
                           'items': [{'index': 1, 'reason': '最近一次执行的实际业务码'}]})
        samples = [parse_body(entry.get('body')) for _, _, entry in history]
        declared = load_declared_schema(store, case)
        extra, extra_groups, meta = build_suggestions(samples, declared, source)
        offset = len(suggestions)
        suggestions.extend(extra)
        for group in extra_groups:
            groups.append({**group, 'items': [{'index': item['index'] + offset, 'reason': item['reason']}
                                              for item in group['items']]})
        return {'caseId': case['id'], 'runId': run['id'], 'runName': run.get('name', ''),
                'executedAt': run.get('finishedAt'), 'responseStatus': response['status'],
                'businessCode': business_code, 'suggestions': suggestions, 'groups': groups,
                'schemaSource': meta['schemaSource'], 'samples': meta['samples'],
                'note': '建议取自最近一次执行的实际响应与响应 schema（OpenAPI 声明优先，否则由最近 '
                        '%d 次响应推断），代表当前行为而非确认契约；必填/类型/枚举/边界建议同样需人工核对后保存，'
                        '并按需移除「断言待校验」标签。' % meta['samples']}

    def _find_leaf_result(run, result_id, step_id=None):
        for result in run.get('results') or []:
            if result.get('id') != result_id:
                continue
            if not step_id:
                return result
            for step in result.get('steps') or []:
                if step.get('id') == step_id:
                    return step
        return None

    @application.post('/api/cases/drafts/from-failure')
    async def draft_case_from_failure(payload: CaseDraftFromFailureInput, request: Request):
        """从历史失败样本生成骨架用例草稿，直接进入用例库的待校准清单。

        请求复用源用例定义（不复制执行时的已解析地址，避免把环境变量/密钥固化进草稿）；
        断言取自该失败样本的实际响应并按响应 schema 扩展（必填/类型/枚举/边界），
        统一打上「断言待校验」+「历史失败样本」标签与 run 来源标记，走既有校准闭环。
        """
        store = request.app.state.store
        run = store.get_run(payload.runId)
        if not run:
            raise HTTPException(404, '执行记录不存在：%s' % payload.runId)
        leaf = _find_leaf_result(run, payload.resultId, payload.stepId)
        if leaf is None:
            raise HTTPException(404, '未找到对应的执行结果（resultId=%s）。' % payload.resultId)
        response = leaf.get('response')
        if not isinstance(response, dict) or 'status' not in response:
            raise HTTPException(400, '该执行结果没有响应样本，无法生成用例草稿；请先在可执行环境下跑一轮。')
        source_case = None
        if leaf.get('caseId'):
            source_case = next((c for c in store.list('cases') if c.get('id') == leaf.get('caseId')), None)
        if source_case is None:
            raise HTTPException(400, '该执行结果未关联仍存在的源用例（可能已删除），无法复用请求定义生成草稿。')
        source = 'run:{}'.format(run['id'])
        suggestions = [{'type': 'status', 'expected': response['status'], 'op': 'eq', 'source': source}]
        body = parse_body(response.get('body'))
        if isinstance(body, dict) and 'code' in body:
            suggestions.append({'type': 'json', 'path': 'code', 'expected': body['code'], 'op': 'eq', 'source': source})
        extra, _groups, meta = build_suggestions([body], load_declared_schema(store, source_case), source)
        suggestions.extend(extra)
        tags = [tag for tag in (source_case.get('tags') or [])
                if str(tag).strip().casefold() not in {PENDING_TAG.casefold(), '骨架用例', 'skeleton', 'assertions-pending'}]
        for tag in ('历史失败样本', PENDING_TAG):
            if tag not in tags:
                tags.append(tag)
        title = (payload.title or ('%s · 失败样本草稿' % source_case.get('title', '')))[:500]
        data = CaseInput(
            title=title, systemId=source_case['systemId'], moduleId=source_case.get('moduleId'),
            type=source_case.get('type', 'API'), priority=source_case.get('priority', 'P1'), tags=tags,
            steps=('来自执行「%s」的失败样本（%s）；请求复用源用例，断言取自该次响应。'
                   % (run.get('name', ''), leaf.get('name', '')))[:500],
            expected=('失败样本草稿：请先执行一次再批量校准断言；校准后移除「%s」标签才纳入验收。' % PENDING_TAG),
            automation=source_case.get('automation', 'http'), request=source_case.get('request') or {},
            assertions=suggestions, extract=source_case.get('extract') or [],
            browserSteps=source_case.get('browserSteps') or []).model_dump(exclude_none=True)
        async with request.app.state.mutation_lock:
            saved = store.put('cases', data)
        return {**saved, 'draft': {'sourceRunId': run['id'], 'sourceResultId': payload.resultId,
                                   **({'sourceStepId': payload.stepId} if payload.stepId else {}),
                                   'sourceCaseId': source_case['id'], 'schemaSource': meta['schemaSource'],
                                   'suggestions': len(suggestions)}}

    @application.post('/api/cases/drafts/from-traffic')
    async def drafts_from_traffic(payload: TrafficDraftInput, request: Request):
        """从 mock 录制流量生成骨架用例草稿（HAR 或请求/响应数组），直接进入待校准清单。"""
        from backend.traffic import TrafficError, build_drafts, parse_traffic
        store = request.app.state.store
        _required(store, 'systems', payload.systemId)
        if payload.moduleId:
            module = _required(store, 'modules', payload.moduleId)
            if module['systemId'] != payload.systemId:
                raise HTTPException(400, 'Module must belong to the selected system')
        try:
            exchanges, skipped, total = parse_traffic(text=payload.text, records=payload.records)
            drafts = build_drafts(exchanges)
        except TrafficError as error:
            raise HTTPException(400, str(error))
        created = []
        async with request.app.state.mutation_lock:
            for draft in drafts:
                data = CaseInput(
                    title=draft['title'], systemId=payload.systemId, moduleId=payload.moduleId,
                    type='API', priority='P1', tags=draft['tags'], steps=draft['steps'],
                    expected=draft['expected'], automation='http', request=draft['request'],
                    assertions=draft['assertions'], extract=[], browserSteps=[],
                ).model_dump(exclude_none=True)
                created.append(store.put('cases', data))
        return {
            'created': len(created), 'recordings': len(exchanges), 'totalRecordings': total,
            'skipped': skipped,
            'items': [{'id': case['id'], 'title': case['title'], 'method': draft['method'],
                       'url': draft['request']['url'], 'assertions': len(case['assertions']),
                       'recordings': draft['recordings']}
                      for case, draft in zip(created, drafts)],
            'message': '已从 %d 条录制生成 %d 条骨架用例草稿，请先执行一次再批量校准断言。'
                       % (len(exchanges), len(created)),
        }

    # 缺陷单：失败一键建单（本地缺陷单 + 可配置推送通道与回执）。
    @application.get('/api/defects/channel')
    async def get_defect_channel(request: Request):
        from backend.defects import public_channel
        store = request.app.state.store
        return public_channel(store.get('defectChannels', 'default'))

    @application.put('/api/defects/channel')
    async def update_defect_channel(payload: DefectChannelInput, request: Request):
        from backend.defects import PROVIDER_LABELS, public_channel, validate_webhook_url
        store = request.app.state.store
        existing = store.get('defectChannels', 'default') or {}
        try:
            url = validate_webhook_url(payload.webhookUrl)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        if payload.enabled and not url:
            raise HTTPException(400, '启用推送通道前请填写推送地址（Jira/禅道 Webhook 或公司中转服务地址）。')
        token = existing.get('token') if payload.token is None else (payload.token or '')
        record = {'id': 'default', 'provider': payload.provider,
                  'name': payload.name or PROVIDER_LABELS.get(payload.provider, '推送通道'),
                  'webhookUrl': url, 'projectKey': payload.projectKey, 'issueType': payload.issueType,
                  'token': token or '', 'enabled': payload.enabled}
        async with request.app.state.mutation_lock:
            saved = store.put('defectChannels', record)
        return public_channel(saved)

    @application.post('/api/defects')
    async def create_defect(payload: DefectCreateInput, request: Request):
        from backend.defects import default_repro, push_defect
        store = request.app.state.store
        run = store.get_run(payload.runId)
        if not run:
            raise HTTPException(404, '执行记录不存在：%s' % payload.runId)
        leaf = _find_leaf_result(run, payload.resultId, payload.stepId)
        if not leaf:
            raise HTTPException(404, '执行结果不存在，或不属于本次任务：%s' % payload.resultId)
        status = leaf.get('status')
        if status not in ('failed', 'error', 'blocked'):
            raise HTTPException(400, '只有失败/错误/阻塞的执行结果才能建缺陷单；该结果状态为 %s。' % (status or '未知'))
        case_id = leaf.get('caseId')
        case = store.get('cases', case_id) if case_id else None
        secrets = _known_secrets(store) | _run_snapshot_secrets(run)
        fallback_name = leaf.get('name') or (case or {}).get('title') or case_id or '未命名用例'
        title = payload.title or ('【执行失败】' + fallback_name)[:300]
        failure = next((assertion for assertion in leaf.get('assertions') or [] if not assertion.get('passed')), None)
        reason = (leaf.get('contractHint') or leaf.get('error')
                  or ((failure.get('error') or failure.get('message')) if failure else '')
                  or '执行器未返回具体原因。')
        repro = payload.repro or default_repro({'caseId': case_id, 'environmentId': run.get('environmentId'),
                                                'runId': run['id']})
        description = payload.description or '\n'.join([
            '任务：%s（%s）' % (run.get('name', ''), run.get('id')),
            '批次：%s' % (run.get('batchNo') or '未指定'),
            '用例：%s（%s）' % (((case or {}).get('title') or fallback_name), case_id or '未关联'),
            '失败原因：%s' % reason,
            '复现命令：%s' % repro,
        ])
        defect = {
            'id': uuid.uuid4().hex, 'runId': run['id'], 'resultId': payload.resultId,
            **({'stepId': payload.stepId} if payload.stepId else {}),
            'caseId': case_id, 'caseTitle': (case or {}).get('title') or leaf.get('name') or '',
            'title': _redact(title, secrets)[:300], 'description': _redact(description, secrets)[:10000],
            'severity': payload.severity, 'assignee': payload.assignee,
            'repro': _redact(repro, secrets)[:1000],
            'batchNo': run.get('batchNo'), 'environmentId': run.get('environmentId'),
            'status': 'open', 'provider': None, 'projectKey': '', 'externalKey': None, 'receipt': None,
            'operator': _operator(request), 'createdAt': timestamp(),
        }
        channel = store.get('defectChannels', 'default') or {}
        if channel.get('enabled') and channel.get('webhookUrl'):
            receipt = await push_defect(channel, defect)
            defect.update({'provider': channel.get('provider') or 'webhook',
                           'projectKey': channel.get('projectKey') or '',
                           'externalKey': receipt.get('externalKey'),
                           'status': 'pushed' if receipt.get('ok') else 'push-failed',
                           'receipt': receipt})
        async with request.app.state.mutation_lock:
            saved = store.put('defects', defect)
        return _public(store, saved)

    @application.get('/api/defects')
    async def list_defects(request: Request, runId: Optional[str] = None, limit: int = Query(50, ge=1, le=200)):
        store = request.app.state.store
        records = store.list('defects')
        if runId:
            records = [record for record in records if record.get('runId') == runId]
        records.sort(key=lambda item: str(item.get('createdAt') or ''), reverse=True)
        return {'limit': limit, 'total': len(records), 'items': [_public(store, item) for item in records[:limit]]}

    @application.post('/api/defects/{identifier}/retry-push')
    async def retry_defect_push(identifier: str, request: Request):
        from backend.defects import push_defect
        store = request.app.state.store
        defect = store.get('defects', identifier)
        if not defect:
            raise HTTPException(404, '缺陷单不存在：%s' % identifier)
        channel = store.get('defectChannels', 'default') or {}
        if not (channel.get('enabled') and channel.get('webhookUrl')):
            raise HTTPException(400, '尚未配置并启用缺陷单推送通道，无法重推；请先到工作区设置里配置推送地址。')
        receipt = await push_defect(channel, defect)
        defect.update({'provider': channel.get('provider') or 'webhook',
                       'projectKey': channel.get('projectKey') or '',
                       'externalKey': receipt.get('externalKey') or defect.get('externalKey'),
                       'status': 'pushed' if receipt.get('ok') else 'push-failed', 'receipt': receipt})
        async with request.app.state.mutation_lock:
            saved = store.put('defects', defect)
        return _public(store, saved)

    # 套件报告推送订阅：执行终态推送结论（失败摘要、复现命令、门禁链接）到 Webhook / 邮件。
    @application.get('/api/report-subscriptions')
    async def list_report_subscriptions(request: Request):
        from backend.notifications import public_smtp, public_subscription
        store = request.app.state.store
        items = sorted(store.list('reportSubscriptions'), key=lambda item: str(item.get('createdAt') or ''), reverse=True)
        suites = {item['id']: item.get('name') or '' for item in store.list('suites')}
        for item in items:
            item['suiteName'] = suites.get(item.get('suiteId') or '', '')
        deliveries = sorted(store.list('notificationDeliveries'),
                            key=lambda item: str(item.get('at') or ''), reverse=True)[:50]
        return {'items': [public_subscription(item) for item in items],
                'deliveries': [_public(store, item) for item in deliveries],
                'smtp': public_smtp(store.get('smtpSettings', 'default')),
                'onResultLabels': {'always': '每次执行', 'failed': '仅失败时', 'success': '仅通过时'}}

    @application.put('/api/report-subscriptions/smtp')
    async def update_smtp_settings(payload: SmtpSettingsInput, request: Request):
        from backend.notifications import public_smtp, validate_target
        store = request.app.state.store
        existing = store.get('smtpSettings', 'default') or {}
        if payload.enabled:
            if not payload.host.strip():
                raise HTTPException(400, '启用 SMTP 邮件推送前请填写 SMTP 服务器地址。')
            if payload.fromAddr.strip():
                validate_target('email', payload.fromAddr)
            if payload.user.strip():
                validate_target('email', payload.user)
        smtp = {'id': 'default', 'host': payload.host, 'port': payload.port, 'user': payload.user,
                'fromAddr': payload.fromAddr, 'useTls': payload.useTls, 'enabled': payload.enabled,
                'password': existing.get('password', '') if payload.password is None else payload.password}
        async with request.app.state.mutation_lock:
            saved = store.put('smtpSettings', smtp)
        return public_smtp(saved)

    @application.post('/api/report-subscriptions')
    async def create_report_subscription(payload: ReportSubscriptionInput, request: Request):
        from backend.notifications import public_subscription, validate_target
        store = request.app.state.store
        target = validate_target(payload.kind, payload.target)
        if not target:
            raise HTTPException(400, '请填写推送地址（Webhook URL 或收件人邮箱）。')
        if payload.suiteId and not store.get('suites', payload.suiteId):
            raise HTTPException(404, '套件不存在：%s' % payload.suiteId)
        record = {'name': payload.name or (payload.target[:60]), 'suiteId': payload.suiteId or '',
                  'kind': payload.kind, 'target': target, 'token': payload.token or '',
                  'onResult': payload.onResult, 'enabled': payload.enabled, 'lastReceipt': None}
        async with request.app.state.mutation_lock:
            saved = store.put('reportSubscriptions', record)
        return public_subscription(saved)

    @application.put('/api/report-subscriptions/{identifier}')
    async def update_report_subscription(identifier: str, payload: ReportSubscriptionInput, request: Request):
        from backend.notifications import public_subscription, validate_target
        store = request.app.state.store
        existing = store.get('reportSubscriptions', identifier)
        if not existing:
            raise HTTPException(404, '推送订阅不存在：%s' % identifier)
        target = validate_target(payload.kind, payload.target)
        if not target:
            raise HTTPException(400, '请填写推送地址（Webhook URL 或收件人邮箱）。')
        if payload.suiteId and not store.get('suites', payload.suiteId):
            raise HTTPException(404, '套件不存在：%s' % payload.suiteId)
        existing.update({'name': payload.name or target[:60], 'suiteId': payload.suiteId or '',
                         'kind': payload.kind, 'target': target,
                         'token': existing.get('token', '') if payload.token is None else payload.token,
                         'onResult': payload.onResult, 'enabled': payload.enabled})
        async with request.app.state.mutation_lock:
            saved = store.put('reportSubscriptions', existing)
        return public_subscription(saved)

    @application.delete('/api/report-subscriptions/{identifier}')
    async def delete_report_subscription(identifier: str, request: Request):
        store = request.app.state.store
        async with request.app.state.mutation_lock:
            if not store.delete('reportSubscriptions', identifier):
                raise HTTPException(404, '推送订阅不存在：%s' % identifier)
        return {'ok': True}

    @application.post('/api/report-subscriptions/{identifier}/test')
    async def test_report_subscription(identifier: str, request: Request):
        from backend.notifications import build_report, deliver, public_subscription, _scrub_report
        store = request.app.state.store
        sub = store.get('reportSubscriptions', identifier)
        if not sub:
            raise HTTPException(404, '推送订阅不存在：%s' % identifier)
        runs = list(store.iter_runs(statuses=('passed', 'failed', 'error')))
        if sub.get('suiteId'):
            runs = [item for item in runs if item.get('suiteId') == sub['suiteId']]
        if not runs:
            raise HTTPException(400, '该订阅关联的套件尚无执行记录，请先执行一次再测试推送。')
        run = max(runs, key=lambda item: str(item.get('finishedAt') or ''))
        suite = store.get('suites', sub['suiteId']) if sub.get('suiteId') else None
        report = _scrub_report(store, run, build_report(store, run, suite, str(request.base_url).rstrip('/')))
        receipt = await deliver(sub, report, store.get('smtpSettings', 'default'))
        delivery = {'subscriptionId': sub['id'], 'subscriptionName': sub.get('name') or '',
                    'kind': sub.get('kind') or 'webhook', 'target': sub.get('target') or '',
                    'suiteId': sub.get('suiteId') or '', 'runId': run.get('id'), 'status': run.get('status'),
                    'subject': '[测试] ' + report['subject'], 'body': report['body'], 'receipt': receipt,
                    'at': timestamp()}
        async with request.app.state.mutation_lock:
            store.put('notificationDeliveries', delivery)
            sub['lastReceipt'] = receipt
            saved = store.put('reportSubscriptions', sub)
        return {'subscription': public_subscription(saved), 'delivery': _public(store, delivery)}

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

    @application.post('/api/suites/{identifier}/run')
    async def run_suite(identifier: str, request: Request, payload: Optional[SuiteRunInput] = None):
        store = request.app.state.store
        async with request.app.state.mutation_lock:
            suite = _required(store, 'suites', identifier, 404)
            overrides = payload.model_dump(exclude_none=True) if payload else {}
            run = build_suite_run(store, suite, overrides)
        return _public(store, run)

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
    async def retry_run(identifier: str, request: Request, payload: Optional[RetryRunInput] = None):
        """重跑失败项：不带请求体重跑全部失败 / 错误结果；带 resultIds（失败归因
        事件内的结果 ID）则只重跑选中事件涉及的用例与场景。"""
        store = request.app.state.store
        async with request.app.state.mutation_lock:
            run = store.create_run(_retry_payload(_run(store, identifier),
                                                  payload.resultIds if payload else None))
        return _public(store, run)

    @application.get('/api/runs/{identifier}/attribution')
    async def run_attribution(identifier: str, request: Request):
        """失败聚类归因：把本批失败收敛为少数事件（M << N），环境类标记「疑似环境问题」。

        纯规划模块 attribution.py 聚类；事件内条目带 resultId / stepId 供详情定位，
        批量重跑取 rerunResultIds 调既有 retry（只重跑事件内用例）。任务未结束时
        返回 409；无失败时事件列表为空。
        """
        from backend.attribution import attribute_results, rerun_result_ids
        store = request.app.state.store
        run = _run(store, identifier)
        if run.get('status') in ('queued', 'running'):
            raise HTTPException(409, '任务尚未结束，请等执行结束后再查看失败归因。')
        public = _public(store, run)
        events, summary = attribute_results(public.get('results') or [])
        return {'runId': run['id'], 'runStatus': run.get('status'), 'summary': summary,
                'events': events, 'rerunResultIds': rerun_result_ids(events)}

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
                if kind == 'suites' and existing.get('patrol'):
                    # 巡检运行痕迹属于服务端维护字段，编辑套件内容不能把它清掉。
                    data['patrol'] = copy.deepcopy(existing['patrol'])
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
                if kind == 'cases':
                    from backend.revisions import build_revision, save_revision
                    revision = build_revision(existing, data, actor)
                    if revision:
                        save_revision(store, revision)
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
