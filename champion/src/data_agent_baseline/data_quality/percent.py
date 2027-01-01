"""Lossless percent-sign removal for explicit percentage-point contracts."""
import re

_NUMBER = re.compile(r'[+-]?[0-9]+(?:\.[0-9]+)?%')
_REMOVE = re.compile(r'去掉百分号|去除百分号|不含百分号|移除百分号|(?:strip|remove) (?:the )?(?:percent sign|%)', re.I)
_CONFLICT = re.compile(
    r'不(?:要|能|可|得)?(?:去掉|去除|移除)|保留百分号|禁止|勿去|换算|折算|缩放|缩小|放大|因子|倍数|倍增|除以|乘以|乘上|除[0-9]|按比例|百分之一|'
    r'百分比转|比例|小数形式|小数表示|小数值|小数单位|小数点|转为小数|转换为小数|转成小数|改为小数|四舍五入|截断|取整|基点|千分|万分|'
    r'[-+]?\d+\s*倍|[÷/×*]\s*\d|[零一二两三四五六七八九十\d]+\s*位|前导零|代码|编号|标识符|'
    r'\b(?:bps?|fraction|ratio|scale|round|divide|multiply|decimal|id|identifier|code|keep percent|do not|never)\b', re.I)
_NULLS = (None, '', 'NULL', 'NaN')


def preserve_nan(rule):
    """Only shield explicit missing markers from model-generated erasure."""
    source = str(rule.get('doc_format') or '')
    target = str(rule.get('target_format') or '')
    explicit = re.search(r'NaN.{0,8}(?:为空|留空|置空|NULL|empty)', target, re.I)
    declared = (re.search(r'缺失|空值|missing|null', source, re.I) and
                re.search(r'(?:缺失|空值|missing).{0,8}(?:为空|留空|置空|NULL|empty)', target, re.I))
    veto = re.search(r'非空|不要|不得|保留\s*NaN|不留空|禁止|不为空|NaN\s*保持|不转', target, re.I)
    return bool('NaN' in source and (explicit or declared) and not veto)


def sql_projection(plan, rows, stats):
    """Project a declared missing token to SQL NULL without modifying the original artifact."""
    rules = plan.get('column_normalize') or {}
    cols = [c for c, s in stats.items() if s.get('preserved_nan') and
            s.get('method') in ('local_percent', 'missing_only') and preserve_nan(rules.get(c, {}))]
    if not cols:
        return rows, {}
    counts = {}
    projected = [dict(row) for row in rows]
    for col in cols:
        for row in projected:
            if row.get(col) == 'NaN':
                row[col] = None
                counts[col] = counts.get(col, 0) + 1
    return projected, counts


def eligible(rule, semantic, values):
    """Check every value, including values beyond the model's distinct sample."""
    source = str(rule.get('doc_format') or '')
    target = str(rule.get('target_format') or '')
    meaning = str(semantic.get('task_meaning') or '') if isinstance(semantic, dict) else ''
    if not re.search(r'百分|percent|%', source, re.I) or not _REMOVE.search(target):
        return False
    if _CONFLICT.search(target + ' ' + meaning) or re.search(r'不带百分号|不含百分号', source):
        return False
    # A numeric example with a changed scale contradicts a literal suffix strip.
    for left, right in re.findall(r"([+-]?\d+(?:\.\d+)?)%['\" ]*(?:→|->|=>)\s*['\"]?([+-]?\d+(?:\.\d+)?)", target):
        if left != right:
            return False
    if re.search(r'(?:缺失|空值|NaN|missing).{0,6}(?:[=为填置]\s*[-+]?\d|补零|填零)', target, re.I):
        return False
    seen = False
    for value in values:
        if value in _NULLS:
            continue
        if not isinstance(value, str) or not _NUMBER.fullmatch(value):
            return False
        seen = True
    return seen


def convert(rows, columns):
    """Keep the source rows untouched. Never map a textual marker to an empty string."""
    result = [dict(row) for row in rows]
    stats = {}
    for col in columns:
        stat = stats[col] = dict(method='local_percent', applied=0, skipped_null=0,
                                 preserved_nan=0, failed=0, coerced=0, errors=[], samples=[])
        for row in result:
            value = row.get(col)
            if value in _NULLS:
                stat['skipped_null'] += 1
                stat['preserved_nan'] += int(value == 'NaN')
                continue
            if not _NUMBER.fullmatch(value):
                raise ValueError('inconsistent percent column')
            row[col] = value[:-1]
            stat['applied'] += 1
            if len(stat['samples']) < 20:
                pair = f"{value!r} -> {row[col]!r}"
                if pair not in stat['samples']:
                    stat['samples'].append(pair)
    return result, stats
