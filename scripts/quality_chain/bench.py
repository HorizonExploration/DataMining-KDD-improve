"""Offline evaluation adapter. Leave the original acceptance artifacts untouched."""
from collections import Counter, defaultdict
import csv
import datetime as dt
from decimal import Decimal
import io
import sys
import tempfile
import zipfile

import duckdb
import pandas as pd
from fidelity import resolve


def development(folder, write):
    sys.path.insert(0, str(folder))
    import grade as g
    seal = g.read(folder / 'seal.json')
    # The original stamp explicitly pins the pre-P20 fanout implementation.
    # Pin the new runtime separately, leaving the original archive untouched.
    from tools_v2.quality_config import resolve_data_quality
    if set(resolve_data_quality().values()) != {'off'}:
        raise ValueError('P19 control must run with P20 disabled')
    pinned = g.read(g.Path(__file__).with_name('p20_sources.json'))
    if g.digest(folder/'seal.json') != pinned['seal']:
        raise ValueError('unrecognized historical seal')
    expected = {**seal['files'], **pinned['code']}
    for name, checksum in expected.items():
        base = g.BASE if name.startswith(('doc_tools/', 'tools_v2/', 'data_quality/')) else folder
        if g.digest(base/name) != checksum:
            raise ValueError(f'fidelity source drift: {name}')
    if g.digest(folder / 'frozen.json') != seal['prediction']:
        raise ValueError('fidelity inputs changed')
    src = g.columns()
    geo = {r['id']: r['properties']['STATE'] for r in g.read(g.INPUT / 'geo.json')['features']}
    kinds = dict(V='date', F='date', G='numeric', R='numeric', C='identifier', A='month')
    panels = g.read(folder / 'frozen.json')
    decisions = []
    for name, group in sorted(panels.items()):
        k = name[0]
        if [v for v, _, _ in src[k]] != group['B0']:
            raise ValueError('input alignment')
        group['new'], info = resolve(group['B0'], kinds[k])
        decisions.append(dict(case=name, **info))
    write('development_columns', decisions)
    refs = g.reference(src)
    records = []
    for name, group in sorted(panels.items()):
        k = name[0]
        expected = g.ideal(k, src[k], refs[k], geo)
        # Existing fixture builder accepts four slots. Put new in place of raw in
        # an isolated second copy to keep the original Python and queries intact.
        for new in (False, True):
            slots = dict(group, B0=group['new']) if new else group
            with tempfile.TemporaryDirectory() as tmp:
                names, state = g.state_for(tmp, src, {name: slots}, geo)
                try:
                    for arm in (['B0'] if new else ['B0', 'B1', 'B2', 'B1s']):
                        tab = names[name, arm]
                        check = g.query(state, 'select val from '+tab+' order by cast(record_id as int)')
                        if [x[0] for x in check] != slots[arm]:
                            raise ValueError('storage drift')
                        for (tag, sql), ref in zip(g.QUERIES[k], expected, strict=True):
                            result = g.query(state, sql.replace('{tab}', tab))
                            records.append(dict(case=name, field=k, arm='new' if new else arm, query=tag,
                                                correct=int(Counter(result) == Counter(ref)),
                                                result_sha256=g.freeze_hash(result)))
                finally:
                    state.conn.close()
    old = {(r['case'], r['arm'], r['query']): r['result_sha256'] for r in g.table(folder/'queries.csv')}
    got = {(r['case'], r['arm'], r['query']): r['result_sha256'] for r in records if r['arm'] != 'new'}
    if old != got or len(got) != 272:
        raise ValueError('baseline replay mismatch')
    write('development_queries', records)
    total = {}
    for arm in ['B0', 'B1', 'B2', 'new', 'B1s']:
        acc = {}
        for k in kinds:
            bits = [r['correct'] for r in records if r['field'] == k and r['arm'] == arm]
            acc[k] = sum(bits) / len(bits)
        weighted = (sum(acc[k] for k in 'VFAC') + (acc['G'] + acc['R']) / 2) / 5
        total[arm] = dict(correct=sum(r['correct'] for r in records if r['arm'] == arm),
                          weighted=round(100 * weighted, 4), fields=acc)
    return total


