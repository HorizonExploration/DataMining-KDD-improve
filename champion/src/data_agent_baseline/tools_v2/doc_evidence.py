"""Document provenance lookup and key-metric conflict verification (S2-02, S2-03)."""
from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

from tools_v2.artifact_cache import file_digest

DOC_EVIDENCE_SCHEMA_VERSION = 1

_WINDOW_PATTERNS = [
    (re.compile(rf'(?<!\d){number}[-\s]*(?:年|years?)|(?<![一二三四五六七八九十]){word}年', re.I), f'{number}Y')
    for number, word in ((1, '一'), (3, '三'), (5, '五'), (10, '十'))
]
_PERIOD_PATTERNS = [
    (re.compile(r'年化|annualized', re.I), 'annualized'),
    (re.compile(r'累计|成立以来|cumulative', re.I), 'cumulative'),
]
_APPROVAL_PATTERNS = [
    (re.compile(r'初值|未经审计|preliminary|unaudited', re.I), 'preliminary'),
    (re.compile(r'核准值|已核准|经审计|approved|audited', re.I), 'approved'),
]
_UNIT_PATTERNS = [
    (re.compile(r'亿元|hundred\s+million\s+yuan', re.I), '1e8_CNY'),
    (re.compile(r'万元|ten\s+thousand\s+yuan', re.I), '1e4_CNY'),
    (re.compile(r'%|％|percent', re.I), 'percent'),
]
_MISSING_TEXT_RE = re.compile(r'(?:缺失|未披露|暂无|不适用|\bN/?A\b|--|—)', re.I)


def _split_clauses(line: str) -> list[str]:
    return [c.strip() for c in re.split(r'[。；;|\n]+', line) if c.strip()]


def _extract_tags(text: str) -> dict[str, set[str]]:
    windows = {tag for pat, tag in _WINDOW_PATTERNS if pat.search(text)}
    periods = {tag for pat, tag in _PERIOD_PATTERNS if pat.search(text)}
    approvals = {tag for pat, tag in _APPROVAL_PATTERNS if pat.search(text)}
    units = {tag for pat, tag in _UNIT_PATTERNS if pat.search(text)}
    return {'window': windows, 'period': periods, 'approval': approvals, 'unit': units}


def _numbers_in_text(text: str) -> list[str]:
    return re.findall(r'(?<![\d.−-])[−-]?\d+(?:\.\d+)?(?!\d|\.\d|\s*(?:年|years?\b))', text.replace('−', '-'), re.I)


def _narrow_snippet(doc_lines: list[str], line_no: int, *, column_name: str = '', expected_value: str = '',
                    metric_unit: str = '') -> tuple[int, str]:
    """Return 1-based line_no and narrowed clause/sentence around line_no."""
    if line_no < 1 or line_no > len(doc_lines):
        return line_no, ''
    raw_line = doc_lines[line_no - 1].strip()
    clauses = _split_clauses(raw_line)
    if not clauses:
        return line_no, raw_line
    # Prefer clause containing expected_value or column_name
    numeric = expected_value.rstrip('%％').strip()
    if re.fullmatch(r'-?\d+(?:\.\d+)?', numeric):
        number = Decimal(numeric)
        matches = [clause for clause in clauses if any(
            Decimal(token) == number for token in _numbers_in_text(clause)
        )]
        if len(matches) > 1:
            if expected_value.endswith(('%', '％')):
                matches = [clause for clause in matches if 'percent' in _extract_tags(clause)['unit']]
            elif metric_unit.endswith('_CNY'):
                matches = [clause for clause in matches if any(
                    unit.endswith('_CNY') for unit in _extract_tags(clause)['unit'])]
            if len(matches) != 1:
                return line_no, ''
        if matches:
            fragments = re.split(r'[，,](?!\d{3}\b)', matches[0])
            hits = [index for index, fragment in enumerate(fragments)
                    if any(Decimal(token) == number for token in _numbers_in_text(fragment))]
            if len(hits) == 1:
                start = hits[0]
                while start and not _extract_tags(fragments[start])['window']:
                    start -= 1
                return line_no, '，'.join(fragments[start:hits[0] + 1])
            return line_no, matches[0]
        missing = [clause for clause in clauses if _MISSING_TEXT_RE.search(clause)]
        return line_no, missing[0] if number == 0 and len(missing) == 1 else ''
    elif expected_value:
        for clause in clauses:
            if expected_value in clause:
                return line_no, clause
    for cl in clauses:
        if column_name and column_name.lower() in cl.lower():
            return line_no, cl
    return line_no, ''


