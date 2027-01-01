"""Offline deterministic prediction refinement and derived-provenance generation.

Inputs are strictly read-only task context and completed verified predictions.
Output contracts are local to the offline refinement stage.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path
from typing import Any

from source_checks import (
    align_abbreviations_with_audit,
    latest_period_with_audit,
    nationality_with_audit,
    registration_groups_with_audit,
)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'champion/src/data_agent_baseline'))
from tools_v2.artifact_cache import atomic_json, digest_json, file_digest
from tools_v2.run_state import read_verified_prediction
from output_contract import (
    OutputContract,
    analyze_projection_helpers,
    column_semantic_role,
    extract_minimal_contract,
    normalize_column_token,
    protected_column_indices,
    question_requests_multiple_outputs,
    requested_column_semantics,
    requests_numeric_amount,
    requests_polar_answer,
    requests_record_total,
)

DEFAULT_STAGES = ('dates', 'projection', 'evidence', 'vote', 'video')
STAGES = (*DEFAULT_STAGES, 'finalize')
REFINEMENT_POLICY_VERSION = 'p17-03'
REFINEMENT_SCHEMA_VERSION = 3

GENERIC_RULES: tuple[str, ...] = (
    'dates:cn_numeral_to_iso',
    'dates:midnight_normalized',
    'projection:unique_record_id_to_scalar_count',
    'projection:drop_unrequested_helpers',
    'finalize:verified_count_total',
    'finalize:polar_case',
    'finalize:currency_to_number',
    'vote:majority_consensus',
)
FINANCE_DOMAIN_RULES: tuple[str, ...] = (
    'projection:single_label_keep',
    'evidence:doc_horizon_contradiction_filtered',
    'evidence:unambiguous_secuabbr_map',
    'source_check:nationality_exclude_unknown',
    'source_check:row_aligned_secuabbr',
    'source_check:registration_groups_cross_table',
    'source_check:latest_period_recovered',
    'video:slide_corroboration',
)


def classify_rule_category(reason: str) -> str:
    """Distinguish generic cleaning rules from finance-domain or run-specific rules."""
    prefix = str(reason or '').split(':', 2)
    head = ':'.join(prefix[:2])
    if head in GENERIC_RULES or prefix[0] == 'dates':
        return 'generic'
    if head in FINANCE_DOMAIN_RULES or prefix[0] in {'evidence', 'source_check', 'video'}:
        return 'finance_domain'
    return 'generic' if prefix[0] in {'projection', 'vote'} else 'finance_domain'

_OFFLINE_REFINEMENT_FILES = (
    'scripts/output_contract.py',
    'scripts/refine_predictions.py',
    'scripts/source_checks.py',
    'scripts/benchmark_replay.py',
)
_SHARED_DEPENDENCY_FILES = (
    'champion/src/data_agent_baseline/tools_v2/artifact_cache.py',
    'champion/src/data_agent_baseline/tools_v2/run_state.py',
)


def token(s: str) -> str:
    return normalize_column_token(s)


_CN_DIGIT = {'零': 0, '〇': 0, '一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9}


def _parse_cn_uint_1_to_31(part: str) -> int | None:
    s = part.strip()
    if not s:
        return None
    if len(s) == 1:
        if s == '十':
            return 10
        val = _CN_DIGIT.get(s)
        return val if val and val >= 1 else None
    if s == '二十':
        return 20
    if s == '三十':
        return 30
    if len(s) == 2 and s[0] == '十':
        ones = _CN_DIGIT.get(s[1])
        return (10 + ones) if ones and ones >= 1 else None
    if len(s) == 3 and s[1] == '十' and s[0] in {'二', '三'}:
        tens = _CN_DIGIT[s[0]] * 10
        ones = _CN_DIGIT.get(s[2])
        if ones and ones >= 1:
            return tens + ones
    return None


def _parse_cn_numeral_date(value: str) -> str | None:
    m = re.fullmatch(r'\s*([零〇一二三四五六七八九]{4})年([一二三四五六七八九十]{1,2})月([一二三四五六七八九十]{1,3})日\s*', value)
    if not m:
        return None
    year = int(''.join(str(_CN_DIGIT[ch]) for ch in m.group(1)))
    month = _parse_cn_uint_1_to_31(m.group(2))
    day = _parse_cn_uint_1_to_31(m.group(3))
    if month is None or day is None or not (1 <= month <= 12):
        return None
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


_VERBATIM_RE = re.compile(
    r'原文|原样|原始格式|保持原格式|保持原文|as\s+shown|as\s+written|verbatim|exact\s+format',
    re.I,
)


def dates_with_audit(q: str, table: list[list[str]]) -> tuple[list[list[str]], list[str], list[str]]:
    """Normalize Chinese-numeral calendar dates and apply midnight timestamps for period-end fields."""
    if not table or not table[0]:
        return table, [], []
    if _VERBATIM_RE.search(q or ''):
        return table, [], ['dates:verbatim_format_preserved']
    result = [row.copy() for row in table]
    reasons: list[str] = []

    cn_changed_cols: list[str] = []
    for i, col in enumerate(table[0]):
        if not re.search(r'enddate|reportdate|reportingdate|截止日期|报告[日期]|snapshotdate|tradedate', token(col)):
            continue
        col_changed = False
        for row in result[1:]:
            if i < len(row):
                parsed = _parse_cn_numeral_date(row[i])
                if parsed is not None and parsed != row[i]:
                    row[i] = parsed
                    col_changed = True
        if col_changed:
            cn_changed_cols.append(col)
    if cn_changed_cols:
        reasons.append(f'dates:cn_numeral_to_iso:{",".join(cn_changed_cols)}')

    if (
        not re.search(r'yyyy|mm-dd|格式|format|date only', q, re.I)
        and re.search(r'报告[日期]|截止日|end dates?|balance sheet|banking records', q, re.I)
    ):
        changed_cols: list[str] = []
        for i, col in enumerate(table[0]):
            if not re.search(r'enddate|reportdate|reportingdate|截止日期|报告[日期]', token(col)):
                continue
            col_changed = False
            for row in result[1:]:
                if i < len(row) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', row[i]):
                    try:
                        date.fromisoformat(row[i])
                    except ValueError:
                        continue
                    row[i] += ' 00:00:00'
                    col_changed = True
            if col_changed:
                changed_cols.append(col)
        if changed_cols:
            reasons.append(f'dates:midnight_normalized:{",".join(changed_cols)}')

    if reasons:
        return result, reasons, []
    return table, [], []


def dates(q: str, table: list[list[str]]) -> list[list[str]]:
    return dates_with_audit(q, table)[0]


def select(table: list[list[str]], indices: list[int]) -> list[list[str]]:
    return [[row[i] for i in indices] for row in table]


def projection_with_audit(
    q: str,
    table: list[list[str]],
    contract: OutputContract | None = None,
) -> tuple[list[list[str]], list[str], list[str]]:
    """Remove provably unrequested helper columns using shared OutputContract semantics."""
    if not table or not table[0]:
        return table, [], []
    h = list(map(token, table[0]))
    if len(h) < 2:
        return table, [], []

    c = contract if contract is not None else extract_minimal_contract(q)
    req_roles = requested_column_semantics(q)
    multi = question_requests_multiple_outputs(q)
    protected, drop_reasons, blocked_notes = analyze_projection_helpers(q, table[0], table[1:], c)
    unknowns: list[str] = list(blocked_notes)

    # 1. Detail-to-scalar-count conversion: requires shared scalar_count contract AND strict unique non-empty record_id
    if (
        c.answer_type == 'scalar_count'
        and c.granularity == 'scalar'
        and c.allow_duplicates is not False
        and not re.search(r'分组|分别|明细|列出|不同|去重|按|每|\b(?:distinct|unique|group\s+by|per\s+|for\s+each)\b', q, re.I)
        and 'recordid' in h
        and not any(column_semantic_role(col) == 'count' for col in table[0])
    ):
        rid_idx = h.index('recordid')
        ids = [r[rid_idx].strip() for r in table[1:] if rid_idx < len(r)]
        if ids and all(ids) and len(ids) == len(set(ids)):
            return [['record_count'], [str(len(ids))]], ['projection:unique_record_id_to_scalar_count'], []
        unknowns.append('projection:non_unique_or_empty_record_id_preserved')

    # 2. Single-label projection: ONLY when question does NOT request multiple outputs,
    #    does NOT ask for codes/counts/IDs/extra attributes, and protects every explicitly requested column.
    labels = [
        (r'full term for', r'longtitle|fullterm'),
        (r'most frequently performed procedures', r'procedurename|treatmentname|longtitle|shorttitle'),
        (r'^list the companies with', r'chinameabbr|companyabbr|公司简称'),
        (r'哪种.+均值最[大小]', r'(?:.*typename|(?:.*(?:oper(?:at(?:e|ing|ion))?|fund_?oper|trade|busi(?:ness)?|service|pay(?:ment)?|delivery)_?mode)|.*类型|.*方式)'),
        (r'列出基金简称[。！]?$|^which funds |^among funds.+which funds|(?:找|查|列|筛)(?:出|下|一下)?.{0,24}的基金[。！？]?$', r'secuabbr|tradeabbr|证券简称|基金简称'),
    ]
    if (
        not multi
        and len(protected) <= 1
        and 'code' not in req_roles
        and 'id' not in req_roles
        and 'count' not in req_roles
        and not re.search(r'\b(include|along with|and their|how many|codes?|counts?|frequency)\b|列出.+及|同时|分别', q, re.I)
    ):
        for question_pat, label_pat in labels:
            if not re.search(question_pat, q, re.I):
                continue
            matches = [i for i, name in enumerate(h) if re.fullmatch(label_pat, name)]
            if len(matches) == 1:
                idx = matches[0]
                if protected and idx not in protected:
                    unknowns.append('projection:protected_column_blocked_single_label')
                    continue
                # Collision guard: block single-label projection if remaining entity column collapses distinct key/name rows
                key_cols = [
                    j for j, tok in enumerate(h)
                    if j != idx and tok in {'innercode', 'secucode', 'chiname', 'chinameabbr', 'companycode', 'fundcode'}
                ]
                if key_cols and table[1:]:
                    seen_lbl: dict[str, tuple[str, ...]] = {}
                    collision = False
                    for r in table[1:]:
                        lv = r[idx].strip() if idx < len(r) else ''
                        kv = tuple(r[k].strip() if k < len(r) else '' for k in key_cols)
                        if lv in seen_lbl and seen_lbl[lv] != kv:
                            collision = True
                            break
                        seen_lbl[lv] = kv
                    if collision:
                        unknowns.append(f'projection:blocked_entity_or_composite_key_collision:{table[0][idx]}')
                        continue
                dropped = [table[0][i] for i in range(len(h)) if i != idx]
                if dropped:
                    return select(table, [idx]), [f'projection:single_label_keep:{table[0][idx]}'], unknowns

    # 3. Positive-evidence helper removal: ONLY columns proven by analyze_projection_helpers
    keep = [i for i in range(len(h)) if i not in drop_reasons]
    if keep and len(keep) < len(h):
        dropped = [table[0][i] for i in range(len(h)) if i in drop_reasons]
        return select(table, keep), [f'projection:drop_unrequested_helpers:{",".join(dropped)}'], unknowns
    return table, [], unknowns


def projection(q: str, table: list[list[str]]) -> list[list[str]]:
    return projection_with_audit(q, table)[0]


_TOTAL_LABEL = re.compile(r'合计|总计|(?:grand\s+)?total', re.I)
# One base currency throughout. No scale conversion, floating point, or locale guessing.
_MONEY_CELL = re.compile(
    r'(-?(?:0|[1-9][0-9]*|[1-9][0-9]{0,2}(?:,[0-9]{3})+)(?:\.[0-9]+)?)\s*'
    r'(元|人民币|美元|欧元|英镑|CNY|RMB|USD|EUR|GBP)'
)


def _verified_count_total(q: str, headers: list[str], rows: list[list[str]],
                          contract: OutputContract) -> list[list[str]] | None:
    """Project an existing total only if one detail dimension corroborates it exactly."""
    counts = [i for i, name in enumerate(headers) if not re.search(r'[%％]', name) and re.search(
        r'(?:记录|数据行)(?:总数|数|数量)$|^(?:行数|总数|数量|(?:total)?(?:records?|rows?)?(?:count|cnt)|n)$',
        token(name))]
    if len(counts) != 1 or protected_column_indices(q, headers, contract) - set(counts):
        return None
    metric = counts[0]
    markers = [(r, i) for r, row in enumerate(rows) for i, v in enumerate(row)
               if _TOTAL_LABEL.fullmatch(v.strip())]
    if len(markers) != 1:
        return None
    total, group = markers[0]
    labels = [row[group].strip().casefold() for r, row in enumerate(rows) if r != total]
    if (len(set(labels)) != len(labels) or not all(labels)
            or any(re.search(r'合计|小计|总计|(?:sub\s*)?total\b', label) for label in labels)):
        return None
    for i, name in enumerate(headers):
        if i in (metric, group):
            continue
        values = {row[i].strip() for row in rows}
        if (len(values) != 1 or not re.search(r'[^\W\d_]', rows[0][i])
                or column_semantic_role(name) in {'count', 'date', 'record_id', 'entity_id', 'code'}):
            return None
    # Bound integer parsing even on untrusted model output (up to DECIMAL(38,0)).
    values = [r[metric].strip() for r in rows]
    if not all(re.fullmatch(r'0|[1-9][0-9]{0,37}', v) for v in values):
        return None
    if sum(int(v) for i, v in enumerate(values) if i != total) != int(values[total]):
        return None
    return [[headers[metric]], [values[total]]]


def finalize_with_audit(
    q: str, table: list[list[str]], contract: OutputContract | None = None,
) -> tuple[list[list[str]], list[str], list[str]]:
    """Optional last step after projection. Never synthesize rows or fill missing values."""
    if len(table) < 2 or not table[0] or any(len(row) != len(table[0]) for row in table):
        return table, [], []
    if _VERBATIM_RE.search(q) or re.search(
        r'保留|格式|照抄|原封不动|大小写|\b(?:format\w*|preserve|unchanged|exactly|'
        r'as\s+(?:is|displayed|printed|(?:they\s+)?appear))\b',
        q, re.I,
    ):
        return table, [], ['finalize:explicit_format_preserved']

    headers, rows = table[0], table[1:]
    if len(headers) > 1:
        c = contract or extract_minimal_contract(q)
        if len(rows) >= 3 and requests_record_total(q, c):
            result = _verified_count_total(q, headers, rows, c)
            if result is not None:
                return result, ['finalize:verified_count_total'], []
            return table, [], ['finalize:unverified_total_preserved']
        return table, [], []

    if len(rows) == 1 and rows[0][0].lower() in {'yes', 'no'} and requests_polar_answer(q, headers[0]):
        canonical = rows[0][0].capitalize()
        if canonical != rows[0][0]:
            return [headers.copy(), [canonical]], ['finalize:polar_case'], []

    if requests_numeric_amount(q, headers[0]) and any(_MONEY_CELL.fullmatch(r[0].strip()) for r in rows):
        unit = None
        result = [headers.copy()]
        for (value,) in rows:
            if not value.strip():
                result.append([value])
                continue
            m = _MONEY_CELL.fullmatch(value.strip())
            if not m or (unit is not None and unit != m[2]):
                return table, [], ['finalize:ambiguous_amount_preserved']
            unit = m[2]
            result.append([m[1].replace(',', '')])
        if unit is not None:
            return result, ['finalize:currency_to_number'], []
    return table, [], []


def security_map(context: Path) -> dict[str, str]:
    """Collect unambiguous short names from the task's own read-only security identifiers."""
    aliases: dict[str, set[str]] = defaultdict(set)

    def add(headers: list[str], rows: Any) -> None:
        names = list(map(token, headers))
        short = next((i for i, c in enumerate(names) if c in {'secuabbr', '证券简称', '基金简称'}), None)
        code_indices = [i for i, c in enumerate(names) if c in {'secucode', '证券代码', '基金代码'}]
        keys = [i for i, c in enumerate(names) if c in {
            'secucode', '证券代码', '基金代码', 'chinameabbr', '基金中文简称', '中文名称缩写', 'chiname', '基金中文名称',
        }]
        if short is None or not keys:
            return
        rows_list = list(rows)
        short_vals = [str(r[short]).strip() for r in rows_list if len(r) == len(names) and r[short]]
        if not short_vals:
            return
        digit_short_ratio = sum(1 for v in short_vals if re.fullmatch(r'\d+', v)) / len(short_vals)
        # Detect swapped code/short columns: either short values match code values, OR
        # short is predominantly pure digits while the nominal code column contains non-code text.
        if code_indices and digit_short_ratio > 0.5:
            code_vals = [
                str(r[ci]).strip()
                for r in rows_list if len(r) == len(names)
                for ci in code_indices if r[ci]
            ]
            code_non_code = sum(1 for cv in code_vals if not re.fullmatch(r'[A-Za-z0-9._-]+', cv))
            if (code_vals and code_non_code * 2 >= len(code_vals)) or set(short_vals) <= set(code_vals):
                return
        for row in rows_list:
            if len(row) != len(names) or not row[short]:
                continue
            sv = str(row[short]).strip()
            row_codes = {str(row[ci]).strip() for ci in code_indices if row[ci]}
            if sv in row_codes:
                continue
            for i in keys:
                if row[i]:
                    aliases[str(row[i]).strip()].add(sv)

    csv_dir = Path(context) / 'csv'
    if csv_dir.is_dir():
        for path in sorted(csv_dir.glob('*.csv')):
            try:
                with path.open(encoding='utf-8-sig', newline='') as f:
                    rows = csv.reader(f)
                    add(next(rows, []), rows)
            except (OSError, UnicodeError, csv.Error):
                continue
    db_dir = Path(context) / 'db'
    if db_dir.is_dir():
        for db in sorted(db_dir.glob('*.sqlite')):
            try:
                with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as con:
                    for name, in con.execute("SELECT name FROM sqlite_master WHERE type='table'"):
                        cur = con.execute('SELECT * FROM "' + name.replace('"', '""') + '"')
                        add([d[0] for d in cur.description], cur)
            except sqlite3.Error:
                continue
    return {k: next(iter(v)) for k, v in aliases.items() if len(v) == 1}


