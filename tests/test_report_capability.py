"""P1-3 报告按能力聚合：capability_summary 纯函数、报告分节、run 详情与导出端点。"""
import json

from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Config
from backend.report import capability_summary, render_report


def _index(**entries):
    return entries


def _result(rid, case_id, status, name=None, error=None):
    return {'id': rid, 'caseId': case_id, 'name': name or case_id, 'status': status,
            'assertions': [], **({'error': error} if error else {})}


def test_summary_groups_cases_by_capability_with_counts():
    index = _index(c1={'moduleId': 'm1', 'capability': '下单', 'system': '交易'},
                   c2={'moduleId': 'm1', 'capability': '下单', 'system': '交易'},
                   c3={'moduleId': 'm2', 'capability': '退款', 'system': '交易'})
    groups = capability_summary([_result('r1', 'c1', 'passed'), _result('r2', 'c2', 'failed', error='余额不足'),
                                 _result('r3', 'c3', 'passed')], index)
    assert [g['capability'] for g in groups] == ['下单', '退款']
    order = groups[0]
    assert order['moduleId'] == 'm1' and order['system'] == '交易'
    assert (order['total'], order['passed'], order['failed'], order['blocked']) == (2, 1, 1, 0)
    assert order['status'] == 'failed'
    assert groups[1]['status'] == 'passed'
    assert order['items'][1]['error'] == '余额不足'
    assert order['items'][0]['resultId'] == 'r1' and order['items'][0]['source'] is None
    assert order['items'][0]['stepId'] is None


def test_scenario_steps_expand_with_source_label_and_result_id():
    index = _index(c1={'moduleId': 'm1', 'capability': '登录', 'system': '交易'},
                   c2={'moduleId': 'm2', 'capability': '下单', 'system': '交易'})
    scenario = {'id': 'r-s', 'scenarioId': 's', 'name': '主链路', 'status': 'failed', 'assertions': [],
                'steps': [_result('r-s-0', 'c1', 'passed', name='登录用例'),
                          _result('r-s-1', 'c2', 'failed', name='下单用例', error='库存不足')]}
    groups = capability_summary([scenario], index)
    assert {g['capability'] for g in groups} == {'登录', '下单'}
    place = next(g for g in groups if g['capability'] == '下单')
    item = place['items'][0]
    assert item['source'] == '场景「主链路」· 步骤 2'
    assert item['stepId'] == 'r-s-1'
    assert item['resultId'] == 'r-s' and item['name'] == '下单用例' and item['error'] == '库存不足'
    assert place['status'] == 'failed'


def test_unassigned_and_unknown_capability_buckets():
    index = _index(c1={'moduleId': None, 'capability': None, 'system': None},
                   c2={'moduleId': 'ghost', 'capability': None, 'system': None})
    groups = capability_summary([_result('r1', 'c1', 'passed'), _result('r2', 'c2', 'passed'),
                                 _result('r3', 'deleted-case', 'passed')], index)
    names = [g['capability'] for g in groups]
    assert names.count('未关联能力') == 1 and '未知能力' in names
    unassigned = next(g for g in groups if g['capability'] == '未关联能力')
    assert unassigned['moduleId'] is None and unassigned['total'] == 2
    unknown = next(g for g in groups if g['capability'] == '未知能力')
    assert unknown['moduleId'] == 'ghost' and unknown['total'] == 1


def test_groups_sorted_failed_first_and_verdict_priority():
    index = _index(**{f'c{i}': {'moduleId': f'm{i}', 'capability': name, 'system': 'S'}
                      for i, name in enumerate(['甲', '乙', '丙', '丁'])})
    results = [_result('r0', 'c0', 'passed'), _result('r1', 'c1', 'blocked'),
               _result('r2', 'c2', 'running'), _result('r3', 'c3', 'error')]
    groups = capability_summary(results, index)
    assert [g['capability'] for g in groups] == ['丁', '乙', '丙', '甲']
    assert [g['status'] for g in groups] == ['failed', 'blocked', 'pending', 'passed']


def test_md_and_html_report_gain_capability_section_without_touching_result_lines():
    index = _index(c1={'moduleId': 'm1', 'capability': '下单', 'system': '交易系统'},
                   c2={'moduleId': 'm2', 'capability': '退款', 'system': '交易系统'})
    run = {'id': 'r', 'name': '能力报告', 'status': 'failed', 'logs': [],
           'results': [_result('r1', 'c1', 'passed', name='创建订单'),
                       {'id': 'r-s', 'scenarioId': 's', 'name': '退款链路', 'status': 'failed', 'assertions': [],
                        'steps': [_result('r-s-0', 'c2', 'failed', name='发起退款', error='余额不足')]}]}
    plain = render_report(run, 'md')
    md = render_report(run, 'md', case_index=index)
    assert '## 能力汇总' not in plain
    assert '## 能力汇总' in md and '能力「下单」' in md and '交易系统' in md
    assert '场景「退款链路」· 步骤 1' in md
    assert md.count('结果：') == plain.count('结果：')
    assert md.index('## 能力汇总') < md.index('## 失败与阻塞') < md.index('## 创建订单')
    html = render_report(run, 'html', case_index=index)
    assert '<h2>能力汇总</h2>' in html and '能力「下单」' in html


