"""Optional, schema-specific checks against the current task's read-only inputs."""
import csv
import math
import re
import sqlite3
from collections import Counter
from contextlib import closing


def query(context, sql, params=()):
    db = context/'db/sub_db.sqlite'
    if not db.exists():
        return []
    with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro', uri=True)) as con:
        try:
            return con.execute(sql, params).fetchall()
        except sqlite3.OperationalError as e:
            if 'no such table' in str(e) or 'no such column' in str(e):
                return []
            raise


def nationality(q, table, h, context):
    if not re.search(r'non[- ]Chinese\s+fund managers?', q, re.I):
        return table
    if re.search(r'\b(and|or|with|include|count|how many|code|nationality)\b', q, re.I):
        return table
    column = next((h.index(c) for c in ('name', 'chinesename', 'managername') if c in h), None)
    if column is None:
        return table
    known = {name for name, country in query(context, 'SELECT ChineseName, Nationality FROM mf_personalinfo')
             if country and country.strip() and country.strip() not in {'中国', 'China', 'CN'}}
    # Only narrow an existing answer when every qualifying name is accounted for.
    rows = [[r[column]] for r in table[1:] if r[column] in known]
    if known and set(r[0] for r in rows) == known:
        return [[table[0][column]]] + rows
    return table


def align_abbreviations(table, h, context):
    """An alias can be ambiguous. Require all supplied columns to agree row for row."""
    if 'chinameabbr' not in h or len(set(h)) != len(h) or len(h) < 2:
        return table
    idx = h.index('chinameabbr')
    for path in sorted((context/'csv').glob('*.csv')):
        with path.open(encoding='utf-8-sig', newline='') as f:
            reader = csv.reader(f)
            names = [c.lower() for c in next(reader, [])]
            if 'secuabbr' not in names or not set(h).issubset(names):
                continue
            cols = [names.index(key) for key in h]
            short = names.index('secuabbr')
            rows = list(reader)
            if len(rows) != len(table)-1:
                continue
            if all(len(r) == len(names) and r[short] and [r[i] for i in cols] == pred
                   for r, pred in zip(rows, table[1:])):
                result = [row.copy() for row in table]
                result[0][idx] = 'SecuAbbr'
                for row, source in zip(result[1:], rows):
                    row[idx] = source[short]
                return result
    return table


def registration_groups(q, table, context):
    """Join Markdown company codes to registered provinces before counting equity events."""
    threshold = re.search(r'未流通A股(?:股数)?(?:超过|大于)([\d.]+)([万亿]?)', q)
    if not threshold or not re.search(r'按注册省份分组', q) or '记录数' not in q:
        return table
    path = context/'doc/lc_stockarchives.md'
    if not path.exists() or len(table[0]) != 2:
        return table
    value = float(threshold[1]) * {'': 1, '万': 1e4, '亿': 1e8}[threshold[2]]
    codes, provinces = {}, {}
    for line in path.read_text().splitlines():
        record = re.search(r'(?:档案|记录)(?:索引)?\s*\*\*(\d+)\*\*', line)
        if not record:
            continue
        key = record[1]
        code = re.search(r'公司(?:内部)?(?:编码|代码)[^。]*?\*\*(\d+)\*\*', line)
        region = re.search(r'注册地[^。]*?\*\*([^*]+?(?:省|市|自治区))\*\*', line)
        for mapping, match in [(codes, code), (provinces, region)]:
            if match and mapping.setdefault(key, match[1]) != match[1]:
                return table
    if not codes or not provinces or len(set(codes.values())) != len(codes):
        return table
    lookup = {code: provinces[k] for k, code in codes.items() if k in provinces}
    events = query(context, 'SELECT CompanyCode FROM lc_sharestru WHERE NonListedShares > ?', (value,))
    if any(str(code) in codes.values() and str(code) not in lookup for code, in events):
        return table
    counts = Counter(lookup[str(code)] for code, in events if str(code) in lookup)
    if not counts:
        return table
    return [['province', 'record_count']] + [[k, str(n)] for k,n in counts.most_common()]


def latest_period(q, table, h, context):
    """Recover a missing period from a unique source row matching every reported amount."""
    if not re.search(r'latest record.+balance sheet', q, re.I) or len(table) != 2:
        return table
    fields = {'totalassets': '总资产', 'totalliabilities': '总负债',
              'netforeignassets': '国外净资产', 'foreignliabilities': '国外负债'}
    if len(set(h)) < 2 or not set(h).issubset(fields):
        return table
    columns = ','.join(fields[k] for k in h)
    rows = query(context, f'SELECT 截止日期,{columns} FROM 其他存款性公司资产负债表')
    try:
        dates = [r[0] for r in rows if r[0] and all(
            x is not None and math.isclose(float(x), float(y.replace(',', '')), rel_tol=1e-12)
            for x,y in zip(r[1:], table[1]))]
    except ValueError:
        return table
    if len(dates) == 1 and dates[0] == max(r[0] for r in rows if r[0]):
        return [['EndDate'] + table[0], [str(dates[0])] + table[1]]
    return table