def evidence_with_audit(
    q: str,
    table: list[list[str]],
    context: Path,
    contract: OutputContract | None = None,
) -> tuple[list[list[str]], list[str], list[str]]:
    if not table or not table[0]:
        return table, [], []
    c = contract if contract is not None else extract_minimal_contract(q)
    reasons: list[str] = []
    unknowns: list[str] = []

    h = list(map(token, table[0]))
    table, r, u = nationality_with_audit(q, table, h, context, contract=c)
    if r:
        reasons.append(r)
    if u:
        unknowns.append(u)

    table, r, u = registration_groups_with_audit(q, table, context)
    if r:
        reasons.append(r)
    if u:
        unknowns.append(u)

    table, r, u = latest_period_with_audit(q, table, list(map(token, table[0])), context)
    if r:
        reasons.append(r)
    if u:
        unknowns.append(u)

    h = list(map(token, table[0]))
    # Exclude a return attributed to the wrong horizon only on explicit negative document evidence.
    period = re.search(r'([一二三四五六七八九十\d]+年)(?:累计)?回报率', q)
    if period and '基金简称' in q and len(h) == 2 and h[0] in {'secuabbr', '基金简称', 'fundabbr'}:
        doc_dir = Path(context) / 'doc'
        lines = [
            line.replace('**', '')
            for p in (sorted(doc_dir.glob('*.md')) if doc_dir.is_dir() else [])
            for line in p.read_text(encoding='utf-8').splitlines()
            if period[1] in line
        ]
        missing = re.compile(period[1] + r'期?回报率[^。；]{0,32}(?:缺失|无法获取|为NaN)')

        def contradicted(row: list[str]) -> bool:
            name, value = row
            related = [line for line in lines if name and name in line and period[1] in line]
            return bool(
                len(related) == 1 and value and value in related[0]
                and missing.search(related[0]) and re.search(r'年回报率', related[0])
            )

        kept = [r for r in table[1:] if not contradicted(r)]
        if kept and len(kept) < len(table) - 1:
            table = [table[0]] + kept
            reasons.append(f'evidence:doc_horizon_contradiction_filtered:{len(table) - 1}')

    req_roles = requested_column_semantics(q)
    h = list(map(token, table[0]))
    if (
        (
            re.search(r'基金简称|fund abbreviation|which funds|^for the funds', q, re.I)
            or (
                '基金' in q
                and any(col in h for col in ('chinameabbr', '基金中文简称'))
                and not re.search(r'基金公司|基金管理人|基金经理|全称', q)
            )
        )
        and 'short_name' not in req_roles
        and 'full_name' not in req_roles
        and 'code' not in req_roles
        and not re.search(r'中文简称|full name|codes?|代码', q, re.I)
        and len(table) > 1
    ):
        keys = [
            h.index(col) for col in (
                'securitycode', 'secucode', '证券代码', 'fundcode',
                'chinameabbr', '基金中文简称', 'chiname', '基金中文名称',
                'fundabbr', 'fundshortname', 'fundfullname', 'fundname',
            ) if col in h
        ]
        if keys and not set(h).intersection({'secuabbr', '证券简称', '基金简称'}):
            aligned, r, u = align_abbreviations_with_audit(table, h, context)
            if r:
                reasons.append(r)
                return aligned, reasons, unknowns
            if u:
                unknowns.append(u)
            mapping = security_map(context)
            for i in keys:
                mapped = [mapping.get(r[i].strip()) for r in table[1:]]
                if all(mapped):
                    result = [row.copy() for row in table]
                    result[0][i] = 'SecuAbbr'
                    for row, value in zip(result[1:], mapped):
                        row[i] = value
                    reasons.append(f'evidence:unambiguous_secuabbr_map:{table[0][i]}')
                    return result, reasons, unknowns
            unknowns.append('evidence:ambiguous_or_incomplete_secuabbr_map')
    return table, reasons, unknowns


