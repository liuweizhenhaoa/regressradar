"""给 Agent 对话正常请求用例加 skipWhen.envMissing（幂等）。

无 DASHSCOPE_API_KEY 时该用例执行结果为 skipped，不计入 failed；
其余 75 条 TradeAgent 用例保持原状。用例数据只通过 Radar API 修改。
"""
import json
import sys
from urllib import error, request

TITLE = 'Agent 对话（自然语言交易） · 正常请求'
BASE = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8767'


def call(path, payload=None, method=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = request.Request(BASE.rstrip('/') + '/api' + path, data=data,
                          method=method or ('POST' if data else 'GET'),
                          headers={'Content-Type': 'application/json', 'Accept': 'application/json'})
    try:
        with request.urlopen(req, timeout=30) as response:
            return json.loads(response.read().decode())
    except error.HTTPError as exc:
        raise SystemExit('%s %s -> %s %s' % (method or 'GET', path, exc.code, exc.read().decode()[:500]))


case = next((item for item in call('/cases?limit=1000') if item.get('title') == TITLE), None)
if not case:
    raise SystemExit('case not found: ' + TITLE)
payload = {key: value for key, value in case.items() if key not in ('id', 'createdAt', 'updatedAt')}
payload['skipWhen'] = {'envMissing': ['DASHSCOPE_API_KEY']}
call('/cases/%s' % case['id'], payload, 'PUT')
print('updated %s skipWhen=%s' % (case['id'], payload['skipWhen']))
