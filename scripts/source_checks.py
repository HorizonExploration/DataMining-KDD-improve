"""Optional, read-only source-backed checks against the current task's input context.

Every check validates source completeness and unambiguous matching before modifying
any prediction. When sources are missing, partial, or ambiguous, the original table
is preserved unchanged and an explicit ``unknown`` audit note is returned.
"""
from __future__ import annotations

import csv
import math
import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Any


def query(context: Path, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    db = Path(context) / 'db/sub_db.sqlite'
    if not db.exists():
        return []
    with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as con:
        try:
            return con.execute(sql, params).fetchall()
        except sqlite3.OperationalError as e:
            if 'no such table' in str(e) or 'no such column' in str(e):
                return []
            raise


def nationality_with_audit(
    q: str,
    table: list[list[str]],
    h: list[str],
    context: Path,
    contract: Any = None,
) -> tuple[list[list[str]], str | None, str | None]:
    if not re.search(r'non[- ]Chinese\s+fund managers?', q, re.I):
        return table, None, None
    if re.search(r'\b(and|or|with|include|count|how many|code|nationality)\b', q, re.I):
        return table, None, None
    if contract is not None:
        if getattr(contract, 'keep_nulls', None) is True:
            return table, None, 'nationality:contract_allows_nulls'
        if any(getattr(nf, 'allow_unknown', None) is True for nf in getattr(contract, 'negation_filters', ())):
            return table, None, 'nationality:contract_allows_unknown'
    column = next((h.index(c) for c in ('name', 'chinesename', 'managername') if c in h), None)
    if column is None:
        return table, None, None
    raw_rows = query(context, 'SELECT ChineseName, Nationality FROM mf_personalinfo')
    if not raw_rows:
        return table, None, 'nationality:source_missing'
    known = {
        name for name, country in raw_rows
        if country and str(country).strip() and str(country).strip() not in {'中国', 'China', 'CN'}
    }
    if not known:
        return table, None, 'nationality:no_known_non_chinese_entities'
    # Only narrow an existing answer when every qualifying known name is accounted for.
    rows = [[r[column]] for r in table[1:] if r[column] in known]
    if set(r[0] for r in rows) == known:
        new_table = [[table[0][column]]] + rows
        if new_table != table:
            return new_table, 'source_check:nationality_exclude_unknown', None
        return table, None, None
    return table, None, 'nationality:incomplete_entity_coverage'


def nationality(q: str, table: list[list[str]], h: list[str], context: Path) -> list[list[str]]:
    return nationality_with_audit(q, table, h, context)[0]


def align_abbreviations_with_audit(
    table: list[list[str]],
    h: list[str],
    context: Path,
) -> tuple[list[list[str]], str | None, str | None]:
    """An alias can be ambiguous. Require all supplied columns to agree row for row."""
    if 'chinameabbr' not in h or len(set(h)) != len(h) or len(h) < 2:
        return table, None, None
    idx = h.index('chinameabbr')
    csv_dir = Path(context) / 'csv'
    if not csv_dir.is_dir():
        return table, None, 'align_abbreviations:csv_dir_missing'
    saw_candidate = False
    for path in sorted(csv_dir.glob('*.csv')):
        try:
            with path.open(encoding='utf-8-sig', newline='') as f:
                reader = csv.reader(f)
                names = [c.lower() for c in next(reader, [])]
                if 'secuabbr' not in names or not set(h).issubset(names):
                    continue
                saw_candidate = True
                cols = [names.index(key) for key in h]
                short = names.index('secuabbr')
                rows = list(reader)
                if len(rows) != len(table) - 1:
                    continue
                if all(len(r) == len(names) and r[short] and [r[i] for i in cols] == pred
                       for r, pred in zip(rows, table[1:])):
                    result = [row.copy() for row in table]
                    result[0][idx] = 'SecuAbbr'
                    for row, source in zip(result[1:], rows):
                        row[idx] = source[short]
                    return result, 'source_check:row_aligned_secuabbr', None
        except (OSError, UnicodeError, csv.Error):
            continue
    if saw_candidate:
        return table, None, 'align_abbreviations:row_alignment_mismatch'
    return table, None, None


def align_abbreviations(table: list[list[str]], h: list[str], context: Path) -> list[list[str]]:
    return align_abbreviations_with_audit(table, h, context)[0]


def registration_groups_with_audit(
    q: str,
    table: list[list[str]],
    context: Path,
) -> tuple[list[list[str]], str | None, str | None]:
    """Join Markdown company codes to registered provinces before counting equity events."""
    threshold = re.search(r'未流通A股(?:股数)?(?:超过|大于)([\d.]+)([万亿]?)', q)
    if not threshold or not re.search(r'按注册省份分组', q) or '记录数' not in q:
        return table, None, None
    path = Path(context) / 'doc/lc_stockarchives.md'
    if not path.is_file() or not table or len(table[0]) != 2:
        return table, None, 'registration_groups:source_missing_or_shape_mismatch'
    value = float(threshold[1]) * {'': 1, '万': 1e4, '亿': 1e8}[threshold[2]]
    codes: dict[str, str] = {}
    provinces: dict[str, str] = {}
    try:
        lines = path.read_text(encoding='utf-8').splitlines()
    except (OSError, UnicodeError):
        return table, None, 'registration_groups:archive_unreadable'
    for line in lines:
        record = re.search(r'(?:档案|记录)(?:索引)?\s*\*\*(\d+)\*\*', line)
        if not record:
            continue
        key = record[1]
        code = re.search(r'公司(?:内部)?(?:编码|代码)[^。]*?\*\*(\d+)\*\*', line)
        region = re.search(r'注册地[^。]*?\*\*([^*]+?(?:省|市|自治区))\*\*', line)
        for mapping, match in [(codes, code), (provinces, region)]:
            if match and mapping.setdefault(key, match[1]) != match[1]:
                return table, None, 'registration_groups:conflicting_archive_mapping'
    if not codes or not provinces or len(set(codes.values())) != len(codes):
        return table, None, 'registration_groups:incomplete_or_duplicate_codes'
    lookup = {code: provinces[k] for k, code in codes.items() if k in provinces}
    events = query(context, 'SELECT CompanyCode FROM lc_sharestru WHERE NonListedShares > ?', (value,))
    if not events:
        return table, None, 'registration_groups:events_source_empty'
    known_only = re.search(r'(?:仅|只|在)[^，。；]{0,12}(?:已(?:给出|提供|知|记录)注册地|注册地(?:信息)?(?:已知|明确|非空))', q)
    include_missing = re.search(r'(?:包括|包含|保留|计入|列出)[^，。；]{0,12}(?:未知|缺失|未给出|不详|所有|全部)', q)
    unmapped = {str(code) for code, in events} - lookup.keys()
    if unmapped and (not known_only or include_missing or not unmapped.isdisjoint(codes.values())):
        return table, None, 'registration_groups:event_company_missing_province'
    counts = Counter(lookup[str(code)] for code, in events if str(code) in lookup)
    if not counts:
        return table, None, 'registration_groups:no_matched_events'
    new_table = [['province', 'record_count']] + [[k, str(n)] for k, n in counts.most_common()]
    if new_table != table:
        return new_table, 'source_check:registration_groups_cross_table', None
    return table, None, None


def registration_groups(q: str, table: list[list[str]], context: Path) -> list[list[str]]:
    return registration_groups_with_audit(q, table, context)[0]


def latest_period_with_audit(
    q: str,
    table: list[list[str]],
    h: list[str],
    context: Path,
) -> tuple[list[list[str]], str | None, str | None]:
    """Recover a missing period from a unique source row matching every reported amount."""
    if not re.search(r'latest record.+balance sheet|最新.*资产负债表', q, re.I) or len(table) != 2:
        return table, None, None
    fields = {
        'totalassets': '总资产',
        'totalliabilities': '总负债',
        'netforeignassets': '国外净资产',
        'foreignliabilities': '国外负债',
        '总资产': '总资产',
        '总负债': '总负债',
        '国外净资产': '国外净资产',
        '国外负债': '国外负债',
    }
    if len(set(h)) < 2 or not set(h).issubset(fields):
        return table, None, None
    columns = ','.join(fields[k] for k in h)
    rows = query(context, f'SELECT 截止日期,{columns} FROM 其他存款性公司资产负债表')
    if not rows:
        return table, None, 'latest_period:source_missing'
    try:
        dates = [
            r[0] for r in rows
            if r[0] and all(
                x is not None and math.isclose(float(x), float(str(y).replace(',', '')), rel_tol=1e-12)
                for x, y in zip(r[1:], table[1])
            )
        ]
    except ValueError:
        return table, None, 'latest_period:non_numeric_value'
    valid_dates = [r[0] for r in rows if r[0]]
    if len(dates) == 1 and valid_dates and dates[0] == max(valid_dates):
        return [['EndDate'] + table[0], [str(dates[0])] + table[1]], 'source_check:latest_period_recovered', None
    return table, None, 'latest_period:ambiguous_or_not_latest'


def latest_period(q: str, table: list[list[str]], h: list[str], context: Path) -> list[list[str]]:
    return latest_period_with_audit(q, table, h, context)[0]
