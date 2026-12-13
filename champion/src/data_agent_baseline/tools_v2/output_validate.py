"""Independent tri-state prediction validation using DuckDB statistics (S1-03, R1)."""
from __future__ import annotations

import ast
import csv
import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from tools_v2.artifact_cache import atomic_json, file_digest
from tools_v2.datasource_runtime import normalize_query
from tools_v2.output_contract import OutputContract
from tools_v2.run_state import valid_csv

VALIDATION_SCHEMA_VERSION = 1
_NULL_LITERALS = frozenset({'', 'null', 'NULL', 'None', 'none', 'NaN', 'nan'})


@dataclass(frozen=True)
class NormalizedPredicate:
    """Minimal normalized comparison predicate shared between question and SQL WHERE."""

    column: str
    operator: str  # >= | <= | > | < | = | != | not_in | is_null | is_not_null
    value: Any
    value_type: str  # num | str | list | null
    negated: bool = False
    logical_connector: str = 'AND'  # AND | OR | UNKNOWN
    scope: str = 'where'  # question | knowledge | where
    uses_coalesce: bool = False


@dataclass
class ValidationCheck:
    rule_id: str
    status: str  # pass | fail | unknown
    severity: str = 'hard'  # hard | soft
    expected: Any = None
    observed: Any = None
    evidence: Any = None
    message: str = ''

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _quote_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def extract_run_sql_queries(solver_code: str) -> list[str]:
    """Extract SQL strings passed to run_sql(...) from solver.py using AST."""
    if not solver_code or not solver_code.strip():
        return []
    try:
        tree = ast.parse(solver_code)
    except SyntaxError:
        return []
    str_vars: dict[str, str] = {}
    queries: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                str_vars[node.targets[0].id] = node.value.value
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            fn_name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else '')
            if fn_name == 'run_sql' and node.args:
                arg0 = node.args[0]
                if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                    queries.append(arg0.value)
                elif isinstance(arg0, ast.Name) and arg0.id in str_vars:
                    queries.append(str_vars[arg0.id])
    return queries


def _strip_sql_quotes_and_parens(sql: str) -> str:
    """Replace string/quoted literals with spaces outside top-level structure matching."""
    out: list[str] = []
    in_sq = False
    in_dq = False
    i = 0
    while i < len(sql):
        ch = sql[i]
        if ch == "'" and not in_dq:
            if in_sq and i + 1 < len(sql) and sql[i + 1] == "'":
                out.append('  ')
                i += 2
                continue
            in_sq = not in_sq
            out.append(' ')
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
            out.append(' ')
        elif in_sq or in_dq:
            out.append(' ')
        else:
            out.append(ch)
        i += 1
    return ''.join(out)


def _split_top_level_and(where_part: str) -> tuple[list[str], bool]:
    """Split WHERE clause on top-level AND outside quotes and parentheses; detect OR at any paren depth."""
    if not where_part or not where_part.strip():
        return [], False
    conjuncts: list[str] = []
    has_or = False
    depth = 0
    in_sq = False
    in_dq = False
    start = 0
    i = 0
    n = len(where_part)
    while i < n:
        ch = where_part[i]
        if ch == "'" and not in_dq:
            if in_sq and i + 1 < n and where_part[i + 1] == "'":
                i += 2
                continue
            in_sq = not in_sq
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
        elif not in_sq and not in_dq:
            if ch == '(':
                depth += 1
            elif ch == ')' and depth > 0:
                depth -= 1
            else:
                m_or = re.match(r'\bOR\b', where_part[i:], re.I)
                if m_or and (i == 0 or not (where_part[i - 1].isalnum() or where_part[i - 1] == '_')):
                    has_or = True
                if depth == 0:
                    m_and = re.match(r'\bAND\b', where_part[i:], re.I)
                    if m_and and (i == 0 or not (where_part[i - 1].isalnum() or where_part[i - 1] == '_')):
                        part = where_part[start:i].strip()
                        if part:
                            conjuncts.append(part)
                        i += len(m_and.group(0))
                        start = i
                        continue
        i += 1
    tail = where_part[start:].strip()
    if tail:
        conjuncts.append(tail)
    return conjuncts, has_or


def _extract_from_and_where(sql: str) -> tuple[str, str, str] | None:
    """Split simple single-SELECT `SELECT <sel> FROM <from> WHERE <where>` or return None if complex/unparseable."""
    cleaned = sql.strip().rstrip(';').strip()
    if not cleaned:
        return None
    masked = _strip_sql_quotes_and_parens(cleaned)
    if re.match(r'^\s*WITH\b', masked, re.I) or re.search(r'\b(?:UNION|INTERSECT|EXCEPT)\b', masked, re.I):
        return None
    if re.search(r'\bGROUP\s+BY\b|\bHAVING\b', masked, re.I):
        return None
    # Reject scalar/FROM subqueries to prevent false provenance
    if re.search(r'\(\s*SELECT\b', masked, re.I):
        return None
    m = re.match(r'^\s*SELECT\s+(.*?)\s+FROM\s+(.*)$', cleaned, re.I | re.S)
    if not m:
        return None
    sel_part = m.group(1).strip()
    tail = m.group(2).strip()
    tail_no_limit = re.split(r'\b(?:ORDER\s+BY|LIMIT)\b', tail, maxsplit=1, flags=re.I)[0].strip()
    wm = re.split(r'\bWHERE\b', tail_no_limit, maxsplit=1, flags=re.I)
    from_part = wm[0].strip()
    where_part = wm[1].strip() if len(wm) > 1 else ''
    return sel_part, from_part, where_part


def _inspect_solver_ast(solver_code: str) -> dict[str, Any]:
    """Inspect solver.py AST for multiple run_sql calls, conditional SQL branches, or Python post-processing."""
    if not solver_code or not solver_code.strip():
        return {'clean': False, 'reason': 'empty_solver'}
    try:
        tree = ast.parse(solver_code)
    except SyntaxError:
        return {'clean': False, 'reason': 'syntax_error'}

    run_sql_nodes: list[ast.AST] = []
    branched = False

    def _visit(node: ast.AST, in_branch: bool) -> None:
        nonlocal branched
        if isinstance(node, ast.FunctionDef) and node.name == 'run_sql':
            return
        if isinstance(node, ast.Call):
            fn = node.func
            fn_name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else '')
            if fn_name == 'run_sql':
                run_sql_nodes.append(node)
                if in_branch:
                    branched = True
        # Ignore scaffold schema summary print guard
        if isinstance(node, ast.If):
            try:
                src_seg = ast.unparse(node.test)
            except Exception:
                src_seg = ''
            if '_schema_flag' not in src_seg and 'pred_df is None' not in src_seg:
                for child in ast.iter_child_nodes(node):
                    _visit(child, True)
                return
        next_branch = in_branch or isinstance(node, (ast.Try, ast.For, ast.AsyncFor, ast.While, ast.FunctionDef, ast.AsyncFunctionDef))
        for child in ast.iter_child_nodes(node):
            _visit(child, next_branch)

    _visit(tree, False)
    if not run_sql_nodes:
        return {'clean': False, 'reason': 'no_run_sql_found'}
    if len(run_sql_nodes) > 1:
        return {'clean': False, 'reason': 'multiple_run_sql_calls'}
    if branched:
        return {'clean': False, 'reason': 'conditional_or_unexecuted_sql_branch'}

    # Detect Python post-processing mutating result / query_result / pred_df after run_sql assignment
    sql_stmt_idx = None
    for idx, stmt in enumerate(tree.body):
        if any(n is stmt or n in ast.walk(stmt) for n in run_sql_nodes):
            sql_stmt_idx = idx
            break
    if sql_stmt_idx is not None:
        for stmt in tree.body[sql_stmt_idx + 1:]:
            if isinstance(stmt, (ast.Import, ast.ImportFrom)):
                continue
            if isinstance(stmt, ast.If):
                try:
                    test_txt = ast.unparse(stmt.test)
                except Exception:
                    test_txt = ''
                if 'pred_df is None' in test_txt:
                    continue
            # Allow boilerplate `query_result = result` and `pred_df = _finalize_prediction_for_task(...)` / `pred_df = result`
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name):
                tname = stmt.targets[0].id
                if tname == 'query_result' and isinstance(stmt.value, ast.Name) and stmt.value.id == 'result':
                    continue
                if tname == 'pred_df':
                    if isinstance(stmt.value, ast.Name) and stmt.value.id == 'result':
                        continue
                    if isinstance(stmt.value, ast.Call):
                        fn = stmt.value.func
                        fn_name = fn.id if isinstance(fn, ast.Name) else ''
                        if fn_name == '_finalize_prediction_for_task':
                            continue
            return {'clean': False, 'reason': 'python_postprocessing_present'}
    return {'clean': True, 'reason': 'ok'}


