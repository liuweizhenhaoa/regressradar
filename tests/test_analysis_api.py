import asyncio
import importlib
import json
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import event
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config


def seed(client):
    system = client.post('/api/systems', json={'name': '交易系统', 'code': 'SHOP'}).json()
    module = client.post('/api/modules', json={'name': '订单模块', 'systemId': system['id']}).json()
    case = client.post('/api/cases', json={'title': '订单查询', 'systemId': system['id'], 'moduleId': module['id']}).json()
    change = client.post('/api/changes', json={'title': '订单变更', 'modules': [module['id']]}).json()
    return system, module, case, change


def test_analysis_persists_across_app_restart_and_marks_legacy_stale(tmp_path):
    config = Config(data_dir=tmp_path, run_worker=False)
    with TestClient(create_app(config), base_url='http://127.0.0.1') as client:
        _, _, _, change = seed(client)
        endpoint = '/api/changes/' + change['id'] + '/analysis'
        assert client.get(endpoint).status_code == 200
        assert client.get(endpoint).json() is None
        saved = client.post('/api/analyze', json={'changeId': change['id']}).json()
        assert saved['stale'] is False and saved['analyzedAt']
        assert len(saved['sourceFingerprint']) == 64
        assert client.get(endpoint).json() == saved
    app = create_app(config)
    with TestClient(app, base_url='http://127.0.0.1') as client:
        assert client.get(endpoint).json() == saved
        assert client.get('/api/changes/missing/analysis').status_code == 404
        legacy = {key: value for key, value in saved.items() if key not in ('sourceFingerprint', 'analyzedAt', 'stale')}
        app.state.store.put('analyses', dict(legacy, id=change['id']))
        assert client.get(endpoint).json()['stale'] is True


