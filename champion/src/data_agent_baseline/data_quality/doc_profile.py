"""Profile the SQL projection of one extracted document, without repairing business data."""
from collections import Counter
from contextlib import closing
from decimal import Decimal
import re
import sqlite3

from .columns import resolve


def missing(value):
    return value is None or (isinstance(value, str) and value.strip() in ('', 'NULL'))


def ks_distance(observed, absent):
    """Two empirical CDFs with ties. Descriptive distance only, not a significance test."""
    if not observed or not absent:
        return None
    a, b = Counter(observed), Counter(absent)
    n, m = len(observed), len(absent)
    u = v = peak = 0
    for value in sorted(a.keys() | b.keys()):
        u += a[value]
        v += b[value]
        peak = max(peak, abs(u*m - v*n))
    return round(peak / (n*m), 6)


def key_like(plan, raw, final):
    from doc_tools.fanout_struct import _identifier_column
    schema = plan.get('schema') or {}
    for name in (raw, final):
        spec = schema.get(name) or {}
        if _identifier_column(plan, name):
            return True
        # Extracted schema may use compact English names or a Chinese prefix followed by ID.
        if re.search(r'(?:id|code|identifier|_key|_no|_zip)$', name.rsplit('_',1)[0], re.I):
            return True
        if isinstance(spec, dict) and any(re.search(
                r'编号|代码|标识符|前导零|(?<![a-z])(?:id|code|identifier)(?![a-z])',
                str(spec.get(k, '')), re.I) for k in ('doc_meaning','task_meaning')):
            return True
    return False