def _analyze_select_expression(sel_part: str) -> dict[str, Any]:
    """Classify SELECT aggregate expression and detect non-identity arithmetic tampering."""
    s = re.sub(r'\s+AS\s+(?:"[^"]+"|`[^`]+`|\[[^\]]+\]|[A-Za-z0-9_\u4e00-\u9fff]+)\s*$', '', sel_part.strip(), flags=re.I).strip()
    ident = r'[\"`\[]?([A-Za-z0-9_\u4e00-\u9fff\.]+)[\"`\]]?'
    m_dist = re.match(rf'^COUNT\s*\(\s*DISTINCT\s+{ident}\s*\)$', s, re.I)
    if m_dist:
        col = m_dist.group(1).split('.')[-1]
        return {'agg_kind': 'count_distinct', 'agg_col': col, 'pure_agg': True, 'arithmetic_tamper': False}
    m_star = re.match(r'^COUNT\s*\(\s*\*\s*\)$', s, re.I)
    if m_star:
        return {'agg_kind': 'count_all', 'agg_col': None, 'pure_agg': True, 'arithmetic_tamper': False}
    m_col = re.match(rf'^COUNT\s*\(\s*{ident}\s*\)$', s, re.I)
    if m_col:
        col = m_col.group(1).split('.')[-1]
        return {'agg_kind': 'count_col', 'agg_col': col, 'pure_agg': True, 'arithmetic_tamper': False}
    m_tamper = re.match(rf'^COUNT\s*\(\s*(?:\*|DISTINCT\s+{ident}|{ident})\s*\)\s*[+\-*/]', s, re.I)
    if m_tamper:
        if 'DISTINCT' in s.upper():
            col = next((g for g in m_tamper.groups() if g), None)
            kind = 'count_distinct'
        elif m_tamper.group(2):
            col = m_tamper.group(2).split('.')[-1]
            kind = 'count_col'
        else:
            col = None
            kind = 'count_all'
        return {'agg_kind': kind, 'agg_col': col.split('.')[-1] if col else None, 'pure_agg': False, 'arithmetic_tamper': True}
    return {'agg_kind': 'other', 'agg_col': None, 'pure_agg': False, 'arithmetic_tamper': False}


_OP_SYNONYMS: dict[str, tuple[str, ...]] = {
    '>': ('>', 'greater than', 'more than', 'exceed', 'exceeds', 'exceeding', 'above', 'over', '超过', '大于', '高于', '多于'),
    '>=': ('>=', 'at least', 'no less than', 'not less than', 'not below', '不少于', '不低于', '至少', '大于等于'),
    '<': ('<', 'less than', 'fewer than', 'below', 'under', '小于', '低于', '少于'),
    '<=': ('<=', 'at most', 'no more than', 'not more than', 'not exceeding', '不超过', '不高于', '至多', '小于等于'),
    '=': ('=', 'equal to', 'equals', 'is', '等于', '为'),
    '!=': ('!=', '<>', 'not ', 'non-', 'non ', 'excluding', 'except', '非', '不是', '不等于', '排除', '不含'),
    '<>': ('!=', '<>', 'not ', 'non-', 'non ', 'excluding', 'except', '非', '不是', '不等于', '排除', '不含'),
}


def _value_corroborated_in_text(val: str, ctx_lower: str) -> bool:
    v = val.strip().lower()
    if not v:
        return False
    if v in ctx_lower:
        return True
    if v == 'chn' and any(tok in ctx_lower for tok in ('china', 'chinese', '中国', '中国籍', '内地')):
        return True
    if v == 'usa' and any(tok in ctx_lower for tok in ('usa', 'united states', 'american', '美国')):
        return True
    if v == 'jpn' and any(tok in ctx_lower for tok in ('japan', 'japanese', '日本')):
        return True
    return False


def _extract_predicates_from_text(
    text: str,
    *,
    table_columns: set[str] | None = None,
    scope: str = 'question',
) -> list[NormalizedPredicate]:
    """Extract explicit column-operator-value predicates (including !=, <>, is not) from text."""
    preds: list[NormalizedPredicate] = []
    seen: set[tuple[str, str, Any, str]] = set()
    cols_lower = {c.lower() for c in (table_columns or set())}
    stop_words = {'what', 'how', 'there', 'which', 'where', 'that', 'this', 'is', 'are', 'it', 'they'}
    stop_vals = {'and', 'or', 'the', 'a', 'an', 'in', 'on', 'at', 'of', 'not', 'null', 'equal'}
    occupied_spans: list[tuple[int, int]] = []

    def _overlaps(s: int, e: int) -> bool:
        return any(not (e <= os_ or s >= oe_) for os_, oe_ in occupied_spans)

    for m in re.finditer(
        r'(?<![A-Za-z0-9_])([A-Za-z][A-Za-z0-9_\u4e00-\u9fff]*)\s*(>=|<=|!=|<>|==|=|>|<)\s*(-?\d+(?:\.\d+)?)(?![A-Za-z0-9_])',
        text,
    ):
        col = m.group(1).lower()
        raw_op = m.group(2)
        op = '=' if raw_op == '==' else ('!=' if raw_op == '<>' else raw_op)
        try:
            val = float(m.group(3))
        except ValueError:
            continue
        if cols_lower and col not in cols_lower:
            continue
        occupied_spans.append((m.start(), m.end()))
        key = (col, op, val, 'num')
        if key not in seen:
            seen.add(key)
            preds.append(NormalizedPredicate(
                column=col, operator=op, value=val, value_type='num',
                negated=(op == '!='), scope=scope,
            ))

    for m in re.finditer(
        r"(?<![A-Za-z0-9_])([A-Za-z][A-Za-z0-9_\u4e00-\u9fff]*)\s*(==|=|!=|<>)\s*(?:'([^']+)'|\"([^\"]+)\")",
        text,
    ):
        col = m.group(1).lower()
        raw_op = m.group(2)
        op = '=' if raw_op == '==' else ('!=' if raw_op == '<>' else raw_op)
        lit = m.group(3) if m.group(3) is not None else m.group(4)
        if not lit or (cols_lower and col not in cols_lower):
            continue
        occupied_spans.append((m.start(), m.end()))
        key = (col, op, lit, 'str')
        if key not in seen:
            seen.add(key)
            preds.append(NormalizedPredicate(
                column=col, operator=op, value=lit, value_type='str',
                negated=(op == '!='), scope=scope,
            ))

    for m in re.finditer(
        r'(?<![A-Za-z0-9_])([A-Za-z][A-Za-z0-9_\u4e00-\u9fff]*)\s*(==|=|!=|<>|\bis\s+not\b|\bis\b)\s*([A-Za-z0-9_][A-Za-z0-9_\-]*)',
        text, re.I,
    ):
        if _overlaps(m.start(), m.end()):
            continue
        col = m.group(1).lower()
        raw_op = re.sub(r'\s+', ' ', m.group(2).lower().strip())
        lit = m.group(3)
        if re.fullmatch(r'-?\d+(?:\.\d+)?', lit):
            continue
        if raw_op == 'is' and not (cols_lower and col in cols_lower):
            continue
        if col in stop_words or lit.lower() in stop_vals:
            continue
        if cols_lower and col not in cols_lower:
            continue
        op = '!=' if raw_op in ('!=', '<>', 'is not') else '='
        key = (col, op, lit, 'str')
        if key not in seen:
            seen.add(key)
            preds.append(NormalizedPredicate(
                column=col, operator=op, value=lit, value_type='str',
                negated=(op == '!='), scope=scope,
            ))
    return preds


