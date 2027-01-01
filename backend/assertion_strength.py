"""断言强度评分：识别「只断言 status=200」的弱断言用例，纳入校准优先级。

评分只用于提醒与排序，不改变执行结果或验收口径。
"""
from __future__ import annotations

STRONG_TYPES = ('schema', 'sql', 'eventually')


def score_assertions(assertions):
    """返回 {score, level, weak, reasons, summary}；level 为 weak/medium/strong。"""
    items = [item for item in (assertions or []) if isinstance(item, dict)]
    if not items:
        return {'score': 0, 'level': 'weak', 'weak': True,
                'reasons': ['未配置任何断言，仅按 HTTP 2xx 默认判定'],
                'summary': '未配置断言'}
    types = [str(item.get('type') or '') for item in items]
    reasons = []
    score = 20
    if set(types) <= {'status', 'duration'}:
        reasons.append('只校验 HTTP 状态码或耗时，未校验响应内容')
        return {'score': score, 'level': 'weak', 'weak': True,
                'reasons': reasons, 'summary': '仅状态码断言'}
    if 'contains' in types or 'duration' in types:
        score = 45
    json_items = [item for item in items if item.get('type') == 'json']
    meaningful_json = [item for item in json_items if item.get('path') and item.get('expected') is not None]
    if meaningful_json:
        score = max(score, 65 if len(meaningful_json) == 1 else 80)
    if any(kind in STRONG_TYPES for kind in types):
        score = max(score, 90)
    if 'schema' in types or 'sql' in types:
        score = 95
    if len(items) >= 4:
        score = max(score, 85)
    if score < 75:
        level = 'weak' if score <= 50 else 'medium'
        if level == 'weak':
            reasons.append('响应内容校验不足，建议补充 JSON 路径、契约或数据库断言')
        return {'score': score, 'level': level, 'weak': level == 'weak',
                'reasons': reasons, 'summary': '断言偏弱'}
    return {'score': score, 'level': 'strong', 'weak': False,
            'reasons': [], 'summary': '断言充分'}
