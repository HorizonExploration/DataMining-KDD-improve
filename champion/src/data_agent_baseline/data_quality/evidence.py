"""Derive an optional database copy from a complete, anchored document extraction."""
from collections import Counter
from dataclasses import replace
import hashlib
import re

from .columns import resolve


# Do not reinterpret a revision-only field as a disclosed business value.
_SAME = re.compile(r'(?:与|同)\s*(?:raw|原值|原始值)\s*(?:相同|一致|相等)|'
                   r'(?:无|未)(?:发生)?(?:修正|更正|修订).{0,8}(?:沿用|采用|使用|取)(?:原值|原始值|raw)|'
                   r'\b(?:same as|use)\s+(?:the )?raw\b', re.I)
_UNSAFE = re.compile(r'底价|下限|上限|意向|估算|预估|讨论|暂定|待定|尚未|撤回|无效|作废|误报|原报|初报|初步|草案|'
                     r'更正为|修正为|修订为|调整为|改为|核定为|修正前|错误|不适用|'
                     r'\b(?:preliminary|draft|estimate|retracted|withdrawn|revised|pending)\b', re.I)
_NUMBER = re.compile(r'-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?')
_UNIT = re.compile(r'单位\s*[:：为]?\s*([%％a-zA-Z\u4e00-\u9fff/]+)')
_MODIFIER = re.compile(r'经?(?:修正|更正|修订)后的?|原始|最终|初始|报告值|确认值')


def contract(schema, raw, final):
    """Require explicit unmodified-value semantics plus an identical unit and shared label."""
    a, b = schema.get(raw), schema.get(final)
    if not isinstance(a, dict) or not isinstance(b, dict):
        return None
    x, y = (str(t.get('task_meaning') or '') for t in (a, b))
    meaning = y + ' ' + str(b.get('doc_meaning') or '')
    if not _SAME.search(meaning) or re.search(r'仅用于|仅记录|仅保留|初步|意向|讨论|估值|标识|编号|换算|比例|倍数|保留原文', x+y):
        return None
    if not all(re.search(r'数值|小数|浮点|整数|\bnumeric\b', s, re.I) for s in (x, y)):
        return None
    units = [_UNIT.findall(s.replace('％', '%')) for s in (x, y)]
    if units[0] != units[1] or len(units[0]) != 1:
        return None
    labels = [_MODIFIER.sub('', re.split('[,，;；(（]', s)[0]).strip().rstrip('值率') for s in (x, y)]
    short, long = sorted(labels, key=len)
    if len(short) < 2 or not long.startswith(short) or short in ('数值', '金额', '数量', '数据'):
        return None
    return short, units[0][0]


def verify_line(line, record, value, label, unit):
    """Admit one signed literal in a labelled sentence. Decline conflicting evidence."""
    if not record or not re.search(r'(?<![\w.])'+re.escape(record)+r'(?![\w.])', line, re.ASCII):
        return 'record'
    hits = list(re.finditer(r'(?<![0-9.+-])'+re.escape(value)+r'(?![0-9.])', line))
    if len(hits) != 1:
        return 'value'
    start, end = hits[0].span()
    context = line.replace('％', '%')
    if not re.match(r'\s*'+re.escape(unit)+r'(?![a-zA-Z0-9/])', context[end:]):
        return 'unit'
    left = re.split('[。；;！？]', context[:start])[-1]
    right = re.split('[。；;！？]', context[end:])[0]
    if _UNSAFE.search(left+value+right) or re.search(r'缺失|未披露|未公布|未提供|未确定', left+right):
        return 'revision'
    if label not in left + value + right:
        return 'field'
    # A later sentence can supersede this entire assertion.
    if re.search(r'撤回|作废|无效|已更正|后更正|已修订|已修正', context[end:]):
        return 'superseded'
    return 'supported'


def project(res, document, mode):
    """Return (database StructResult, audit). Never mutate the cached extraction."""
    report = dict(mode=mode, proposed=0, applied=0, counts={}, evidence=[])
    if mode == 'off':
        return res, report
    if mode not in ('audit', 'apply'):
        raise ValueError('invalid source recovery mode')
    cols = set(res.columns)
    pairs = [(k, k[:-4]+'_final') for k in sorted(cols) if k.endswith('_raw')
             and k[:-4] not in cols and k[:-4]+'_final' in cols]
    if not pairs:
        return res, dict(report, status='no_pair')
    ids = [r.get('record_id') for r in res.rows]
    if (res.n_failed_sections or res.n_sections < 1 or res.n_universe != len(ids)
            or res.primary_key != ['record_id'] or not all(isinstance(x, str) and x.strip() for x in ids)
            or len(set(ids)) != len(ids) or len({c.casefold() for c in cols}) != len(res.columns)
            or res.provenance_schema_version != 1):
        return res, dict(report, status='incomplete')
    data = document.read_bytes()
    if not res.doc_sha256 or hashlib.sha256(data).hexdigest() != res.doc_sha256:
        return res, dict(report, status='source_mismatch')
    lines = data.decode('utf-8-sig').splitlines()
    counts = Counter()
    edits = []
    eligible = {}
    for raw, final in pairs:
        values = [r.get(raw) for r in res.rows]
        if not all(isinstance(v, str) for v in values):
            continue
        gaps = [i for i, r in enumerate(res.rows) if r.get(final) == '' and values[i] not in ('', 'NULL')]
        if not gaps:
            continue
        spec = contract(res.plan.get('schema') or {}, raw, final)
        section = res.col_to_section.get(raw)
        if (not spec or not section or res.col_to_section.get(final) != section
                or any(res.normalize_stats.get(c, {}).get('failed') for c in (raw, final))):
            counts['contract'] += len(gaps)
            continue
        parsed, info = resolve(values, 'numeric')
        if info['decision'] != 'resolved' or parsed != values:
            counts['format'] += len(gaps)
            continue
        eligible[final] = len(gaps)
        anchors = [str(res.provenance.get(k, {}).get(section, '')) for k in ids]
        uses = Counter(anchors)
        for i in gaps:
            a = anchors[i]
            if not a.isdecimal() or len(a) > 9 or uses[a] != 1 or not 1 <= int(a) <= len(lines):
                counts['anchor'] += 1
                continue
            if not _NUMBER.fullmatch(values[i]):
                counts['format'] += 1
                continue
            reason = verify_line(lines[int(a)-1], ids[i], values[i], *spec)
            counts[reason] += 1
            if reason == 'supported':
                edits.append((i, final, values[i]))
                report['evidence'].append(dict(column=final, row=i+1, line=int(a)))
    # Selective recovery can bias aggregate queries when wording correlates with
    # the value. Allow a column only when *every* recoverable gap is supported.
    matched = Counter(field for _, field, _ in edits)
    blocked = sorted(k for k, n in eligible.items() if matched[k] != n)
    edits = [e for e in edits if e[1] not in blocked]
    report.update(status='checked', counts=dict(counts), proposed=len(edits),
                  blocked_columns=blocked, source=res.doc_sha256)
    if mode == 'apply' and edits:
        rows = [r.copy() for r in res.rows]
        for i, field, value in edits:
            rows[i][field] = value
        report['applied'] = len(edits)
        return replace(res, rows=rows), report
    return res, report