def _extract_question_filters(ctx_lower: str, table_columns: set[str] | None = None) -> list[dict[str, Any]]:
    """Backward-compatible wrapper returning normalized filter dicts."""
    preds = _extract_predicates_from_text(ctx_lower, table_columns=table_columns)
    return [
        {'col': p.column, 'op': p.operator, 'val': p.value, 'kind': p.value_type, 'negated': p.negated}
        for p in preds
    ]


def _analyze_question_logic(
    question: str,
    knowledge: str,
    table_columns: set[str] | None = None,
) -> dict[str, Any]:
    """Analyze question/knowledge predicates, connectors, complexity, and conflicts."""
    q_low = (question or '').lower()
    q_preds = _extract_predicates_from_text(question or '', table_columns=table_columns, scope='question')
    kn_preds = _extract_predicates_from_text(knowledge or '', table_columns=table_columns, scope='knowledge')

    # Merge predicates preserving order; detect direct question vs knowledge conflicts
    q_kn_conflict = False
    for qp in q_preds:
        for kp in kn_preds:
            if qp.column == kp.column and qp.value_type == kp.value_type:
                if (qp.operator, qp.value) != (kp.operator, kp.value) and qp.operator in ('=', '!=') and kp.operator in ('=', '!='):
                    q_kn_conflict = True
                elif qp.operator == kp.operator and qp.value != kp.value and qp.operator in ('>=', '>', '<=', '<', '='):
                    q_kn_conflict = True

    combined: list[NormalizedPredicate] = list(q_preds)
    seen_comb = {(p.column, p.operator, p.value, p.value_type) for p in combined}
    for kp in kn_preds:
        key = (kp.column, kp.operator, kp.value, kp.value_type)
        if key not in seen_comb:
            seen_comb.add(key)
            combined.append(kp)

    q_clean = re.sub(r'(?i)\b(?:or\s+(?:unknown|missing|null|unspecified))\b', ' ', q_low)
    has_or_near_pred = bool(re.search(
        r"(?:>=|<=|!=|<>|=|>|<|\bis\b)\s*(?:-?\d+(?:\.\d+)?|'[^']*'|\"[^\"]*\"|[a-z0-9_\-]+)\s*(?:\bor\b|或者|或是)",
        q_clean,
    ))
    q_has_or = has_or_near_pred or '或' in q_clean or (len(q_preds) >= 2 and bool(re.search(r'\bor\b', q_clean)))
    q_has_and = bool(re.search(r'(?i)(?<!\w)and(?!\w)|并且|而且|且', q_clean))
    q_has_parens = bool(re.search(r'\([^()]*\b(?:and|or)\b[^()]*\)', q_clean, re.I)) or bool(
        re.search(r'\([^()]*\([^()]*\)[^()]*\)', q_clean)
    )
    q_double_neg = bool(re.search(
        r'(?i)\bnot\s+(?:non[-\s]|excluding|except|without|never)\b|\bneither\b.+\bnor\b|并非(?:非|不)|不是不含',
        q_low,
    ))
    return {
        'predicates': combined,
        'q_preds': q_preds,
        'kn_preds': kn_preds,
        'q_has_or': q_has_or,
        'q_has_and': q_has_and,
        'q_has_parens': q_has_parens,
        'q_double_neg': q_double_neg,
        'q_kn_conflict': q_kn_conflict,
    }


def _strip_outer_parens(expr: str) -> str:
    s = expr.strip()
    while len(s) >= 2 and s[0] == '(' and s[-1] == ')':
        depth = 0
        in_sq = False
        in_dq = False
        matched = True
        for idx, ch in enumerate(s):
            if ch == "'" and not in_dq:
                if in_sq and idx + 1 < len(s) and s[idx + 1] == "'":
                    continue
                in_sq = not in_sq
            elif ch == '"' and not in_sq:
                in_dq = not in_dq
            elif not in_sq and not in_dq:
                if ch == '(':
                    depth += 1
                elif ch == ')':
                    depth -= 1
                    if depth == 0 and idx < len(s) - 1:
                        matched = False
                        break
        if matched and depth == 0:
            s = s[1:-1].strip()
        else:
            break
    return s


def _parse_sql_where_conjunct(conj: str) -> NormalizedPredicate | None:
    """Parse a single simple SQL WHERE conjunct into a NormalizedPredicate, or None if complex."""
    s = _strip_outer_parens(conj)
    if not s:
        return None

    m_coal = re.match(
        r"^COALESCE\s*\(\s*[\"`\[]?(?:[A-Za-z0-9_]+\.)?([A-Za-z0-9_\u4e00-\u9fff]+)[\"`\]]?\s*,\s*'[^']*'\s*\)\s*(!=|<>)\s*'([^']*)'$",
        s,
        re.I,
    )
    if m_coal:
        return NormalizedPredicate(
            column=m_coal.group(1).lower(),
            operator='!=',
            value=m_coal.group(3),
            value_type='str',
            negated=True,
            uses_coalesce=True,
        )

    m_neq_str = re.match(
        r"^[\"`\[]?(?:[A-Za-z0-9_]+\.)?([A-Za-z0-9_\u4e00-\u9fff]+)[\"`\]]?\s*(!=|<>)\s*'([^']*)'$",
        s,
        re.I,
    )
    if m_neq_str:
        return NormalizedPredicate(
            column=m_neq_str.group(1).lower(),
            operator='!=',
            value=m_neq_str.group(3),
            value_type='str',
            negated=True,
        )

    m_nin = re.match(
        r"^[\"`\[]?(?:[A-Za-z0-9_]+\.)?([A-Za-z0-9_\u4e00-\u9fff]+)[\"`\]]?\s+NOT\s+IN\s*\(([^)]+)\)$",
        s,
        re.I,
    )
    if m_nin:
        vals = tuple(sorted(re.findall(r"'([^']*)'", m_nin.group(2))))
        if vals:
            return NormalizedPredicate(
                column=m_nin.group(1).lower(),
                operator='not_in',
                value=vals,
                value_type='list',
                negated=True,
            )

    m_null = re.match(
        r'^[\"`\[]?(?:[A-Za-z0-9_]+\.)?([A-Za-z0-9_\u4e00-\u9fff]+)[\"`\]]?\s+IS\s+(NOT\s+)?NULL$',
        s,
        re.I,
    )
    if m_null:
        is_not = bool(m_null.group(2))
        return NormalizedPredicate(
            column=m_null.group(1).lower(),
            operator='is_not_null' if is_not else 'is_null',
            value=None,
            value_type='null',
            negated=is_not,
        )

    m_num = re.match(
        r'^[\"`\[]?(?:[A-Za-z0-9_]+\.)?([A-Za-z0-9_\u4e00-\u9fff]+)[\"`\]]?\s*(>=|<=|!=|<>|=|>|<)\s*(-?\d+(?:\.\d+)?)$',
        s,
        re.I,
    )
    if m_num:
        raw_op = m_num.group(2)
        op = '!=' if raw_op == '<>' else raw_op
        try:
            num_val = float(m_num.group(3))
        except ValueError:
            return None
        return NormalizedPredicate(
            column=m_num.group(1).lower(),
            operator=op,
            value=num_val,
            value_type='num',
            negated=(op == '!='),
        )

    m_eq = re.match(
        r"^[\"`\[]?(?:[A-Za-z0-9_]+\.)?([A-Za-z0-9_\u4e00-\u9fff]+)[\"`\]]?\s*=\s*'([^']*)'$",
        s,
        re.I,
    )
    if m_eq:
        return NormalizedPredicate(
            column=m_eq.group(1).lower(),
            operator='=',
            value=m_eq.group(2),
            value_type='str',
            negated=False,
        )

    return None


def _sql_matches_question_pred(sp: NormalizedPredicate, qf: NormalizedPredicate) -> bool:
    if sp.column != qf.column:
        return False
    if sp.value_type == 'num' and qf.value_type == 'num':
        return sp.operator == qf.operator and abs(float(sp.value) - float(qf.value)) < 1e-9
    if qf.value_type == 'str':
        if sp.operator == qf.operator and sp.value_type == 'str':
            return sp.value == qf.value
        if qf.operator == '!=' and sp.operator == 'not_in' and isinstance(sp.value, tuple):
            return qf.value in sp.value
    return False


