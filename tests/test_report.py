import json
from pathlib import Path


def test_report_exists():
    assert Path('backend/report.py').exists(), 'real execution report is not implemented'


def test_export_redacts_secrets_and_escapes_html():
    from backend.report import render_report, public_run
    run = {'id': 'r', 'name': '<script>alert(1)</script>', 'status': 'failed', 'stats': {'passed': 0, 'failed': 1}, 'snapshot': {'environment': {'secrets': {'token': 'my-super-secret'}}}, 'logs': ['Authorization my-super-secret'], 'results': [{'name': '<img src=x onerror=alert(2)>', 'status': 'failed', 'variables': {'accessToken': 'hidden-value'}, 'assertions': [{'name': '<b>unsafe</b>', 'passed': False}]}]}
    output = render_report(run, 'html')
    assert '<script>' not in output
    assert '<img src=x' not in output
    assert 'my-super-secret' not in output
    assert '&lt;script&gt;' in output
    data = json.loads(render_report(run, 'json'))
    assert 'snapshot' not in data
    assert data['results'][0]['variables']['accessToken'] == '[REDACTED]'
    assert 'my-super-secret' not in render_report(run, 'md')
    assert public_run(run)['logs'] == ['Authorization [REDACTED]']


def test_generated_response_tokens_are_redacted_without_environment_secret():
    from backend.report import public_run
    run = {'results': [{'response': {'status': 200, 'body': '{"accessToken":"dynamic-secret","user":"demo"}'}}]}
    output = public_run(run)
    assert 'dynamic-secret' not in json.dumps(output)
    assert 'demo' in json.dumps(output)


def test_json_response_secret_is_also_removed_from_plain_logs():
    from backend.report import public_run, render_report
    run = {'results': [{'response': {'status': 200, 'body': '{"accessToken":"fresh-secret-921"}'},
                        'logs': ['received fresh-secret-921']}], 'logs': ['fresh-secret-921']}
    assert 'fresh-secret-921' not in json.dumps(public_run(run))
    assert 'fresh-secret-921' not in render_report(run, 'html')


def test_report_preserves_auth_metadata_words_and_structural_ids():
    from backend.report import public_run
    run = {'id': 'token-run', 'snapshot': {'collection': {
        'auth': {'type': 'bearer', 'bearer': [{'key': 'token', 'value': 'private-credential', 'type': 'string'}]}}},
        'results': [{'caseId': 'token-case', 'logs': ['token string bearer private-credential']}]}
    result = public_run(run)
    assert result['id'] == 'token-run'
    assert result['results'][0]['caseId'] == 'token-case'
    assert result['results'][0]['logs'] == ['token string bearer [REDACTED]']


def test_report_hides_newman_transport_metadata_but_keeps_user_values():
    from backend.report import public_run
    key = '__regression_newman_scope__'
    metadata = {'format': 'regression-newman-scopes/v1', 'collections': {},
                'environment': [{'key': 'token', 'value': 'dynamic-private'}], 'exported': {}}
    run = {'results': [{'variables': {key: 'user-value', key + '1': metadata},
                        'logs': ['dynamic-private']}]}
    result = public_run(run)
    assert result['results'][0]['variables'] == {key: 'user-value'}
    assert result['results'][0]['logs'] == ['[REDACTED]']


def test_public_api_hides_transport_metadata_without_losing_redaction(tmp_path):
    from backend.app import _public
    from backend.config import Config
    from backend.store import Store
    key = '__regression_newman_scope__'
    metadata = {'format': 'regression-newman-scopes/v1', 'collections': {},
                'environment': [{'key': 'token', 'value': 'dynamic-private'}], 'exported': {}}
    store = Store(Config(data_dir=tmp_path, run_worker=False))
    try:
        result = _public(store, {'results': [{'variables': {key: 'user-value', key + '1': metadata},
                                             'logs': ['dynamic-private']}]})
        assert result['results'][0]['variables'] == {key: 'user-value'}
        assert result['results'][0]['logs'] == ['[REDACTED]']
    finally:
        store.close()


