"""Candidate field profiling, entity-key binding, and display column disambiguation (S2-01)."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from tools_v2.artifact_cache import atomic_json
from tools_v2.datasource_runtime import DatasourceState, _quote, build_datasource_state

FIELD_EVIDENCE_SCHEMA_VERSION = 1

_NUMERIC_TOKENS = ('INT', 'DECIMAL', 'NUMERIC', 'DOUBLE', 'FLOAT', 'REAL', 'HUGEINT', 'BIGINT')
_DATE_TOKENS = ('DATE', 'TIME', 'TIMESTAMP')


def _infer_column_role(col_name: str, dtype: str, distinct_count: int, total_rows: int) -> str:
    low = col_name.strip().lower()
    up_type = (dtype or '').upper()
    if any(tok in up_type for tok in _DATE_TOKENS) or re.search(r'(?:^|_)(?:date|time|dt|year|month|日期|时间|年份)$', low):
        return 'date'
    if re.search(r'(?:^|_)(?:record_id|entity_id|company_id|fund_id|innercode|secucode|companycode|id|key)$|主键|编号$', low):
        if 'code' in low or '代码' in low or 'secu' in low:
            return 'code' if 'secucode' in low or 'stockcode' in low or 'fundcode' in low else 'entity_key'
        return 'entity_key'
    if re.search(r'trading.*abbr|secu.*abbr|ticker.*abbr|交易简称|证券简称', low):
        return 'trading_abbr'
    if re.search(r'full.*name|company.*name|chi.*name(?!.*abbr)|全称', low):
        return 'full_name'
    if re.search(r'abbr|short.*name|简称', low):
        return 'short_name'
    if re.search(r'code|ticker|symbol|代码', low):
        return 'code'
    if re.search(r'unit|currency|单位|币种', low):
        return 'unit_hint'
    if any(tok in up_type for tok in _NUMERIC_TOKENS):
        return 'metric'
    if re.search(r'name|title|名称|姓名', low):
        return 'full_name'
    if re.search(r'简介|说明|备注|描述|摘要|详情|内容|背景|intro|desc|remark|summary|profile|comment|note|detail|bio', low):
        return 'text'
    if total_rows > 0 and distinct_count == total_rows and not any(tok in up_type for tok in _NUMERIC_TOKENS):
        return 'entity_key'
    return 'text'


def profile_candidate_fields(state: DatasourceState) -> dict[str, Any]:
    """Profile all columns in deterministic table/column-name order (column-permutation invariant)."""
    tables_out: list[dict[str, Any]] = []
    # Sort tables deterministically by canonical name
    for tbl in sorted(state.tables, key=lambda t: t.canonical):
        qtbl = _quote(tbl.canonical)
        with state._conn_lock:
            desc = state.conn.execute(f'DESCRIBE {qtbl}').fetchall()
        # Sort columns alphabetically so column permutation never changes output order or tie-breaking
        col_defs = sorted([(str(r[0]), str(r[1])) for r in desc], key=lambda item: item[0])
        if not col_defs:
            continue

        exprs = ['COUNT(*) AS _total']
        for idx, (cname, _) in enumerate(col_defs):
            qc = _quote(cname)
            exprs.append(f'COUNT({qc}) AS "c{idx}__nn"')
            exprs.append(f'COUNT(DISTINCT {qc}) AS "c{idx}__nd"')
        with state._conn_lock:
            agg_row = state.conn.execute(f'SELECT {", ".join(exprs)} FROM {qtbl}').fetchone()
        total_rows = int(agg_row[0] or 0) if agg_row else 0

        col_profiles: list[dict[str, Any]] = []
        for idx, (cname, dtype) in enumerate(col_defs):
            nn = int(agg_row[1 + idx * 2] or 0)
            nd = int(agg_row[2 + idx * 2] or 0)
            qc = _quote(cname)
            with state._conn_lock:
                sample_rows = state.conn.execute(
                    f'SELECT DISTINCT CAST({qc} AS VARCHAR) FROM {qtbl} WHERE {qc} IS NOT NULL ORDER BY 1 LIMIT 3'
                ).fetchall()
            samples = [str(r[0]) for r in sample_rows]
            role = _infer_column_role(cname, dtype, nd, total_rows)
            col_profiles.append({
                'table': tbl.canonical,
                'column': cname,
                'dtype': dtype,
                'total_rows': total_rows,
                'non_null_count': nn,
                'non_null_rate': (nn / total_rows) if total_rows else 0.0,
                'distinct_count': nd,
                'role': role,
                'samples': samples,
            })
        tables_out.append({
            'table': tbl.canonical,
            'source_type': tbl.source_type,
            'total_rows': total_rows,
            'columns': col_profiles,
        })
    return {'tables': tables_out}


def compute_join_coverage(
    state: DatasourceState,
    left_table: str,
    left_col: str,
    right_table: str,
    right_col: str,
) -> dict[str, Any]:
    """Compute left/right key coverage and whether join causes 1-to-many or many-to-many row expansion."""
    ql, qrc = _quote(left_table), _quote(right_table)
    qlc, qrc_col = _quote(left_col), _quote(right_col)
    sql = f"""
    SELECT
        (SELECT COUNT(*) FROM {ql}) AS left_rows,
        (SELECT COUNT(DISTINCT {qlc}) FROM {ql} WHERE {qlc} IS NOT NULL) AS left_distinct,
        (SELECT COUNT(*) FROM {qrc}) AS right_rows,
        (SELECT COUNT(DISTINCT {qrc_col}) FROM {qrc} WHERE {qrc_col} IS NOT NULL) AS right_distinct,
        (SELECT COUNT(*) FROM {ql} l INNER JOIN {qrc} r ON CAST(l.{qlc} AS VARCHAR) = CAST(r.{qrc_col} AS VARCHAR)) AS joined_rows,
        (SELECT COUNT(DISTINCT CAST(l.{qlc} AS VARCHAR)) FROM {ql} l INNER JOIN {qrc} r ON CAST(l.{qlc} AS VARCHAR) = CAST(r.{qrc_col} AS VARCHAR)) AS matched_keys
    """
    with state._conn_lock:
        row = state.conn.execute(sql).fetchone()
    l_rows, l_dist, r_rows, r_dist, j_rows, m_keys = [int(x or 0) for x in row]
    return {
        'left': f'{left_table}.{left_col}',
        'right': f'{right_table}.{right_col}',
        'left_rows': l_rows,
        'left_distinct': l_dist,
        'right_rows': r_rows,
        'right_distinct': r_dist,
        'joined_rows': j_rows,
        'matched_keys': m_keys,
        'left_key_coverage': (m_keys / l_dist) if l_dist else 0.0,
        'right_key_coverage': (m_keys / r_dist) if r_dist else 0.0,
        'causes_row_expansion': j_rows > l_rows or j_rows > r_rows,
    }


def _norm_ident(name: str) -> str:
    return re.sub(r'[\s_]+', '', str(name).strip().lower())


_GENERIC_COLUMN_WORDS = frozenset({
    'name', 'code', 'id', 'key', 'title', 'type', 'date', 'time', 'value',
    'count', 'status', 'text', 'note', 'label', 'rank', 'year', 'month',
})


def _is_explicit_column_mention(col_name: str, text: str) -> bool:
    """Require quoted/backticked match for generic words and whole-word match for ASCII identifiers."""
    c = (col_name or '').strip()
    if not c or not text:
        return False
    if c.lower() in _GENERIC_COLUMN_WORDS:
        return bool(re.search(rf'(?:[`"\']){re.escape(c)}(?:[`"\'])', text, re.I))
    if c.isascii():
        return bool(re.search(rf'(?<![A-Za-z0-9_]){re.escape(c)}(?![A-Za-z0-9_])', text, re.I))
    return len(c) >= 2 and (c in text)


def disambiguate_entity_and_display_fields(
    state: DatasourceState,
    *,
    question: str,
    knowledge: str = '',
    table_name: str | None = None,
    relevant_tables: set[str] | list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Select entity key and display field purely from question/knowledge/profile evidence (column-order invariant)."""
    prof = profile_candidate_fields(state)
    rel_norm = {
        re.sub(r'^df_', '', str(rt).strip()).lower()
        for rt in (relevant_tables or ())
        if str(rt).strip()
    }
    all_cols: list[dict[str, Any]] = []
    for t in prof['tables']:
        if table_name and t['table'] != table_name:
            continue
        if rel_norm and re.sub(r'^df_', '', t['table'].strip()).lower() not in rel_norm:
            continue
        all_cols.extend(t['columns'])
    if not all_cols and rel_norm:
        for t in prof['tables']:
            if table_name and t['table'] != table_name:
                continue
            all_cols.extend(t['columns'])

    # Sort deterministically regardless of source schema order
    all_cols.sort(key=lambda c: (c['table'], c['column']))
    text = f'{question}\n{knowledge}'.strip()
    q_low = (question or '').lower()

    # 1. Identify entity keys
    key_candidates = [c for c in all_cols if c['role'] in ('entity_key', 'code')]
    key_candidates.sort(key=lambda c: (
        0 if c['role'] == 'entity_key' else 1,
        -c['non_null_rate'],
        -c['distinct_count'],
        c['table'],
        c['column'],
    ))
    selected_entity_key = key_candidates[0] if key_candidates else None

    # 2. Determine requested display field role strictly from question + knowledge (NO global abbr bias)
    display_roles = ('full_name', 'short_name', 'trading_abbr', 'code')
    display_candidates = [c for c in all_cols if c['role'] in display_roles]

    desired_role: str | None = None
    evidence_reason = ''
    trading_request = r'交易简称|证券简称|trading\s*abbr|secu\s*abbr'
    if re.search(trading_request, text, re.I):
        desired_role = 'trading_abbr'
        evidence_reason = '题意或 knowledge 明确要求交易/证券简称'
    elif re.search(r'(?<!交易)(?<!证券)简称|short\s*name|abbreviation', q_low, re.I):
        # If both short_name and trading_abbr exist and question only says "简称", check knowledge for explicit column mention
        explicit_hits = [c for c in display_candidates if _is_explicit_column_mention(c['column'], text)]
        if len(explicit_hits) == 1:
            desired_role = explicit_hits[0]['role']
            evidence_reason = f'文本明确提及字段名 {explicit_hits[0]["column"]}'
        elif any(c['role'] == 'short_name' for c in display_candidates) and not any(c['role'] == 'trading_abbr' for c in display_candidates):
            desired_role = 'short_name'
            evidence_reason = '要求简称且仅存在 short_name 候选'
        elif any(c['role'] == 'trading_abbr' for c in display_candidates) and not any(c['role'] == 'short_name' for c in display_candidates):
            desired_role = 'trading_abbr'
            evidence_reason = '要求简称且仅存在 trading_abbr 候选'
        else:
            desired_role = None
            evidence_reason = '同时存在多种简称候选且缺少明确字段指定'
    elif re.search(r'全称|full\s*name|complete\s*name', q_low, re.I):
        desired_role = 'full_name'
        evidence_reason = '题意要求全称'
    elif re.search(r'代码|ticker|symbol|\bcode\b', q_low, re.I):
        desired_role = 'code'
        evidence_reason = '题意要求代码/编码'
    else:
        # Check explicit column name mention in question/knowledge
        explicit_hits = [c for c in display_candidates if _is_explicit_column_mention(c['column'], text)]
        if len(explicit_hits) == 1:
            desired_role = explicit_hits[0]['role']
            evidence_reason = f'文本明确提及字段名 {explicit_hits[0]["column"]}'

    # Filter matching display candidates
    selected_display = None
    rejected: list[dict[str, str]] = []
    status = 'unknown'

    if desired_role is not None:
        matched = [c for c in display_candidates if c['role'] == desired_role]
        # Prefer explicit column name match if multiple share the same role
        explicit_in_role = [c for c in matched if _is_explicit_column_mention(c['column'], text)]
        if len(explicit_in_role) == 1:
            selected_display = explicit_in_role[0]
        elif len(matched) == 1:
            selected_display = matched[0]
        elif len(matched) > 1:
            # Disambiguate by highest non_null_rate if strictly unique winner, else unknown
            best_rate = max(c['non_null_rate'] for c in matched)
            top = [c for c in matched if abs(c['non_null_rate'] - best_rate) < 1e-9]
            if len(top) == 1:
                selected_display = top[0]
                evidence_reason += ' (按非空覆盖率唯一胜出)'
            else:
                status = 'unknown'
                evidence_reason = f'存在多个同角色 ({desired_role}) 候选，无法唯一消歧'

    if selected_display is not None:
        status = 'pass'
        for c in display_candidates:
            if c is selected_display:
                continue
            reason = (
                f'角色 {c["role"]} 与需求 {desired_role} 不符'
                if c['role'] != desired_role
                else '同角色中非空覆盖或显式匹配度较低'
            )
            rejected.append({'table': c['table'], 'column': c['column'], 'role': c['role'], 'reason': reason})
    else:
        for c in display_candidates:
            rejected.append({
                'table': c['table'],
                'column': c['column'],
                'role': c['role'],
                'reason': evidence_reason or '未能确定唯一展示字段',
            })

    # 3. Check entity-to-display row pairing (homonym /同名异人 or 1-to-many drift)
    pairing_check = {'status': 'unknown', 'homonym_count': 0, 'one_key_multi_display': 0}
    if selected_entity_key is not None and selected_display is not None and selected_entity_key['table'] == selected_display['table']:
        key_distinct = int(selected_entity_key.get('distinct_count') or 0)
        disp_distinct = int(selected_display.get('distinct_count') or 0)
        key_is_entity = selected_entity_key.get('role') == 'entity_key'
        check_one_to_many = key_is_entity or (key_distinct > 0 and disp_distinct >= key_distinct * 0.5)
        qt = _quote(selected_entity_key['table'])
        qk = _quote(selected_entity_key['column'])
        qd = _quote(selected_display['column'])
        with state._conn_lock:
            homonyms = state.conn.execute(
                f'SELECT COUNT(*) FROM (SELECT {qd} FROM {qt} WHERE {qd} IS NOT NULL GROUP BY {qd} HAVING COUNT(DISTINCT {qk}) > 1)'
            ).fetchone()[0]
            multi_disp = state.conn.execute(
                f'SELECT COUNT(*) FROM (SELECT {qk} FROM {qt} WHERE {qk} IS NOT NULL GROUP BY {qk} HAVING COUNT(DISTINCT {qd}) > 1)'
            ).fetchone()[0] if check_one_to_many else 0
        pairing_check = {
            'status': ('pass' if multi_disp == 0 else 'fail') if check_one_to_many else 'unknown',
            'homonym_count': int(homonyms or 0),
            'one_key_multi_display': int(multi_disp or 0),
            'note': '同名异人需保留 entity_key 区分' if homonyms else ('实体键与展示字段一一对应' if check_one_to_many else '多对多维度事实表跳过一对多硬校验'),
        }

    return {
        'schema_version': FIELD_EVIDENCE_SCHEMA_VERSION,
        'status': status,
        'selected_entity_key': selected_entity_key,
        'selected_display_field': selected_display,
        'explicit_display_request': bool(
            selected_display and (
                (desired_role == 'trading_abbr' and re.search(trading_request, q_low))
                or (desired_role == 'full_name' and re.search(r'全称|full\s*name|complete\s*name', q_low))
            )
        ),
        'rejected_candidates': rejected,
        'pairing_check': pairing_check,
        'reason': evidence_reason or '语义歧义无法消除，保留 unknown',
        'profiles': prof['tables'],
    }