def evidence(q: str, table: list[list[str]], context: Path) -> list[list[str]]:
    return evidence_with_audit(q, table, context)[0]


def normalize(value: str) -> Any:
    s = value.strip()
    try:
        n = Decimal(s.replace(',', ''))
        return n if n.is_finite() else s
    except InvalidOperation:
        return s


def vote(candidates: list[tuple[str, list[list[str]], list[str]]], minimum: int) -> int:
    # Vote for complete relations, preserving row associations and multiplicities.
    # Ties and weak pluralities retain the first source.
    groups: dict[Any, list[int]] = defaultdict(list)
    for i, (_, table, _) in enumerate(candidates):
        key = (len(table[0]), frozenset(Counter(tuple(map(normalize, r)) for r in table[1:]).items()))
        groups[key].append(i)
    winner = max(groups.values(), key=len)
    if len(candidates[winner[0]][1][0]) != len(candidates[0][1][0]):
        return 0
    if len(winner) >= minimum and len(winner) * 2 > len(candidates):
        return winner[0]
    return 0


def video_choice(q: str, candidates: list[tuple[str, list[list[str]], list[str]]], runs: list[Path], task: str, default: int) -> int:
    # For label lists explicitly scoped to the video, seek corroboration in slide text.
    if not re.search(r'视频中展示|shown in the video', q, re.I):
        return default
    slides = []
    for run in runs:
        path = run / 'temp/logs' / task / 'timeline_hiccup.txt'
        if path.is_file():
            slides.append(path.read_text(encoding='utf-8'))
    if not slides:
        return default

    def support(table: list[list[str]]) -> int:
        if len(table) < 2 or len(table[0]) != 1:
            return 0
        labels = {r[0].strip() for r in table[1:]}
        if any(len(s) < 2 or not re.search(r'[一-龥a-zA-Z]', s) for s in labels):
            return 0
        return sum(all(s in text for s in labels) for text in slides)

    counts = [support(t) for _, t, _ in candidates]
    best = max(counts)
    if best >= 2 and best * 2 > len(slides) and not counts[default]:
        return counts.index(best)
    return default