def test_every_analysis_input_and_settings_revision_invalidates_result(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        system, module, case, change = seed(client)
        scenario = client.post('/api/scenarios', json={'name': '订单流程', 'steps': [{'caseId': case['id']}]}).json()
        endpoint = '/api/changes/' + change['id'] + '/analysis'
        for kind, record, patch in [
            ('changes', change, {'description': '范围已更新'}),
            ('modules', module, {'paths': ['orders/']}),
            ('cases', case, {'priority': 'P0'}),
            ('scenarios', scenario, {'name': '新的流程'}),
            ('systems', system, {'name': '新的交易系统'}),
        ]:
            saved = client.post('/api/analyze', json={'changeId': change['id']}).json()
            assert saved['stale'] is False
            app.state.store.put(kind, dict(record, **patch))
            stale = client.get(endpoint).json()
            assert stale['stale'] is True
            assert stale['sourceFingerprint'] == saved['sourceFingerprint']
        client.post('/api/analyze', json={'changeId': change['id']})
        client.put('/api/settings', json={'ai': {'enabled': False, 'apiKey': 'DO_NOT_EXPOSE_CREDENTIAL'}})
        response = client.get(endpoint)
        assert response.json()['stale'] is True
        assert 'DO_NOT_EXPOSE_CREDENTIAL' not in response.text and 'apiKey' not in response.text
        refreshed = client.post('/api/analyze', json={'changeId': change['id']}).json()
        # Saving identical options is still a new configuration revision.
        client.put('/api/settings', json={'ai': {'enabled': False, 'apiKey': 'DO_NOT_EXPOSE_CREDENTIAL'}})
        assert client.get(endpoint).json()['stale'] is True
        assert refreshed['stale'] is False


def test_captured_inputs_become_stale_while_provider_waits_and_old_completion_cannot_replace_new(tmp_path, monkeypatch):
    module = importlib.import_module('backend.app')
    from backend.analysis import rule_analysis

    async def run():
        entered, release = asyncio.Event(), asyncio.Event()
        captured = []

        async def controlled(change, modules, cases, scenarios, settings, systems=None):
            captured.append(change['title'])
            if len(captured) == 1:
                entered.set()
                await release.wait()
            result = rule_analysis(change, modules, cases, scenarios, systems=systems)
            result['summary'] = change['title']
            return result

        monkeypatch.setattr(module, 'analyze', controlled)
        app = create_app(Config(data_dir=tmp_path, run_worker=False))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1') as client:
                change = (await client.post('/api/changes', json={'title': '原始变更', 'description': '原始范围'})).json()
                endpoint = '/api/changes/' + change['id'] + '/analysis'
                old = asyncio.create_task(client.post('/api/analyze', json={'changeId': change['id']}))
                await entered.wait()
                assert (await client.put('/api/changes/' + change['id'], json=dict(change, title='新的变更'))).status_code == 200
                newer = await client.post('/api/analyze', json={'changeId': change['id']})
                assert newer.status_code == 200 and newer.json()['stale'] is False
                release.set()
                old_response = await old
                assert old_response.status_code == 409
                assert (await client.get(endpoint)).json() == newer.json()
                assert captured == ['原始变更', '新的变更']

                # Without a competing analysis, the old input's result can be kept,
                # but POST must reject auto-selection and GET must mark it stale.
                captured.clear()
                entered.clear()
                release.clear()
                pending = asyncio.create_task(client.post('/api/analyze', json={'changeId': change['id']}))
                await entered.wait()
                await client.put('/api/changes/' + change['id'], json=dict(change, title='再次修改'))
                release.set()
                result = await pending
                # A stale POST must not feed automatic Regression selection.
                assert result.status_code == 409
                persisted = (await client.get(endpoint)).json()
                assert persisted['stale'] is True and persisted['summary'] == '新的变更'
                assert '再次修改' not in json.dumps(persisted, ensure_ascii=False)

    asyncio.run(run())


def test_concurrent_api_instances_do_not_overwrite_newer_analysis(tmp_path, monkeypatch):
    module = importlib.import_module('backend.app')
    from backend.analysis import rule_analysis

    async def run():
        entered, release = asyncio.Event(), asyncio.Event()
        calls = []

        async def controlled(change, modules, cases, scenarios, settings, systems=None):
            index = len(calls)
            calls.append(index)
            if index == 0:
                entered.set()
                await release.wait()
            return dict(rule_analysis(change, modules, cases, scenarios, systems), summary='较早结果' if index == 0 else '最新结果')

        monkeypatch.setattr(module, 'analyze', controlled)
        config = Config(data_dir=tmp_path, run_worker=False)
        first, second = create_app(config), create_app(config)
        async with first.router.lifespan_context(first), second.router.lifespan_context(second):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=first), base_url='http://127.0.0.1') as one, httpx.AsyncClient(transport=httpx.ASGITransport(app=second), base_url='http://127.0.0.1') as two:
                change = (await one.post('/api/changes', json={'title': '并发变更', 'description': '并发分析'})).json()
                old = asyncio.create_task(one.post('/api/analyze', json={'changeId': change['id']}))
                await entered.wait()
                latest = await two.post('/api/analyze', json={'changeId': change['id']})
                release.set()
                assert (await old).status_code == 409
                assert (await one.get('/api/changes/' + change['id'] + '/analysis')).json() == latest.json()

    asyncio.run(run())


