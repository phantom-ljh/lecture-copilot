"""Unpromoted, benchmark-only recipe. Never imported by the application."""
import json
import re


def payload(original, source, model_name):
    value = json.loads(original(source, model_name))
    user = json.loads(value['messages'][1]['content'])
    hints = []
    for segment in source.segments:
        for pattern, english, chinese in (
            (r'\bdiscount\s+rates?\b', 'discount rate', '折现率'),
            (r'\breciprocal\s+lattices?\b', 'reciprocal lattice', '倒格子'),
            (r'\b(?:ideal\s+spring|spring\s+constant)\b', 'spring (mechanics)', '弹簧'),
        ):
            if re.search(pattern, segment.text, re.IGNORECASE):
                hints.append({'id': segment.id, 'term': english, 'chinese': chinese})
    user['terminology_hints'] = hints
    user['task'] = (
        '用简体中文总结。优先写最终结论，必须保留支持结论的条件、否定、不确定性和更正关系。'
        '不要将初步观察或虚构情景写成确定事实。星期和日期不能互换。'
        '术语提示仅适用于指定原句；不能据此添加事实。词义不确定时保留英文并标注待核查。'
    )
    value['messages'][1]['content'] = json.dumps(user, ensure_ascii=False, separators=(',', ':'))
    return json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()