def resolve_cell_provenance(
    doc_path: Path,
    provenance_payload: dict[str, Any],
    record_id: str,
    column_name: str,
    expected_value: str = '',
    *,
    source: tuple[str, list[str]] | None = None,
    metric_unit: str = '',
) -> dict[str, Any]:
    """Trace (record_id, column_name) back to doc line and narrowed clause."""
    if source is None and not doc_path.is_file():
        return {'status': 'unknown', 'degraded': True, 'reason': 'doc_file_missing'}

    prov_status = provenance_payload.get('provenance_status', 'available')
    prov_map = provenance_payload.get('provenance') or {}
    if prov_status != 'available' or not prov_map:
        return {'status': 'unknown', 'degraded': True, 'reason': prov_status or 'provenance_missing'}

    if source is None:
        raw = doc_path.read_bytes()
        source = hashlib.sha256(raw).hexdigest(), raw.decode('utf-8').splitlines()
    actual_sha, doc_lines = source
    recorded_sha = provenance_payload.get('doc_sha256', '')
    if recorded_sha and recorded_sha != actual_sha:
        return {
            'status': 'unknown',
            'degraded': True,
            'reason': 'doc_sha256_mismatch',
            'doc_sha256': actual_sha,
            'recorded_sha256': recorded_sha,
        }

    rec_prov = prov_map.get(str(record_id))
    if not isinstance(rec_prov, dict) or not rec_prov:
        return {'status': 'unknown', 'degraded': True, 'reason': f'record_id_not_in_provenance:{record_id}'}

    col_to_sec = provenance_payload.get('col_to_section') or {}
    sec_id = col_to_sec.get(column_name)
    raw_line_spec = None
    if sec_id is not None and str(sec_id) in rec_prov:
        raw_line_spec = rec_prov[str(sec_id)]
    elif sec_id is None and len(rec_prov) == 1:
        sec_id, raw_line_spec = next(iter(rec_prov.items()))
    else:
        return {'status': 'unknown', 'degraded': True, 'reason': 'unresolved_column_section'}

    if not raw_line_spec:
        return {'status': 'unknown', 'degraded': True, 'reason': 'missing_src_line'}

    m = re.search(r'\d+', str(raw_line_spec))
    if not m:
        return {'status': 'unknown', 'degraded': True, 'reason': f'unparseable_src_line:{raw_line_spec}'}
    line_no = int(m.group(0))
    resolved_line, snippet = _narrow_snippet(doc_lines, line_no, column_name=column_name, expected_value=expected_value,
                                             metric_unit=metric_unit)
    if not snippet:
        return {'status': 'unknown', 'degraded': True, 'reason': f'unresolved_snippet:{line_no}'}

    return {
        'status': 'pass',
        'degraded': False,
        'doc_name': doc_path.name,
        'doc_sha256': actual_sha,
        'record_id': str(record_id),
        'column': column_name,
        'section_id': str(sec_id),
        'line_no': resolved_line,
        'snippet': snippet,
        'snippet_sha256': hashlib.sha256(snippet.encode('utf-8')).hexdigest(),
    }