def reference_air(dates, carbon, temp):
    out = [defaultdict(list) for _ in range(4)]
    for day, c, t in zip(dates, carbon, temp, strict=True):
        month = day[:7]
        out[0][month].append(1)
        for i, val in enumerate((c, t), 1):
            if Decimal(val) != -200:
                out[i][month].append(Decimal(val))
            else:
                out[i][month]  # include empty groups
        if -200 not in (Decimal(c), Decimal(t)):
            out[3][dt.date.fromisoformat(day).isoweekday()].append(1)
    return [Counter((key, len(v), sum(v) if v else None) if i in (1, 2) else (key, len(v))
                    for key, v in groups.items()) for i, groups in enumerate(out)]


def holdout(archive, write, sha):
    import accept as a
    if sha(archive) != 'd4a64013fb385288a8a48d9d193ca7079b2e1bbddf6f8d458feb8c08ab2b8a2a':
        raise ValueError('UCI snapshot mismatch')
    with zipfile.ZipFile(archive) as z:
        buf = z.read('AirQualityUCI.csv')
    rows = list(csv.DictReader(io.StringIO(buf.decode('utf-8-sig')), delimiter=';'))
    rows = [r for r in rows if r['Date']]
    keys = ('Date', 'CO(GT)', 'T')
    raw = [[r[k] for r in rows] for k in keys]
    auto = [[d.date().isoformat() if not pd.isna(d) else x for x, d in zip(raw[0],
             pd.to_datetime(pd.Series(raw[0]), format='mixed', errors='coerce'))]]
    for col in raw[1:]:
        auto.append([s if pd.isna(n) else str(n) for s, n in zip(col, pd.to_numeric(pd.Series(col), errors='coerce'))])
    from doc_tools import fanout_struct as fs
    code = "def transform(s, data=" + repr(dict(zip(raw[0], auto[0]))) + "):\n    return data.get(s,s)"
    dates, stats = a.apply(fs, 'F', raw[0], code)
    if not stats.get('applied'):
        raise ValueError(f'date conversion did not execute: {stats}')
    protected = [dates] + [a.apply(fs, 'G', col, None)[0] for col in raw[1:]]
    new = [resolve(col, k) for col, k in zip(raw, ('date', 'numeric', 'numeric'))]
    write('holdout_columns', [dict(column=key, **pair[1]) for key, pair in zip(keys, new)])
    # No explicit formats enter resolve. Separated reference and positive control.
    explicit = [[dt.datetime.strptime(s, '%d/%m/%Y').date().isoformat() for s in raw[0]]]
    explicit += [[s.replace(',', '.') for s in col] for col in raw[1:]]
    ref = reference_air(*explicit)
    experiments = {'raw': raw, 'auto': auto, 'project': protected, 'new': [x[0] for x in new],
                   'explicit': explicit, 'duckdb': None}
    records = []
    with duckdb.connect(':memory:') as db:
        for arm, data in experiments.items():
            if data is None:
                db.read_csv(io.BytesIO(buf), delimiter=';', header=True).to_table('uci')
                db.execute('create or replace view fields as select "Date" as d, "CO(GT)" as c, "T" as t from uci where "Date" is not null')
            else:
                db.register('fields', pd.DataFrame(dict(zip('dct', data))))
            db.execute('''create or replace temp table typed as select try_cast(d as date) as dayval,
                     nullif(try_cast(c as decimal(18,5)), -200) as co,
                     nullif(try_cast(t as decimal(18,5)), -200) as temp from fields''')
            n = db.execute('select count(*) from typed').fetchone()[0]
            if n != len(rows):
                raise ValueError('source drift')
            for i, expr in enumerate(['count(*)', 'count(co),sum(co)', 'count(temp),sum(temp)', 'count(*)']):
                key = "strftime(dayval,'%Y-%m')" if i < 3 else 'isodow(dayval)'
                cond = '' if i < 3 else ' and co is not null and temp is not null'
                result = Counter(db.execute(f'select {key},{expr} from typed where dayval is not null{cond} group by 1').fetchall())
                records.append(dict(arm=arm, query=('month', 'carbon', 'temperature', 'weekday')[i],
                                    correct=int(result == ref[i]), missing=sum((ref[i]-result).values()),
                                    extra=sum((result-ref[i]).values())))
            if data is not None:
                db.unregister('fields')
    write('holdout_queries', records)
    return dict(rows=len(rows), correct={arm: sum(r['correct'] for r in records if r['arm'] == arm)
                                        for arm in experiments})
