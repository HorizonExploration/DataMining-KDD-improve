"""Explicit, idempotent output projection and text-fidelity preservation (S1-02)."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pandas as pd

from tools_v2.artifact_cache import atomic_json, digest_json
from tools_v2.output_contract import (
    OutputContract,
    extract_minimal_contract,
    is_technical_aux_column,
    normalize_column_token,
    parse_solver_contract_annotations,
    protected_column_indices,
)
from tools_v2.quality_config import feature_enabled

TECHNICAL_AUX_NAMES = frozenset({
    'record_id',
    '_record_id',
    '_entity_key',
    'entity_key',
    '_sort_key',
    'sort_key',
    '_rank',
    '_row_num',
    '_rn',
})


def _norm_col(name: str) -> str:
    return normalize_column_token(name)


def _match_target_column(req_name: str, df_cols: list[str]) -> tuple[list[str], str]:
    """Match a requested target column against DataFrame columns safely."""
    if req_name in df_cols:
        return [req_name], 'exact'
    norm_req = _norm_col(req_name)
    if not norm_req:
        return [], 'empty'
    ci = [c for c in df_cols if str(c).strip().lower() == req_name.strip().lower()]
    if len(ci) == 1:
        return ci, 'case_insensitive'
    if len(ci) > 1:
        return ci, 'ambiguous'
    norm_matches = [c for c in df_cols if _norm_col(c) == norm_req]
    if len(norm_matches) == 1:
        return norm_matches, 'normalized'
    if len(norm_matches) > 1:
        return norm_matches, 'ambiguous'
    return [], 'missing'


def finalize_prediction(
    df: pd.DataFrame | None,
    contract: OutputContract | None,
    *,
    enabled: bool = False,
    question: str = '',
) -> tuple[pd.DataFrame | None, dict[str, Any]]:
    """Project DataFrame safely without corrupting row order, duplicates, leading zeros, literal NA, or dates."""
    if df is None:
        return None, {'status': 'disabled' if not enabled else 'unknown', 'applied': False, 'reason': 'df_is_none'}
    if not enabled or contract is None:
        return df, {'status': 'disabled', 'applied': False, 'columns_before': list(df.columns), 'columns_after': list(df.columns)}

    cols_before = list(df.columns)
    protected_idx = protected_column_indices(question, [str(c) for c in cols_before], contract) if question else set()
    protected_cols = {cols_before[i] for i in protected_idx if i < len(cols_before)}
    explicit_aux = set(contract.auxiliary_columns or [])
    target_reqs = [c for c in contract.target_columns if c.role in ('target', '')]

    # Case 1: explicit target columns specified -> verify unique mapping before dropping any confirmed auxiliary column
    if target_reqs:
        mapped: list[str] = []
        ambiguous: list[dict[str, Any]] = []
        missing: list[str] = []
        for req in target_reqs:
            hits, kind = _match_target_column(req.name, cols_before)
            if kind in ('exact', 'case_insensitive', 'normalized') and len(hits) == 1:
                if hits[0] not in mapped:
                    mapped.append(hits[0])
            elif kind == 'ambiguous':
                ambiguous.append({'target': req.name, 'candidates': hits})
            else:
                missing.append(req.name)

        if missing or ambiguous:
            return df, {
                'status': 'fail' if missing else 'unknown',
                'applied': False,
                'reason': 'target_mapping_incomplete',
                'missing_targets': missing,
                'ambiguous_targets': ambiguous,
                'columns_before': cols_before,
                'columns_after': cols_before,
            }

        extra_cols = [c for c in cols_before if c not in mapped]
        if not extra_cols:
            return df, {
                'status': 'pass',
                'applied': False,
                'dropped_columns': [],
                'columns_before': cols_before,
                'columns_after': cols_before,
            }

        # Only remove columns when auxiliary_allowed is explicitly False OR column is explicitly confirmed auxiliary/technical
        confirmed_aux = {
            c for c in extra_cols
            if c not in protected_cols and (c in explicit_aux or is_technical_aux_column(str(c)))
        }
        if contract.auxiliary_allowed is False:
            conflicts = [col for col in extra_cols if col in protected_cols]
            if conflicts:
                return df, {
                    'status': 'unknown', 'applied': False,
                    'reason': 'protected_target_conflict', 'protected_targets': conflicts,
                    'columns_before': cols_before, 'columns_after': cols_before,
                }
            dropped = extra_cols
            out_df = df.loc[:, mapped].copy()
            return out_df, {
                'status': 'pass',
                'applied': True,
                'dropped_columns': dropped,
                'columns_before': cols_before,
                'columns_after': list(out_df.columns),
            }
        if confirmed_aux:
            kept = [c for c in cols_before if c not in confirmed_aux]
            out_df = df.loc[:, kept].copy()
            return out_df, {
                'status': 'pass',
                'applied': True,
                'dropped_columns': [c for c in cols_before if c in confirmed_aux],
                'columns_before': cols_before,
                'columns_after': list(out_df.columns),
            }
        return df, {
            'status': 'unknown',
            'applied': False,
            'reason': 'unconfirmed_extra_columns_preserved',
            'extra_columns': extra_cols,
            'columns_before': cols_before,
            'columns_after': cols_before,
        }

    # Case 2: no explicit target column names, only confirmed technical/auxiliary columns can be safely dropped
    # if at least one non-auxiliary column remains.
    confirmed_aux = [
        c for c in cols_before
        if c not in protected_cols and (c in explicit_aux or is_technical_aux_column(str(c)))
    ]
    kept = [c for c in cols_before if c not in set(confirmed_aux)]
    if confirmed_aux and kept:
        out_df = df.loc[:, kept].copy()
        return out_df, {
            'status': 'pass',
            'applied': True,
            'dropped_columns': confirmed_aux,
            'columns_before': cols_before,
            'columns_after': list(out_df.columns),
        }

    return df, {
        'status': 'unknown',
        'applied': False,
        'reason': 'no_explicit_target_or_confirmed_aux',
        'columns_before': cols_before,
        'columns_after': cols_before,
    }


def finalize_prediction_for_task(df: pd.DataFrame | None, task_dir: Path) -> pd.DataFrame | None:
    """Task-scoped helper invoked by scaffolded solver.py when projection is enabled."""
    if df is None or not feature_enabled('projection'):
        return df
    task_dir = Path(task_dir).resolve()
    question = ''
    knowledge = ''
    task_id = task_dir.name
    tj = task_dir / 'task.json'
    if tj.is_file():
        try:
            td = json.loads(tj.read_text(encoding='utf-8'))
            question = str(td.get('question', ''))
            task_id = str(td.get('task_id', task_id))
        except (OSError, ValueError):
            pass
    km = task_dir / 'context/knowledge.md'
    if km.is_file():
        try:
            knowledge = km.read_text(encoding='utf-8')
        except OSError:
            pass
    solver_py = task_dir / 'workdir/solver.py'
    explicit_spec = {}
    if solver_py.is_file():
        try:
            explicit_spec = parse_solver_contract_annotations(solver_py.read_text(encoding='utf-8'))
        except OSError:
            pass
    contract = extract_minimal_contract(question, knowledge=knowledge, task_id=task_id, explicit_spec=explicit_spec or None)
    final_df, rep = finalize_prediction(df, contract, enabled=True, question=question)
    if final_df is not None:
        rid_col = next((c for c in ('record_id', '_record_id') if c in df.columns), None)
        if rid_col is not None:
            record_ids = [str(v).strip() for v in df[rid_col].tolist() if str(v).strip()]
            if record_ids:
                try:
                    csv_bytes = final_df.to_csv(index=False).encode('utf-8')
                    rows_sig = digest_json({
                        'cols': [str(c) for c in final_df.columns],
                        'rows': [[str(v) for v in row] for row in final_df.itertuples(index=False, name=None)],
                    })
                    prov_path = task_dir / 'workdir/.projection_provenance.json'
                    atomic_json(prov_path, {
                        'schema_version': 1,
                        'prediction_csv_sha256': hashlib.sha256(csv_bytes).hexdigest(),
                        'canonical_rows_sha256': rows_sig,
                        'source_rid_column': rid_col,
                        'record_ids': list(dict.fromkeys(record_ids)),
                        'dropped_columns': list(rep.get('dropped_columns') or []),
                        'post_columns': [str(c) for c in final_df.columns],
                    })
                except OSError:
                    pass
    return final_df
