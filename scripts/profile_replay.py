"""Replay archived extracted documents. No predictors, answers or generated SQL are read."""
import argparse
from collections import Counter, defaultdict
import csv
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys
from tempfile import TemporaryDirectory

from loguru import logger

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'champion/src/data_agent_baseline'))
from doc_tools import doc_prepare as prep
from data_quality.doc_profile import profile, prioritized, paired

WAVES = ('p15_full_1215_0016_72895', 'p17_full_1228_2014_50417', 'p17_repeat_1229_0843_346')
DRIFT = re.compile(r'-> (identifier_changed|value_erased|(?:invalid_(?:source_)?calendar_date)|date_[a-z_]+)(?=[:\s]|$)')


def write_csv(out, rows):
    with out.open('w', encoding='utf-8-sig',newline='') as f:
        if rows:
            w = csv.DictWriter(f,fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)


def norm_checks(doc, wave, task):
    rules = doc.plan.get('column_normalize') or {}
    for col,entry in doc.normalize_stats.items():
        codes = sorted({m[1] for error in entry.get('errors',[]) if (m:=DRIFT.search(error))})
        # A sufficient condition only. Generated transforms can remove commas too.
        fallback = (col not in rules and any(re.search(r"\d,\d{3}",s) for s in entry.get('samples',[])))
        if fallback or codes:
            yield dict(wave=wave,task=task,table=doc.table_name,field=col,
                       observed_fallback=int(fallback),guard='|'.join(codes))


def sql_crosscheck(doc, pairs):
    """Independent aggregation on a side copy, including the raw values not exposed to Solver."""
    db = sqlite3.connect(':memory:')
    try:
        db.execute('CREATE TABLE sides (src TEXT, dest TEXT)')
        for p in pairs:
            db.execute('DELETE FROM sides')
            db.executemany('INSERT INTO sides VALUES (?,?)',
                           ((r.get(p['raw']),r.get(p['field'])) for r in doc.rows))
            total, gaps = db.execute("""
                SELECT COUNT(*), COUNT(*) FILTER (WHERE dest IS NULL OR TRIM(dest) IN ('','NULL'))
                FROM sides WHERE src IS NOT NULL AND TRIM(src) NOT IN ('','NULL')
            """).fetchone()
            if (total,gaps) != (p['raw_present'],p['gaps']):
                raise ValueError('paired SQL and Python counts disagree')
    finally:
        db.close()


def controlled(airfile):
    # Same denominator and count missing. Vary only the selected positions, never a business repair.
    with airfile.open(encoding='utf-8-sig') as f:
        values = sorted(int(r['Passengers']) for r in csv.DictReader(f))
    if len(values) != 144:
        raise ValueError('Expected the original 144 monthly passenger counts')
    cases = []
    for case, mask in [('even_ranks',set(range(1,144,4))), ('top_quartile',set(range(108,144)))]:
        rows = [dict(x=str(x),y='' if i in mask else str(x)) for i,x in enumerate(values)]
        p = paired(rows,'x','y')
        # Verify all CDF steps independently by brute force, including ties.
        ref = max(abs(sum(x<=v for i,x in enumerate(values) if i in mask)/36 -
                      sum(x<=v for i,x in enumerate(values) if i not in mask)/108) for v in set(values))
        if p['ks'] != round(ref,6):
            raise ValueError('KS mismatch')
        mean = Decimal(sum(values))/144
        remaining = Decimal(sum(int(d['y']) for d in rows if d['y']))/108
        cases.append(dict(scenario=case,rows=144,missing=p['gaps'],ks=p['ks'],
                          max_share_change=p['max_share_change'],full_mean=float(mean),
                          observed_mean=round(float(remaining),6),relative_shift_pct=round(float(100*(remaining/mean-1)),4)))
    return cases


def run(runs,airfile,out):
    logger.disable('doc_tools')
    summary = Counter()
    by_wave = {}
    rows, fields, tasks, norm = [], [], [], []
    fingerprint = hashlib.sha256()
    with TemporaryDirectory() as tmp:
        db = Path(tmp)/'replay.db'
        for wave,dirname in zip('ABC',WAVES):
            source = runs/dirname/'temp/logs'
            paths = sorted(source.glob('task_*/doc_extract/*.result.json'))
            if not paths:
                raise FileNotFoundError(source)
            per_task = defaultdict(list)
            entry = Counter()
            for path in paths:
                task = path.parents[1].name
                raw = path.read_bytes()
                fingerprint.update(path.relative_to(runs).as_posix().encode()+b'\0'+hashlib.sha256(raw).digest())
                doc = prep._restore_result(json.loads(raw))
                prep._write_struct_to_db(doc,db)
                report = profile(doc,prep._db_excluded_cols(doc.columns),db)
                sql_crosscheck(doc,report['pairs'])
                per_task[task].append(report)
                norm.extend(norm_checks(doc,wave,task))
                key = report['primary_key']
                stats = dict(tables=1,rows=report['rows'],sql_columns=len(report['fields']),
                             exact=int(report['projection']['ok']),pairs=len(report['pairs']),
                             key_warnings=int(bool(key and (key['repeats'] or key['missing']))),
                             normalized_fields=len(doc.normalize_stats))
                rows.append(dict(wave=wave,task=task,table=doc.table_name,**stats))
                entry.update(stats)
                for p in report['pairs']:
                    fields.append(dict(wave=wave,task=task,table=doc.table_name,**p))
                    entry.update(dict(gaps=p['gaps'],gap_columns=int(p['gaps']>0),
                                      literal_nulls=p['literal_nulls'],
                                      other_gaps=p['gaps']-p['literal_nulls'],
                                      without_main=p['gaps'] if not p['has_main'] else 0,
                                      ks_columns=int(p['ks'] is not None),
                                      ks_displayable=int(p['ks'] is not None and min(p['paired'],p['gaps'])>=5)))
            for task,reports in per_task.items():
                warnings = prioritized(reports)
                if len(warnings)>2:
                    raise ValueError('per-task warning budget')
                tasks.append(dict(wave=wave,task=task,documents=len(reports),
                                  warning_count=len(warnings),suggestions=' / '.join(warnings)))
                entry.update(dict(tasks_with_docs=1,flagged=int(bool(warnings)),alerts=len(warnings)))
            by_wave[wave] = dict(entry)
            summary.update(entry)
    sample = controlled(airfile)
    summary.update(dict(normalizer_guard_fields=sum(bool(x['guard']) for x in norm),
                        fallback_fields=sum(x['observed_fallback'] for x in norm)))
    result = dict(inputs=list(WAVES),document_digest=fingerprint.hexdigest(),
                  air_sha256=hashlib.sha256(airfile.read_bytes()).hexdigest(),totals=dict(summary),
                  by_wave=by_wave,controlled=sample)
    out.mkdir(exist_ok=True,parents=True)
    for name,seq in [('tables',rows),('pairs',fields),('hints',tasks),('normalization',norm),('controlled',sample)]:
        write_csv(out/(name+'.csv'),seq)
    (out/'summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(summary),sort_keys=True))
    print(sample)
    if summary['exact'] != summary['tables']:
        raise ValueError('projection mismatches found, see tables.csv')


if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--runs',type=Path,required=True)
    ap.add_argument('--airline',type=Path,required=True)
    ap.add_argument('--out',type=Path,required=True)
    args=ap.parse_args()
    run(args.runs,args.airline,args.out)
