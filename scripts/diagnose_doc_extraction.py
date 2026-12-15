"""Read-only upstream document extraction diagnostics (P12 L5).

Classifies each task/document extraction strictly from existing read-only logs,
DBs, provenance metadata, and raw context/doc files without triggering any LLM calls,
re-extraction, voting, or judge agents. Missing provenance alone NEVER implies missed
extraction and is reported conservatively as ``insufficient_provenance``.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Any

DOC_DIAG_STATUSES = (
    'no_docs',
    'skipped_by_relevance',
    'naturally_empty_or_sparse',
    'parse_or_extract_failed',
    'proven_missed_section_or_records',
    'insufficient_provenance',
    'verified_complete',
    'unknown',
)

_EMPTY_OR_SPARSE_RE = re.compile(r'无相关记录|暂无数据|内容为空|未披露|缺失|无法获取|为NaN|no\s+records?\s+found', re.I)
_EXPLICIT_RECORD_ID_RE = re.compile(r'(?:档案|记录|战略)(?:索引|单元|条目)?\s*\*?\*?(\d+)\*?\*?')
_HEADING_RE = re.compile(r'^\s{0,3}#{1,3}\s+(.+?)\s*$')


def _section_line_ranges(plan: dict[str, Any]) -> list[tuple[str, int, int, list[str]]]:
    sections = []
    for sec in plan.get('sections') or []:
        if not isinstance(sec, dict):
            continue
        sid = str(sec.get('id', '')).strip()
        try:
            s_line = int(sec.get('start_line') or 0)
            e_line = int(sec.get('end_line') or 0)
        except (TypeError, ValueError):
            s_line, e_line = 0, 0
        cols = [str(c) for c in (sec.get('columns') or []) if c != 'record_id']
        if sid:
            sections.append((sid, s_line, e_line, cols))
    return sections


def _record_present_in_lines(lines: list[str], rid: str, start_line: int, end_line: int) -> bool | None:
    """Return True if rid appears explicitly in 1-based [start_line, end_line], False if section bounds valid and absent, None if invalid."""
    if not lines or start_line < 1 or end_line < start_line or start_line > len(lines):
        return None
    chunk = '\n'.join(lines[start_line - 1 : min(end_line, len(lines))])
    found_ids = set(_EXPLICIT_RECORD_ID_RE.findall(chunk))
    if rid in found_ids:
        return True
    if rid.isdigit() and any(f.isdigit() and int(f) == int(rid) for f in found_ids):
        return True
    return False


def _check_provenance_alignment(
    md_lines: list[str],
    prov_map: dict[str, Any],
) -> list[dict[str, Any]]:
    """Detect non-zero provenance lines that point to a different explicit record ID or out-of-range line."""
    if not md_lines or not prov_map:
        return []
    mismatches: list[dict[str, Any]] = []
    n_lines = len(md_lines)
    for rid, sec_map in prov_map.items():
        if not isinstance(sec_map, dict):
            continue
        rid_str = str(rid).strip()
        for sid, raw_ln in sec_map.items():
            ln_txt = str(raw_ln or '').strip()
            if not ln_txt or ln_txt in ('0', 'NULL', 'None', 'nan'):
                continue
            try:
                ln_no = int(ln_txt)
            except ValueError:
                mismatches.append({'record_id': rid_str, 'section': str(sid), 'line': ln_txt, 'reason': 'non_integer_line'})
                continue
            if ln_no <= 0:
                continue
            if ln_no > n_lines:
                mismatches.append({'record_id': rid_str, 'section': str(sid), 'line': ln_no, 'reason': 'line_out_of_range'})
                continue
            exact_ids = set(_EXPLICIT_RECORD_ID_RE.findall(md_lines[ln_no - 1]))
            if exact_ids and rid_str not in exact_ids:
                if not (rid_str.isdigit() and any(x.isdigit() and int(x) == int(rid_str) for x in exact_ids)):
                    mismatches.append({
                        'record_id': rid_str,
                        'section': str(sid),
                        'line': ln_no,
                        'line_ids': sorted(exact_ids)[:5],
                        'reason': 'line_points_to_other_record',
                    })
    return mismatches


def _is_edit_distance_one(a: str, b: str) -> bool:
    la, lb = len(a), len(b)
    if abs(la - lb) > 1 or a == b:
        return False
    if la == lb:
        return sum(ca != cb for ca, cb in zip(a, b)) == 1
    short_s, long_s = (a, b) if la < lb else (b, a)
    i = j = diff = 0
    while i < len(short_s) and j < len(long_s):
        if short_s[i] != long_s[j]:
            diff += 1
            if diff > 1:
                return False
            j += 1
        else:
            i += 1
            j += 1
    return True


def _match_id_variant(missing_id: str, known_ids: set[str]) -> str | None:
    """Return a known ID if missing_id is a zero-pad or extra/missing-digit typo variant (never distinct sequential IDs)."""
    for kid in sorted(known_ids):
        if kid == missing_id:
            continue
        if missing_id.isdigit() and kid.isdigit() and int(missing_id) == int(kid):
            return kid
        if len(missing_id) >= 3 and len(kid) >= 3 and len(missing_id) != len(kid):
            if kid in missing_id or missing_id in kid or _is_edit_distance_one(missing_id, kid):
                return kid
    return None


def _parse_py_str_list(raw: str) -> set[str]:
    try:
        val = json.loads(raw.replace("'", '"'))
        if isinstance(val, list):
            return {str(x) for x in val}
    except ValueError:
        pass
    return set()


def _load_run_relevance_votes(run_log_path: Path | None) -> dict[str, dict[str, set[str]]]:
    """Parse final majority-vote relevant and skipped doc stems from loguru_run.log (read-only)."""
    votes: dict[str, dict[str, set[str]]] = {}
    if run_log_path is None or not run_log_path.is_file():
        return votes
    pat = re.compile(r'\|\s*(task_\d+)\s*\|.*\[doc_relevance\].*relevant=(\[[^\]]*\]).*skipped=(\[[^\]]*\])')
    try:
        for line in run_log_path.read_text(encoding='utf-8', errors='ignore').splitlines():
            m = pat.search(line)
            if m:
                tid = m.group(1)
                votes[tid] = {
                    'relevant': _parse_py_str_list(m.group(2)),
                    'skipped': _parse_py_str_list(m.group(3)),
                }
    except OSError:
        pass
    return votes


def _load_run_relevance_skips(run_log_path: Path | None) -> dict[str, set[str]]:
    """Optionally parse final majority-vote skipped doc stems from loguru_run.log (read-only)."""
    votes = _load_run_relevance_votes(run_log_path)
    return {tid: info['skipped'] for tid, info in votes.items() if info.get('skipped')}


def _load_solver_text(task_pred_dir: Path | None) -> str | None:
    if task_pred_dir is None:
        return None
    solver_path = Path(task_pred_dir) / 'solver.py'
    if not solver_path.is_file():
        return None
    try:
        return solver_path.read_text(encoding='utf-8', errors='ignore')
    except OSError:
        return None


def _table_used_in_solver(solver_text: str | None, stem: str, table_name: str) -> bool | None:
    if solver_text is None:
        return None
    candidates = {stem.lower(), table_name.lower()}
    low = solver_text.lower()
    return any(re.search(rf'(?<![a-z0-9_]){re.escape(name)}(?![a-z0-9_])', low) for name in candidates if name)


def _load_relevance_verdicts(task_log_dir: Path) -> dict[str, dict[str, Any]]:
    rel_file = task_log_dir / 'doc_relevance_allmsg.json'
    if not rel_file.is_file():
        return {}
    try:
        msgs = json.loads(rel_file.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    verdicts: dict[str, dict[str, Any]] = {}
    for msg in msgs if isinstance(msgs, list) else []:
        for part in msg.get('parts') or []:
            args = part.get('args')
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    continue
            if isinstance(args, dict) and isinstance(args.get('verdicts'), list):
                for item in args['verdicts']:
                    if isinstance(item, dict) and item.get('doc_name'):
                        verdicts[str(item['doc_name'])] = {
                            'relevant': bool(item.get('relevant')),
                            'reason': str(item.get('reason', '')),
                        }
    return verdicts


def _load_summary_tables(task_log_dir: Path) -> dict[str, dict[str, Any]]:
    summary_file = task_log_dir / 'doc_extract/summary.json'
    if not summary_file.is_file():
        return {}
    try:
        data = json.loads(summary_file.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    tables = data.get('tables') or []
    by_stem: dict[str, dict[str, Any]] = {}
    for item in tables:
        if isinstance(item, dict) and item.get('doc_name'):
            stem = Path(str(item['doc_name'])).stem
            by_stem[stem] = item
            if item.get('table_name'):
                by_stem.setdefault(str(item['table_name']), item)
    return by_stem


def _sqlite_row_count_and_rids(db_path: Path, table_name: str) -> tuple[int | None, set[str]]:
    if not db_path.is_file():
        return None, set()
    try:
        with closing(sqlite3.connect(db_path.resolve().as_uri() + '?mode=ro', uri=True)) as con:
            tables = {
                r[0]
                for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if table_name not in tables:
                return None, set()
            quoted = '"' + table_name.replace('"', '""') + '"'
            cnt = int(con.execute(f'SELECT COUNT(*) FROM {quoted}').fetchone()[0])
            cols = [d[1] for d in con.execute(f'PRAGMA table_info({quoted})').fetchall()]
            rids: set[str] = set()
            if 'record_id' in cols:
                rids = {
                    str(r[0]).strip()
                    for r in con.execute(f'SELECT record_id FROM {quoted}').fetchall()
                    if r[0] is not None and str(r[0]).strip()
                }
            return cnt, rids
    except sqlite3.Error:
        return None, set()


def diagnose_one_document(
    *,
    stem: str,
    md_path: Path | None,
    has_pdf_only: bool,
    relevance_verdict: dict[str, Any] | None,
    skipped_in_run_log: bool = False,
    final_vote_relevant: bool | None = None,
    summary_exists: bool = False,
    summary_entry: dict[str, Any] | None,
    task_log_dir: Path,
    task_db_dir: Path,
    solver_text: str | None = None,
) -> dict[str, Any]:
    """Classify a single document extraction cleanly without mutating files or calling models."""
    db_path = task_db_dir / f'{stem}.db'
    table_name = str((summary_entry or {}).get('table_name') or stem)
    db_rows, db_rids = _sqlite_row_count_and_rids(db_path, table_name)
    if db_rows is None and not db_path.is_file():
        legacy_db = task_db_dir / '_doc_extracted.db'
        if legacy_db.is_file():
            db_rows, db_rids = _sqlite_row_count_and_rids(legacy_db, table_name)

    round1_relevant = None if relevance_verdict is None else bool(relevance_verdict.get('relevant'))
    final_vote = 'skipped' if skipped_in_run_log else ('relevant' if final_vote_relevant is True else 'unknown')
    extracted_in_summary = summary_entry is not None
    has_materialized_table = extracted_in_summary or (db_rows is not None)
    used_in_solver = _table_used_in_solver(solver_text, stem, table_name)
    relevance_conflict = bool(
        (round1_relevant is False and (final_vote == 'relevant' or extracted_in_summary or (db_rows is not None and db_rows > 0)))
        or (final_vote == 'skipped' and has_materialized_table)
    )
    rel_meta = {
        'final_vote': final_vote,
        'round1_verdict': 'relevant' if round1_relevant is True else ('skipped' if round1_relevant is False else 'missing'),
        'extracted_in_summary': extracted_in_summary,
        'db_rows': db_rows,
        'queryable': db_rows is not None,
        'used_in_solver_sql': used_in_solver,
        'relevance_conflict': relevance_conflict,
    }

    diag = _classify_one_document(
        stem=stem,
        md_path=md_path,
        has_pdf_only=has_pdf_only,
        relevance_verdict=relevance_verdict,
        skipped_in_run_log=skipped_in_run_log,
        final_vote=final_vote,
        round1_relevant=round1_relevant,
        has_materialized_table=has_materialized_table,
        summary_exists=summary_exists,
        summary_entry=summary_entry,
        task_log_dir=task_log_dir,
        db_rows=db_rows,
        db_rids=db_rids,
    )
    merged = dict(rel_meta)
    merged.update(diag.get('evidence') or {})
    diag['evidence'] = merged
    return diag


def _classify_one_document(
    *,
    stem: str,
    md_path: Path | None,
    has_pdf_only: bool,
    relevance_verdict: dict[str, Any] | None,
    skipped_in_run_log: bool,
    final_vote: str,
    round1_relevant: bool | None,
    has_materialized_table: bool,
    summary_exists: bool,
    summary_entry: dict[str, Any] | None,
    task_log_dir: Path,
    db_rows: int | None,
    db_rids: set[str],
) -> dict[str, Any]:
    diag: dict[str, Any] = {
        'doc_stem': stem,
        'status': 'unknown',
        'reason': '',
        'evidence': {},
    }

    if not has_materialized_table and (
        skipped_in_run_log
        or (final_vote == 'unknown' and round1_relevant is False)
        or (summary_exists and final_vote != 'relevant')
    ):
        diag['status'] = 'skipped_by_relevance'
        if skipped_in_run_log:
            diag['reason'] = 'majority_vote_skipped_in_run_log'
        elif summary_exists and summary_entry is None:
            diag['reason'] = 'filtered_before_doc_prepare_summary'
        else:
            diag['reason'] = str((relevance_verdict or {}).get('reason') or 'marked_irrelevant')
        return diag

    if summary_entry is not None and summary_entry.get('error'):
        diag['status'] = 'parse_or_extract_failed'
        diag['reason'] = str(summary_entry.get('error'))
        diag['evidence'] = {
            'n_total': summary_entry.get('n_total'),
            'n_failed': summary_entry.get('n_failed'),
        }
        return diag

    if has_pdf_only and (md_path is None or not md_path.is_file()):
        if summary_entry is None and db_rows is None:
            diag['status'] = 'parse_or_extract_failed'
            diag['reason'] = 'pdf_without_extracted_markdown_or_db'
            return diag

    md_text = ''
    if md_path is not None and md_path.is_file():
        try:
            md_text = md_path.read_text(encoding='utf-8')
        except (OSError, UnicodeError) as err:
            diag['status'] = 'parse_or_extract_failed'
            diag['reason'] = f'markdown_unreadable:{type(err).__name__}'
            return diag

    # Empty or explicitly empty raw markdown before looking for missing tables
    stripped_md = md_text.strip()
    if md_path is not None and md_path.is_file() and not stripped_md:
        diag['status'] = 'naturally_empty_or_sparse'
        diag['reason'] = 'empty_source_markdown'
        return diag

    if db_rows is None and summary_entry is None:
        if final_vote == 'relevant' or round1_relevant is True:
            diag['status'] = 'insufficient_provenance'
            diag['reason'] = 'doc_extract_absent_after_relevant_vote'
        else:
            diag['status'] = 'unknown'
            diag['reason'] = 'missing_extract_logs_and_db'
        return diag

    if db_rows == 0 and stripped_md and not _EMPTY_OR_SPARSE_RE.search(stripped_md):
        # Source markdown had content without sparse markers yet produced 0 rows
        headings = [m.group(1) for ln in md_text.splitlines() if (m := _HEADING_RE.match(ln))]
        explicit_ids = sorted(set(_EXPLICIT_RECORD_ID_RE.findall(md_text)))
        if explicit_ids:
            diag['status'] = 'proven_missed_section_or_records'
            diag['reason'] = 'source_has_record_ids_but_zero_db_rows'
            diag['evidence'] = {'headings': headings[:5], 'explicit_ids': explicit_ids[:10]}
            return diag
        diag['status'] = 'insufficient_provenance'
        diag['reason'] = (
            'heading_or_description_without_records'
            if headings
            else 'no_explicit_record_ids_for_empty_table'
        )
        diag['evidence'] = {'headings': headings[:5]}
        return diag

    # Check provenance availability; NEVER equate missing provenance to missed extraction.
    prov_path = task_log_dir / 'doc_extract' / f'{stem}.provenance.json'
    result_path = task_log_dir / 'doc_extract' / f'{stem}.result.json'
    cache_src_path = task_log_dir / 'doc_extract' / f'{stem}.cache_source.json'
    prov_data: dict[str, Any] = {}
    res_data: dict[str, Any] = {}
    cache_src_data: dict[str, Any] = {}
    if prov_path.is_file():
        try:
            prov_data = json.loads(prov_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            prov_data = {}
    if result_path.is_file():
        try:
            res_data = json.loads(result_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            res_data = {}
    if cache_src_path.is_file():
        try:
            cache_src_data = json.loads(cache_src_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            cache_src_data = {}
    cache_source = cache_src_data.get('source')

    stats = res_data.get('stats') if isinstance(res_data.get('stats'), dict) else {}
    n_failed_sections = int(stats.get('n_failed_sections', 0) or (summary_entry or {}).get('n_failed', 0) or 0)
    md_lines = md_text.splitlines() if md_text else []

    if not prov_data and res_data.get('provenance'):
        prov_data = {'provenance_status': 'available', 'provenance': res_data['provenance']}
    prov_status = prov_data.get('provenance_status')
    prov_map = prov_data.get('provenance')

    if n_failed_sections > 0:
        plan = res_data.get('plan') if isinstance(res_data.get('plan'), dict) else {}
        sec_ranges = _section_line_ranges(plan)
        explicit_ids = set(_EXPLICIT_RECORD_ID_RE.findall(md_text)) if md_text else set()
        prov_keys = {str(k).strip() for k in prov_map.keys() if str(k).strip()} if isinstance(prov_map, dict) else set()
        known_ids = prov_keys | db_rids
        if sec_ranges and md_lines and isinstance(prov_map, dict) and explicit_ids and explicit_ids.issubset(known_ids):
            missed_bound: list[dict[str, Any]] = []
            optional_empty: list[dict[str, Any]] = []
            for rid in sorted(explicit_ids):
                rmap = prov_map.get(rid)
                if not isinstance(rmap, dict):
                    continue
                for sid, s_line, e_line, _cols in sec_ranges:
                    raw_ln = str(rmap.get(sid, '') or '').strip()
                    if raw_ln and raw_ln not in ('0', 'NULL', 'None', 'nan'):
                        continue
                    present = _record_present_in_lines(md_lines, rid, s_line, e_line)
                    if present is True:
                        missed_bound.append({'record_id': rid, 'section': sid, 'lines': [s_line, e_line]})
                    elif present is False:
                        optional_empty.append({'record_id': rid, 'section': sid})
            if not missed_bound and optional_empty:
                diag['status'] = 'naturally_empty_or_sparse'
                diag['reason'] = 'optional_empty_sections_not_missed'
                diag['evidence'] = {
                    'stats': stats or {'n_failed': n_failed_sections},
                    'optional_empty_sections': optional_empty[:20],
                }
                if cache_source:
                    diag['evidence']['cache_source'] = cache_source
                return diag
        diag['status'] = 'proven_missed_section_or_records' if res_data else 'parse_or_extract_failed'
        diag['reason'] = f'n_failed_sections={n_failed_sections}'
        diag['evidence'] = {'stats': stats or {'n_failed': n_failed_sections}}
        if cache_source:
            diag['evidence']['cache_source'] = cache_source
        return diag

    if not prov_data or prov_status != 'available' or not isinstance(prov_map, dict) or not prov_map:
        diag['status'] = 'insufficient_provenance'
        diag['reason'] = 'provenance_missing_or_unavailable'
        diag['evidence'] = {
            'provenance_file_exists': prov_path.is_file(),
            'provenance_status': prov_status,
            'db_rows': db_rows,
        }
        if cache_source:
            diag['evidence']['cache_source'] = cache_source
        return diag

    # Provenance is available: check explicit source IDs & heading sections vs extracted records/sections.
    explicit_ids = set(_EXPLICIT_RECORD_ID_RE.findall(md_text)) if md_text else set()
    prov_keys = {str(k).strip() for k in prov_map.keys() if str(k).strip()}
    known_ids = prov_keys | db_rids
    missing_ids = sorted(explicit_ids - known_ids) if explicit_ids else []
    if missing_ids:
        variant_pairs: list[list[str]] = []
        true_missing: list[str] = []
        for mid in missing_ids:
            matched_kid = _match_id_variant(mid, known_ids)
            if matched_kid is not None:
                variant_pairs.append([mid, matched_kid])
            else:
                true_missing.append(mid)
        extra_known = bool(known_ids - explicit_ids)
        prov_lines = [
            int(str(v).strip())
            for rmap in prov_map.values() if isinstance(rmap, dict)
            for v in rmap.values() if str(v).strip().isdigit() and int(str(v).strip()) > 0
        ]
        max_prov_line = max(prov_lines) if prov_lines else 0
        truncated_tail = False
        if true_missing and md_lines and max_prov_line > 0:
            missing_lines = [
                i for i, ln in enumerate(md_lines, 1)
                if any(mid in _EXPLICIT_RECORD_ID_RE.findall(ln) for mid in true_missing)
            ]
            truncated_tail = bool(missing_lines) and min(missing_lines) > max_prov_line
        if not true_missing or extra_known:
            diag['status'] = 'unknown'
            diag['reason'] = (
                'id_numbering_mismatch_or_variant'
                if not true_missing
                else f'explicit_source_record_ids_missing:{len(missing_ids)}'
            )
        else:
            diag['status'] = 'proven_missed_section_or_records'
            diag['reason'] = f'explicit_source_record_ids_missing:{len(missing_ids)}'
        diag['evidence'] = {
            'source_explicit_id_count': len(explicit_ids),
            'extracted_id_count': len(known_ids),
            'missing_sample': missing_ids[:10],
        }
        if truncated_tail:
            diag['evidence']['sub_category'] = 'truncated_tail'
            diag['evidence']['max_provenance_line'] = max_prov_line
        if variant_pairs:
            diag['evidence']['sub_category'] = 'id_mismatch'
            diag['evidence']['id_variant_pairs'] = variant_pairs[:10]
        if cache_source:
            diag['evidence']['cache_source'] = cache_source
        return diag

    n_sections = stats.get('n_sections')
    headings = [m.group(1) for ln in md_text.splitlines() if (m := _HEADING_RE.match(ln))] if md_text else []
    mapped_sections = {
        str(sec_id)
        for rec_map in prov_map.values()
        if isinstance(rec_map, dict)
        for sec_id in rec_map.keys()
    }
    if isinstance(n_sections, int) and n_sections > 0 and len(mapped_sections) < n_sections:
        diag['status'] = 'insufficient_provenance'
        diag['reason'] = f'mapped_sections_below_total:{len(mapped_sections)}<{n_sections}'
        diag['evidence'] = {'mapped_sections': sorted(mapped_sections), 'n_sections': n_sections}
        if cache_source:
            diag['evidence']['cache_source'] = cache_source
        return diag

    if db_rows == 0 or (md_text and _EMPTY_OR_SPARSE_RE.search(md_text) and not explicit_ids):
        diag['status'] = 'naturally_empty_or_sparse'
        diag['reason'] = 'source_indicates_sparse_or_missing_values'
        diag['evidence'] = {'db_rows': db_rows, 'headings_count': len(headings)}
        if cache_source:
            diag['evidence']['cache_source'] = cache_source
        return diag

    misaligned = _check_provenance_alignment(md_lines, prov_map)
    if misaligned:
        diag['status'] = 'unknown'
        diag['reason'] = 'provenance_line_key_mismatch'
        diag['evidence'] = {'sub_category': 'misaligned_key', 'misaligned_sample': misaligned[:10]}
        if cache_source:
            diag['evidence']['cache_source'] = cache_source
        return diag

    if explicit_ids and explicit_ids == prov_keys == db_rids and (db_rows or 0) >= len(explicit_ids):
        diag['status'] = 'verified_complete'
        diag['reason'] = 'provenance_and_records_consistent'
        diag['evidence'] = {
            'db_rows': db_rows,
            'provenance_records': len(prov_keys),
            'mapped_sections': sorted(mapped_sections),
        }
        if (db_rows or 0) > len(explicit_ids):
            diag['evidence']['legal_multi_row'] = True
        if cache_source:
            diag['evidence']['cache_source'] = cache_source
        return diag

    diag['status'] = 'unknown'
    diag['reason'] = 'insufficient_structural_anchors_to_confirm_completeness'
    if cache_source:
        diag['evidence']['cache_source'] = cache_source
    return diag


def diagnose_task_doc_extraction(
    task_input_dir: Path,
    task_log_dir: Path,
    task_db_dir: Path,
    *,
    skipped_stems_override: set[str] | None = None,
    relevant_stems_override: set[str] | None = None,
    task_pred_dir: Path | None = None,
) -> dict[str, Any]:
    """Inspect one task's read-only document extraction artifacts without calling models."""
    doc_dir = Path(task_input_dir) / 'context/doc'
    if not doc_dir.is_dir():
        return {'task_id': Path(task_input_dir).name, 'status': 'no_docs', 'documents': [], 'counts': {'no_docs': 1}}

    doc_files = sorted(p for p in doc_dir.iterdir() if p.is_file() and p.suffix.lower() in {'.md', '.pdf', '.txt'})
    if not doc_files:
        return {'task_id': Path(task_input_dir).name, 'status': 'no_docs', 'documents': [], 'counts': {'no_docs': 1}}

    stems: dict[str, dict[str, Any]] = {}
    for p in doc_files:
        entry = stems.setdefault(p.stem, {'md': None, 'pdf': False})
        if p.suffix.lower() in {'.md', '.txt'}:
            entry['md'] = p
        elif p.suffix.lower() == '.pdf':
            entry['pdf'] = True

    verdicts = _load_relevance_verdicts(Path(task_log_dir))
    summary_file = Path(task_log_dir) / 'doc_extract/summary.json'
    summary_exists = summary_file.is_file()
    summary_by_stem = _load_summary_tables(Path(task_log_dir))
    skipped_override = set(skipped_stems_override or ())
    relevant_override = set(relevant_stems_override or ())
    solver_text = _load_solver_text(task_pred_dir)

    docs: list[dict[str, Any]] = []
    for stem in sorted(stems):
        info = stems[stem]
        md_path = info['md']
        # Also allow materialized reflow .md under temp work/context/doc when input only had .pdf
        alt_md = Path(task_db_dir).parent / 'doc' / f'{stem}.md'
        if md_path is None and alt_md.is_file():
            md_path = alt_md
        docs.append(diagnose_one_document(
            stem=stem,
            md_path=md_path,
            has_pdf_only=bool(info['pdf'] and md_path is None),
            relevance_verdict=verdicts.get(stem),
            skipped_in_run_log=(stem in skipped_override),
            final_vote_relevant=(True if stem in relevant_override else None),
            summary_exists=summary_exists,
            summary_entry=summary_by_stem.get(stem),
            task_log_dir=Path(task_log_dir),
            task_db_dir=Path(task_db_dir),
            solver_text=solver_text,
        ))

    counts = Counter(d['status'] for d in docs)
    return {
        'task_id': Path(task_input_dir).name,
        'status': 'diagnosed',
        'documents': docs,
        'counts': dict(counts),
    }


