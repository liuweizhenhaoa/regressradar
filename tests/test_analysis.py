import asyncio
import json

MODULES = [
    {'id': 'billing', 'name': 'Billing', 'systemId': 'shop', 'paths': ['src/billing/'], 'dependencies': []},
    {'id': 'checkout', 'name': 'Checkout', 'systemId': 'shop', 'paths': ['src/checkout/**'], 'dependencies': ['billing']},
    {'id': 'other', 'name': 'Other', 'systemId': 'shop', 'paths': ['src/other'], 'dependencies': []},
]
CASES = [
    {'id': 'bill-case', 'title': 'Bill', 'moduleId': 'billing', 'systemId': 'shop', 'priority': 'P1', 'request': {'body': 'NEVER_SEND_BODY', 'headers': {'Authorization': 'SECRET'}}},
    {'id': 'checkout-case', 'title': 'Checkout', 'moduleId': 'checkout', 'systemId': 'shop', 'priority': 'P0'},
    {'id': 'other-case', 'title': 'Other', 'moduleId': 'other', 'systemId': 'shop', 'priority': 'P1'},
]
SCENARIOS = [{'id': 'flow', 'name': 'Flow', 'steps': [{'caseId': 'checkout-case'}]}]
CHANGE = {'id': 'change', 'title': 'Billing update', 'description': '', 'modules': [], 'diff': 'diff --git a/src/billing/pay.py b/src/billing/pay.py\n--- a/src/billing/pay.py\n+++ b/src/billing/pay.py\n+TOKEN=NEVER_SEND_DIFF_BODY'}


def test_rules_derive_path_impact_and_reverse_dependency_closure():
    from backend.analysis import rule_analysis
    result = rule_analysis(CHANGE, MODULES, CASES, SCENARIOS)
    assert result['provider'] == 'rules'
    assert set(result['impactedModuleIds']) == {'billing', 'checkout'}
    assert {r['caseId'] for r in result['recommendations']} == {'bill-case', 'checkout-case'}
    assert result['scenarioIds'] == ['flow']
    assert all(r['reason'] and 0 <= r['score'] <= 100 for r in result['recommendations'])
    assert rule_analysis({'modules': [], 'diff': ''}, MODULES, CASES, SCENARIOS)['recommendations'] == []


def test_system_dependencies_expand_downstream_without_duplicate_module_edges():
    from backend.analysis import rule_analysis, analyze
    systems = [{'id': 'billing-system', 'dependencies': []},
               {'id': 'checkout-system', 'dependencies': ['billing-system']},
               {'id': 'portal-system', 'dependencies': ['checkout-system']},
               {'id': 'unrelated', 'dependencies': []}]
    modules = [{'id': 'billing', 'systemId': 'billing-system'},
               {'id': 'checkout', 'systemId': 'checkout-system'},
               {'id': 'portal', 'systemId': 'portal-system'},
               {'id': 'other', 'systemId': 'unrelated'}]
    cases = [{'id': 'c-' + m['id'], 'moduleId': m['id'], 'systemId': m['systemId']} for m in modules]
    cases.append({'id': 'unmapped-checkout', 'systemId': 'checkout-system'})
    change = {'modules': ['billing']}
    result = rule_analysis(change, modules, cases, [], systems=systems)
    assert set(result['impactedModuleIds']) == {'billing', 'checkout', 'portal'}
    assert {r['caseId'] for r in result['recommendations']} == {'c-billing', 'c-checkout', 'c-portal', 'unmapped-checkout'}
    assert '系统' in next(r['reason'] for r in result['recommendations'] if r['caseId'] == 'c-checkout')
    assert asyncio.run(analyze(change, modules, cases, [], {'enabled': False}, systems=systems)) == result
    systems[0]['dependencies'] = ['portal-system']
    assert set(rule_analysis(change, modules, cases, [], systems=systems)['impactedModuleIds']) == {'billing', 'checkout', 'portal'}


def test_rule_explanations_use_names_and_distinguish_system_scope_from_propagation():
    from backend.analysis import rule_analysis
    systems = [{'id': 'shop', 'name': '交易系统', 'dependencies': []}]
    cases = CASES + [{'id': 'unmapped', 'systemId': 'shop', 'title': '系统检查'}]
    result = rule_analysis(CHANGE, MODULES, cases, [], systems=systems)
    reasons = {r['caseId']: r['reason'] for r in result['recommendations']}
    assert 'Billing' in reasons['bill-case'] and '代码路径' in reasons['bill-case']
    assert 'Checkout' in reasons['checkout-case'] and '能力依赖' in reasons['checkout-case']
    assert '交易系统' in reasons['unmapped'] and '未关联能力' in reasons['unmapped']
    assert '传播' not in reasons['unmapped'] and 'None' not in reasons['unmapped']
    assert '影响' in result['summary'] and '推荐' in result['summary']
    risks = rule_analysis(CHANGE, MODULES, [], [], systems=systems)['risks']
    assert any('Billing' in risk and '用例' in risk for risk in risks)
    assert '未匹配' in rule_analysis({}, MODULES, [], [])['risks'][0]


def test_explicit_module_impact_and_cycle_terminate():
    from backend.analysis import rule_analysis
    modules = [dict(MODULES[0], dependencies=['checkout']), MODULES[1]]
    assert set(rule_analysis({'modules': ['billing']}, modules, CASES, SCENARIOS)['impactedModuleIds']) == {'billing', 'checkout'}


