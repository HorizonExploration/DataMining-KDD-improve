"""Replay finished document traces locally. Never execute archived Python or read predictions."""
import argparse
import asyncio
from collections import Counter
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path
from unittest.mock import patch

from profile_replay import ROOT, WAVES
from doc_tools import fanout_struct as fan
from tools_v2.quality_config import DOC_DEFAULTS
from tools_v2 import model_http
from loguru import logger
import duckdb


def rebuild(file):
    doc = json.loads(file.read_bytes())
    plan = doc['plan']
    trace_file = file.with_name(file.name.replace('.result.json','.fanout_allmsg.json'))
    trace = json.loads(trace_file.read_bytes())['trace']
    passed = {str(item['section_id']): item for item in trace if item['role']=='section' and item['ok']}
    parts = []
    for section in plan['sections']:
        item = passed.get(str(section['id']))
        if not item:
            return None
        failed, header, rows, _ = fan.validate_table(
            item['reply'], 'stop', section, set(map(str,plan['record_universe'])))
        if failed:
            return None
        parts.append((section, header, rows, failed))
    cols, rows, _ = fan.assemble_wide(plan, parts)
    if [r['record_id'] for r in rows] != [r['record_id'] for r in doc['rows']]:
        return None
    return doc, trace, cols, rows


def query_check(source, projected, columns):
    """Compare numeric aggregates to the raw percentages with a separate SQL parser."""
    import pandas as pd
    series = [(c, row[c], new[c]) for c in columns for row, new in zip(source, projected, strict=True)]
    with duckdb.connect(':memory:') as db:
        db.register('rates', pd.DataFrame(series, columns=['col','source','projected']))
        return db.execute("""
            WITH parsed AS (
                SELECT col, TRY_CAST(regexp_replace(source, '%$', '') AS DECIMAL(38,16)) AS x,
                       TRY_CAST(projected AS DECIMAL(38,16)) AS y,
                       TRY_CAST(projected AS DOUBLE) AS floating
                FROM rates
            )
            SELECT col, COUNT(x)=COUNT(y) AND SUM(x)=SUM(y) AND MIN(x)=MIN(y) AND MAX(x)=MAX(y),
                   count(*) FILTER (WHERE NOT isfinite(floating))
            FROM parsed GROUP BY col
        """).fetchall()


async def measure(file, counts):
    counts['documents'] += 1
    restored = rebuild(file)
    if not restored:
        counts['incomplete_excluded'] += 1
        return False
    doc, trace, cols, raw = restored
    plan = doc['plan']
    local = fan.local_percent_columns(plan, raw, cols)
    if not local:
        return False
    counts['documents_with_local_rules'] += 1
    # No model allowance. The real code must still finish local work.
    converted, stats, deferred = await fan.normalize_document(plan,raw,cols,[])
    counts['documents_with_remaining_model_work'] += int(deferred)
    counts['local_columns'] += len(local)
    counts['local_cells'] += len(local)*len(raw)
    counts['model_replies_on_local_columns'] += sum(
        1 for z in trace if z.get('role')=='normalizer' and z.get('col') in local and z.get('reply'))
    projected, markers = fan.percent.sql_projection(plan, converted, stats)
    counts['declared_nan_to_sql_null'] += sum(markers.values())
    for _, equal_agg, nonfinite in query_check(raw, projected, local):
        counts['checked_sql_groups'] += 1
        counts['matching_sql_groups'] += int(bool(equal_agg))
        counts['nonfinite_if_cast_to_double'] += nonfinite
    for c in local:
        assert stats[c]['failed']==0 and stats[c]['method']=='local_percent'
        for before, after in zip(raw,converted,strict=True):
            if before[c].endswith('%'):
                assert after[c]+'%' == before[c]
            else:
                assert after[c] == before[c]
        if c not in doc['normalize_stats']:
            counts['no_historical_conversion'] += 1
            continue
        counts['paired_columns'] += 1
        equal = True
        for before, after, historical in zip(raw,converted,doc['rows'],strict=True):
            counts['paired_cells'] += 1
            is_number = before[c].endswith('%')
            counts['paired_numbers'] += int(is_number)
            if after[c] == historical[c]:
                counts['exact_cells'] += 1
                continue
            equal = False
            if not is_number:
                counts['marker_difference'] += 1
                continue
            try:
                same = Decimal(after[c]) == Decimal(historical[c])
            except (InvalidOperation, TypeError):
                same = False
            counts['numeric_text_only' if same else 'numeric_difference'] += 1
        counts['exact_columns'] += int(equal)
    return True


async def run(folders):
    remote = 'Replay must not use a model'
    output = {}
    base = model_http.configure_stage_budget(1)
    base.protect_solvers(['replay'],80)
    tasks, docs = set(), set()
    with patch.dict(os.environ, **DOC_DEFAULTS, KDD_COLUMN_FIDELITY='off'), \
            patch.object(fan, 'generate_transforms', side_effect=AssertionError(remote)):
        for folder in folders:
            counts = Counter()
            for file in sorted((folder/'temp/logs').glob('task_*/doc_extract/*.result.json')):
                if await measure(file,counts):
                    task = file.parent.parent.name
                    tasks.add(task)
                    docs.add((task,file.name))
            if not counts:
                raise ValueError(f'No archived extractions under {folder.name}')
            output[folder.name] = dict(counts)
    assert base.total_http_attempts == 0
    return dict(waves=output, tasks_with_local_rules=len(tasks), unique_documents=len(docs),
                model_requests=base.total_http_attempts)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runs', nargs='*', type=Path)
    args = parser.parse_args()
    logger.disable('doc_tools')
    print(json.dumps(asyncio.run(run(args.runs or [ROOT/'runs'/w for w in WAVES])),indent=2))