def save_field_evidence(log_dir: Path, evidence: dict[str, Any], task_identity: str = '') -> Path:
    """Persist field disambiguation evidence into temp/logs/<task>/evidence.json."""
    ev_path = log_dir / 'evidence.json'
    existing: dict[str, Any] = {}
    if ev_path.is_file():
        try:
            import json
            existing = json.loads(ev_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            existing = {}
    existing.update({
        'schema_version': FIELD_EVIDENCE_SCHEMA_VERSION,
        'task_identity': task_identity,
        'updated_at': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
        'field_disambiguation': evidence,
    })
    atomic_json(ev_path, existing)
    return ev_path


def render_field_disambiguation_hint(field_ev: dict[str, Any]) -> str:
    """Render concise field disambiguation guidance for Solver agent_instruction (R2.1)."""
    if not field_ev:
        return ''
    sel_key = field_ev.get('selected_entity_key')
    sel_disp = field_ev.get('selected_display_field')
    rejected = field_ev.get('rejected_candidates') or []
    pairing = field_ev.get('pairing_check') or {}
    if (
        field_ev.get('status') != 'pass'
        and pairing.get('homonym_count', 0) == 0
        and pairing.get('status') != 'fail'
    ):
        return ''

    lines = ['\n\n## 字段消歧与实体绑定提示 (fields)']
    lines.append(f"- 消歧状态: {field_ev.get('status', 'unknown')} ({field_ev.get('reason', '')})")
    if sel_key:
        lines.append(
            f"- 推荐实体键: `{sel_key['table']}.{sel_key['column']}` "
            f"(role={sel_key['role']}, distinct={sel_key['distinct_count']}/{sel_key['total_rows']})"
        )
    if sel_disp:
        lines.append(
            f"- 推荐展示字段: `{sel_disp['table']}.{sel_disp['column']}` "
            f"(role={sel_disp['role']}, non_null_rate={sel_disp['non_null_rate']:.2f}, samples={sel_disp['samples']})"
        )
    elif field_ev.get('status') == 'unknown':
        lines.append('- 展示字段存在歧义 (unknown): 先在目标表内按同一实体键并排抽查名称、简称和代码，再根据题面与知识选择。不能仅凭非空率或列顺序确定展示口径。')
        candidates = [f"{item['table']}.{item['column']}" for item in rejected if item['role'] != 'code']
        if candidates:
            lines.append('- 待核实的名称候选: ' + '、'.join(candidates[:8]))
    if rejected and sel_disp:
        rej_str = '; '.join(f"{r['table']}.{r['column']}({r['reason']})" for r in rejected[:5])
        lines.append(f"- 已否决候选: {rej_str}")
    if pairing.get('homonym_count', 0) > 0:
        lines.append(f"- 注意同名异人: 检测到 {pairing['homonym_count']} 组同名不同实体，关联/去重时必须保留实体键。")
    if pairing.get('status') == 'fail':
        lines.append(f"- 警告行内错配风险: 同实体键对应多个展示值 ({pairing.get('one_key_multi_display', 0)} 组)。")
    return '\n'.join(lines) + '\n'


def check_prediction_field_pairing(
    field_ev: dict[str, Any],
    pred_path: Path | None = None,
    solver_code: str = '',
    *,
    answer_type: str = 'unknown',
) -> list[dict[str, Any]]:
    """Dynamically re-check candidate prediction & SQL against field disambiguation evidence (R2.1)."""
    checks: list[dict[str, Any]] = []
    if not field_ev:
        return checks

    pairing = field_ev.get('pairing_check') or {}
    if pairing.get('status') == 'fail':
        checks.append({
            'rule_id': 'entity_display_pairing',
            'status': 'fail',
            'severity': 'soft',
            'observed': pairing,
            'message': '源表存在同一实体键对应多个展示值（需核对是否行内错配）',
        })

    sel_disp = field_ev.get('selected_display_field')
    sel_key = field_ev.get('selected_entity_key')
    rejected = field_ev.get('rejected_candidates') or []
    status = field_ev.get('status', 'unknown')

    if status == 'pass' and sel_disp and pred_path is not None and pred_path.is_file():
        import csv
        try:
            with pred_path.open(encoding='utf-8-sig', newline='') as f:
                reader = csv.reader(f)
                header = next(reader, [])
                rows = list(reader)
        except (OSError, UnicodeError, csv.Error):
            header, rows = [], []

        disp_col = sel_disp['column']
        disp_norm = _norm_ident(disp_col)
        disp_role = str(sel_disp.get('role') or '')
        col_roles = {
            col.get('column'): str(col.get('role') or '')
            for tbl in (field_ev.get('profiles') or [])
            for col in (tbl.get('columns') or [])
            if col.get('column')
        }
        rej_cols = {
            r['column']
            for r in rejected
            if r.get('column')
            and r['column'] != disp_col
            and _norm_ident(r['column']) != disp_norm
            and (not disp_role or r.get('role') != disp_role)
        }
        # Check if prediction header or SQL used a rejected display column while omitting selected display column
        header_set = set(header)
        header_norms = {_norm_ident(h) for h in header_set}
        has_disp_match = (disp_col in header_set) or (disp_norm in header_norms) or bool(
            disp_role and any(col_roles.get(h) == disp_role for h in header_set)
        )
        used_rej_in_header = sorted(header_set & rej_cols)
        used_rej_in_sql = sorted(c for c in rej_cols if re.search(rf'\b{re.escape(c)}\b', solver_code or ''))
        if not has_disp_match and (used_rej_in_header or (used_rej_in_sql and not re.search(rf'\b{re.escape(disp_col)}\b', solver_code or ''))):
            profile_rates = {
                col.get('column'): float(col.get('non_null_rate', 0.0) or 0.0)
                for tbl in (field_ev.get('profiles') or [])
                for col in (tbl.get('columns') or [])
                if col.get('column')
            }
            sel_rate = float(sel_disp.get('non_null_rate', 0.0) or 0.0)
            used_cols = used_rej_in_header or used_rej_in_sql
            used_better_coverage = any(profile_rates.get(c, 0.0) > sel_rate + 1e-6 for c in used_cols)
            confirmed = field_ev.get('explicit_display_request') and used_rej_in_header and not used_better_coverage
            checks.append({
                'rule_id': 'field_selection_mismatch',
                'status': 'fail' if confirmed else 'unknown',
                'severity': 'hard' if confirmed else 'soft',
                'expected': disp_col,
                'observed': used_cols,
                'evidence': field_ev.get('reason', ''),
                'message': (
                    f'候选使用了覆盖率更高的字段 {used_cols}，保守降级为 unknown（避免用低非空字段 {disp_col} 误替换）'
                    if used_better_coverage
                    else f'候选输出或SQL使用了被否决字段 {used_cols}，而非需求字段 {disp_col}'
                ),
            })
        else:
            # Check in-row pairing inside the actual prediction.csv if both entity_key and disp_col appear
            if sel_key and sel_key['column'] in header_set and disp_col in header_set:
                k_idx = header.index(sel_key['column'])
                d_idx = header.index(disp_col)
                seen: dict[str, set[str]] = {}
                for row in rows:
                    if len(row) > max(k_idx, d_idx):
                        seen.setdefault(row[k_idx], set()).add(row[d_idx])
                bad_keys = [k for k, vals in seen.items() if len(vals) > 1]
                if bad_keys:
                    checks.append({
                        'rule_id': 'entity_display_pairing',
                        'status': 'fail',
                        'severity': 'hard',
                        'observed': {'mismatched_keys': bad_keys[:5]},
                        'message': f'预测结果中实体键 {sel_key["column"]} 与展示字段 {disp_col} 出现行内错配',
                    })
                    return checks
            checks.append({
                'rule_id': 'field_disambiguation_check',
                'status': 'pass',
                'severity': 'soft',
                'expected': disp_col,
                'observed': header,
                'message': f'展示字段 {disp_col} 与实体绑定验证通过',
            })
    elif status == 'unknown' and answer_type != 'scalar_count':
        checks.append({
            'rule_id': 'field_disambiguation_check',
            'status': 'unknown',
            'severity': 'soft',
            'message': field_ev.get('reason', '字段消歧存在未解决歧义，保留 unknown'),
        })

    return checks