def _corroborate_where_conjuncts(
    conjuncts: list[str],
    *,
    question: str,
    knowledge: str,
    contract: OutputContract | None,
    table_columns: set[str] | None = None,
    has_sql_or: bool = False,
) -> tuple[bool, str]:
    """Verify independently that SQL WHERE predicates bind columns, operators, values, and connectors."""
    ctx_lower = f'{question}\n{knowledge}'.lower()
    ctx_nums: set[float] = set()
    for m in re.finditer(r'-?\d+(?:\.\d+)?', ctx_lower):
        try:
            ctx_nums.add(float(m.group(0)))
        except ValueError:
            pass

    q_intent = _analyze_question_logic(question, knowledge, table_columns=table_columns)
    if q_intent['q_kn_conflict']:
        return False, 'question_knowledge_filter_conflict'
    if q_intent['q_double_neg']:
        return False, 'double_or_complex_negation_unproven'
    if q_intent['q_has_parens'] or (q_intent['q_has_or'] and q_intent['q_has_and']):
        return False, 'mixed_or_parenthesized_logic_unproven'
    if q_intent['q_has_or'] and not has_sql_or:
        return False, 'logical_connector_mismatch:question_or_vs_sql_and'
    if has_sql_or:
        return False, 'logical_connector_mismatch:question_and_vs_sql_or' if not q_intent['q_has_or'] else 'disjunctive_where_unproven'

    q_filters: list[NormalizedPredicate] = q_intent['predicates']
    mentioned_cols = {
        c.lower()
        for c in (table_columns or set())
        if re.search(rf'(?<![a-z0-9_]){re.escape(c.lower())}(?![a-z0-9_])', ctx_lower)
    }

    if not conjuncts:
        if contract is not None and contract.negation_filters:
            return False, 'question_negation_not_applied'
        if q_filters:
            return False, f'missing_question_filter:{q_filters[0].column}'
        if re.search(r'(?:>=|<=|!=|<>|>|<)\s*-?\d+(?:\.\d+)?|\b(?:exceed|above|below|at\s+least|at\s+most|greater\s+than|less\s+than)\s+\d+', ctx_lower):
            return False, 'question_filter_not_applied'
        if contract is not None and contract.answer_type == 'scalar_count':
            plain_count = re.fullmatch(
                r'how many (?:distinct |unique |total |all )?[\w-]+(?: are there| exist| in total)?'
                r'|(?:count|number of) (?:all |distinct |unique )?[\w-]+'
                r'|(?:共有|一共|总共|有)?多少(?:条记录|行|条数据)',
                question.strip().rstrip('?.？。').strip(), re.I,
            )
            if not plain_count:
                return False, 'unproven_full_table_count'
        return True, 'no_where_filters_expected'

    sql_preds: list[NormalizedPredicate] = []
    for conj in conjuncts:
        sp = _parse_sql_where_conjunct(conj)
        if sp is None:
            return False, f'unproven_where_predicate:{conj[:60]}'

        if sp.operator in ('is_null', 'is_not_null'):
            if sp.operator == 'is_not_null' and contract is not None and contract.keep_nulls is False:
                sql_preds.append(sp)
                continue
            return False, f'unproven_null_filter:{sp.column}'

        if sp.negated and sp.value_type in ('str', 'list'):
            vals = list(sp.value) if isinstance(sp.value, tuple) else [str(sp.value)]
            has_neg_intent = (
                bool(contract and contract.negation_filters)
                or any(tok in ctx_lower for tok in _OP_SYNONYMS['!='])
                or any(qf.negated for qf in q_filters)
            )
            if not has_neg_intent or not all(_value_corroborated_in_text(v, ctx_lower) for v in vals):
                return False, f'unproven_negation_filter:{sp.column}'
            for qf in q_filters:
                if qf.column == sp.column and not qf.negated and qf.operator == '=':
                    return False, f'where_operator_mismatch:{sp.column} {sp.operator} vs {qf.operator}'
            if mentioned_cols and sp.column not in mentioned_cols and not any(_value_corroborated_in_text(v, ctx_lower) for v in vals):
                return False, f'where_column_uncorroborated:{sp.column}'
            sql_preds.append(sp)
            continue

        if sp.value_type == 'num':
            num_val = float(sp.value)
            if num_val not in ctx_nums:
                return False, f'unproven_where_threshold:{sp.column} {sp.operator} {num_val}'
            for qf in q_filters:
                if qf.value_type == 'num' and qf.operator == sp.operator and abs(float(qf.value) - num_val) < 1e-9 and qf.column != sp.column:
                    return False, f'where_column_mismatch:{sp.column} vs {qf.column}'
                if qf.value_type == 'num' and qf.column == sp.column and abs(float(qf.value) - num_val) < 1e-9 and qf.operator != sp.operator:
                    return False, f'where_operator_mismatch:{sp.column} {sp.operator} vs {qf.operator}'
            if mentioned_cols and sp.column not in mentioned_cols:
                return False, f'where_column_uncorroborated:{sp.column}'
            num_txt = str(int(num_val)) if num_val.is_integer() else str(num_val)
            exact_cmp = re.search(rf'\b{re.escape(sp.column)}\s*(>=|<=|!=|<>|=|>|<)\s*{re.escape(num_txt)}\b', ctx_lower)
            if exact_cmp:
                ex_op = '!=' if exact_cmp.group(1) == '<>' else exact_cmp.group(1)
                if ex_op != sp.operator:
                    return False, f'where_operator_mismatch:{sp.column} {sp.operator} {num_txt} vs {ex_op}'
            op_tokens = _OP_SYNONYMS.get(sp.operator, ())
            if not any(tok in ctx_lower for tok in op_tokens):
                return False, f'unproven_where_operator:{sp.column} {sp.operator} {num_txt}'
            if sp.operator == '>' and f'>= {num_txt}' in ctx_lower and f'> {num_txt}' not in ctx_lower:
                return False, f'where_operator_mismatch:{sp.column} > {num_txt}'
            if sp.operator == '>=' and ('exceed' in ctx_lower or 'greater than' in ctx_lower or '大于' in ctx_lower or '超过' in ctx_lower) and '>=' not in ctx_lower and 'at least' not in ctx_lower and '不少于' not in ctx_lower:
                return False, f'where_operator_mismatch:{sp.column} >= {num_txt}'
            if sp.operator == '<' and f'<= {num_txt}' in ctx_lower and f'< {num_txt}' not in ctx_lower:
                return False, f'where_operator_mismatch:{sp.column} < {num_txt}'
            if sp.operator == '<=' and ('less than' in ctx_lower or 'fewer than' in ctx_lower or 'below' in ctx_lower or '小于' in ctx_lower or '低于' in ctx_lower) and '<=' not in ctx_lower and 'at most' not in ctx_lower and '不超过' not in ctx_lower:
                return False, f'where_operator_mismatch:{sp.column} <= {num_txt}'
            sql_preds.append(sp)
            continue

        if sp.value_type == 'str' and sp.operator == '=':
            lit = str(sp.value)
            for qf in q_filters:
                if qf.value_type == 'str' and qf.value == lit and qf.column != sp.column:
                    return False, f'where_column_mismatch:{sp.column} vs {qf.column}'
                if qf.value_type == 'str' and qf.column == sp.column:
                    if qf.operator != '=':
                        return False, f'where_operator_mismatch:{sp.column} = vs {qf.operator}'
                    if qf.value != lit:
                        return False, f'where_value_mismatch:{sp.column}={lit} vs {qf.value}'
            if mentioned_cols and sp.column not in mentioned_cols:
                return False, f'where_column_uncorroborated:{sp.column}'
            if not _value_corroborated_in_text(lit, ctx_lower):
                return False, f'unproven_where_equality:{sp.column}={lit}'
            sql_preds.append(sp)
            continue

        return False, f'unproven_where_predicate:{conj[:60]}'

    # Reject when ANY explicit question predicate (numeric, string =, or !=) is omitted or mismatched
    sql_cols = {sp.column for sp in sql_preds}
    for qf in q_filters:
        if qf.column not in sql_cols:
            return False, f'missing_question_filter:{qf.column}'
        if not any(_sql_matches_question_pred(sp, qf) for sp in sql_preds):
            return False, f'missing_or_mismatched_question_filter:{qf.column} {qf.operator} {qf.value}'

    # Reject when question states negation intent (e.g. non-Chinese / !=) omitted from SQL WHERE
    if contract is not None and contract.negation_filters:
        if not any(sp.negated for sp in sql_preds):
            return False, 'question_negation_not_applied'

    return True, 'corroborated'


