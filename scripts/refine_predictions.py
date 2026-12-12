"""Offline candidate generation. Inputs are task context and completed predictions only."""
import argparse
import csv
import hashlib
import io
import json
import re
import sqlite3
import sys
from functools import lru_cache
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from source_checks import align_abbreviations, latest_period, nationality, registration_groups

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'champion/src/data_agent_baseline'))
from tools_v2.artifact_cache import digest_json, file_digest

STAGES = ('dates', 'projection', 'evidence', 'vote', 'video')


def token(s):
    return re.sub(r'[\s_-]', '', s).lower()


def dates(q, table):
    """Use midnight timestamps for period-end fields unless a format is specified."""
    if re.search(r'yyyy|mm-dd|格式|format|date only', q, re.I):
        return table
    if not re.search(r'报告[日期]|截止日|end dates?|balance sheet|banking records', q, re.I):
        return table
    result = [row.copy() for row in table]
    for i, col in enumerate(table[0]):
        if not re.search(r'enddate|reportdate|reportingdate|截止日期|报告[日期]', token(col)):
            continue
        for row in result[1:]:
            if re.fullmatch(r'\d{4}-\d{2}-\d{2}', row[i]):
                try:
                    date.fromisoformat(row[i])
                except ValueError:
                    continue
                row[i] += ' 00:00:00'
    return result


def select(table, indices):
    return [[row[i] for i in indices] for row in table]


def projection(q, table):
    """Remove helper columns only when the question and headers agree."""
    h = list(map(token, table[0]))
    if len(h) < 2:
        return table
    if (re.search(r'(总共|一共|合计).{0,4}(几次|几笔|多少次|多少条)', q)
            and not re.search(r'分组|分别|明细|列出|不同|去重|按|每', q)
            and 'recordid' in h and not any(re.search(r'count|cnt|次数', c) for c in h)):
        ids = [r[h.index('recordid')].strip() for r in table[1:]]
        if ids and all(ids) and len(ids) == len(set(ids)):
            return [['record_count'], [str(len(ids))]]
    # Requests for a single label or term, without its code, rank or statistic.
    labels = [
        (r'full term for', r'longtitle|fullterm'),
        (r'most frequently performed procedures', r'procedurename|treatmentname|longtitle'),
        (r'^list the companies with', r'chinameabbr|companyabbr|公司简称'),
        (r'哪种.+均值最[大小]', r'.*typename|.*类型|.*方式'),
        (r'列出基金简称[。！]?$|^which funds |^among funds.+which funds', r'secuabbr|tradeabbr|证券简称|基金简称'),
    ]
    if not re.search(r'\b(include|along with|and their|how many|codes?|counts?|frequency)\b|列出.+及|同时|分别', q, re.I):
        for question, label in labels:
            matches = [i for i, name in enumerate(h) if re.fullmatch(label, name)]
            if len(matches) == 1 and re.search(question, q, re.I):
                return select(table, matches)
    drop = set()
    if len(h) > 2 and not re.search(r'\bid\b|identifier|序号|编号|分组|几次|几笔|多少次|多少条', q, re.I):
        drop.add('recordid')
    if re.search(r'最多|最少|most frequent', q, re.I) and not re.search(r'多少|数量|how many', q, re.I):
        drop.update(c for c in h if re.search(r'cnt$|count$', c))
    if '基金' in q and 'secuabbr' in h and not re.search(r'代码|中文名|缩写|编号', q):
        drop.update(('secucode', 'chinameabbr'))
    keep = [i for i, c in enumerate(h) if c not in drop]
    return select(table, keep) if keep else table