@lru_cache(maxsize=60)
def input_fingerprint(directory: Path) -> str:
    return digest_json({
        str(p.relative_to(directory)): file_digest(p)
        for p in sorted(directory.rglob('*')) if p.is_file()
    })


def refinement_identity(
    root: Path,
    stages: list[str],
    source_runs: list[dict[str, Any]],
    *,
    minimum: int = 3,
) -> dict[str, Any]:
    """Build deterministic derived identity binding offline rules, shared deps, stage order, and source runs."""
    root = Path(root).resolve()
    offline_hashes = {
        rel: file_digest(root / rel)
        for rel in _OFFLINE_REFINEMENT_FILES
        if (root / rel).is_file()
    }
    shared_hashes = {
        rel: file_digest(root / rel)
        for rel in _SHARED_DEPENDENCY_FILES
        if (root / rel).is_file()
    }
    return {
        'schema_version': REFINEMENT_SCHEMA_VERSION,
        'policy_version': REFINEMENT_POLICY_VERSION,
        'stage_order': list(stages),
        'vote_minimum': int(minimum),
        'refinement_source_hashes': offline_hashes,
        'shared_dependency_hashes': shared_hashes,
        'source_runs': source_runs,
    }


def read_prediction(run: Path, task: str, identity: str) -> list[list[str]] | None:
    folder = run / 'predictions' / task
    path = folder / 'prediction.csv'
    receipt = folder / 'completion.json'
    if not path.exists() or not receipt.exists():
        return None
    return read_verified_prediction(folder, identity).table