def paired(rows, raw, final, identifier=False):
    """Compare raw distributions using the final column solely as a missingness mask."""
    src, mask = [], []
    literal_nulls = 0
    for row in rows:
        x = row.get(raw)
        if not missing(x):
            src.append(str(x).strip())
            mask.append(missing(row.get(final)))
            literal_nulls += int(str(row.get(final)).strip() == 'NULL')
    gaps = sum(mask)
    info = dict(raw=raw, field=final, raw_present=len(src), gaps=gaps,
                paired=len(src)-gaps, literal_nulls=literal_nulls, ks=None,
                status='one_group', direction=None, max_share_change=None)
    if identifier:
        info['status'] = 'identifier'
    elif 0 < gaps < len(src):
        if any(len(x) > 128 for x in src):
            info['status'] = 'oversize'
            return info
        values, fmt = resolve(src, 'numeric')
        info['status'] = fmt['decision']
        if info['status'] == 'resolved':
            known = [Decimal(x) for x, lost in zip(values, mask) if not lost]
            lost = [Decimal(x) for x, miss in zip(values, mask) if miss]
            info['ks'] = ks_distance(known, lost)
            # Compare the available raw values to the full raw population, keeping ties.
            info['max_share_change'] = ks_distance(known, known + lost)
            # Mean direction can cancel or be sensitive to tails. Report median direction.
            def med2(items):
                s = sorted(items)
                return s[(len(s)-1)//2] + s[len(s)//2]
            delta = med2(lost) - med2(known)
            info['direction'] = 'higher' if delta > 0 else 'lower' if delta < 0 else 'equal'
    return info


def projection_check(res, kept, db_path):
    """Check the exact projected schema and row multiset. The comparison includes duplicates."""
    expected = []
    occurrences = Counter()
    for name in kept:
        occurrences[name.lower()] += 1
        n = occurrences[name.lower()]
        expected.append(name if n == 1 else f'{name}_{n}')
    table = '"' + res.table_name.replace('"', '""') + '"'
    with closing(sqlite3.connect(db_path.resolve().as_uri()+'?mode=ro', uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        cur = db.execute('SELECT * FROM ' + table)
        schema_ok = [c[0] for c in cur.description] == expected
        remaining = Counter(tuple(row.get(c, '') for c in kept) for row in res.rows)
        extra = count = 0
        for item in cur:
            count += 1
            if remaining[item] > 0:
                remaining[item] -= 1
            else:
                extra += 1
        absent = sum(remaining.values())
    return dict(ok=schema_ok and not (extra or absent), schema_ok=schema_ok,
                rows=count, extra=extra, missing=absent)


def profile(res, excluded, db_path):
    """Use the actual post-recovery projection including cached extractions."""
    rows, cols = res.rows, res.columns
    kept = [name for name in cols if name not in excluded]
    fields = {}
    for name in kept:
        values = [row.get(name) for row in rows if not missing(row.get(name))]
        stat = res.normalize_stats.get(name) or {}
        fields[name] = dict(nonempty=len(values), distinct=len(set(values)),
                            nulls=len(rows)-len(values), failed=stat.get('failed', 0))
        if stat.get('preserved_nan') and 'NaN' in values:
            fields[name]['nan_literals'] = values.count('NaN')
    key = res.primary_key
    keys = [key] if isinstance(key, str) else list(key or [])
    if not keys and 'record_id' in kept:
        keys = ['record_id']
    key_info = None
    if keys and all(k in kept for k in keys):
        tuples = [tuple(r[k] for k in keys) for r in rows if all(not missing(r.get(k)) for k in keys)]
        key_info = dict(columns=keys, missing=len(rows)-len(tuples), repeats=len(tuples)-len(set(tuples)))
    pairs = []
    for raw in excluded:
        if not raw.endswith('_raw'):
            continue
        stem = raw[:-4]
        final = stem + '_final'
        if final not in kept:
            continue
        entry = paired(rows, raw, final, key_like(res.plan, raw, final))
        entry['has_main'] = stem in kept
        pairs.append(entry)
    return dict(version=1, table=res.table_name, rows=len(rows), excluded=list(excluded),
                fields=fields, primary_key=key_info, pairs=pairs,
                projection=projection_check(res, kept, db_path))


def _label(name):
    # Only bounded identifiers can appear in the additional model hint.
    if isinstance(name, str) and re.fullmatch(r'[A-Za-z0-9_一-鿿]{1,48}', name):
        return name


def prioritized(reports):
    """Two alerts per task at most. Prefer failed integrity, then key and column issues."""
    choices = []
    for report in reports:
        table = _label(report['table'])
        if not table:
            continue
        prefix = f'表 {table}'
        if not report['projection']['ok']:
            choices.append((0, 0, 0, prefix+' 的写入核对失败，先核查表结构和行数。'))
            continue
        key = report['primary_key']
        if key and (key['missing'] or key['repeats']):
            choices.append((1, -key['missing']-key['repeats'], 0,
                            f"{prefix} 声明键缺失 {key['missing']} 行，重复超额 {key['repeats']} 行。关联前核查粒度。"))
        for p in report['pairs']:
            if p['has_main'] or not p['gaps'] or not _label(p['field']):
                continue
            suffix = ''
            if p['ks'] is not None and min(p['gaps'], p['paired']) >= 5:
                suffix = f" 两组原始数值分布距离 D={p['ks']:.2f}。"
            text = (f"{prefix}.{p['field']} 在 {p['raw_present']} 条有原始值的记录中"
                    f"有 {p['gaps']} 条为空。"+suffix+" 若用此列，核查原文与统计分母，勿自动回填。")
            choices.append((2, -p['gaps'], -p['ks'] if suffix else 0, text))
        if any(st.get('nan_literals') for st in report['fields'].values()):
            choices.append((3, 0, 0, prefix + ' 保留了 NaN 文本。核对缺失语义后，数值聚合可用 '
                            'TRY_CAST(... AS DECIMAL(38,16))，避免直接转 DOUBLE 引入非有限值。'))
        for name, st in report['fields'].items():
            if st['failed'] and _label(name):
                choices.append((3, -st['failed'], 0, f"{prefix}.{name} 有 {st['failed']} 次转换失败，核查类型与原值。"))
    return [text for *_, text in sorted(choices)[:2]]
