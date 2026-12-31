"""示例项目一键配置：一个可立即执行的「商城订单」小项目，含系统/域/能力/环境/用例/场景/套件。

环境地址指向本服务内置的演示接口 /api/demo/orders，加载后无需外部依赖即可真实执行：
- 数据驱动用例按两组入参各跑一次（查询订单）；
- 异常用例验证 404 与业务码；
- 创建订单后由回归场景提取 orderId 再回查；
- 套件「示例 · 下单冒烟」一键发起。

纯规划 + 直接落库；不覆盖同名示例：已存在 code=demo-mall 的系统时返回 409 提示。
"""
import secrets

DEMO_SYSTEM_CODE = 'demo-mall'
DEMO_TAG = '示例'
EXISTING_ORDER_IDS = {'1001': {'amount': 99.0, 'sku': 'SKU-001', 'quantity': 1, 'status': 'PAID'},
                      '1002': {'amount': 199.5, 'sku': 'SKU-002', 'quantity': 2, 'status': 'PAID'}}


def demo_order(order_id):
    """内置演示接口的确定性响应：(HTTP 状态码, 响应体)。"""
    if order_id in EXISTING_ORDER_IDS:
        data = {'id': order_id, **EXISTING_ORDER_IDS[order_id]}
        return 200, {'code': 0, 'message': 'ok', 'data': data}
    if order_id.startswith('D') and len(order_id) >= 5:
        # 创建接口生成的单号（D 开头）总能查到，保持演示流程无状态可重复执行。
        return 200, {'code': 0, 'message': 'ok',
                     'data': {'id': order_id, 'amount': 0.0, 'sku': 'SKU-DEMO', 'quantity': 1, 'status': 'CREATED'}}
    return 404, {'code': 40400, 'message': '订单不存在', 'data': None}


def create_demo_order(payload):
    """内置演示接口：创建订单，返回 (HTTP 状态码, 响应体)。"""
    if not isinstance(payload, dict):
        return 400, {'code': 40000, 'message': '请求体必须是 JSON 对象'}
    sku = payload.get('sku')
    quantity = payload.get('quantity', 1)
    if not isinstance(sku, str) or not sku.strip():
        return 400, {'code': 40000, 'message': 'sku 不能为空'}
    if not isinstance(quantity, int) or isinstance(quantity, bool) or not 1 <= quantity <= 99:
        return 400, {'code': 40000, 'message': 'quantity 必须是 1-99 的整数'}
    order_id = 'D' + secrets.token_hex(3).upper()
    return 201, {'code': 0, 'message': 'ok',
                 'data': {'id': order_id, 'sku': sku.strip(), 'quantity': quantity, 'status': 'CREATED'}}


def demo_project(base_url):
    """返回待落库的示例项目定义；base_url 为内置演示接口所在服务地址。"""
    base_url = base_url.rstrip('/')
    return {
        'name': '商城订单',
        'code': DEMO_SYSTEM_CODE,
        'description': '内置示例项目：商城订单查询与创建，可直接一键执行冒烟套件。',
        'domain': {'name': '交易核心', 'description': '订单查询与创建链路'},
        'modules': [
            {'key': 'query', 'name': '订单查询', 'paths': ['services/orders/query.py'],
             'dependencies': []},
            {'key': 'create', 'name': '订单创建', 'paths': ['services/orders/create.py'],
             'dependencies': ['query']},
        ],
        'environment': {'name': '示例环境（内置演示接口）', 'baseUrl': base_url, 'variables': {}},
        'cases': [
            {
                'key': 'query-dataset', 'module': 'query', 'title': '查询订单（按入参展开）',
                'owner': '示例', 'priority': 'P0',
                'request': {'method': 'GET', 'url': '{{baseUrl}}/api/demo/orders/{{orderId}}'},
                'assertions': [
                    {'type': 'status', 'expected': 200},
                    {'type': 'json', 'path': 'data.id', 'op': 'exists', 'expected': True},
                    {'type': 'json', 'path': 'data.status', 'op': 'eq', 'expected': 'PAID'},
                    {'type': 'json', 'path': 'data.amount', 'op': 'gte', 'expected': 0},
                ],
                'datasets': [
                    {'label': '普通订单', 'values': {'orderId': '1001'}},
                    {'label': '大额订单', 'values': {'orderId': '1002'}},
                ],
                'steps': 'GET /api/demo/orders/{{orderId}}，分别用 orderId=1001 与 1002 各执行一次。',
                'expected': '两次都返回 200，data.id 存在且 data.status 为 PAID。',
            },
            {
                'key': 'query-missing', 'module': 'query', 'title': '查询不存在的订单', 'priority': 'P1',
                'request': {'method': 'GET', 'url': '{{baseUrl}}/api/demo/orders/9999'},
                'assertions': [
                    {'type': 'status', 'expected': 404},
                    {'type': 'json', 'path': 'code', 'op': 'eq', 'expected': 40400},
                    {'type': 'json', 'path': 'data', 'op': 'type', 'expected': 'null'},
                ],
                'steps': 'GET /api/demo/orders/9999。',
                'expected': '返回 404，业务码 40400，data 为 null。',
            },
            {
                'key': 'create-order', 'module': 'create', 'title': '创建订单', 'priority': 'P0',
                'request': {'method': 'POST', 'url': '{{baseUrl}}/api/demo/orders',
                            'headers': {'Content-Type': 'application/json'},
                            'body': '{"sku": "SKU-DEMO", "quantity": 2}'},
                'assertions': [
                    {'type': 'status', 'expected': 201},
                    {'type': 'json', 'path': 'data.id', 'op': 'exists', 'expected': True},
                    {'type': 'json', 'path': 'data.status', 'op': 'eq', 'expected': 'CREATED'},
                ],
                'steps': 'POST /api/demo/orders，创建一笔 SKU-DEMO × 2 的订单。',
                'expected': '返回 201，生成 D 开头的单号，状态 CREATED。',
            },
            {
                'key': 'query-by-id', 'module': 'query', 'title': '按单号回查订单', 'priority': 'P1',
                'request': {'method': 'GET', 'url': '{{baseUrl}}/api/demo/orders/{{orderId}}'},
                'assertions': [
                    {'type': 'status', 'expected': 200},
                    {'type': 'json', 'path': 'data.id', 'op': 'exists', 'expected': True},
                ],
                'steps': '由回归场景把上一步创建出的单号（提取为 orderId）用 {{orderId}} 回查。',
                'expected': '返回 200，data.id 存在。',
            },
        ],
        'scenario': {'name': '下单并回查', 'description': '创建订单 → 提取 orderId → 回查订单详情',
                     'priority': 'P0'},
        'suite': {'name': '示例 · 下单冒烟', 'purpose': 'smoke',
                  'description': '示例项目的冒烟集：查询（数据驱动）、异常查询、创建订单与回查场景。',
                  'parallel': 2, 'retries': 0, 'failFast': False,
                  'schedule': {'enabled': False, 'intervalMinutes': 60}},
    }