def test_report_distinguishes_execution_item_stats_from_leaf_counts():
    index = _index(c1={'moduleId': 'm1', 'capability': '下单', 'system': '交易'})
    stats = {'total': 2, 'passed': 2, 'failed': 0, 'blocked': 0}
    run = {'id': 'r', 'name': '混合执行', 'status': 'passed', 'stats': stats, 'logs': [],
           'results': [_result('standalone', 'c1', 'passed'),
                       {'id': 'scenario', 'name': '场景', 'status': 'passed', 'steps': [
                           _result('step1', 'c1', 'passed'), _result('step2', 'c1', 'passed')]}]}
    for format in ('md', 'html'):
        report = render_report(run, format, case_index=index)
        assert '执行项统计（独立用例或场景）' in report
        assert '能力计数单位：叶子用例/步骤' in report
        assert '总计 2' in report
        assert '用例统计' not in report
    data = json.loads(render_report(run, 'json', case_index=index))
    assert data['stats'] == stats and data['capabilitySummary'][0]['total'] == 3
    assert [item['stepId'] for item in data['capabilitySummary'][0]['items']] == [None, 'step1', 'step2']


def test_json_report_includes_capability_summary():
    index = _index(c1={'moduleId': 'm1', 'capability': '下单', 'system': '交易'})
    run = {'id': 'r', 'name': 'x', 'status': 'passed', 'logs': [], 'results': [_result('r1', 'c1', 'passed')]}
    data = json.loads(render_report(run, 'json', case_index=index))
    assert data['capabilitySummary'][0]['capability'] == '下单'
    assert 'capabilitySummary' not in json.loads(render_report(run, 'json'))


def _workspace(client):
    system = client.post('/api/systems', json={'name': '交易系统', 'code': 'trade'}).json()
    module = client.post('/api/modules', json={'name': '下单能力', 'systemId': system['id']}).json()
    env = client.post('/api/environments', json={'name': '联调', 'variables': {'baseUrl': 'http://127.0.0.1:8766'},
                                                 'secrets': {'token': 'cap-secret'}}).json()

    def case(title, module_id=None):
        return client.post('/api/cases', json={'title': title, 'systemId': system['id'],
                                               **({'moduleId': module_id} if module_id else {}),
                                               'type': 'API', 'automation': 'http',
                                               'request': {'method': 'GET', 'url': '/health'},
                                               'assertions': [{'type': 'status', 'expected': 200}]}).json()
    return system, module, env, case


def _finish(store, run_id, results, status):
    store.claim_run('report-capability-test')
    run = store.get_run(run_id)
    run['results'] = results
    run['status'] = status
    run['stats'] = {'total': len(results), 'passed': sum(r['status'] == 'passed' for r in results),
                    'failed': sum(r['status'] in ('failed', 'error') for r in results),
                    'blocked': sum(r['status'] == 'blocked' for r in results)}
    store.update_run(run)


def test_run_detail_and_report_endpoint_aggregate_by_capability(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        system, module, env, case = _workspace(client)
        assigned = case('创建订单', module['id'])
        loose = case('游离用例')
        created = client.post('/api/runs', json={'name': '能力聚合任务', 'environmentId': env['id'],
                                                 'caseIds': [assigned['id'], loose['id']]}).json()
        _finish(app.state.store, created['id'],
                [_result('r1', assigned['id'], 'failed', name='创建订单', error='cap-secret 泄漏检查'),
                 _result('r2', loose['id'], 'passed', name='游离用例')], 'failed')
        detail = client.get('/api/runs/' + created['id']).json()
        summary = detail['capabilitySummary']
        assert [g['capability'] for g in summary] == ['下单能力', '未关联能力']
        assert summary[0]['system'] == '交易系统' and summary[0]['status'] == 'failed'
        assert 'cap-secret' not in json.dumps(summary, ensure_ascii=False)
        assert summary[0]['items'][0]['error'] == '[REDACTED] 泄漏检查'
        md = client.get('/api/runs/' + created['id'] + '/report', params={'format': 'md'}).text
        assert '## 能力汇总' in md and '能力「下单能力」' in md and '未关联能力' in md
        assert 'cap-secret' not in md
        data = json.loads(client.get('/api/runs/' + created['id'] + '/report', params={'format': 'json'}).text)
        assert data['capabilitySummary'][0]['capability'] == '下单能力'


def test_run_without_snapshot_still_reports_unassigned(tmp_path):
    app = create_app(Config(data_dir=tmp_path, run_worker=False))
    with TestClient(app, base_url='http://127.0.0.1') as client:
        _, _, env, case = _workspace(client)
        created = client.post('/api/runs', json={'name': '旧任务', 'environmentId': env['id'],
                                                 'caseIds': [case('旧用例')['id']]}).json()
        store = app.state.store
        store.claim_run('report-capability-test')
        run = store.get_run(created['id'])
        run['snapshot'] = {}
        store.update_run(run)
        _finish(store, created['id'], [_result('r1', 'gone', 'passed', name='旧用例')], 'passed')
        summary = client.get('/api/runs/' + created['id']).json()['capabilitySummary']
        assert len(summary) == 1 and summary[0]['capability'] == '未关联能力'