@pytest.fixture
def validation_workspace(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        system, module, case, change = seed(client)
        env = client.post('/api/environments', json={'name': '验证环境', 'secrets': {'TOKEN': 'validation-private'}}).json()
        yield client, {'system': system, 'module': module, 'case': case, 'change': change, 'env': env}


def validation(client, change_id):
    detail = client.get('/api/changes/' + change_id)
    assert detail.status_code == 200
    bootstrap = client.get('/api/bootstrap')
    assert bootstrap.status_code == 200
    listed = next(change for change in bootstrap.json()['changes'] if change['id'] == change_id)
    assert detail.json()['validation'] == listed['validation']
    assert 'validation-private' not in detail.text + bootstrap.text
    return detail.json()['validation']


def validation_run(client, assets, *, status='passed', finished=True, **scope):
    response = client.post('/api/runs', json={'name': '变更验证', 'changeId': assets['change']['id'],
                                              'environmentId': assets['env']['id'],
                                              **(scope or {'caseIds': [assets['case']['id']]})})
    assert response.status_code == 200
    run = response.json()
    if status != 'queued':
        # Simulate persisted history only; never call a runner or start a worker.
        store = client.app.state.store
        claimed = store.claim_run('validation-test')
        assert claimed['id'] == run['id']
        claimed.update(status=status, finishedAt='2026-01-01T00:00:00+00:00' if finished else None)
        assert store.update_run(claimed)
    return run


def test_change_validation_requires_analysis_and_preserves_manual_run_history(validation_workspace):
    client, assets = validation_workspace
    change_id = assets['change']['id']
    assert validation(client, change_id) == {'status': 'unanalysed'}
    run = validation_run(client, assets)
    assert validation(client, change_id) == {'status': 'unanalysed', 'lastRunId': run['id']}
    assert client.post('/api/analyze', json={'changeId': change_id}).status_code == 200
    # A manual run from before analysis is not retroactively a full change validation.
    assert validation(client, change_id) == {'status': 'unrun', 'lastRunId': run['id']}


@pytest.mark.parametrize('status,finished,expected', [
    ('queued', False, 'running'), ('running', False, 'running'),
    ('failed', True, 'failed'), ('error', True, 'failed'), ('cancelled', True, 'failed'),
    ('passed', True, 'passed'), ('passed', False, 'unrun'),
])
def test_change_validation_uses_current_snapshot_and_completed_status(validation_workspace, status, finished, expected):
    client, assets = validation_workspace
    change_id = assets['change']['id']
    assert client.post('/api/analyze', json={'changeId': change_id}).status_code == 200
    assert validation(client, change_id) == {'status': 'unrun'}
    run = validation_run(client, assets, status=status, finished=finished)
    assert validation(client, change_id) == {'status': expected, 'lastRunId': run['id']}


@pytest.mark.parametrize('kind,asset,changes', [
    ('changes', 'change', {'description': '新变更内容'}),
    ('cases', 'case', {'priority': 'P0'}), ('modules', 'module', {'paths': ['new/path/']}),
    ('systems', 'system', {'name': '新系统名称'}),
    ('environments', 'env', {'secrets': {'TOKEN': 'rotated-private-credential'}}),
])
def test_change_validation_invalidates_after_source_edits(validation_workspace, kind, asset, changes):
    client, assets = validation_workspace
    change_id = assets['change']['id']
    client.post('/api/analyze', json={'changeId': change_id})
    run = validation_run(client, assets)
    assert validation(client, change_id)['status'] == 'passed'
    response = client.put('/api/' + kind + '/' + assets[asset]['id'], json=dict(assets[asset], **changes))
    assert response.status_code == 200
    assert validation(client, change_id) == {'status': 'stale', 'lastRunId': run['id']}
    assert 'rotated-private-credential' not in client.get('/api/bootstrap').text


def test_reanalysis_does_not_revalidate_old_run_snapshot(validation_workspace):
    client, assets = validation_workspace
    change_id = assets['change']['id']
    client.post('/api/analyze', json={'changeId': change_id})
    old = validation_run(client, assets)
    client.put('/api/changes/' + change_id, json=dict(assets['change'], description='新的分析范围'))
    client.post('/api/analyze', json={'changeId': change_id})
    assert validation(client, change_id) == {'status': 'unrun', 'lastRunId': old['id']}
    current = validation_run(client, assets)
    assert validation(client, change_id) == {'status': 'passed', 'lastRunId': current['id']}


def test_validation_streams_history_once_per_bootstrap_and_latest_linked_run(validation_workspace):
    client, assets = validation_workspace
    store = client.app.state.store
    change_id = assets['change']['id']
    client.post('/api/analyze', json={'changeId': change_id})
    validation_run(client, assets)
    latest = validation_run(client, assets, status='failed')
    other = client.post('/api/changes', json={'title': '其它变更'}).json()
    for index in range(6):
        store.create_run({'name': 'unrelated-%d' % index})
    before = store.list_runs(), store.list('changes'), store.list('analyses')
    statements = []
    def observe(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)
    event.listen(store.engine, 'before_cursor_execute', observe)
    try:
        with patch.object(store, 'latest_runs_for_changes', wraps=store.latest_runs_for_changes) as history, \
                patch.object(store, 'list_runs', side_effect=AssertionError('Full history must not be loaded')):
            response = client.get('/api/bootstrap')
        history.assert_called_once_with({change_id, other['id']})
        job_selects = [sql for sql in statements if sql.startswith('SELECT') and 'jobs.payload' in sql]
        assert len(job_selects) == 2  # One five-run page, one validation scan for all changes.
        data = response.json()
        assert latest['id'] not in {run['id'] for run in data['runs']}
        changes = {change['id']: change['validation'] for change in data['changes']}
        assert changes[change_id] == {'status': 'failed', 'lastRunId': latest['id']}
        assert changes[other['id']] == {'status': 'unanalysed'}
        assert client.get('/api/changes/' + change_id).json()['validation'] == changes[change_id]
    finally:
        event.remove(store.engine, 'before_cursor_execute', observe)
    assert not any(sql.lstrip().upper().startswith(('INSERT', 'UPDATE', 'DELETE')) for sql in statements)
    assert (store.list_runs(), store.list('changes'), store.list('analyses')) == before


def test_bootstrap_validation_stops_at_newest_linked_run(validation_workspace):
    client, assets = validation_workspace
    store = client.app.state.store
    change_id = assets['change']['id']
    client.post('/api/analyze', json={'changeId': change_id})
    for index in range(47):
        store.create_run({'name': 'unrelated-%d' % index})
    latest = validation_run(client, assets, status='queued')
    with patch.object(store, '_job_value', wraps=store._job_value) as decrypt_run:
        response = client.get('/api/bootstrap')
    assert response.status_code == 200
    assert response.json()['changes'][0]['validation'] == {'status': 'running', 'lastRunId': latest['id']}
    assert decrypt_run.call_count == 6  # Five summaries plus one latest-associated run.


@pytest.mark.parametrize('analysis_patch', [{'sourceFingerprint': None}, {'stale': True}])
def test_invalid_execution_analysis_cannot_claim_validation_passed(validation_workspace, analysis_patch):
    client, assets = validation_workspace
    change_id = assets['change']['id']
    client.post('/api/analyze', json={'changeId': change_id})
    store = client.app.state.store
    validation_run(client, assets, status='queued')
    run = store.claim_run('validation-test')
    run['analysis'].update(analysis_patch)
    run.update(status='passed', finishedAt='2026-01-01T00:00:00+00:00')
    store.update_run(run)
    assert validation(client, change_id) == {'status': 'unrun', 'lastRunId': run['id']}


def test_partial_scope_is_not_complete_change_validation(validation_workspace):
    client, assets = validation_workspace
    change_id = assets['change']['id']
    client.post('/api/cases', json={'title': '第二条推荐用例', 'systemId': assets['system']['id'],
                                    'moduleId': assets['module']['id']})
    client.post('/api/analyze', json={'changeId': change_id})
    run = validation_run(client, assets)
    assert validation(client, change_id) == {'status': 'unrun', 'lastRunId': run['id']}


def test_scenario_steps_can_cover_recommended_cases(validation_workspace):
    client, assets = validation_workspace
    change_id = assets['change']['id']
    scenario = client.post('/api/scenarios', json={'name': '验证场景', 'steps': [{'caseId': assets['case']['id']}]}).json()
    client.post('/api/analyze', json={'changeId': change_id})
    run = validation_run(client, assets, scenarioIds=[scenario['id']])
    assert validation(client, change_id) == {'status': 'passed', 'lastRunId': run['id']}
    client.put('/api/scenarios/' + scenario['id'], json=dict(scenario, name='已编辑场景'))
    assert validation(client, change_id)['status'] == 'stale'


def test_public_analysis_carries_file_matches_and_tolerates_legacy_records(tmp_path):
    from backend.app import _public_analysis
    from backend.config import Config
    from backend.store import Store
    store = Store(Config(data_dir=tmp_path, run_worker=False))
    try:
        record = {'provider': 'rules', 'recommendations': [], 'scenarioIds': [], 'impactedModuleIds': [],
                  'risks': [], 'summary': 's', 'fileMatches': [{'path': 'a.py', 'moduleIds': []}]}
        assert _public_analysis(store, record, 'fp')['fileMatches'] == [{'path': 'a.py', 'moduleIds': []}]
        legacy = {k: v for k, v in record.items() if k != 'fileMatches'}
        assert _public_analysis(store, legacy, 'fp')['fileMatches'] == []
    finally:
        store.close()