def test_report_shows_execution_context_and_failure_first_summary():
    from backend.report import render_report
    run = {'id': 'r', 'name': 'daily', 'status': 'failed',
           'environmentName': '联调环境', 'changeTitle': '登录字段调整',
           'stats': {'total': 3, 'passed': 1, 'failed': 1, 'blocked': 1},
           'results': [{'name': '通过用例', 'status': 'passed', 'assertions': []},
                       {'name': '失败用例', 'status': 'failed', 'error': 'Expected 503; received 200', 'assertions': []},
                       {'name': '阻塞用例', 'status': 'blocked', 'error': 'manual case', 'assertions': []}],
           'logs': []}
    md = render_report(run, 'md')
    assert '联调环境' in md and '登录字段调整' in md
    assert '总计 3' in md and '失败 1' in md and '阻塞 1' in md
    assert md.index('## 失败与阻塞') < md.index('## 通过用例')
    assert 'Expected 503; received 200' in md.split('## 失败与阻塞')[1].split('## 通过用例')[0]


def test_scenario_steps_are_labelled_in_order():
    from backend.report import render_report
    run = {'id': 'r', 'name': 'chain', 'status': 'failed', 'logs': [],
           'results': [{'name': '主链路', 'status': 'failed', 'steps': [
               {'name': '登录', 'status': 'passed', 'assertions': []},
               {'name': '支付', 'status': 'failed', 'error': '余额不足', 'assertions': []}]}]}
    md = render_report(run, 'md')
    assert '步骤 1 · 登录' in md and '步骤 2 · 支付' in md


def test_report_render_times_in_shanghai_wall_clock():
    from backend.report import render_report
    run = {'id': 'r', 'name': 'x', 'status': 'passed', 'results': [], 'logs': [],
           'startedAt': '2026-12-10T10:00:00+00:00', 'finishedAt': '2026-12-10T10:05:00Z'}
    for kind in ('md', 'html'):
        output = render_report(run, kind)
        assert '2026-12-10 18:00:00' in output
        assert '2026-12-10 18:05:00' in output


def test_display_time_keeps_unparseable_values():
    from backend.report import display_time
    assert display_time('未开始') == '未开始'
    assert display_time(None) is None
    assert display_time('2026-12-10T10:00:00') == '2026-12-10 18:00:00'


def test_html_report_uses_light_product_theme():
    from backend.report import render_report
    out = render_report({'id': 'r', 'name': 'x', 'status': 'passed', 'results': [], 'logs': []}, 'html')
    assert '#0a0e16' not in out
    assert '#f2f4f7' in out and '#0c1424' in out


def test_report_shows_expected_and_actual_for_passed_assertions():
    from backend.report import render_report
    run = {'id': 'r', 'name': 'pass', 'status': 'passed', 'logs': [],
           'stats': {'total': 1, 'passed': 1, 'failed': 0, 'blocked': 0, 'skipped': 0},
           'results': [{'name': '健康检查', 'status': 'passed', 'assertions': [
               {'name': 'status', 'passed': True, 'expected': 200, 'actual': 200},
               {'name': 'json: code', 'passed': True, 'expected': 0, 'actual': 0}]}]}
    for kind in ('html', 'md'):
        out = render_report(run, kind)
        assert '期望 200' in out and '实际 200' in out
        assert '期望 0' in out and '实际 0' in out
    # 旧结果没有 expected/actual 时不得报错或伪造值。
    legacy = {'id': 'r', 'name': 'legacy', 'status': 'passed', 'logs': [],
              'results': [{'name': '旧结果', 'status': 'passed', 'assertions': [{'name': 'status', 'passed': True}]}]}
    assert '旧结果' in render_report(legacy, 'html')


def test_report_labels_skipped_and_keeps_it_out_of_failures():
    from backend.report import render_report
    run = {'id': 'r', 'name': 'skip', 'status': 'passed', 'logs': [],
           'stats': {'total': 2, 'passed': 1, 'failed': 0, 'blocked': 0, 'skipped': 1},
           'results': [{'name': '通过项', 'status': 'passed', 'assertions': []},
                       {'name': 'Agent 对话', 'status': 'skipped', 'skipReason': '环境缺少变量 DASHSCOPE_API_KEY'}]}
    for kind in ('html', 'md'):
        out = render_report(run, kind)
        assert '跳过' in out and 'DASHSCOPE_API_KEY' in out
        assert '总计 2' in out and '跳过 1' in out
    assert '失败与阻塞' not in render_report(run, 'md')