def _extract_negation_predicate(where_part: str) -> tuple[str, list[str]] | None:
    if not where_part:
        return None
    # Match optional table alias + col != 'VAL' or col <> 'VAL' or COALESCE(col, '') != 'VAL'
    m = re.search(
        r"(?:COALESCE\s*\(\s*)?[\"`\[]?(?:[A-Za-z0-9_]+\.)?([A-Za-z0-9_\u4e00-\u9fff]+)[\"`\]]?(?:\s*,\s*'[^']*'\s*\))?\s*(?:!=|<>)\s*'([^']*)'",
        where_part,
        re.I,
    )
    if m:
        return m.group(1), [m.group(2)]
    m_in = re.search(
        r"[\"`\[]?(?:[A-Za-z0-9_]+\.)?([A-Za-z0-9_\u4e00-\u9fff]+)[\"`\]]?\s+NOT\s+IN\s*\(([^)]+)\)",
        where_part,
        re.I,
    )
    if m_in:
        vals = re.findall(r"'([^']*)'", m_in.group(2))
        if vals:
            return m_in.group(1), vals
    return None


def compute_independent_stats(
    conn: Any,
    *,
    table_or_sql: str,
    entity_col: str | None = None,
    filter_col: str | None = None,
    excluded_values: list[str] | None = None,
    where_clause: str = '',
    scope_proven: bool = True,
) -> dict[str, Any]:
    """Compute independent verification counts directly from DuckDB without trusting Solver prints."""
    raw = table_or_sql.strip()
    if re.match(r'^\s*(?:SELECT|WITH)\b', raw, re.I):
        src = f'({raw}) AS _v'
    elif re.search(r'\s|\bJOIN\b', raw, re.I):
        src = raw
    else:
        src = f'{_quote_ident(raw)} AS _v'
    where_sql = f' WHERE {where_clause}' if where_clause.strip() else ''

    row = conn.execute(f'SELECT COUNT(*) FROM {src}{where_sql}').fetchone()
    detail_count = int(row[0]) if row else 0

    stats: dict[str, Any] = {
        'scope_proven': bool(scope_proven),
        'detail_row_count': detail_count,
        'record_count': detail_count,
    }

    if entity_col:
        ec = _quote_ident(entity_col)
        erow = conn.execute(
            f'SELECT COUNT(DISTINCT {ec}) FROM {src}{where_sql}'
        ).fetchone()
        stats['distinct_entity_count'] = int(erow[0]) if erow else 0

    if filter_col:
        fc = _quote_ident(filter_col)
        excl = excluded_values or []
        excl_literals = ', '.join("'" + str(v).replace("'", "''") + "'" for v in excl)
        unknown_cond = (
            f"({fc} IS NULL OR TRIM(CAST({fc} AS VARCHAR)) = '' "
            f"OR LOWER(TRIM(CAST({fc} AS VARCHAR))) IN ('unknown', 'null', 'none', 'nan'))"
        )
        excl_cond = f"CAST({fc} AS VARCHAR) IN ({excl_literals})" if excl_literals else 'FALSE'
        q = f"""
        SELECT
            SUM(CASE WHEN NOT ({unknown_cond}) AND NOT ({excl_cond}) THEN 1 ELSE 0 END) AS known_matching,
            SUM(CASE WHEN NOT ({unknown_cond}) AND ({excl_cond}) THEN 1 ELSE 0 END) AS known_excluded,
            SUM(CASE WHEN ({unknown_cond}) THEN 1 ELSE 0 END) AS unknown_count
        FROM {src}{where_sql}
        """
        frow = conn.execute(q).fetchone()
        stats['negation_breakdown'] = {
            'known_matching': int(frow[0] or 0),
            'known_excluded': int(frow[1] or 0),
            'unknown_count': int(frow[2] or 0),
        }
    return stats