def test_llm_uses_bounded_metadata_and_validates_identifiers():
    import httpx
    import pytest
    from backend.analysis import analyze, AnalysisError
    seen = []
    response_data = {'recommendations': [{'caseId': 'bill-case', 'score': 90, 'reason': 'Billing changed'}], 'scenarioIds': [], 'impactedModuleIds': ['billing'], 'risks': [], 'summary': 'Check billing'}

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(response_data)}}]})

    settings = {'enabled': True, 'baseUrl': 'https://llm.test/v1', 'model': 'company-model', 'apiKey': 'PRIVATE_API_KEY'}
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result = await analyze(CHANGE, MODULES, CASES, SCENARIOS, settings, client=client)
            assert result['provider'] == 'llm'
            response_data['recommendations'][0]['caseId'] = 'invented'
            with pytest.raises(AnalysisError):
                await analyze(CHANGE, MODULES, CASES, SCENARIOS, settings, client=client)
    asyncio.run(run())
    assert str(seen[0].url) == 'https://llm.test/v1/chat/completions'
    sent = seen[0].content.decode()
    assert 'NEVER_SEND' not in sent and 'SECRET' not in sent and 'PRIVATE_API_KEY' not in sent
    assert seen[0].headers['Authorization'] == 'Bearer PRIVATE_API_KEY'


def test_llm_failure_never_silently_falls_back_to_rules():
    import httpx
    import pytest
    from backend.analysis import analyze, AnalysisError
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(503))) as client:
            with pytest.raises(AnalysisError, match='AI 服务返回 HTTP 503'):
                await analyze(CHANGE, MODULES, CASES, SCENARIOS, {'enabled': True, 'baseUrl': 'https://llm.test/v1', 'model': 'm', 'apiKey': 'secret'}, client=client)
    asyncio.run(run())


def test_rule_analysis_reports_file_level_matches_and_unmatched_paths():
    from backend.analysis import rule_analysis
    modules = [{'id': 'm1', 'name': '登录', 'systemId': 's1', 'paths': ['services/identity/login.py'], 'dependencies': []}]
    change = {'diff': 'diff --git a/services/identity/login.py b/services/identity/login.py\n'
                      '--- a/services/identity/login.py\n+++ b/services/identity/login.py\n@@ -1,2 +1,3 @@\n+x\n'
                      'diff --git a/services/legacy/unknown.py b/services/legacy/unknown.py\n'
                      '--- /dev/null\n+++ b/services/legacy/unknown.py\n@@ -0,0 +1,2 @@\n+y\n', 'modules': []}
    result = rule_analysis(change, modules, [], [])
    assert result['fileMatches'] == [{'path': 'services/identity/login.py', 'moduleIds': ['m1']},
                                     {'path': 'services/legacy/unknown.py', 'moduleIds': []}]
    assert any('services/legacy/unknown.py' in risk for risk in result['risks'])


def test_analysis_schema_carries_file_matches():
    from backend.schemas import AnalysisResult
    result = AnalysisResult(recommendations=[], scenarioIds=[], impactedModuleIds=[], risks=[], summary='s')
    assert result.fileMatches == []


def test_smoke_cases_downweighted_and_business_ranked_first():
    from backend.analysis import rule_analysis
    modules = [{'id': 'orders', 'name': '下单能力', 'systemId': 'shop', 'paths': ['src/orders/'], 'dependencies': []}]
    cases = [
        {'id': 'biz', 'title': '创建订单', 'moduleId': 'orders', 'systemId': 'shop', 'priority': 'P0',
         'automation': 'http', 'request': {'method': 'POST', 'url': '/orders?token=SECRET_QUERY'}},
        {'id': 'health', 'title': '健康检查', 'moduleId': 'orders', 'systemId': 'shop', 'priority': 'P0',
         'automation': 'http', 'request': {'method': 'GET', 'url': '{{baseUrl}}/health'}},
        {'id': 'ping', 'title': '探活', 'moduleId': 'orders', 'systemId': 'shop', 'priority': 'P2',
         'automation': 'http', 'request': {'method': 'GET', 'url': 'http://127.0.0.1:8766/ping'}},
        {'id': 'smoke-title', 'title': '冒烟-查询订单', 'moduleId': 'orders', 'systemId': 'shop', 'priority': 'P1',
         'automation': 'http', 'request': {'method': 'GET', 'url': '/orders/list'}},
    ]
    result = rule_analysis({'modules': ['orders'], 'diff': ''}, modules, cases, [])
    recs = {r['caseId']: r for r in result['recommendations']}
    assert recs['biz']['score'] == 95
    assert recs['health']['score'] <= 40 and recs['ping']['score'] <= 40 and recs['smoke-title']['score'] <= 40
    assert '降权' in recs['health']['reason'] and '降权' in recs['ping']['reason'] and '降权' in recs['smoke-title']['reason']
    assert result['recommendations'][0]['caseId'] == 'biz'


def test_reason_appends_request_summary_without_query_values():
    from backend.analysis import rule_analysis
    modules = [{'id': 'orders', 'name': '下单能力', 'systemId': 'shop', 'paths': [], 'dependencies': []}]
    cases = [
        {'id': 'biz', 'title': '创建订单', 'moduleId': 'orders', 'systemId': 'shop', 'priority': 'P0',
         'automation': 'http', 'request': {'method': 'POST', 'url': '/orders?token=SECRET_QUERY#frag'}},
        {'id': 'manual', 'title': '人工核对', 'moduleId': 'orders', 'systemId': 'shop', 'priority': 'P1',
         'automation': 'manual'},
    ]
    result = rule_analysis({'modules': ['orders'], 'diff': ''}, modules, cases, [])
    reasons = {r['caseId']: r['reason'] for r in result['recommendations']}
    assert '请求 POST /orders。' in reasons['biz']
    assert 'SECRET_QUERY' not in reasons['biz'] and 'frag' not in reasons['biz']
    assert '请求' not in reasons['manual']