def diagnose_run(run_dir: Path, input_root: Path, *, tasks: list[str] | None = None) -> dict[str, Any]:
    """Run read-only doc extraction diagnostics over an exited run directory."""
    run_dir = Path(run_dir).resolve()
    input_root = Path(input_root).resolve()
    task_ids = tasks or sorted(p.name for p in input_root.glob('task_*') if p.is_dir())
    run_votes = _load_run_relevance_votes(run_dir / 'temp/loguru_run.log')
    per_task = []
    totals: Counter[str] = Counter()
    for tid in task_ids:
        tvote = run_votes.get(tid) or {}
        res = diagnose_task_doc_extraction(
            input_root / tid,
            run_dir / 'temp/logs' / tid,
            run_dir / 'temp' / tid / 'context/db',
            skipped_stems_override=tvote.get('skipped'),
            relevant_stems_override=tvote.get('relevant'),
            task_pred_dir=run_dir / 'predictions' / tid,
        )
        per_task.append(res)
        totals.update(res.get('counts') or {})
    return {
        'run_dir': str(run_dir),
        'task_count': len(per_task),
        'document_status_totals': dict(sorted(totals.items())),
        'tasks': per_task,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dir', type=Path)
    parser.add_argument('--input-root', type=Path, default=Path(__file__).resolve().parents[1] / 'data/input60')
    parser.add_argument('--tasks', nargs='*', default=None)
    args = parser.parse_args(argv)
    report = diagnose_run(args.run_dir, args.input_root, tasks=args.tasks)
    print(json.dumps({
        'run_dir': report['run_dir'],
        'task_count': report['task_count'],
        'document_status_totals': report['document_status_totals'],
        'sample_non_trivial': [
            {
                'task_id': t['task_id'],
                'docs': [
                    {'doc_stem': d['doc_stem'], 'status': d['status'], 'reason': d['reason']}
                    for d in t['documents']
                    if d['status'] != 'skipped_by_relevance'
                ],
            }
            for t in report['tasks']
            if any(d['status'] != 'skipped_by_relevance' for d in t['documents'])
        ][:15],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