def build_independent_stats_for_task(
    task_dir: Path,
    solver_code: str,
    contract: OutputContract | None,
    *,
    question: str | None = None,
    knowledge: str | None = None,
) -> dict[str, Any]:
    """Derive query consistency and non-circular independent DuckDB statistics (never trusting prediction.csv)."""
    task_dir = Path(task_dir).resolve()
    queries = extract_run_sql_queries(solver_code)
    ast_info = _inspect_solver_ast(solver_code)
    if not ast_info['clean']:
        return {
            'scope_proven': False,
            'query_consistency': 'unknown',
            'reason': ast_info['reason'],
        }
    if not queries:
        return {
            'scope_proven': False,
            'query_consistency': 'unknown',
            'reason': 'no_literal_run_sql_query',
        }

    q_text = question if question is not None else ''
    kn_text = knowledge if knowledge is not None else ''
    if question is None and (task_dir / 'task.json').is_file():
        try:
            q_text = str(json.loads((task_dir / 'task.json').read_text(encoding='utf-8')).get('question', ''))
        except (OSError, ValueError):
            pass
    if knowledge is None and (task_dir / 'context/knowledge.md').is_file():
        try:
            kn_text = (task_dir / 'context/knowledge.md').read_text(encoding='utf-8')
        except OSError:
            pass

    from tools_v2.explore_tool import _get_state

    state = _get_state(task_dir)
    raw_sql = queries[-1]
    norm_sql, _, _ = normalize_query(state, raw_sql)
    norm_sql = norm_sql.strip().rstrip(';')
    parsed = _extract_from_and_where(norm_sql)
    if parsed is None:
        return {
            'scope_proven': False,
            'query_consistency': 'unknown',
            'reason': 'unparseable_or_no_from_scope',
            'sql': norm_sql,
        }

    sel_part, from_part, where_part = parsed
    sel_info = _analyze_select_expression(sel_part)
    has_join = bool(re.search(r'\bJOIN\b|,', _strip_sql_quotes_and_parens(from_part), re.I))
    conjuncts, has_or = _split_top_level_and(where_part)

    # Identify negation conjunct(s) while preserving ALL remaining conjunctive filters
    neg_hits: list[tuple[int, tuple[str, list[str]], bool]] = []
    for idx, c in enumerate(conjuncts):
        hit = _extract_negation_predicate(c)
        if hit is not None:
            parsed_c = _parse_sql_where_conjunct(c)
            uses_coal = bool(parsed_c and parsed_c.uses_coalesce)
            neg_hits.append((idx, hit, uses_coal))
    neg_idx = neg_hits[0][0] if neg_hits else None
    neg_pred = neg_hits[0][1] if neg_hits else None
    neg_uses_coalesce = neg_hits[0][2] if neg_hits else False
    filter_col = neg_pred[0] if neg_pred else None
    excluded_vals = neg_pred[1] if neg_pred else None
    remaining_conjuncts = [c for i, c in enumerate(conjuncts) if i != neg_idx]
    base_where = ' AND '.join(f'({c})' for c in remaining_conjuncts) if remaining_conjuncts else ('' if neg_pred else where_part)

    with state._conn_lock:
        try:
            table_columns: set[str] | None = None
            if not has_join:
                try:
                    desc_rows = state.conn.execute(f'DESCRIBE {from_part}').fetchall()
                    table_columns = {str(r[0]) for r in desc_rows if r and r[0] is not None}
                except Exception:  # noqa: BLE001
                    table_columns = None

            # Corroborate WHERE & FROM & SELECT independently against question/knowledge (never self-validate SQL WHERE!)
            scope_proven = True
            scope_reason = 'corroborated'
            if has_join:
                scope_proven = False
                scope_reason = 'join_row_multiplication_unproven'
            elif len(neg_hits) > 1:
                scope_proven = False
                scope_reason = 'multiple_negation_predicates_unproven'
            else:
                ok_where, why_where = _corroborate_where_conjuncts(
                    conjuncts, question=q_text, knowledge=kn_text, contract=contract,
                    table_columns=table_columns, has_sql_or=has_or,
                )
                if not ok_where:
                    scope_proven = False
                    scope_reason = why_where

            where_sql = f' WHERE {where_part}' if where_part.strip() else ''
            # 1) Layer 2: execute solver's own single-SELECT query cleanly to verify execution consistency
            sql_executed_value: Any = None
            clean_agg_value: int | None = None
            agg_kind = sel_info['agg_kind']
            agg_col = sel_info['agg_col']
            if agg_kind in ('count_all', 'count_distinct', 'count_col'):
                # Value of raw SQL (including any arithmetic tampering like COUNT(*) + 96)
                raw_row = state.conn.execute(f'SELECT {sel_part} FROM {from_part}{where_sql}').fetchone()
                sql_executed_value = raw_row[0] if raw_row else None
                if agg_kind == 'count_distinct' and agg_col:
                    c_row = state.conn.execute(
                        f'SELECT COUNT(DISTINCT {_quote_ident(agg_col)}) FROM {from_part}{where_sql}'
                    ).fetchone()
                    clean_agg_value = int(c_row[0] or 0) if c_row else 0
                elif agg_kind == 'count_col' and agg_col:
                    c_row = state.conn.execute(
                        f'SELECT COUNT({_quote_ident(agg_col)}) FROM {from_part}{where_sql}'
                    ).fetchone()
                    clean_agg_value = int(c_row[0] or 0) if c_row else 0
                    null_row = state.conn.execute(
                        f'SELECT COUNT(*) - COUNT({_quote_ident(agg_col)}) FROM {from_part}{where_sql}'
                    ).fetchone()
                    if null_row and int(null_row[0] or 0) > 0 and (contract is None or contract.keep_nulls is None):
                        scope_proven = False
                        scope_reason = 'nulls_in_counted_column_unproven'
                else:
                    c_row = state.conn.execute(f'SELECT COUNT(*) FROM {from_part}{where_sql}').fetchone()
                    clean_agg_value = int(c_row[0] or 0) if c_row else 0

            # Check distinct vs raw row count ambiguity for scalar_count
            if agg_kind == 'count_all' and contract is not None and contract.answer_type == 'scalar_count':
                wants_distinct = (contract.allow_duplicates is False) or bool(
                    re.search(r'(?i)\b(?:distinct|unique)\b|去重|唯一', q_text)
                )
                if wants_distinct:
                    scope_proven = False
                    scope_reason = 'distinct_granularity_uses_count_star_unproven'

            # 2) Layer 3: base breakdown + independent entity/negation/expected count
            stats = compute_independent_stats(
                state.conn,
                table_or_sql=from_part,
                entity_col=agg_col if agg_kind == 'count_distinct' else None,
                filter_col=filter_col,
                excluded_values=excluded_vals,
                where_clause=base_where,
                scope_proven=scope_proven,
            )

            expected_scalar = clean_agg_value
            if filter_col and where_part:
                fc = _quote_ident(filter_col)
                unk_sql = (
                    f"({fc} IS NULL OR TRIM(CAST({fc} AS VARCHAR)) = '' "
                    f"OR LOWER(TRIM(CAST({fc} AS VARCHAR))) IN ('unknown', 'null', 'none', 'nan'))"
                )
                admitted_unk = state.conn.execute(
                    f'SELECT COUNT(*) FROM {from_part} WHERE ({where_part}) AND ({unk_sql})'
                ).fetchone()
                admitted_unk_n = int(admitted_unk[0] or 0) if admitted_unk else 0
                stats['unknown_values_in_output'] = admitted_unk_n
                stats['negation_uses_coalesce'] = neg_uses_coalesce
                allow_unk = bool(contract is not None and any(nf.allow_unknown is True for nf in contract.negation_filters))
                explicit_excl_nulls = bool(contract is not None and contract.keep_nulls is False)
                unk_total = int((stats.get('negation_breakdown') or {}).get('unknown_count', 0) or 0)
                if neg_uses_coalesce and not allow_unk:
                    scope_proven = False
                    stats['scope_proven'] = False
                    scope_reason = 'negation_coalesce_null_leakage'
                elif unk_total > 0 and admitted_unk_n == 0 and allow_unk:
                    scope_proven = False
                    stats['scope_proven'] = False
                    scope_reason = 'unknown_rows_excluded_despite_allow_unknown'
                elif unk_total > 0 and admitted_unk_n == 0 and not allow_unk and not explicit_excl_nulls:
                    scope_proven = False
                    stats['scope_proven'] = False
                    scope_reason = 'negation_null_handling_unconfirmed'
                if agg_kind == 'count_all' and isinstance(stats.get('negation_breakdown'), dict) and not allow_unk:
                    expected_scalar = int(stats['negation_breakdown']['known_matching'])

            stats['expected_scalar_count'] = expected_scalar
            if agg_kind == 'count_distinct' and clean_agg_value is not None:
                stats['detail_row_count'] = int(clean_agg_value)
            elif expected_scalar is not None and filter_col:
                stats['detail_row_count'] = int(expected_scalar)

            stats['agg_kind'] = agg_kind
            stats['agg_col'] = agg_col
            stats['pure_agg'] = sel_info['pure_agg']
            stats['arithmetic_tamper'] = sel_info['arithmetic_tamper']
            stats['sql_executed_value'] = sql_executed_value
            stats['clean_agg_value'] = clean_agg_value
            stats['scope_reason'] = scope_reason

            # Ranking boundary tie check when contract specifies top_n and query has ORDER BY
            if contract is not None and contract.top_n is not None and not has_join:
                ob_m = re.search(r'\bORDER\s+BY\s+([^\s,;]+(?:\s+(?:ASC|DESC))?)', norm_sql, re.I)
                if ob_m:
                    order_expr = ob_m.group(1)
                    order_col = re.split(r'\s+', order_expr.strip())[0]
                    top_rows = state.conn.execute(
                        f'SELECT {order_col} FROM {from_part}{where_sql} ORDER BY {order_expr} LIMIT {int(contract.top_n) + 1}'
                    ).fetchall()
                    if len(top_rows) > contract.top_n:
                        stats['boundary_tie'] = (top_rows[contract.top_n - 1][0] == top_rows[contract.top_n][0])
                    else:
                        stats['boundary_tie'] = False
        except Exception as exc:  # noqa: BLE001
            return {
                'scope_proven': False,
                'query_consistency': 'unknown',
                'reason': f'duckdb_stats_error:{type(exc).__name__}:{exc}',
            }

    stats['sql_checked'] = norm_sql
    return stats


def _read_raw_csv(pred_path: Path) -> tuple[list[str], list[list[str]]]:
    with pred_path.open(encoding='utf-8-sig', newline='') as handle:
        reader = csv.reader(handle, strict=True)
        header = next(reader)
        rows = list(reader)
    return header, rows


_POLLUTED_COMMA_NUM_RE = re.compile(
    r'^[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?(?:\s*(?:元|美元|港元|RMB|USD|CNY))?$'
)
_POLLUTED_UNIT_NUM_RE = re.compile(
    r'^[+-]?\d+(?:\.\d+)?\s*(?:元|美元|港元|RMB|USD|CNY)$'
)
_PLAIN_NUM_RE = re.compile(r'^[+-]?\d+(?:\.\d+)?$')