def verify_key_metrics_against_doc(
    records: list[dict[str, Any]],
    *,
    doc_path: Path,
    provenance_payload: dict[str, Any],
    key_columns: list[str],
    metric_spec: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Verify key extracted fields against source doc snippets without mutating inputs/cache (S2-03)."""
    conflicts: list[dict[str, Any]] = []
    verified: list[dict[str, Any]] = []
    unknowns: list[dict[str, Any]] = []
    specs = metric_spec or {}
    source = None
    if doc_path.is_file():
        raw = doc_path.read_bytes()
        source = hashlib.sha256(raw).hexdigest(), raw.decode('utf-8').splitlines()

    for row in records:
        rid = str(row.get('record_id', '') or '')
        if not rid:
            unknowns.append({'reason': 'row_missing_record_id', 'row': row})
            continue
        for col in key_columns:
            if col not in row:
                continue
            val = row[col]
            val_str = '' if val is None else str(val).strip()
            if not val_str:
                unknowns.append({'reason': 'missing_value', 'record_id': rid, 'column': col})
                continue
            col_spec = specs.get(col, {})
            loc = resolve_cell_provenance(
                doc_path, provenance_payload, rid, col, expected_value=val_str, source=source,
                metric_unit=col_spec.get('unit') or '',
            )
            if loc['status'] != 'pass':
                unknowns.append({
                    'rule_id': 'doc_provenance_unavailable',
                    'status': 'unknown',
                    'record_id': rid,
                    'column': col,
                    'reason': loc.get('reason', 'unknown'),
                })
                continue

            snippet = loc['snippet']
            tags = _extract_tags(snippet)
            window = col_spec.get('window')
            if window and len(tags['window']) != 1:
                unknowns.append({'reason': 'ambiguous_window', 'record_id': rid, 'column': col})
                continue

            # 1. Explicit missing declaration vs numeric 0
            if re.fullmatch(r'-?0(?:\.0+)?[%％]?', val_str) and _MISSING_TEXT_RE.search(snippet) and not re.search(r'(?:^|[^\d.])0(?:\.0+)?(?![\d.])', snippet):
                if window and window not in tags['window']:
                    unknowns.append({'reason': 'unrelated_missing_window', 'record_id': rid, 'column': col})
                    continue
                conflicts.append({
                    'rule_id': 'missing_coerced_to_zero',
                    'status': 'fail',
                    'severity': 'hard',
                    'record_id': rid,
                    'column': col,
                    'line_no': loc['line_no'],
                    'snippet': snippet,
                    'observed': val_str,
                    'expected': 'NULL / missing',
                    'local_recheck_request': {'action': 'recheck_local_evidence', 'record_id': rid, 'column': col, 'line_no': loc['line_no']},
                    'message': f'原文第 {loc["line_no"]} 行声明缺失/未披露，但抽取值为 {val_str}',
                })
                continue

            # 2. Time window mismatch (e.g. 5Y vs 10Y)
            exp_win = col_spec.get('window')
            if exp_win and tags['window'] and exp_win not in tags['window']:
                conflicts.append({
                    'rule_id': 'metric_window_mismatch',
                    'status': 'fail',
                    'severity': 'hard',
                    'record_id': rid,
                    'column': col,
                    'line_no': loc['line_no'],
                    'snippet': snippet,
                    'expected': exp_win,
                    'observed': sorted(tags['window']),
                    'local_recheck_request': {'action': 'recheck_local_evidence', 'record_id': rid, 'column': col, 'line_no': loc['line_no']},
                    'message': f'时间窗口错位: 期望 {exp_win}, 原文第 {loc["line_no"]} 行为 {sorted(tags["window"])}',
                })
                continue

            # 3. Cumulative vs annualized mismatch
            exp_per = col_spec.get('period')
            if exp_per and tags['period'] and exp_per not in tags['period']:
                conflicts.append({
                    'rule_id': 'metric_period_mismatch',
                    'status': 'fail',
                    'severity': 'hard',
                    'record_id': rid,
                    'column': col,
                    'line_no': loc['line_no'],
                    'snippet': snippet,
                    'expected': exp_per,
                    'observed': sorted(tags['period']),
                    'local_recheck_request': {'action': 'recheck_local_evidence', 'record_id': rid, 'column': col, 'line_no': loc['line_no']},
                    'message': f'统计口径错位: 期望 {exp_per}, 原文第 {loc["line_no"]} 行为 {sorted(tags["period"])}',
                })
                continue

            # 4. Preliminary vs approved value mismatch
            exp_app = col_spec.get('approval')
            if exp_app and tags['approval'] and exp_app not in tags['approval']:
                conflicts.append({
                    'rule_id': 'metric_approval_mismatch',
                    'status': 'fail',
                    'severity': 'hard',
                    'record_id': rid,
                    'column': col,
                    'line_no': loc['line_no'],
                    'snippet': snippet,
                    'expected': exp_app,
                    'observed': sorted(tags['approval']),
                    'local_recheck_request': {'action': 'recheck_local_evidence', 'record_id': rid, 'column': col, 'line_no': loc['line_no']},
                    'message': f'核准状态错位: 期望 {exp_app}, 原文第 {loc["line_no"]} 行为 {sorted(tags["approval"])}',
                })
                continue

            # 5. Unit mismatch
            exp_unit = col_spec.get('unit')
            if exp_unit and tags['unit'] and exp_unit not in tags['unit']:
                conflicts.append({
                    'rule_id': 'metric_unit_mismatch',
                    'status': 'fail',
                    'severity': 'hard',
                    'record_id': rid,
                    'column': col,
                    'line_no': loc['line_no'],
                    'snippet': snippet,
                    'expected': exp_unit,
                    'observed': sorted(tags['unit']),
                    'local_recheck_request': {'action': 'recheck_local_evidence', 'record_id': rid, 'column': col, 'line_no': loc['line_no']},
                    'message': f'单位不一致: 期望 {exp_unit}, 原文第 {loc["line_no"]} 行为 {sorted(tags["unit"])}',
                })
                continue

            # 6. Metric label mismatch (same number, different metric)
            exp_label = col_spec.get('metric_label')
            if exp_label and exp_label not in snippet:
                other_labels = col_spec.get('confusable_labels') or []
                hit_other = [lbl for lbl in other_labels if lbl in snippet]
                if hit_other:
                    conflicts.append({
                        'rule_id': 'metric_label_mismatch',
                        'status': 'fail',
                        'severity': 'hard',
                        'record_id': rid,
                        'column': col,
                        'line_no': loc['line_no'],
                        'snippet': snippet,
                        'expected': exp_label,
                        'observed': hit_other,
                        'local_recheck_request': {'action': 'recheck_local_evidence', 'record_id': rid, 'column': col, 'line_no': loc['line_no']},
                        'message': f'同数异指标错配: 期望指标 "{exp_label}", 原文第 {loc["line_no"]} 行为 {hit_other}',
                    })
                    continue

            verified.append({
                'record_id': rid,
                'column': col,
                'line_no': loc['line_no'],
                'snippet': snippet,
                'snippet_sha256': loc['snippet_sha256'],
                'status': 'pass',
            })

    if conflicts:
        overall = 'fail'
    elif verified and not unknowns:
        overall = 'pass'
    else:
        overall = 'unknown'

    return {
        'schema_version': DOC_EVIDENCE_SCHEMA_VERSION,
        'status': overall,
        'verified_count': len(verified),
        'conflict_count': len(conflicts),
        'unknown_count': len(unknowns),
        'verified': verified,
        'conflicts': conflicts,
        'unknowns': unknowns,
    }


def load_provenance_sidecar(sidecar_path: Path) -> dict[str, Any] | None:
    if not sidecar_path.is_file():
        return None
    try:
        return json.loads(sidecar_path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def infer_metric_spec_from_text(
    question: str,
    knowledge: str = '',
    columns: list[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Infer expected window, period, approval, and unit requirements from question & knowledge."""
    tags = _extract_tags(question)
    context = _extract_tags(knowledge)
    for key in tags:
        if not tags[key]:
            tags[key] = context[key]
    base_spec: dict[str, Any] = {}
    if len(tags['window']) == 1:
        base_spec['window'] = next(iter(tags['window']))
    if len(tags['period']) == 1:
        base_spec['period'] = next(iter(tags['period']))
    if len(tags['approval']) == 1:
        base_spec['approval'] = next(iter(tags['approval']))
    if len(tags['unit']) == 1:
        base_spec['unit'] = next(iter(tags['unit']))
    if not base_spec or not columns:
        return {}
    candidates = [col for col in columns if col != 'record_id' and not col.startswith('__')]
    if 'window' in base_spec:
        window = base_spec['window']
        named_windows = {}
        for col in candidates:
            label = re.sub(r'(one|three|five|ten)(?=years?)',
                           lambda match: {'one': '1', 'three': '3', 'five': '5', 'ten': '10'}[match[0]],
                           col.lower().replace('_', ''))
            windows = _extract_tags(label)['window']
            windows.update(num + 'Y' for num in re.findall(r'(?<!\d)(\d+)y(?:ears?|r)?(?![a-z])', col.lower()))
            if windows:
                named_windows[col] = windows
        if named_windows:
            candidates = [col for col in candidates if named_windows.get(col) == {window}]
        elif len(candidates) > 1:
            candidates = [col for col in candidates if col.lower() in question.lower()]
    if base_spec.get('period') == 'cumulative':
        candidates = [col for col in candidates if not re.search(r'年化|annualized|_ann\b', col, re.I)]
    if base_spec.get('approval') != 'preliminary' and not re.search(r'初步|初报|原始|\braw\b', question, re.I):
        candidates = [col for col in candidates if not (col.endswith('_raw') and col[:-4] + '_final' in candidates)]
    return {col: dict(base_spec) for col in candidates}


def _load_doc_table_rows(task_dir: Path, doc_stem: str, log_extract_dir: Path) -> tuple[list[str], list[dict[str, Any]]]:
    import sqlite3

    db_path = task_dir / 'context/db' / f'{doc_stem}.db'
    if db_path.is_file():
        try:
            with sqlite3.connect(str(db_path)) as conn:
                conn.row_factory = sqlite3.Row
                tbl_row = conn.execute("SELECT name FROM sqlite_master WHERE type='table' LIMIT 1").fetchone()
                if tbl_row:
                    tname = tbl_row[0]
                    rows = [dict(r) for r in conn.execute(f'SELECT * FROM "{tname}"').fetchall()]
                    cols = list(rows[0].keys()) if rows else []
                    return cols, rows
        except sqlite3.Error:
            pass

    res_path = log_extract_dir / f'{doc_stem}.result.json'
    if res_path.is_file():
        try:
            data = json.loads(res_path.read_text(encoding='utf-8'))
            return list(data.get('columns', [])), list(data.get('rows', []))
        except (OSError, ValueError):
            pass
    return [], []


def _read_pred_csv_info(pred_path: Path) -> tuple[list[str], list[list[str]], set[str]]:
    import csv
    header: list[str] = []
    rows: list[list[str]] = []
    rids: set[str] = set()
    try:
        with pred_path.open(encoding='utf-8-sig', newline='') as f:
            reader = csv.reader(f)
            header = next(reader, [])
            rows = list(reader)
        for col_name in ('record_id', '_record_id'):
            if col_name in header:
                idx = header.index(col_name)
                for row in rows:
                    if len(row) > idx and str(row[idx]).strip():
                        rids.add(str(row[idx]).strip())
    except (OSError, UnicodeError, csv.Error):
        return [], [], set()
    return header, rows, rids


def _resolve_target_rids_for_prediction(
    task_dir: Path,
    pred_path: Path | None,
    doc_rows: list[dict[str, Any]],
    doc_stem: str,
    solver_code: str = '',
) -> tuple[set[str] | None, str]:
    """Identify which doc record_ids the prediction actually depends on, without guessing whole doc on miss."""
    if pred_path is None or not pred_path.is_file():
        # Pre-solver diagnostic hint phase: inspect all rows for Solver prompt hints only
        return None, 'pre_solver_hint'

    header, csv_rows, direct_rids = _read_pred_csv_info(pred_path)
    if direct_rids:
        return direct_rids, 'csv_record_id'

    # Check internal pre-projection mapping saved inside workdir (never in prediction.csv)
    from tools_v2.artifact_cache import digest_json
    for cand_prov in (task_dir / 'workdir/.projection_provenance.json', pred_path.parent / '.projection_provenance.json'):
        if cand_prov.is_file():
            try:
                pmap = json.loads(cand_prov.read_text(encoding='utf-8'))
                cur_sha = file_digest(pred_path)
                cur_rows_sig = digest_json({'cols': header, 'rows': csv_rows})
                if pmap.get('prediction_csv_sha256') == cur_sha or pmap.get('canonical_rows_sha256') == cur_rows_sig:
                    mapped_ids = {str(x).strip() for x in (pmap.get('record_ids') or []) if str(x).strip()}
                    if mapped_ids:
                        return mapped_ids, 'pre_projection_provenance'
            except (OSError, ValueError):
                pass

    # If SQL explicitly references this doc table, check conservative unique token linkage in CSV
    refs_doc = bool(solver_code and re.search(rf'\b{re.escape(doc_stem)}\b', solver_code))
    if refs_doc and csv_rows and doc_rows:
        doc_rids = {str(r.get('record_id', '')).strip() for r in doc_rows if str(r.get('record_id', '')).strip()}
        matched = {cell.strip() for row in csv_rows for cell in row if cell.strip() in doc_rids}
        if matched:
            return matched, 'csv_entity_token_match'

    return set(), 'target_doc_records_unconfirmed'


def run_doc_evidence_checks_for_task(
    task_dir: Path,
    task_log_dir: Path,
    *,
    question: str = '',
    knowledge: str = '',
    pred_path: Path | None = None,
    solver_code: str = '',
    task_identity: str = '',
    relevant_stems: set[str] | None = None,
) -> dict[str, Any]:
    """Run end-to-end doc provenance and key-metric verification with strict target linkage (R2.2, T7)."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from tools_v2.artifact_cache import atomic_json

    task_dir = Path(task_dir)
    task_log_dir = Path(task_log_dir)
    doc_dir = task_dir / 'context/doc'
    log_extract_dir = task_log_dir / 'doc_extract'
    md_files = sorted(doc_dir.glob('*.md')) if doc_dir.is_dir() else []

    if not md_files:
        summary = {
            'schema_version': DOC_EVIDENCE_SCHEMA_VERSION,
            'status': 'unknown',
            'reason': 'no_markdown_docs',
            'tables': [],
            'conflicts': [],
            'validation_checks': [],
        }
        return summary

    all_conflicts: list[dict[str, Any]] = []
    all_unknowns: list[dict[str, Any]] = []
    all_verified: list[dict[str, Any]] = []
    table_reports: list[dict[str, Any]] = []
    val_checks: list[dict[str, Any]] = []
    skipped_docs = []

    for doc_path in md_files:
        stem = doc_path.stem
        if relevant_stems is not None and stem not in relevant_stems:
            skipped_docs.append(doc_path.name)
            continue
        sidecar = load_provenance_sidecar(log_extract_dir / f'{stem}.provenance.json')
        if sidecar is None:
            all_unknowns.append({'doc': doc_path.name, 'reason': 'missing_provenance_sidecar'})
            val_checks.append({
                'rule_id': 'doc_provenance_available',
                'status': 'unknown',
                'severity': 'soft',
                'evidence': {'doc': doc_path.name},
                'message': f'文档 {doc_path.name} 缺少来源 sidecar，降级为 unknown',
            })
            continue

        if sidecar.get('provenance_status') != 'available':
            all_unknowns.append({'doc': doc_path.name, 'reason': sidecar.get('provenance_status')})
            val_checks.append({
                'rule_id': 'doc_provenance_available',
                'status': 'unknown',
                'severity': 'soft',
                'evidence': {'doc': doc_path.name, 'provenance_status': sidecar.get('provenance_status')},
                'message': f'文档 {doc_path.name} 来源状态为 {sidecar.get("provenance_status")}，降级为 unknown',
            })
            continue

        cols, rows = _load_doc_table_rows(task_dir, stem, log_extract_dir)
        if not rows:
            all_unknowns.append({'doc': doc_path.name, 'reason': 'no_extracted_rows'})
            continue

        pred_rids, link_mode = _resolve_target_rids_for_prediction(
            task_dir, pred_path, rows, stem, solver_code=solver_code,
        )
        key_cols = [c for c in cols if c != 'record_id' and not c.startswith('__')]
        if not key_cols and rows:
            key_cols = [c for c in rows[0].keys() if c != 'record_id' and not c.startswith('__')]
        metric_spec = infer_metric_spec_from_text(question, knowledge, key_cols)
        if len(_extract_tags(question)['window']) == 1:
            key_cols = list(metric_spec)
            if not key_cols:
                all_unknowns.append({'doc': doc_path.name, 'reason': 'target_window_column_unconfirmed'})
                continue

        if link_mode == 'target_doc_records_unconfirmed':
            # Cannot prove which doc records produced prediction.csv -> NEVER issue hard fail from unrelated rows!
            diag_rep = verify_key_metrics_against_doc(
                rows,
                doc_path=doc_path,
                provenance_payload=sidecar,
                key_columns=key_cols,
                metric_spec=metric_spec,
            )
            diag_item = {
                'doc': doc_path.name,
                'reason': 'target_doc_records_unconfirmed',
                'diagnostic_conflict_count': diag_rep['conflict_count'],
                'diagnostic_conflicts': diag_rep['conflicts'][:3],
            }
            all_unknowns.append(diag_item)
            val_checks.append({
                'rule_id': 'doc_conflict_unlinked' if diag_rep['conflicts'] else 'doc_target_records_unconfirmed',
                'status': 'unknown',
                'severity': 'soft',
                'evidence': diag_item,
                'message': f'无法确认当前输出实际引用了 {doc_path.name} 的哪些记录，冲突仅记为诊断 unknown（不触发硬错误或自动修正）',
            })
            table_reports.append({
                'doc': doc_path.name,
                'cache_source': sidecar.get('cache_source', 'unknown'),
                'target_link_mode': link_mode,
                'status': 'unknown',
                'verified_count': 0,
                'conflict_count': 0,
                'unknown_count': len(rows),
            })
            continue

        if pred_rids is not None:
            target_rows = [r for r in rows if str(r.get('record_id', '')).strip() in pred_rids]
            if not target_rows:
                # prediction.csv explicitly identified record_ids that do not belong to this doc -> ignore unrelated doc
                all_unknowns.append({'doc': doc_path.name, 'reason': 'prediction_records_not_in_doc'})
                table_reports.append({
                    'doc': doc_path.name,
                    'cache_source': sidecar.get('cache_source', 'unknown'),
                    'target_link_mode': link_mode,
                    'status': 'unknown',
                    'verified_count': 0,
                    'conflict_count': 0,
                    'unknown_count': 0,
                })
                continue
        else:
            target_rows = rows

        rep = verify_key_metrics_against_doc(
            target_rows,
            doc_path=doc_path,
            provenance_payload=sidecar,
            key_columns=key_cols,
            metric_spec=metric_spec,
        )
        table_reports.append({
            'doc': doc_path.name,
            'cache_source': sidecar.get('cache_source', 'unknown'),
            'target_link_mode': link_mode,
            'status': rep['status'],
            'verified_count': rep['verified_count'],
            'conflict_count': rep['conflict_count'],
            'unknown_count': rep['unknown_count'],
        })
        all_verified.extend(rep['verified'])
        all_conflicts.extend(rep['conflicts'])
        all_unknowns.extend(rep['unknowns'])

    for c in all_conflicts:
        val_checks.append({
            'rule_id': c['rule_id'],
            'status': 'fail',
            'severity': c.get('severity', 'hard'),
            'expected': c.get('expected'),
            'observed': c.get('observed'),
            'evidence': {'record_id': c.get('record_id'), 'column': c.get('column'), 'line_no': c.get('line_no'), 'snippet': c.get('snippet')},
            'message': c.get('message', ''),
        })
    if not all_conflicts and all_verified and not all_unknowns:
        val_checks.append({
            'rule_id': 'doc_metric_source_check',
            'status': 'pass',
            'severity': 'soft',
            'observed': {'verified_count': len(all_verified)},
            'message': f'文档抽取指标与原文来源核验一致 ({len(all_verified)} 项)',
        })
    elif not all_conflicts and all_unknowns and not any(v['rule_id'] == 'doc_provenance_available' for v in val_checks):
        val_checks.append({
            'rule_id': 'doc_metric_source_check',
            'status': 'unknown',
            'severity': 'soft',
            'observed': {'unknown_count': len(all_unknowns)},
            'message': '部分文档来源信息不足，降级为 unknown',
        })

    if all_conflicts:
        overall = 'fail'
    elif all_verified and not all_unknowns:
        overall = 'pass'
    else:
        overall = 'unknown'

    summary = {
        'schema_version': DOC_EVIDENCE_SCHEMA_VERSION,
        'status': overall,
        'verified_count': len(all_verified),
        'conflict_count': len(all_conflicts),
        'unknown_count': len(all_unknowns),
        'tables': table_reports,
        'skipped_docs': skipped_docs,
        'conflicts': all_conflicts,
        'unknowns': all_unknowns,
        'validation_checks': val_checks,
    }

    ev_path = task_log_dir / 'evidence.json'
    existing: dict[str, Any] = {}
    if ev_path.is_file():
        try:
            existing = json.loads(ev_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            existing = {}
    existing.update({
        'task_identity': task_identity,
        'updated_at': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
        'document_evidence': {k: v for k, v in summary.items() if k != 'validation_checks'},
    })
    atomic_json(ev_path, existing)
    return summary


def render_doc_evidence_hint(doc_ev: dict[str, Any]) -> str:
    """Render concise document provenance and conflict warnings for Solver agent_instruction (R2.2)."""
    if not doc_ev:
        return ''
    confirmed_conflicts = list(doc_ev.get('conflicts') or [])
    diag_conflicts: list[dict[str, Any]] = []
    for unk in (doc_ev.get('unknowns') or []):
        if isinstance(unk, dict):
            diag_conflicts.extend(unk.get('diagnostic_conflicts') or [])
    surfaced = confirmed_conflicts or diag_conflicts
    if not surfaced:
        return ''
    lines = ['\n\n## 文档来源与指标核验提示 (document)']
    lines.append('只复核与本题相关的候选记录，回看来源整行，特别注意同段落中不同年限、累计与年化、初值与核准值。'
                 '若题面只要有记录的项目，其他期限的数值不能填入缺失期限。逐行查询可在中间结果保留 record_id 用于追溯，'
                 '未要求时不展示该列，聚合查询不要因此改变粒度。')
    lines.append(
        f"- 核验状态: {doc_ev.get('status', 'unknown')} "
        f"(verified={doc_ev.get('verified_count', 0)}, conflicts={len(surfaced)}, unknown={doc_ev.get('unknown_count', 0)})"
    )
    for c in surfaced[:5]:
        lines.append(
            f"- 冲突 [{c.get('rule_id')}] record_id={c.get('record_id')} col={c.get('column')} "
            f"(第 {c.get('line_no')} 行): {c.get('message')} | 原文: {c.get('snippet')}"
        )
    lines.append('- 排除已确认错抽/跨期限污染的记录时，优先直接按 record_id 排除（勿对可空列写 NOT (col_a = col_b) 以免 SQL 三值逻辑误删其他有效行）。')
    return '\n'.join(lines) + '\n'