def security_map(context):
    """Collect unambiguous short names from the task's own security identifiers."""
    aliases = defaultdict(set)

    def add(headers, rows):
        names = list(map(token, headers))
        short = next((i for i, c in enumerate(names) if c in {'secuabbr','证券简称','基金简称'}), None)
        keys = [i for i,c in enumerate(names) if c in {
            'secucode','证券代码','基金代码','chinameabbr','基金中文简称','中文名称缩写','chiname','基金中文名称'}]
        if short is None or not keys:
            return
        for row in rows:
            if len(row) != len(names) or not row[short]:
                continue
            for i in keys:
                if row[i]:
                    aliases[str(row[i]).strip()].add(str(row[short]).strip())

    for path in sorted((context/'csv').glob('*.csv')):
        with path.open(encoding='utf-8-sig', newline='') as f:
            rows = csv.reader(f)
            add(next(rows, []), rows)
    for db in sorted((context/'db').glob('*.sqlite')):
        with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro', uri=True)) as con:
            for name, in con.execute("SELECT name FROM sqlite_master WHERE type='table'"):
                cur = con.execute('SELECT * FROM "' + name.replace('"','""') + '"')
                add([d[0] for d in cur.description], cur)
    return {k: next(iter(v)) for k,v in aliases.items() if len(v) == 1}


def evidence(q, table, context):
    h = list(map(token, table[0]))
    table = nationality(q, table, h, context)
    table = registration_groups(q, table, context)
    table = latest_period(q, table, list(map(token, table[0])), context)
    h = list(map(token, table[0]))
    # Exclude a return attributed to the wrong horizon only on explicit negative evidence.
    period = re.search(r'([一二三四五六七八九十\d]+年)(?:累计)?回报率', q)
    if period and '基金简称' in q and len(h) == 2 and h[0] in {'secuabbr','基金简称','fundabbr'}:
        lines = [line.replace('**', '') for p in (context/'doc').glob('*.md')
                 for line in p.read_text().splitlines() if period[1] in line]
        missing = re.compile(period[1]+r'期?回报率[^。；]{0,32}(?:缺失|无法获取|为NaN)')
        def contradicted(row):
            name, value = row
            related = [line for line in lines if name and name in line and period[1] in line]
            return (len(related) == 1 and value and value in related[0]
                    and missing.search(related[0]) and re.search(r'年回报率', related[0]))
        kept = [r for r in table[1:] if not contradicted(r)]
        if kept:
            table = [table[0]] + kept
    if (re.search(r'基金简称|fund abbreviation|which funds|^for the funds', q, re.I)
            and not re.search(r'中文简称|full name|codes?|代码', q, re.I) and len(table)>1):
        keys = [h.index(c) for c in ('securitycode','secucode','证券代码','fundcode','chinameabbr',
                                        '基金中文简称','fundabbr','fundshortname','fundfullname','fundname') if c in h]
        if keys and not set(h).intersection({'secuabbr','证券简称','基金简称'}):
            aligned = align_abbreviations(table, h, context)
            if aligned != table:
                return aligned
            mapping = security_map(context)
            for i in keys:
                mapped = [mapping.get(r[i].strip()) for r in table[1:]]
                if all(mapped):
                    result = [row.copy() for row in table]
                    result[0][i] = 'SecuAbbr'
                    for row, value in zip(result[1:], mapped):
                        row[i] = value
                    return result
    return table


def normalize(value):
    s = value.strip()
    try:
        n = Decimal(s.replace(',', ''))
        return n if n.is_finite() else s
    except InvalidOperation:
        return s


def vote(candidates, minimum):
    # Vote for complete relations, preserving row associations and multiplicities.
    # Ties and weak pluralities retain the first source.
    groups = defaultdict(list)
    for i, (_, table, _) in enumerate(candidates):
        key = (len(table[0]), frozenset(Counter(tuple(map(normalize, r)) for r in table[1:]).items()))
        groups[key].append(i)
    winner = max(groups.values(), key=len)
    if len(candidates[winner[0]][1][0]) != len(candidates[0][1][0]):
        return 0
    if len(winner) >= minimum and len(winner)*2 > len(candidates):
        return winner[0]
    return 0


def video_choice(q, candidates, runs, task, default):
    # For label lists explicitly scoped to the video, seek corroboration in slide text.
    if not re.search(r'视频中展示|shown in the video', q, re.I):
        return default
    slides = []
    for run in runs:
        path = run/'temp/logs'/task/'timeline_hiccup.txt'
        if path.is_file():
            slides.append(path.read_text())
    if not slides:
        return default
    def support(table):
        if len(table) < 2 or len(table[0]) != 1:
            return 0
        labels = {r[0].strip() for r in table[1:]}
        if any(len(s)<2 or not re.search(r'[一-龥a-zA-Z]', s) for s in labels):
            return 0
        return sum(all(s in text for s in labels) for text in slides)
    counts = [support(t) for _,t,_ in candidates]
    best = max(counts)
    if best >= 2 and best*2 > len(slides) and not counts[default]:
        return counts.index(best)
    return default