def _detect_numeric_format_pollution(
    header: list[str],
    rows: list[list[str]],
) -> list[dict[str, Any]]:
    """Detect numeric columns polluted with thousands commas or trailing currency units."""
    if not rows or not header:
        return []
    findings: list[dict[str, Any]] = []
    for idx, col in enumerate(header):
        vals = [str(r[idx]).strip() for r in rows if idx < len(r) and str(r[idx]).strip()]
        if not vals:
            continue
        polluted = [
            v for v in vals
            if _POLLUTED_COMMA_NUM_RE.match(v) or _POLLUTED_UNIT_NUM_RE.match(v)
        ]
        if not polluted:
            continue
        numeric_like = len(polluted) + sum(1 for v in vals if _PLAIN_NUM_RE.match(v))
        if numeric_like == len(vals):
            findings.append({
                'column': col,
                'polluted_count': len(polluted),
                'total_non_empty': len(vals),
                'samples': polluted[:3],
            })
    return findings


def validate_prediction(
    pred_path: Path,
    contract: OutputContract | None = None,
    *,
    independent_stats: dict[str, Any] | None = None,
    source_info: dict[str, Any] | None = None,
    extra_checks: list[ValidationCheck | dict[str, Any]] | None = None,
    task_id: str = '',
    enabled_features: set[str] | None = None,
) -> dict[str, Any]:
    """Run structural and feature-gated independent semantic validation on a prediction.csv."""
    checks: list[ValidationCheck] = []
    pred_path = Path(pred_path)
    gate_all = enabled_features is None
    proj_on = gate_all or ('projection' in enabled_features)
    logic_on = gate_all or ('logic' in enabled_features)

    # 1. Structure & file integrity check (always runs)
    if not pred_path.is_file():
        checks.append(ValidationCheck(
            rule_id='csv_exists', status='fail', severity='hard',
            expected='existing valid csv', observed='missing',
            message='prediction.csv 不存在',
        ))
        return _build_report(
            task_id or (contract.task_id if contract else ''), pred_path, None, checks,
            contract, source_info, enabled_features=enabled_features,
        )

    sha = file_digest(pred_path)
    if not valid_csv(pred_path):
        checks.append(ValidationCheck(
            rule_id='csv_valid', status='fail', severity='hard',
            expected='valid utf-8 csv with consistent columns', observed='invalid',
            message='prediction.csv 结构无效或无法解析',
        ))
        return _build_report(
            task_id or (contract.task_id if contract else ''), pred_path, sha, checks,
            contract, source_info, enabled_features=enabled_features,
        )

    header, rows = _read_raw_csv(pred_path)
    n_rows, n_cols = len(rows), len(header)
    checks.append(ValidationCheck(
        rule_id='csv_valid', status='pass', severity='hard',
        expected='valid csv', observed={'rows': n_rows, 'cols': n_cols, 'columns': header},
        message='CSV 结构有效',
    ))

    stats = independent_stats or {}
    scope_proven = bool(stats.get('scope_proven', False))

    if contract is None:
        if proj_on or logic_on:
            checks.append(ValidationCheck(
                rule_id='contract_available', status='unknown', severity='soft',
                message='未提供结构化输出契约，仅完成 CSV 结构检验',
            ))
    else:
        # 2. Target column projection check (gated by `projection`)
        if proj_on:
            target_reqs = [c for c in contract.target_columns if c.role in ('target', '')]
            if target_reqs and contract.auxiliary_allowed is False:
                if n_cols > len(target_reqs):
                    checks.append(ValidationCheck(
                        rule_id='target_column_projection', status='fail', severity='hard',
                        expected=f'{len(target_reqs)} target columns: {[c.name for c in target_reqs]}',
                        observed=header,
                        evidence=contract.evidence_snippets,
                        message=f'预测包含多余列: 期望 {len(target_reqs)} 列，实际 {n_cols} 列 ({header})',
                    ))
                elif n_cols < len(target_reqs):
                    checks.append(ValidationCheck(
                        rule_id='target_column_projection', status='fail', severity='hard',
                        expected=f'{len(target_reqs)} target columns',
                        observed=header,
                        evidence=contract.evidence_snippets,
                        message=f'预测缺列: 期望 {len(target_reqs)} 列，实际 {n_cols} 列 ({header})',
                    ))
                else:
                    checks.append(ValidationCheck(
                        rule_id='target_column_projection', status='pass', severity='hard',
                        expected=len(target_reqs), observed=n_cols,
                        message='输出列数与显式目标列一致',
                    ))

            polluted_cols = [] if contract and contract.preserve_number_format else _detect_numeric_format_pollution(header, rows)
            if polluted_cols:
                checks.append(ValidationCheck(
                    rule_id='numeric_format_pollution', status='fail', severity='hard',
                    expected='plain numeric values without thousands commas or trailing currency units',
                    observed=polluted_cols,
                    message=(
                        f"数值列存在千分位逗号或货币单位后缀污染 ({polluted_cols[0]['column']}: "
                        f"{polluted_cols[0]['samples']})，应清洗为纯数字后输出"
                    ),
                ))

        # 3..6 Independent logic checks (strictly gated by `logic`)
        if logic_on:
            # Record SQL execution vs prediction consistency separately from intent/scope alignment
            if stats and 'sql_executed_value' in stats and stats['sql_executed_value'] is not None:
                if stats.get('arithmetic_tamper'):
                    checks.append(ValidationCheck(
                        rule_id='query_output_consistency', status='fail', severity='soft',
                        expected=stats.get('clean_agg_value'), observed=stats.get('sql_executed_value'),
                        message='SQL SELECT 包含对聚合值的算术偏移，非纯粹统计表达式',
                    ))
                elif contract is not None and contract.answer_type == 'scalar_count' and n_rows == 1 and n_cols == 1:
                    try:
                        obs_num = float(rows[0][0].strip())
                        sql_num = float(stats['sql_executed_value'])
                        if abs(obs_num - sql_num) < 1e-9:
                            checks.append(ValidationCheck(
                                rule_id='query_output_consistency', status='pass', severity='soft',
                                expected=stats['sql_executed_value'], observed=rows[0][0].strip(),
                                message='已执行 SQL 结果与输出文件一致（不代表筛选范围已匹配题意）',
                            ))
                        else:
                            checks.append(ValidationCheck(
                                rule_id='query_output_consistency', status='fail', severity='hard',
                                expected=stats['sql_executed_value'], observed=rows[0][0].strip(),
                                message=f'输出值 ({rows[0][0].strip()}) 与已执行 SQL 结果 ({stats["sql_executed_value"]}) 不一致',
                            ))
                    except (ValueError, TypeError):
                        pass

            if contract.answer_type == 'scalar_count' and not contract.preserve_number_format:
                if n_rows != 1 or n_cols != 1:
                    checks.append(ValidationCheck(
                        rule_id='scalar_count_shape', status='fail', severity='hard',
                        expected='1 row x 1 col scalar count',
                        observed={'rows': n_rows, 'cols': n_cols},
                        evidence=contract.evidence_snippets,
                        message='计数题应输出单值标量(1行1列)，当前输出明细或多余列（疑似漏聚合）',
                    ))
                else:
                    raw_val = rows[0][0].strip()
                    try:
                        num_val = float(raw_val)
                    except ValueError:
                        num_val = None
                    expected_raw = stats.get('expected_scalar_count') if stats.get('expected_scalar_count') is not None else stats.get('detail_row_count')
                    if num_val is None or num_val < 0 or (not num_val.is_integer()):
                        checks.append(ValidationCheck(
                            rule_id='scalar_count_value', status='fail', severity='hard',
                            expected='non-negative integer count', observed=raw_val,
                            message=f'计数结果非合法非负整数: {raw_val!r}',
                        ))
                    elif scope_proven and expected_raw is not None:
                        expected_cnt = int(expected_raw)
                        if int(num_val) != expected_cnt:
                            checks.append(ValidationCheck(
                                rule_id='scalar_count_recompute', status='fail', severity='hard',
                                expected=expected_cnt, observed=int(num_val),
                                message=f'独立明细计数={expected_cnt}，与输出计数值 {int(num_val)} 不一致',
                            ))
                        else:
                            checks.append(ValidationCheck(
                                rule_id='scalar_count_recompute', status='pass', severity='hard',
                                expected=expected_cnt, observed=int(num_val),
                                message='计数与独立核验范围统计一致（含去重/复合筛选/空集=0场景）',
                            ))
                    else:
                        reason_hint = stats.get('scope_reason') or stats.get('reason') or 'scope_unproven'
                        checks.append(ValidationCheck(
                            rule_id='scalar_count_recompute', status='unknown', severity='soft',
                            observed=int(num_val),
                            message=f'查询范围与实际题意尚未独立证明 ({reason_hint})，标量计数语义保留 unknown',
                        ))

            if contract.answer_type == 'entity_list' or contract.allow_duplicates is False:
                row_tuples = [tuple(r) for r in rows]
                n_unique = len(set(row_tuples))
                if contract.granularity != 'group' and contract.allow_duplicates is False and n_rows > n_unique:
                    checks.append(ValidationCheck(
                        rule_id='entity_deduplication', status='fail', severity='hard',
                        expected=f'unique rows ({n_unique})', observed=n_rows,
                        evidence=contract.evidence_snippets,
                        message=f'要求不重复/实体名单，但输出 {n_rows} 行中仅 {n_unique} 条唯一记录',
                    ))
                elif scope_proven and 'record_count' in stats:
                    rec_cnt = int(stats['record_count'])
                    if n_unique > rec_cnt:
                        checks.append(ValidationCheck(
                            rule_id='entity_record_upper_bound', status='fail', severity='hard',
                            expected=f'<= {rec_cnt}', observed=n_unique,
                            message=f'去重实体数 {n_unique} 超过同范围记录上界 {rec_cnt}',
                        ))
                    else:
                        checks.append(ValidationCheck(
                            rule_id='entity_record_upper_bound', status='pass', severity='hard',
                            expected=f'<= {rec_cnt}', observed=n_unique,
                            message='实体数满足同范围记录数上界且无重复行',
                        ))
                else:
                    checks.append(ValidationCheck(
                        rule_id='entity_deduplication', status='pass' if n_rows == n_unique else 'unknown',
                        severity='soft',
                        observed={'rows': n_rows, 'unique': n_unique},
                        message='行级去重已满足' if n_rows == n_unique else '粒度/范围未完全证明',
                    ))
            elif contract.allow_duplicates is True or contract.granularity == 'record':
                checks.append(ValidationCheck(
                    rule_id='record_duplicates_preserved', status='pass', severity='soft',
                    observed={'rows': n_rows},
                    message='记录级输出允许重复值，未对合法重复报错',
                ))

            if contract.negation_filters:
                allow_unk = any(nf.allow_unknown is True for nf in contract.negation_filters)
                neg_stats = stats.get('negation_breakdown') if isinstance(stats, dict) else None
                unk_in_out = stats.get('unknown_values_in_output')
                unk_total = int(neg_stats.get('unknown_count', 0) or 0) if isinstance(neg_stats, dict) else 0
                if allow_unk:
                    checks.append(ValidationCheck(
                        rule_id='negation_unknown_leakage', status='pass', severity='soft',
                        message='题意显式允许包含未知值',
                    ))
                elif unk_in_out is not None and int(unk_in_out) > 0:
                    checks.append(ValidationCheck(
                        rule_id='negation_unknown_leakage', status='fail', severity='hard',
                        expected=0, observed=int(unk_in_out),
                        evidence=neg_stats,
                        message=f'否定筛选结果混入 {int(unk_in_out)} 条未知/空值记录',
                    ))
                elif isinstance(neg_stats, dict) and unk_in_out == 0 and unk_total > 0 and contract.keep_nulls is not False:
                    checks.append(ValidationCheck(
                        rule_id='negation_unknown_leakage', status='unknown', severity='soft',
                        expected='explicit null handling policy', observed={'unknown_count_in_scope': unk_total, 'admitted': 0},
                        evidence=neg_stats,
                        message=f'数据存在 {unk_total} 条空值/未知记录，题面未明确是否排除未知值，保留 unknown',
                    ))
                elif scope_proven and isinstance(neg_stats, dict) and unk_in_out == 0:
                    checks.append(ValidationCheck(
                        rule_id='negation_unknown_leakage', status='pass', severity='hard',
                        expected=0, observed=0, evidence=neg_stats,
                        message='否定筛选仅保留显式已知满足条件的记录',
                    ))
                else:
                    checks.append(ValidationCheck(
                        rule_id='negation_unknown_leakage', status='unknown', severity='soft',
                        evidence=neg_stats,
                        message='未获得否定条件输出与未知值的等价对照，保留 unknown',
                    ))

            if contract.answer_type != 'scalar_count' and not scope_proven and stats:
                reason_hint = stats.get('scope_reason') or stats.get('reason') or 'scope_unproven'
                checks.append(ValidationCheck(
                    rule_id='query_scope_corroboration', status='unknown', severity='soft',
                    observed=reason_hint,
                    message=f'查询筛选范围与题意尚未独立证明 ({reason_hint})，保留 unknown',
                ))

            if contract.top_n is not None:
                if n_rows > contract.top_n:
                    if contract.keep_ties is False:
                        checks.append(ValidationCheck(
                            rule_id='ranking_top_n_bound', status='fail', severity='hard',
                            expected=f'<= {contract.top_n}', observed=n_rows,
                            message=f'严格 Top-{contract.top_n} 不允许超出行数，当前输出 {n_rows} 行',
                        ))
                    elif scope_proven and stats.get('boundary_tie') is True:
                        checks.append(ValidationCheck(
                            rule_id='ranking_top_n_ties', status='pass', severity='hard',
                            expected=f'>= {contract.top_n} with boundary ties', observed=n_rows,
                            message=f'Top-{contract.top_n} 含边界并列，输出 {n_rows} 行合法',
                        ))
                    else:
                        checks.append(ValidationCheck(
                            rule_id='ranking_top_n_ties', status='unknown', severity='soft',
                            expected=contract.top_n, observed=n_rows,
                            message=f'Top-{contract.top_n} 输出 {n_rows} 行；未证明是否为边界并列，保留 unknown',
                        ))
                else:
                    checks.append(ValidationCheck(
                        rule_id='ranking_top_n_bound', status='pass', severity='hard',
                        expected=f'<= {contract.top_n}', observed=n_rows,
                        message=f'行数 {n_rows} 满足 Top-{contract.top_n} 上界',
                    ))

    for ec in (extra_checks or []):
        if isinstance(ec, ValidationCheck):
            checks.append(ec)
        elif isinstance(ec, dict):
            checks.append(ValidationCheck(**ec))

    return _build_report(
        task_id or (contract.task_id if contract else ''), pred_path, sha, checks,
        contract, source_info, enabled_features=enabled_features,
    )