def test_report_contains_scenario_steps_and_actual_assertions():
    from backend.report import render_report
    run = {'id': 'r', 'name': 'chain', 'status': 'failed', 'results': [{'name': '主链路', 'status': 'failed', 'steps': [{'name': '登录', 'status': 'passed', 'assertions': [{'name': 'status = 200', 'passed': True}]}, {'name': '支付', 'status': 'failed', 'error': '余额不足', 'assertions': []}]}], 'logs': []}
    for kind in ('html', 'md', 'json'):
        report = render_report(run, kind)
        assert '余额不足' in report
        assert 'status = 200' in report


def test_report_shows_request_response_variables_and_retries():
    from backend.report import render_report
    run = {'id': 'r', 'name': 'api', 'status': 'failed', 'logs': [],
           'results': [{'name': '创建订单', 'status': 'failed', 'durationMs': 120,
                        'request': {'method': 'POST', 'url': 'http://svc/api/orders',
                                    'headers': {'Content-Type': 'application/json'}, 'body': '{"sku": 7}'},
                        'response': {'status': 500, 'headers': {'content-type': 'application/json'},
                                     'body': '{"error": "库存不足"}'},
                        'assertions': [{'name': 'status: 200', 'passed': False, 'error': '期望 200，实际 500'}],
                        'variables': {'orderId': 7},
                        'attempts': [{'status': 'failed', 'durationMs': 60, 'error': '第一次失败'},
                                     {'status': 'failed', 'durationMs': 60, 'error': '第二次失败'}]}]}
    for kind in ('html', 'md'):
        out = render_report(run, kind)
        assert 'POST' in out and 'http://svc/api/orders' in out
        assert '库存不足' in out and '期望 200，实际 500' in out
        assert 'orderId' in out and '重试历史' in out and '第一次失败' in out
    data = json.loads(render_report(run, 'json'))
    assert data['results'][0]['request']['method'] == 'POST'
    assert data['results'][0]['response']['status'] == 500


def test_report_shows_scenario_execution_path_and_variable_handoff():
    from backend.report import render_report
    run = {'id': 'r', 'name': 'chain', 'status': 'failed', 'logs': [],
           'results': [{'name': '订单主链路', 'status': 'failed', 'assertions': [], 'steps': [
               {'name': '登录', 'status': 'passed', 'variables': {'orderId': 'o-1'}, 'assertions': []},
               {'name': '下单', 'status': 'failed', 'error': '余额不足', 'assertions': []}]}]}
    for kind in ('html', 'md'):
        out = render_report(run, kind)
        assert '执行路径' in out
        assert 'orderId' in out and 'o-1' in out
        assert '步骤 2「下单」：余额不足' in out


def test_request_credentials_are_redacted_in_all_formats():
    from backend.report import render_report
    run = {'id': 'r', 'name': 'x', 'status': 'passed', 'logs': [],
           'snapshot': {'environment': {'secrets': {'apiToken': 'sk-live-123'}}},
           'results': [{'name': 'c', 'status': 'passed', 'assertions': [],
                        'request': {'method': 'GET', 'url': 'http://svc/api?token=sk-live-123',
                                    'headers': {'Authorization': 'Bearer sk-live-123'}, 'body': None},
                        'response': {'status': 200, 'body': '{"token": "sk-live-123"}'}}]}
    for kind in ('html', 'md', 'json'):
        assert 'sk-live-123' not in render_report(run, kind)


def test_report_shows_browser_execution_path_and_escapes_bodies():
    from backend.report import render_report
    run = {'id': 'r', 'name': 'ui', 'status': 'passed', 'logs': [],
           'results': [{'name': 'UI 检查', 'status': 'passed', 'assertions': [],
                        'browserSteps': [{'action': 'goto', 'value': 'http://svc/page'},
                                         {'action': 'fill', 'selector': '#name', 'value': 'Runner'}],
                        'request': {'method': 'POST', 'url': 'http://svc/page', 'headers': {},
                                    'body': '<script>alert(1)</script>'}}]}
    for kind in ('html', 'md'):
        out = render_report(run, kind)
        assert '浏览器执行路径' in out and 'goto' in out and '#name' in out
    out = render_report(run, 'html')
    assert '<script>' not in out
    assert '&lt;script&gt;' in out