def generate(
    runs: list[Path],
    dest: Path,
    stages: list[str],
    minimum: int,
    *,
    root: Path = ROOT,
    tasks_override: list[str] | None = None,
    input_root: Path | None = None,
) -> dict[str, Any]:
    root = Path(root).resolve()
    in_root = Path(input_root).resolve() if input_root is not None else (root / 'data/input60')
    ids = (
        list(tasks_override)
        if tasks_override is not None
        else json.loads((root / 'data/public_reference_tasks.json').read_text(encoding='utf-8'))['task_ids']
    )
    if len(set(r.resolve() for r in runs)) != len(runs):
        raise ValueError('Duplicate run')
    if minimum < 1:
        raise ValueError('minimum must be positive')
    fingerprints = {t: input_fingerprint(in_root / t) for t in ids}
    source_hashes = {run: {} for run in runs}
    source_run_records: list[dict[str, Any]] = []
    for run in runs:
        exit_file = run / 'exit-code.txt'
        if not exit_file.is_file() or not exit_file.read_text(encoding='utf-8').strip():
            raise ValueError(f'Run not finished: {run}')
        manifest_file = run / 'run_manifest.json'
        if not manifest_file.is_file():
            raise ValueError(f'Missing run_manifest.json: {run}')
        manifest = json.loads(manifest_file.read_text(encoding='utf-8'))
        if digest_json(manifest['identity']) != manifest['identity_sha256']:
            raise ValueError(f'Manifest mismatch: {run}')
        manifest_inputs = manifest['identity'].get('inputs') or {}
        if any(manifest_inputs.get(t) != fingerprints[t] for t in ids) or (
            tasks_override is None and fingerprints != manifest_inputs
        ):
            raise ValueError(f'Input mismatch: {run}')
        source_run_records.append({
            'name': run.name,
            'identity_sha256': manifest['identity_sha256'],
            'validation_required': bool(manifest['identity'].get('configuration', {}).get('KDD_QUALITY_FEATURES')),
            'exit_code': int(exit_file.read_text(encoding='utf-8').strip()),
            'inputs_sha256': digest_json(fingerprints),
        })

    dest.mkdir(parents=True, exist_ok=False)
    audit: dict[str, Any] = {}
    for task in ids:
        folder = in_root / task
        q = json.loads((folder / 'task.json').read_text(encoding='utf-8'))['question']
        contract = extract_minimal_contract(q)
        candidates: list[tuple[str, list[list[str]], list[str]]] = []
        cand_meta: list[dict[str, Any]] = []
        for run, source_meta in zip(runs, source_run_records):
            parent = run / 'predictions' / task
            if not (parent / 'prediction.csv').is_file() or not (parent / 'completion.json').is_file():
                source_hashes[run][task] = None
                continue
            verified = read_verified_prediction(parent, source_meta['identity_sha256'],
                                                require_validation=source_meta['validation_required'])
            table = verified.table
            source_hashes[run][task] = verified.sha256
            orig_table = [row.copy() for row in table]
            changes: list[str] = []
            change_reasons: list[str] = []
            unknown_notes: list[str] = []
            for stage_name in stages:
                if stage_name == 'dates':
                    new_t, reasons, unknowns = dates_with_audit(q, table)
                elif stage_name == 'evidence':
                    new_t, reasons, unknowns = evidence_with_audit(q, table, folder / 'context', contract=contract)
                elif stage_name == 'projection':
                    new_t, reasons, unknowns = projection_with_audit(q, table, contract=contract)
                elif stage_name == 'finalize':
                    new_t, reasons, unknowns = finalize_with_audit(q, table, contract=contract)
                else:
                    continue
                if table != new_t:
                    changes.append(stage_name)
                change_reasons.extend(reasons)
                unknown_notes.extend(unknowns)
                table = new_t
            candidates.append((run.name, table, changes))
            cand_meta.append({
                'input_prediction_sha256': verified.sha256,
                'validation_verified': 'validation.json' in verified.files,
                'changed': table != orig_table,
                'change_reasons': change_reasons,
                'unknown_notes': unknown_notes,
            })
        if not candidates:
            audit[task] = None
            continue
        idx = vote(candidates, minimum) if 'vote' in stages else 0
        original = idx
        if 'video' in stages:
            idx = video_choice(q, candidates, runs, task, idx)
        source, table, changes = candidates[idx]
        meta = dict(cand_meta[idx])
        if idx != original:
            changes = changes + ['video']
            meta['change_reasons'] = list(meta['change_reasons']) + ['video:slide_corroboration']
            meta['changed'] = True
        elif idx:
            changes = changes + ['vote']
            meta['change_reasons'] = list(meta['change_reasons']) + ['vote:majority_consensus']
            meta['changed'] = True
        output = dest / 'predictions' / task / 'prediction.csv'
        output.parent.mkdir(parents=True)
        with output.open('w', newline='', encoding='utf-8') as f:
            csv.writer(f, lineterminator='\n').writerows(table)
        out_sha = hashlib.sha256(output.read_bytes()).hexdigest()
        audit[task] = {
            'source': source,
            'input_prediction_sha256': meta['input_prediction_sha256'],
            'validation_verified': meta['validation_verified'],
            'sha256': out_sha,
            'changed': bool(meta['changed']),
            'changes': changes,
            'change_reasons': meta['change_reasons'],
            'rule_categories': sorted({classify_rule_category(r) for r in meta['change_reasons']}),
            'unknown_notes': meta['unknown_notes'],
            'eligible': len(candidates),
        }
    for run, source_meta in zip(runs, source_run_records):
        source_meta['predictions_sha256'] = digest_json(source_hashes[run])
    derived_id_obj = refinement_identity(root, list(stages), source_run_records, minimum=minimum)
    info = {
        'schema_version': REFINEMENT_SCHEMA_VERSION,
        'policy_version': REFINEMENT_POLICY_VERSION,
        'stages': list(stages),
        'stage_order': list(stages),
        'sources': [p.name for p in runs],
        'source_runs': source_run_records,
        'derived_identity': derived_id_obj,
        'derived_identity_sha256': digest_json(derived_id_obj),
        'minimum': minimum,
        'tasks': audit,
    }
    atomic_json(dest / 'replay.json', info)
    (dest / 'exit-code.txt').write_text('0\n', encoding='utf-8')
    return info


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dest', type=Path)
    parser.add_argument('runs', nargs='+', type=Path)
    parser.add_argument('--stages', nargs='*', choices=STAGES, default=list(DEFAULT_STAGES))
    parser.add_argument('--minimum', type=int, default=3)
    args = parser.parse_args()
    generate(args.runs, args.dest, args.stages, args.minimum)