def _build_report(
    task_id: str,
    pred_path: Path,
    prediction_sha256: str | None,
    checks: list[ValidationCheck],
    contract: OutputContract | None,
    source_info: dict[str, Any] | None,
    *,
    enabled_features: set[str] | None = None,
) -> dict[str, Any]:
    hard_fails = [c for c in checks if c.status == 'fail' and c.severity == 'hard']
    soft_fails = [c for c in checks if c.status == 'fail' and c.severity != 'hard']
    unknowns = [c for c in checks if c.status == 'unknown']
    semantic_passes = [
        c for c in checks
        if c.status == 'pass' and c.rule_id not in ('csv_exists', 'csv_valid', 'query_output_consistency')
    ]

    if hard_fails:
        overall = 'fail'
    elif semantic_passes and not unknowns and not soft_fails:
        overall = 'pass'
    else:
        overall = 'unknown'

    return {
        'schema_version': VALIDATION_SCHEMA_VERSION,
        'task_id': task_id,
        'status': overall,
        'enabled_features': sorted(enabled_features) if enabled_features is not None else None,
        'csv_valid': any(c.rule_id == 'csv_valid' and c.status == 'pass' for c in checks),
        'unresolved': bool(hard_fails),
        'prediction_path': str(pred_path),
        'prediction_sha256': prediction_sha256,
        'source_info': source_info or {},
        'contract_revision': contract.revision if contract else None,
        'hard_fail_count': len(hard_fails),
        'unknown_count': len(unknowns),
        'checks': [c.to_dict() for c in checks],
        'validated_at': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
    }


def write_validation_report(path: Path, report: dict[str, Any]) -> Path:
    """Atomically write predictions/<task>/validation.json."""
    atomic_json(path, report)
    return path
