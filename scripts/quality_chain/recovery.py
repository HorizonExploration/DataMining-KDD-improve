"""Exploratory, isolated missing-value replay. Never edits a database or a submission."""
import csv
import re
import sqlite3
from pathlib import Path
import duckdb
import pandas as pd

from fidelity import resolve
from lineage import audit, read, ref, require, sha


def supported(value, record, line):
    """Necessary evidence only. An occurrence does not prove semantic identity."""
    if not value or not record or not re.fullmatch(r'-?\d+(?:\.\d+)?', value):
        return False
    if not re.search(r'(?<![0-9.])'+re.escape(record)+r'(?![0-9.])', line):
        return False
    hits = list(re.finditer(r'(?<![\d.+-])'+re.escape(value)+r'(?![\d.])', line))
    if len(hits) != 1:
        return False
    left, right = line[:hits[0].start()], line[hits[0].end():]
    prefix = re.split(r'[。；，,;]', left)[-1]
    suffix = re.split(r'[。；;]', right)[0]
    return not (re.search(r'误报|原报|初报|初步|早期|作废|撤回|无效|修正前|错误|预估|原值', prefix)
                or re.search(r'改为|更正为|修正为|调整为|核定为|作废|无效', suffix))


def frame_for(run, task, name, columns):
    root = run/'temp'/task/'context'
    logs = run/'temp/logs'/task/'doc_extract'
    db = root/'db'/(name+'.db')
    doc = root/'doc'/(name+'.md')
    plan = read(logs/(name+'.result.json'))
    if not doc.is_file() or plan.get('primary_key') != ['record_id']:
        return None
    with (logs/(name+'.tsv')).open(encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f, delimiter='\t'))
    lines = doc.read_text().splitlines()
    conn = sqlite3.connect(db.absolute().as_uri()+'?mode=ro&immutable=1', uri=True)
    try:
        conn.execute('pragma trusted_schema=off')
        name_sql = '"' + name.replace('"', '""') + '"'
        frame = pd.read_sql_query('select * from '+name_sql, conn)
    finally:
        conn.close()
    ids = [r['record_id'] for r in rows]
    require(len(ids) == len(set(ids)) and frame['record_id'].tolist() == ids, 'unaligned records')
    guarded, simple = frame.copy(), frame.copy()
    events = []
    for k in columns:
        raw, final = k+'_raw', k+'_final'
        if k in frame or final not in frame:
            continue
        values = [r[raw] for r in rows]
        normalized, info = resolve(values, 'numeric')
        if info['decision'] != 'resolved':
            continue
        for i, row in enumerate(rows):
            require((frame[final].fillna('').iat[i]) == row[final], 'unaligned values')
            if row[final] or not row[raw]:
                continue
            section = plan.get('col_to_section', {}).get(raw)
            anchor = plan.get('provenance', {}).get(ids[i], {}).get(section, '')
            n = int(anchor) if str(anchor).isdecimal() else 0
            text = lines[n-1] if 1 <= n <= len(lines) else ''
            keep = normalized[i] == row[raw] and supported(row[raw], ids[i], text)
            simple.at[i, final] = row[raw]
            if keep:
                guarded.at[i, final] = row[raw]
            events.append(dict(table=name, column=final, row=i+1, line=n, supported=keep,
                               doc_sha256=sha(doc), db_sha256=sha(db)))
    return (frame, simple, guarded), events


def replay(run, task, tables, raw, q, folder, contract, result):
    hits = [x for x in tables if x['erased'] and x['sql_token'] and
            x['hypothesis'] == 'numeric' and x['decision'] == 'resolved']
    if not hits:
        return {}, [], 'no_candidate'
    names = {x['table'] for x in hits}
    if len(names) != 1:
        return {}, [], 'multiple_sources'
    name, = names
    source = (run/'temp'/task/'workdir/solver.py').read_bytes()
    sql = audit.literal_result(source)
    data = frame_for(run, task, name, [x['field'] for x in hits])
    if data is None:
        return {}, [], 'missing_provenance'
    frames, events = data
    if not events:
        return {}, [], 'base_field_or_no_gap'
    variants = {}
    with duckdb.connect(':memory:', config={'enable_external_access': False, 'threads': 1,
                                           'memory_limit': '512MB'}) as conn:
        statements = conn.extract_statements(sql)
        if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
            return {}, events, 'not_one_select'
        try:
            for kind, df in zip(('base', 'coalesce', 'guarded'), frames):
                conn.register(name, df)
                conn.register('df_'+name, df)
                rows = list(csv.reader(conn.execute(sql).fetchdf().to_csv(index=False).splitlines(keepends=True)))
                if kind == 'base':
                    if rows != raw:
                        return {}, events, 'baseline_mismatch'
                    continue
                if rows[0] != raw[0] or len(rows) != len(raw):
                    return {}, events, 'shape_change'
                # All previously populated output cells must stay at their positions.
                if any(x and x != y for a, b in zip(raw, rows) for x, y in zip(a, b)):
                    return {}, events, 'existing_output_changed'
                a = ref.dates_with_audit(q, rows)[0]
                b = ref.evidence_with_audit(q, a, folder/'context', contract=contract)[0]
                candidate = ref.projection_with_audit(q, b, contract=contract)[0]
                if (candidate[0] != result[0] or len(candidate) != len(result)
                        or any(x and x != y for a, b in zip(result, candidate) for x, y in zip(a, b))):
                    return {}, events, 'downstream_change'
                variants[kind] = candidate
        except duckdb.Error:
            return {}, events, 'unsupported_query'
    return variants, events, 'verified_replay'