def apply_demo_project(store, base_url):
    """把示例项目写入工作区，返回创建摘要（各资产 id 与数量）。"""
    project = demo_project(base_url)
    existing = next((item for item in store.list('systems') if item.get('code') == project['code']), None)
    if existing:
        raise ValueError('示例项目「%s」已存在（系统：%s），无需重复载入。' % (project['name'], existing['name']))
    system = store.put('systems', {
        'name': '示例 · ' + project['name'], 'code': project['code'], 'owner': '示例',
        'description': project['description'], 'dependencies': [], 'archived': False,
    })
    domain = store.put('domains', {'name': project['domain']['name'], 'systemId': system['id'],
                                   'description': project['domain']['description']})
    modules = {}
    for module in project['modules']:
        modules[module['key']] = store.put('modules', {
            'name': module['name'], 'systemId': system['id'], 'domainId': domain['id'],
            'paths': module['paths'],
            'dependencies': [modules[key]['id'] for key in module['dependencies'] if key in modules],
        })
    environment = store.put('environments', {
        'name': project['environment']['name'], 'systemId': system['id'],
        'baseUrl': project['environment']['baseUrl'], 'variables': {}, 'secrets': {},
    })
    cases = {}
    for case in project['cases']:
        payload = {
            'title': case['title'], 'systemId': system['id'], 'moduleId': modules[case['module']]['id'],
            'type': 'API', 'priority': case['priority'], 'owner': case.get('owner') or '',
            'tags': [DEMO_TAG], 'steps': case.get('steps', ''), 'expected': case.get('expected', ''),
            'automation': 'http', 'request': {'method': 'GET', 'url': '', 'headers': {}, 'body': '', 'timeout': 30, **case['request']},
            'assertions': case['assertions'], 'extract': [], 'browserSteps': [],
            'datasets': case.get('datasets', []),
        }
        cases[case['key']] = store.put('cases', payload)
    scenario = store.put('scenarios', {
        'name': project['scenario']['name'], 'description': project['scenario']['description'],
        'systemId': system['id'], 'priority': project['scenario']['priority'],
        'steps': [
            # 第 1 步提取的 orderId 自动进入场景变量池，第 2 步直接用 {{orderId}} 引用即可。
            {'caseId': cases['create-order']['id'], 'variables': {}, 'extract': [{'name': 'orderId', 'path': '$.data.id'}]},
            {'caseId': cases['query-by-id']['id'], 'variables': {}, 'extract': []},
        ],
    })
    suite = store.put('suites', {
        'name': project['suite']['name'], 'systemId': system['id'], 'description': project['suite']['description'],
        'purpose': project['suite']['purpose'],
        'caseIds': [cases[key]['id'] for key in ('query-dataset', 'query-missing', 'create-order')],
        'scenarioIds': [scenario['id']], 'environmentId': environment['id'],
        'parallel': project['suite']['parallel'], 'retries': project['suite']['retries'],
        'failFast': project['suite']['failFast'], 'schedule': project['suite']['schedule'],
    })
    return {
        'message': '示例项目「%s」已载入，可直接到测试套件一键执行。' % project['name'],
        'systemId': system['id'], 'systemName': system['name'],
        'domainId': domain['id'], 'moduleIds': [item['id'] for item in modules.values()],
        'environmentId': environment['id'], 'environmentBaseUrl': environment['baseUrl'],
        'caseIds': [item['id'] for item in cases.values()],
        'scenarioId': scenario['id'], 'suiteId': suite['id'],
        'counts': {'modules': len(modules), 'cases': len(cases), 'scenarios': 1, 'suites': 1, 'environments': 1},
    }