@lru_cache(maxsize=60)
def input_fingerprint(directory):
    return digest_json({str(p.relative_to(directory)): file_digest(p)
                        for p in sorted(directory.rglob('*')) if p.is_file()})


def read_prediction(run, task, identity):
    folder = run/'predictions'/task
    path = folder/'prediction.csv'
    receipt = folder/'completion.json'
    if not path.exists() or not receipt.exists():
        return None
    raw = path.read_bytes()
    info = json.loads(receipt.read_text())
    if (info.get('success') is not True or info.get('run_identity') != identity
            or hashlib.sha256(raw).hexdigest() != info['prediction_sha256']):
        raise ValueError(f'Failed receipt check: {path}')
    table = list(csv.reader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True))
    if not table or not table[0] or any(len(r)!=len(table[0]) for r in table):
        raise ValueError(f'Invalid CSV: {path}')
    return table


def generate(runs, dest, stages, minimum):
    ids = json.loads((ROOT/'data/public_reference_tasks.json').read_text())['task_ids']
    if len(set(r.resolve() for r in runs)) != len(runs):
        raise ValueError('Duplicate run')
    if minimum < 1:
        raise ValueError('minimum must be positive')
    fingerprints = {t: input_fingerprint(ROOT/'data/input60'/t) for t in ids}
    identities = {}
    for run in runs:
        if not (run/'exit-code.txt').exists():
            raise ValueError(f'Run not finished: {run}')
        manifest = json.loads((run/'run_manifest.json').read_text())
        identities[run] = manifest['identity_sha256']
        if digest_json(manifest['identity']) != identities[run]:
            raise ValueError(f'Manifest mismatch: {run}')
        if fingerprints != manifest['identity']['inputs']:
            raise ValueError(f'Input mismatch: {run}')

    dest.mkdir(parents=True, exist_ok=False)
    audit = {}
    for task in ids:
        folder = ROOT/'data/input60'/task
        q = json.loads((folder/'task.json').read_text())['question']
        candidates = []
        for run in runs:
            table = read_prediction(run, task, identities[run])
            if table is None:
                continue
            changes = []
            for name, fn in [('dates',dates), ('evidence',evidence), ('projection',projection)]:
                if name in stages:
                    new = fn(q, table, folder/'context') if name=='evidence' else fn(q, table)
                    if table != new:
                        changes.append(name)
                    table = new
            candidates.append((run.name, table, changes))
        if not candidates:
            audit[task] = None
            continue
        idx = vote(candidates, minimum) if 'vote' in stages else 0
        original = idx
        if 'video' in stages:
            idx = video_choice(q, candidates, runs, task, idx)
        source, table, changes = candidates[idx]
        if idx != original:
            changes = changes + ['video']
        elif idx:
            changes = changes + ['vote']
        output = dest/'predictions'/task/'prediction.csv'
        output.parent.mkdir(parents=True)
        with output.open('w', newline='', encoding='utf-8') as f:
            csv.writer(f, lineterminator='\n').writerows(table)
        audit[task] = dict(source=source, changes=changes, eligible=len(candidates),
                           sha256=hashlib.sha256(output.read_bytes()).hexdigest())
    info = dict(stages=stages, sources=[p.name for p in runs], minimum=minimum, tasks=audit)
    (dest/'replay.json').write_text(json.dumps(info, ensure_ascii=False, indent=2))
    (dest/'exit-code.txt').write_text('0\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dest', type=Path)
    parser.add_argument('runs', nargs='+', type=Path)
    parser.add_argument('--stages', nargs='*', choices=STAGES, default=list(STAGES))
    parser.add_argument('--minimum', type=int, default=3)
    args = parser.parse_args()
    generate(args.runs, args.dest, args.stages, args.minimum)
