"""Column-wise consensus on explicit, unscaled value types."""
from collections import Counter
from datetime import date
from decimal import Decimal
import re


def calendar(s, order):
    if order == 'cn':
        if not re.fullmatch(r'[〇零○OＯo０0一二三四五六七八九0-9]{4}年[一二三四五六七八九十0-9]{1,3}月[一二三四五六七八九十0-9]{1,3}日', s):
            return None
        from doc_tools import fanout_struct as fs
        found = fs._extract_full_dates(re.sub('[○OＯo０0]', '〇', s) if not s[:4].isdecimal() else s)
        return date(*found[0][:3]).isoformat() if len(found) == 1 and found[0][3] else None
    parts = re.fullmatch(r'(\d{1,4})([-/])(\d{1,2})\2(\d{1,4})', s)
    if not parts:
        return None
    d = dict(zip(order, parts.group(1, 3, 4)))
    if len(d['y']) != 4 or max(len(d['m']), len(d['d'])) > 2:
        return None
    try:
        return date(int(d['y']), int(d['m']), int(d['d'])).isoformat()
    except ValueError:
        return None


def number(s, decimal):
    group = ',' if decimal == '.' else '.'
    pattern = rf'[+-]?(?:0|[1-9][0-9]*|[1-9][0-9]{{0,2}}(?:{re.escape(group)}[0-9]{{3}})+)(?:{re.escape(decimal)}[0-9]+)?'
    if re.fullmatch(pattern, s):
        return format(Decimal(s.replace(group, '').replace(decimal, '.')), 'f')


def resolve(raw, kind):
    """Return strings and a decision record. Assumes ONE convention per input column."""
    raw = list(raw)
    if not all(isinstance(x, str) for x in raw):
        raise TypeError('read raw fields as strings')
    if kind not in ('identifier', 'month', 'text', 'date', 'numeric'):
        raise ValueError(kind)
    seen = sorted(set(raw) - {''})
    if not seen or kind not in ('date', 'numeric'):
        return raw, dict(decision='preserve', candidates='', witnesses=0, changed=0)
    parse, formats = ((calendar, ('ymd', 'dmy', 'mdy', 'cn')) if kind == 'date'
                      else (number, ('.', ',')))
    viable = {}
    counts = Counter()
    for fmt in formats:
        values = {x: parse(x, fmt) for x in seen}
        counts.update(x for x, v in values.items() if v is not None)
        if None not in values.values():
            viable[fmt] = values
    variants = {tuple(v.values()) for v in viable.values()}
    if len(variants) == 1:
        mapping = next(iter(viable.values()))
        out = [mapping[x] if x else '' for x in raw]
        decision = 'resolved'
    else:
        out = raw
        decision = 'ambiguous' if variants else 'unsupported_or_mixed'
    return out, dict(decision=decision, candidates='|'.join(viable),
                     witnesses=sum(n == 1 for n in counts.values()),
                     changed=sum(x != y for x, y in zip(raw, out)))



# Schema is an allow-list. Never infer units or target precision from parseability.
_PRESERVE = re.compile(
    r'保留|原[文样貌]|照抄|不转换|中文日期|字符串|文本|年月(?!日)|月份|季度|百分|千分比|[％%]|'
    r'换算|倍数|比例|四舍五入|小数位|时间戳|小时|时分|币种|万|亿|单位|元|公斤|千克|'
    r'\b(?:keep|raw|original|unchanged|verbatim|string|text|month|year|currency|'
    r'percent|ratio|round|timestamp|datetime|unit|code|identifier|id)\b', re.I)
_DATE = re.compile(r'日期|年月日|\bdate\b|yyyy-mm-dd', re.I)
_NUM = re.compile(r'数值|浮点|小数|\b(?:numeric|decimal|float|number|double)\b', re.I)


def _kind(spec, rule):
    meaning = str(spec.get('task_meaning') or '')
    target = str(rule.get('target_format') or '') if isinstance(rule, dict) else ''
    source = str(spec.get('doc_meaning') or '')
    contract = meaning + ' ' + target
    # An explicitly specified locale or grouping convention outranks inference.
    if re.search(r'千分位|千位分隔|小数逗号|逗号作小数|日月年|月日年|日/月|月/日|日优先|月优先|'
                 r'\b(?:thousands?|grouping|decimal comma|day.first|month.first|'
                 r'dd[-/.]mm|(?<!yyyy-)(?<!yyyy/)(?<!yyyy\.)mm[-/.]dd|dmy|mdy)\b', source + ' ' + contract, re.I):
        return None
    if _PRESERVE.search(contract) or re.search(r'换算|单位|[%％]|百分|万|亿|\b(?:ratio|percent|scale)\b', source, re.I):
        return None
    if target and not re.fullmatch(r'date|日期|yyyy-mm-dd|numeric|number|decimal|float|数值|小数', target.strip(), re.I):
        return None
    if _DATE.search(contract) and not _NUM.search(contract):
        return 'date'
    if _NUM.search(contract) and not _DATE.search(contract):
        return 'numeric'
    return None


def verify_columns(plan, rows, baseline, columns, stats, mode):
    """Use the pre-transform strings. Compare against baseline without modifying the input."""
    from doc_tools.fanout_struct import _identifier_column
    schema = plan.get('schema') or {}
    targets = plan.get('column_normalize') or {}
    if not isinstance(schema, dict) or not isinstance(targets, dict):
        return baseline, stats
    output = baseline
    for name in columns:
        spec = schema.get(name)
        if (not isinstance(spec, dict) or name == 'record_id' or name.endswith(('_raw', '_noise'))
                or _identifier_column(plan, name)):
            continue
        kind = _kind(spec, targets.get(name))
        if not kind:
            continue
        src = [r.get(name) for r in rows]
        if not all(isinstance(x, str) or x is None for x in src):
            continue
        values = ['' if x in (None, 'NULL') else x for x in src]
        if not any(values) or any(len(v) > 128 for v in values):
            continue
        # Pure numbers without separators may be internal identifiers or scaled amounts.
        if kind == 'numeric' and not any(',' in v for v in values):
            continue
        proposed, info = resolve(values, kind)
        edits = []
        if info['decision'] == 'resolved':
            edits = [(i, v) for i, v in enumerate(proposed) if values[i] and baseline[i].get(name) != v]
        elif info['decision'] == 'ambiguous':
            # Do not silently choose month-first or strip a possible decimal separator.
            edits = [(i, v) for i, v in enumerate(values) if v and baseline[i].get(name) != v]
        if edits and mode == 'apply':
            if output is baseline:
                output = [dict(r) for r in baseline]
            for i, value in edits:
                output[i][name] = value
        entry = stats.setdefault(name, dict(applied=0, failed=0, skipped_null=0, coerced=0, errors=[], samples=[]))
        entry['fidelity'] = dict(info, kind=kind, mode=mode, proposed=len(edits),
                                 applied=len(edits) if mode == 'apply' else 0)
    return output, stats
