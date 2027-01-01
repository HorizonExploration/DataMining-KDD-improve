"""Pairwise dual-scorer comparison tool for KDD experiment runs (S0-02).

Aligns ``evaluation.json`` by ``task_id`` across two exited runs, validates scope,
lambda, configuration, and prediction reuse comparability, verifies unrounded mean
differences against per-task deltas, and emits ``comparison.csv`` and ``summary.json``.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'champion/src/data_agent_baseline'))
from tools_v2.quality_config import DOC_OPTIONS, document_settings, DATA_QUALITY_KEYS, resolve_data_quality
from tools_v2.run_state import read_verified_prediction
from tools_v2.runtime_config import role_label

COMPARISON_COLUMNS = [
    'task_id',
    'base_course_100',
    'cand_course_100',
    'course_delta',
    'base_official_passed',
    'cand_official_passed',
    'official_delta',
    'zero_transition',
    'pass_transition',
    'base_missing_pred',
    'cand_missing_pred',
    'base_reused',
    'cand_reused',
    'base_model',
    'cand_model',
    'base_validation_status',
    'cand_validation_status',
    'base_repair_rounds',
    'cand_repair_rounds',
    'base_wall_s',
    'cand_wall_s',
    'base_requests',
    'cand_requests',
    'base_total_tokens',
    'cand_total_tokens',
    'base_http_attempts', 'cand_http_attempts',
    'solver_input_match', 'solver_input_differences',
    'base_causes', 'cand_causes', 'base_scorer_conflict', 'cand_scorer_conflict',
    'missing_stats_reason',
]


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding='utf-8'))


def _index_results(rows: list[dict], label: str) -> dict[str, dict]:
    indexed: dict[str, dict] = {}
    dups: list[str] = []
    for row in rows:
        tid = row.get('task_id')
        if not tid or not isinstance(tid, str):
            raise ValueError(f'{label} 存在缺少 task_id 的评分条目')
        if tid in indexed:
            dups.append(tid)
        indexed[tid] = row
    if dups:
        raise ValueError(f'{label} 存在重复 task_id: {sorted(set(dups))}')
    return indexed


def _load_eval_bundle(run_dir: Path, name: str) -> dict[str, Any]:
    eval_path = run_dir / 'evaluation.json'
    if not eval_path.is_file():
        raise ValueError(f'{name} 缺少 evaluation.json: {eval_path}')
    data = _load_json(eval_path)
    course_rows = data.get('course_results')
    official_rows = data.get('official_results')
    if not isinstance(course_rows, list) or not isinstance(official_rows, list):
        raise ValueError(f'{name} 的 evaluation.json 缺少 course_results 或 official_results 列表')

    course_by_id = _index_results(course_rows, f'{name}.course_results')
    official_by_id = _index_results(official_rows, f'{name}.official_results')
    if set(course_by_id) != set(official_by_id):
        missing_off = sorted(set(course_by_id) - set(official_by_id))
        missing_crs = sorted(set(official_by_id) - set(course_by_id))
        raise ValueError(
            f'{name} 双评分题集不一致: missing_official={missing_off}, missing_course={missing_crs}'
        )
    if data.get('task_count') is not None and int(data['task_count']) != len(course_by_id):
        raise ValueError(
            f'{name} task_count={data.get("task_count")} 与实际评分条目数 {len(course_by_id)} 不一致'
        )
    return {
        'raw': data,
        'course': course_by_id,
        'official': official_by_id,
        'task_ids': sorted(course_by_id.keys()),
    }


def _load_run_metadata(run_dir: Path) -> dict[str, Any]:
    manifest = _load_json(run_dir / 'run_manifest.json') if (run_dir / 'run_manifest.json').is_file() else None
    resume = _load_json(run_dir / 'resume.json') if (run_dir / 'resume.json').is_file() else None
    token_summary = None
    ts_path = run_dir / 'temp/logs/token_summary.json'
    if ts_path.is_file():
        try:
            ts = _load_json(ts_path)
            tasks = ts.get('per_task', ts.get('tasks')) if isinstance(ts, dict) else None
            if isinstance(tasks, list):
                token_summary = {item['task_id']: item for item in tasks if isinstance(item, dict) and item.get('task_id')}
            elif isinstance(tasks, dict):
                token_summary = tasks
        except (OSError, ValueError):
            token_summary = None
    return {
        'manifest': manifest,
        'resume': resume,
        'token_summary': token_summary,
    }


def _task_runtime_info(run_dir: Path, task_id: str, meta: dict[str, Any]) -> dict[str, Any]:
    reasons: list[str] = []
    manifest = meta.get('manifest')
    resume = meta.get('resume')
    cfg = (manifest or {}).get('identity', {}).get('configuration', {}) if isinstance(manifest, dict) else {}

    # Determine effective model from configuration when available
    model_name = ''
    if cfg.get('KDD_MODEL_ROUTING') == 'roles':
        model_name = role_label(cfg)
    elif cfg:
        model_name = cfg.get('MODEL_NAME', '')
        video_model = cfg.get('MODEL_VIDEO_NAME', '')
        if video_model and model_name:
            model_name = f'{model_name}|{video_model}'

    # Reuse check from resume.json and completion.json
    reused: bool | str = ''
    comp_path = run_dir / 'predictions' / task_id / 'completion.json'
    if isinstance(resume, dict) and isinstance(resume.get('reused_tasks'), list):
        reused = task_id in resume['reused_tasks']
    if comp_path.is_file():
        try:
            comp = _load_json(comp_path)
            if comp.get('imported_model_trial') or comp.get('experiment_migrations'):
                reused = True
                if isinstance(comp.get('imported_model_trial'), dict) and comp['imported_model_trial'].get('resolved_model'):
                    model_name = str(comp['imported_model_trial']['resolved_model'])
            elif reused == '':
                reused = False
        except (OSError, ValueError):
            reasons.append('invalid_completion')
    elif reused == '':
        reasons.append('no_completion')

    # Validation status
    val_status = ''
    val_path = run_dir / 'predictions' / task_id / 'validation.json'
    if val_path.is_file():
        try:
            val_data = _load_json(val_path)
            val_status = str(val_data.get('status', ''))
        except (OSError, ValueError):
            val_status = 'invalid_json'
    else:
        reasons.append('no_validation')

    # Repair rounds
    repair_rounds: int | str = ''
    rep_path = run_dir / 'temp/logs' / task_id / 'repair_history.jsonl'
    if rep_path.is_file():
        try:
            lines = [ln for ln in rep_path.read_text(encoding='utf-8').splitlines() if ln.strip()]
            repair_rounds = len(lines)
        except OSError:
            reasons.append('unreadable_repair_history')

    # Timing
    wall_s: float | str = ''
    timing_path = run_dir / 'temp/logs' / task_id / 'timing.json'
    if timing_path.is_file():
        try:
            tdata = _load_json(timing_path)
            if isinstance(tdata, dict):
                if 'total_s' in tdata:
                    wall_s = round(float(tdata['total_s']), 3)
                elif 'wall_s' in tdata:
                    wall_s = round(float(tdata['wall_s']), 3)
                elif isinstance(tdata.get('stages'), dict):
                    wall_s = round(sum(float(v) for v in tdata['stages'].values() if isinstance(v, (int, float))), 3)
        except (OSError, ValueError, TypeError):
            reasons.append('invalid_timing')
    else:
        reasons.append('no_timing')

    # Token & requests
    requests_cnt: int | str = ''
    total_tokens: int | str = ''
    ts = (meta.get('token_summary') or {}).get(task_id)
    if isinstance(ts, dict):
        if ts.get('requests') is not None:
            requests_cnt = int(ts['requests'])
        if ts.get('total_tokens') is not None:
            total_tokens = int(ts['total_tokens'])
    else:
        reasons.append('no_token_summary')

    return {
        'reused': reused,
        'model': model_name,
        'validation_status': val_status,
        'repair_rounds': repair_rounds,
        'wall_s': wall_s,
        'requests': requests_cnt,
        'total_tokens': total_tokens,
        'missing_reasons': reasons,
    }


def _zero_transition(base_score_100: float, cand_score_100: float) -> str:
    b_zero = abs(base_score_100) < 1e-9
    c_zero = abs(cand_score_100) < 1e-9
    b_full = abs(base_score_100 - 100.0) < 1e-9
    c_full = abs(cand_score_100 - 100.0) < 1e-9
    if b_zero and not c_zero:
        return 'zero->full' if c_full else 'zero->partial'
    if not b_zero and c_zero:
        return 'full->zero' if b_full else 'partial->zero'
    if b_zero and c_zero:
        return 'stay_zero'
    return 'stay_nonzero'


def _pass_transition(base_pass: bool, cand_pass: bool) -> str:
    if not base_pass and cand_pass:
        return 'fail->pass'
    if base_pass and not cand_pass:
        return 'pass->fail'
    return 'stay_pass' if cand_pass else 'stay_fail'


def _digest_json(value: Any) -> str:
    import hashlib
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _check_exit_code(run_dir: Path, label: str, reasons: list[str]) -> None:
    ec_path = run_dir / 'exit-code.txt'
    if not ec_path.is_file():
        reasons.append(f'{label}_missing_exit_code')
        return
    try:
        raw = ec_path.read_text(encoding='utf-8').strip()
        if raw != '0':
            reasons.append(f'{label}_nonzero_exit_code:{raw}')
    except OSError:
        reasons.append(f'{label}_unreadable_exit_code')


ROOT = Path(__file__).resolve().parents[1]
PUBLIC_TASKS_PATH = ROOT / 'data/public_reference_tasks.json'
REQUIRED_IDENTITY_CFG_KEYS = (
    'MODEL_NAME',
    'MODEL_API_PROFILE',
    'MODEL_THINKING_FORMAT',
    'MODEL_SOLVER_THINKING',
    'ASR_BACKEND',
    'KDD_DOC_CACHE_MODE',
    'MAX_PARALLEL',
    'MODEL_MAX_CONCURRENCY',
    'KDD_QUALITY_FEATURES',
    'KDD_SOLVER_PROMPT',
    'KDD_JOIN_DIAGNOSTICS',
    'KDD_REPAIR_LIMIT',
    'KDD_QUALITY_POLICY_VERSION',
    'KDD_SOLVER_REQUEST_LIMIT',
    'KDD_MAX_STAGE_REQUESTS',
)
REQUIRED_NONEMPTY_CFG_KEYS = (
    'MODEL_NAME',
    'MODEL_API_PROFILE',
    'MODEL_THINKING_FORMAT',
    'MODEL_SOLVER_THINKING',
    'ASR_BACKEND',
    'KDD_DOC_CACHE_MODE',
    'MAX_PARALLEL',
    'MODEL_MAX_CONCURRENCY',
    'KDD_QUALITY_POLICY_VERSION',
    'KDD_SOLVER_REQUEST_LIMIT',
    'KDD_MAX_STAGE_REQUESTS',
)


def _file_sha256(path: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(65536), b''):
            h.update(chunk)
    return h.hexdigest()


def _canonical_public_tasks() -> list[str]:
    return list(json.loads(PUBLIC_TASKS_PATH.read_text(encoding='utf-8'))['task_ids'])


def _canonical_evaluator_hashes() -> dict[str, str]:
    course_p = ROOT / 'champion/src/data_agent_baseline/run_compare_to_gt.py'
    off_p = ROOT / 'DataSpace/evaluation/evaluate.py'
    out: dict[str, str] = {}
    if course_p.is_file():
        out['course_sha256'] = _file_sha256(course_p)
    if off_p.is_file():
        out['official_sha256'] = _file_sha256(off_p)
    return out


def _detect_any_reuse(run_dir: Path, task_ids: list[str], meta: dict[str, Any]) -> list[str]:
    reused: set[str] = set()
    res = meta.get('resume')
    if isinstance(res, dict):
        if isinstance(res.get('reused_tasks'), list):
            reused.update(str(t) for t in res['reused_tasks'])
        if res.get('metric_scope') not in (None, 'new_tasks_only') and not reused:
            reused.add('__resume_scope__')
    for tid in task_ids:
        comp_path = run_dir / 'predictions' / tid / 'completion.json'
        if comp_path.is_file():
            try:
                comp = _load_json(comp_path)
                if comp.get('imported_model_trial') or comp.get('experiment_migrations'):
                    reused.add(tid)
            except (OSError, ValueError):
                pass
    return sorted(reused)


def _validate_manifest_complete(label: str, man: Any, public_set: set[str], eval_bundle: dict[str, Any], reasons: list[str]) -> None:
    if not isinstance(man, dict):
        reasons.append(f'{label}_invalid_manifest_type')
        return
    ident = man.get('identity')
    if not isinstance(ident, dict) or not ident or man.get('identity_sha256') != _digest_json(ident):
        reasons.append(f'{label}_invalid_or_empty_identity')
        return
    if ident.get('schema') != 1:
        reasons.append(f'{label}_invalid_identity_schema')
    man_tasks = man.get('tasks')
    if not isinstance(man_tasks, list) or len(man_tasks) != 60 or len(set(man_tasks)) != 60 or set(man_tasks) != public_set:
        reasons.append(f'{label}_manifest_tasks_not_public60')
    elif set(man_tasks) != set(eval_bundle['task_ids']):
        reasons.append(f'{label}_manifest_eval_tasks_mismatch')
    eval_raw = eval_bundle.get('raw', {})
    ev_mid = eval_raw.get('manifest_identity_sha256')
    if not isinstance(ev_mid, str) or not ev_mid.strip():
        reasons.append(f'{label}_eval_missing_manifest_identity')
    elif ev_mid != man.get('identity_sha256'):
        reasons.append(f'{label}_eval_manifest_identity_mismatch')

    src = ident.get('source')
    if not isinstance(src, dict) or not src or 'champion/src/data_agent_baseline/zz_agent_v2.py' not in src or not all(isinstance(v, str) and bool(v) for v in src.values()):
        reasons.append(f'{label}_incomplete_source_fingerprint')

    inputs = ident.get('inputs')
    if not isinstance(inputs, dict) or set(inputs.keys()) != public_set or not all(isinstance(v, str) and bool(v) for v in inputs.values()):
        reasons.append(f'{label}_incomplete_input_fingerprints')

    ep = ident.get('endpoint_sha256')
    if not isinstance(ep, str) or not ep:
        reasons.append(f'{label}_missing_endpoint_fingerprint')

    cfg = ident.get('configuration')
    if not isinstance(cfg, dict) or not cfg:
        reasons.append(f'{label}_missing_configuration')
    else:
        missing_keys = [k for k in REQUIRED_IDENTITY_CFG_KEYS if k not in cfg or cfg[k] is None]
        empty_req = [k for k in REQUIRED_NONEMPTY_CFG_KEYS if not str(cfg.get(k, '')).strip()]
        if missing_keys or empty_req:
            reasons.append(f'{label}_incomplete_configuration:{",".join(sorted(set(missing_keys + empty_req)))}')
        # Accept retired prompts only when comparing historical runs.
        if cfg.get('KDD_SOLVER_PROMPT') not in ('champion', 'p13', 'p14', 'p17', 'p24_prompt', 'p24') or cfg.get('KDD_JOIN_DIAGNOSTICS') not in ('0', '1'):
            reasons.append(f'{label}_invalid_solver_settings')
        # Legacy alpha has both P20 modes but predates the independent projection profile.
        present = DOC_OPTIONS.keys() & cfg.keys()
        if present == {'KDD_DOC_BUDGET'}:
            # Historic budget-only pilots predate the other switches.
            if cfg['KDD_DOC_BUDGET'] not in ('off', 'solver', 'guard'):
                reasons.append(f'{label}_invalid_document_settings')
        elif present:
            try:
                modes = document_settings(cfg)
                if any(cfg.get(k) != modes[field] for k, (field, _) in DOC_OPTIONS.items()):
                    reasons.append(f'{label}_incomplete_document_settings')
            except (ValueError, AttributeError):
                reasons.append(f'{label}_invalid_document_settings')
        if DATA_QUALITY_KEYS.keys() & cfg.keys():
            try:
                modes = resolve_data_quality(cfg)
                required = {k: v for k, v in DATA_QUALITY_KEYS.items()
                            if k != 'KDD_DOC_PROFILE' or k in cfg}
                if any(cfg.get(key) != modes[field] for key, field in required.items()):
                    reasons.append(f'{label}_incomplete_data_quality_settings')
            except (AttributeError, ValueError):
                reasons.append(f'{label}_invalid_data_quality_settings')
        if str(cfg.get('ASR_BACKEND', '')).strip() == 'local':
            asr = ident.get('asr_weights')
            if not isinstance(asr, dict) or not asr or not all(isinstance(v, str) and bool(v) for v in asr.values()):
                reasons.append(f'{label}_missing_asr_weights')


def _validate_run_artifacts(label: str, run_dir: Path, task_ids: list[str], manifest_sha: str,
                            reasons: list[str], config: dict) -> None:
    if not manifest_sha:
        return
    for tid in task_ids:
        try:
            read_verified_prediction(run_dir / 'predictions' / tid, manifest_sha,
                                     require_validation=bool(config.get('KDD_QUALITY_FEATURES')))
        except (OSError, ValueError, csv.Error):
            reasons.append(f'{label}_missing_or_invalid_task_artifact:{tid}')
            return


def _extract_eval_hashes(eval_raw: dict[str, Any]) -> dict[str, str]:
    ev = eval_raw.get('evaluators')
    if isinstance(ev, dict) and ev.get('course_sha256') and ev.get('official_sha256'):
        return {'course_sha256': str(ev['course_sha256']), 'official_sha256': str(ev['official_sha256'])}
    return {}


def _validate_eval_prediction_binding(
    label: str,
    run_dir: Path,
    task_ids: list[str],
    eval_raw: dict[str, Any],
    reasons: list[str],
    warnings: list[str],
) -> None:
    pred_hashes = eval_raw.get('prediction_hashes')
    pred_digest = eval_raw.get('predictions_sha256')
    if not isinstance(pred_hashes, dict) or not pred_hashes:
        reasons.append(f'{label}_eval_missing_prediction_hashes')
        warnings.append(f'{label} 的 evaluation.json 缺少 prediction_hashes，需要重新评分')
        return
    if not isinstance(pred_digest, str) or pred_digest != _digest_json(pred_hashes):
        reasons.append(f'{label}_eval_prediction_digest_mismatch')
        warnings.append(f'{label} 的 evaluation.json predictions_sha256 不一致，需要重新评分')
        return
    if set(pred_hashes.keys()) != set(task_ids):
        reasons.append(f'{label}_eval_prediction_hashes_task_mismatch')
        warnings.append(f'{label} 的评分题集与 prediction_hashes 不一致，需要重新评分')
        return
    for tid in task_ids:
        pred_file = run_dir / 'predictions' / tid / 'prediction.csv'
        cur_sha = _file_sha256(pred_file) if pred_file.is_file() else None
        if cur_sha != pred_hashes.get(tid):
            reasons.append(f'{label}_stale_evaluation_prediction_changed:{tid}')
            warnings.append(f'{label} 的预测文件 {tid} 在评分后发生变化，必须重新执行 evaluate_run.py')
            return


def _build_comparability(base_dir: Path, cand_dir: Path, base_eval: dict, cand_eval: dict,
                         base_meta: dict, cand_meta: dict) -> dict[str, Any]:
    warnings: list[str] = []
    non_comparable_reasons: list[str] = []
    known_experiment_vars: dict[str, dict[str, Any]] = {}
    config_diffs: dict[str, dict[str, Any]] = {}

    if base_dir.resolve() == cand_dir.resolve():
        non_comparable_reasons.append('same_run_directory')

    public_ids = _canonical_public_tasks()
    public_set = set(public_ids)

    b_raw, c_raw = base_eval['raw'], cand_eval['raw']
    scope_mismatch = set(base_eval['task_ids']) != set(cand_eval['task_ids'])
    if scope_mismatch:
        msg = f'任务范围不一致: base={len(base_eval["task_ids"])}题, cand={len(cand_eval["task_ids"])}题; 仅能对比交集, 不代表全量提升'
        warnings.append(msg)
        non_comparable_reasons.append('scope_mismatch')

    if set(base_eval['task_ids']) != public_set or len(base_eval['task_ids']) != 60 or set(cand_eval['task_ids']) != public_set or len(cand_eval['task_ids']) != 60:
        non_comparable_reasons.append('task_set_not_public60')

    if b_raw.get('lambda') is None or b_raw.get('lambda') != c_raw.get('lambda'):
        warnings.append(f'课程评分 lambda 不同或缺失: base={b_raw.get("lambda")}, cand={c_raw.get("lambda")}')
        non_comparable_reasons.append('lambda_mismatch')

    _check_exit_code(base_dir, 'base', non_comparable_reasons)
    _check_exit_code(cand_dir, 'cand', non_comparable_reasons)

    b_man = base_meta.get('manifest')
    c_man = cand_meta.get('manifest')

    b_ev_h = _extract_eval_hashes(b_raw)
    c_ev_h = _extract_eval_hashes(c_raw)
    if not b_ev_h:
        non_comparable_reasons.append('base_eval_missing_evaluator_fingerprints')
    if not c_ev_h:
        non_comparable_reasons.append('cand_eval_missing_evaluator_fingerprints')
    if not b_ev_h or not c_ev_h:
        non_comparable_reasons.append('missing_evaluator_fingerprints')
    elif b_ev_h != c_ev_h:
        non_comparable_reasons.append('evaluator_fingerprint_mismatch')
    else:
        canon_ev = _canonical_evaluator_hashes()
        if canon_ev and (b_ev_h.get('course_sha256') != canon_ev.get('course_sha256') or b_ev_h.get('official_sha256') != canon_ev.get('official_sha256')):
            non_comparable_reasons.append('evaluator_differs_from_canonical')

    _validate_eval_prediction_binding('base', base_dir, base_eval['task_ids'], b_raw, non_comparable_reasons, warnings)
    _validate_eval_prediction_binding('cand', cand_dir, cand_eval['task_ids'], c_raw, non_comparable_reasons, warnings)

    if not b_man or not c_man:
        warnings.append('缺少 run_manifest.json, 无法核验源码/输入/模型配置一致性 (仅作诊断对比)')
        non_comparable_reasons.append('missing_run_manifest')
    else:
        _validate_manifest_complete('base', b_man, public_set, base_eval, non_comparable_reasons)
        _validate_manifest_complete('cand', c_man, public_set, cand_eval, non_comparable_reasons)

        b_id = b_man.get('identity', {}) if isinstance(b_man, dict) else {}
        c_id = c_man.get('identity', {}) if isinstance(c_man, dict) else {}
        if b_id.get('inputs') != c_id.get('inputs'):
            warnings.append('输入数据指纹不同')
            non_comparable_reasons.append('input_fingerprint_mismatch')
        if b_id.get('endpoint_sha256') != c_id.get('endpoint_sha256'):
            warnings.append('模型 API 端点不同')
            non_comparable_reasons.append('endpoint_mismatch')
        if b_id.get('asr_weights') != c_id.get('asr_weights'):
            warnings.append('ASR 权重指纹不同')
            non_comparable_reasons.append('asr_weights_mismatch')
        if b_id.get('source') != c_id.get('source'):
            warnings.append('源码或脚本指纹不同')
            non_comparable_reasons.append('source_fingerprint_mismatch')

        b_cfg = b_id.get('configuration', {}) if isinstance(b_id.get('configuration'), dict) else {}
        c_cfg = c_id.get('configuration', {}) if isinstance(c_id.get('configuration'), dict) else {}
        quality_keys = {'KDD_QUALITY_FEATURES', 'KDD_REPAIR_LIMIT', 'KDD_SOLVER_PROMPT', 'KDD_JOIN_DIAGNOSTICS',
                        *DOC_OPTIONS, *DATA_QUALITY_KEYS}
        for key in sorted(set(b_cfg) | set(c_cfg)):
            if b_cfg.get(key) != c_cfg.get(key):
                diff = {'base': b_cfg.get(key), 'cand': c_cfg.get(key)}
                if key in quality_keys:
                    known_experiment_vars[key] = diff
                else:
                    config_diffs[key] = diff
        if config_diffs:
            warnings.append(f'运行配置存在差异: {sorted(config_diffs.keys())}')
            non_comparable_reasons.append(f'unmatched_config_diffs:{",".join(sorted(config_diffs.keys()))}')

        if set(base_eval['task_ids']) == public_set and isinstance(b_man.get('identity_sha256'), str):
            _validate_run_artifacts('base', base_dir, base_eval['task_ids'], b_man['identity_sha256'], non_comparable_reasons, b_cfg)
        if set(cand_eval['task_ids']) == public_set and isinstance(c_man.get('identity_sha256'), str):
            _validate_run_artifacts('cand', cand_dir, cand_eval['task_ids'], c_man['identity_sha256'], non_comparable_reasons, c_cfg)

    for label, rdir, ev, meta in (('base', base_dir, base_eval, base_meta), ('cand', cand_dir, cand_eval, cand_meta)):
        reused_list = _detect_any_reuse(rdir, ev['task_ids'], meta)
        if reused_list:
            warnings.append(f'{label} 存在预测复用 ({len(reused_list)} 题)')
            non_comparable_reasons.append(f'{label}_prediction_reuse')

    if len(base_eval['task_ids']) != 60 or len(cand_eval['task_ids']) != 60:
        if 'scope_mismatch' not in non_comparable_reasons and 'task_set_not_public60' not in non_comparable_reasons:
            non_comparable_reasons.append('subset_not_full_60')

    formal_comparable = (len(non_comparable_reasons) == 0)
    comparable_full_60 = formal_comparable and len(base_eval['task_ids']) == 60
    comparison_mode = 'formal' if formal_comparable else 'diagnostic_only'

    return {
        'scope_mismatch': scope_mismatch,
        'formal_comparable': formal_comparable,
        'comparable_full_60': comparable_full_60,
        'comparison_mode': comparison_mode,
        'non_comparable_reasons': non_comparable_reasons,
        'known_experiment_variables': known_experiment_vars,
        'unmatched_config_diffs': config_diffs,
        'warnings': warnings,
    }


def compare_runs(
    base_dir: Path,
    cand_dir: Path,
    out_dir: Path,
    allow_scope_mismatch: bool = False,
) -> dict[str, Any]:
    base_dir = base_dir.resolve()
    cand_dir = cand_dir.resolve()
    out_dir = out_dir.resolve()

    base_eval = _load_eval_bundle(base_dir, 'base')
    cand_eval = _load_eval_bundle(cand_dir, 'cand')
    base_meta = _load_run_metadata(base_dir)
    cand_meta = _load_run_metadata(cand_dir)

    comp = _build_comparability(base_dir, cand_dir, base_eval, cand_eval, base_meta, cand_meta)
    if comp['scope_mismatch'] and not allow_scope_mismatch:
        raise ValueError(
            f'题集范围不一致 (base={len(base_eval["task_ids"])}, cand={len(cand_eval["task_ids"])})；'
            '禁止将交集结果宣称为全量对比。如确需诊断交集, 请显式传 --allow-scope-mismatch。'
        )
    if base_eval['raw'].get('lambda') != cand_eval['raw'].get('lambda'):
        raise ValueError(
            f'评分 lambda 不一致: base={base_eval["raw"].get("lambda")}, cand={cand_eval["raw"].get("lambda")}'
        )

    common_tasks = sorted(set(base_eval['task_ids']) & set(cand_eval['task_ids']))
    if not common_tasks:
        raise ValueError('两个运行没有共同的评测题目')

    rows: list[dict[str, Any]] = []
    base_course_vals: list[float] = []
    cand_course_vals: list[float] = []
    course_deltas: list[float] = []
    base_off_vals: list[float] = []
    cand_off_vals: list[float] = []
    off_deltas: list[float] = []
    improved: list[str] = []
    regressed: list[str] = []
    unchanged: list[str] = []
    zero_trans_counts: Counter[str] = Counter()
    pass_trans_counts: Counter[str] = Counter()

    for tid in common_tasks:
        bc = base_eval['course'][tid]
        cc = cand_eval['course'][tid]
        bo = base_eval['official'][tid]
        co = cand_eval['official'][tid]

        b_c100 = float(bc['score']) * 100.0
        c_c100 = float(cc['score']) * 100.0
        c_delta = c_c100 - b_c100

        b_off = float(bo['score'])
        c_off = float(co['score'])
        o_delta = c_off - b_off
        b_pass = bool(bo.get('passed'))
        c_pass = bool(co.get('passed'))

        base_course_vals.append(b_c100)
        cand_course_vals.append(c_c100)
        course_deltas.append(c_delta)
        base_off_vals.append(b_off)
        cand_off_vals.append(c_off)
        off_deltas.append(o_delta)

        if c_delta > 1e-9 or o_delta > 1e-9:
            improved.append(tid)
        elif c_delta < -1e-9 or o_delta < -1e-9:
            regressed.append(tid)
        else:
            unchanged.append(tid)

        zt = _zero_transition(b_c100, c_c100)
        pt = _pass_transition(b_pass, c_pass)
        zero_trans_counts[zt] += 1
        pass_trans_counts[pt] += 1

        b_pred = bc.get('pred_csv', '')
        c_pred = cc.get('pred_csv', '')
        b_missing = (not b_pred) or (bc.get('error') is not None and 'missing' in str(bc.get('error')).lower()) or (
            isinstance(b_pred, str) and not Path(b_pred).is_file() and abs(b_c100) < 1e-9 and bo.get('error_code') == 'MISSING_PREDICTION'
        )
        c_missing = (not c_pred) or (cc.get('error') is not None and 'missing' in str(cc.get('error')).lower()) or (
            isinstance(c_pred, str) and not Path(c_pred).is_file() and abs(c_c100) < 1e-9 and co.get('error_code') == 'MISSING_PREDICTION'
        )

        b_info = _task_runtime_info(base_dir, tid, base_meta)
        c_info = _task_runtime_info(cand_dir, tid, cand_meta)
        diagnostics = {}
        evidence = []
        for label, directory, meta, score, passed in (
            ('base', base_dir, base_meta, b_c100, b_pass),
            ('cand', cand_dir, cand_meta, c_c100, c_pass),
        ):
            stats = (meta['token_summary'] or {}).get(tid) or {}
            diagnostics[f'{label}_http_attempts'] = stats.get('total_http_attempts', '')
            evidence.append(stats.get('solver_evidence') or {})
            gold = Path(__file__).resolve().parents[1] / 'data/DataSpace-Benchmark/output' / tid / 'gold.csv'
            prediction = directory / 'predictions' / tid / 'prediction.csv'
            causes = ['unavailable']
            if (directory / 'exit-code.txt').is_file() and re.fullmatch(r'task_\d+', tid) and gold.is_file():
                causes = classify_prediction_errors(gold, prediction)['causes']
            diagnostics[f'{label}_causes'] = '|'.join(causes)
            diagnostics[f'{label}_scorer_conflict'] = passed != math.isclose(score, 100.0)
        fields = ('data', 'selection', 'video', 'context')
        available = all(isinstance(item, dict) and all(item.get(key) for key in fields) for item in evidence)
        differences = [key for key in fields if evidence[0][key] != evidence[1][key]] if available else []
        diagnostics['solver_input_match'] = ('different' if differences else 'same') if available else 'unknown'
        diagnostics['solver_input_differences'] = '|'.join(differences)
        reasons = sorted(set([f'base:{r}' for r in b_info['missing_reasons']] + [f'cand:{r}' for r in c_info['missing_reasons']]))

        rows.append({
            **diagnostics,
            'task_id': tid,
            'base_course_100': b_c100,
            'cand_course_100': c_c100,
            'course_delta': c_delta,
            'base_official_passed': b_pass,
            'cand_official_passed': c_pass,
            'official_delta': o_delta,
            'zero_transition': zt,
            'pass_transition': pt,
            'base_missing_pred': b_missing,
            'cand_missing_pred': c_missing,
            'base_reused': b_info['reused'],
            'cand_reused': c_info['reused'],
            'base_model': b_info['model'],
            'cand_model': c_info['model'],
            'base_validation_status': b_info['validation_status'],
            'cand_validation_status': c_info['validation_status'],
            'base_repair_rounds': b_info['repair_rounds'],
            'cand_repair_rounds': c_info['repair_rounds'],
            'base_wall_s': b_info['wall_s'],
            'cand_wall_s': c_info['wall_s'],
            'base_requests': b_info['requests'],
            'cand_requests': c_info['requests'],
            'base_total_tokens': b_info['total_tokens'],
            'cand_total_tokens': c_info['total_tokens'],
            'missing_stats_reason': ';'.join(reasons),
        })

    n = len(common_tasks)
    base_course_mean = sum(base_course_vals) / n
    cand_course_mean = sum(cand_course_vals) / n
    delta_course_mean = sum(course_deltas) / n
    if not math.isclose(delta_course_mean, cand_course_mean - base_course_mean, rel_tol=0.0, abs_tol=1e-9):
        raise AssertionError('Unrounded course delta mean mismatch')

    base_off_mean = sum(base_off_vals) / n
    cand_off_mean = sum(cand_off_vals) / n
    delta_off_mean = sum(off_deltas) / n
    if not math.isclose(delta_off_mean, cand_off_mean - base_off_mean, rel_tol=0.0, abs_tol=1e-9):
        raise AssertionError('Unrounded official delta mean mismatch')

    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / 'comparison.csv'
    with csv_path.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=COMPARISON_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)

    summary = {
        'base_run_dir': str(base_dir),
        'cand_run_dir': str(cand_dir),
        'base_task_count': len(base_eval['task_ids']),
        'cand_task_count': len(cand_eval['task_ids']),
        'compared_task_count': n,
        'solver_input_match': dict(Counter(row['solver_input_match'] for row in rows)),
        'only_in_base': sorted(set(base_eval['task_ids']) - set(cand_eval['task_ids'])),
        'only_in_cand': sorted(set(cand_eval['task_ids']) - set(base_eval['task_ids'])),
        'lambda': base_eval['raw'].get('lambda'),
        'comparability': comp,
        'metrics': {
            'base_course_score_100': base_course_mean,
            'cand_course_score_100': cand_course_mean,
            'course_delta_mean': delta_course_mean,
            'base_official_accuracy': base_off_mean,
            'cand_official_accuracy': cand_off_mean,
            'official_delta_mean': delta_off_mean,
            'base_official_pass_count': sum(1 for r in rows if r['base_official_passed']),
            'cand_official_pass_count': sum(1 for r in rows if r['cand_official_passed']),
            'base_zero_count': sum(1 for v in base_course_vals if abs(v) < 1e-9),
            'cand_zero_count': sum(1 for v in cand_course_vals if abs(v) < 1e-9),
        },
        'task_changes': {
            'improved': improved,
            'regressed': regressed,
            'unchanged': unchanged,
            'zero_transitions': dict(zero_trans_counts),
            'pass_transitions': dict(pass_trans_counts),
        },
    }
    (out_dir / 'summary.json').write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + '\n',
        encoding='utf-8',
    )
    return summary


def _normalize_cell_for_format(val: str) -> str:
    s = str(val or '').strip()
    if not s:
        return ''
    low = s.casefold()
    s_date = re.sub(r'^(\d{4}-\d{2}-\d{2})[T\s]00:00:00(?:\.0+)?$', r'\1', s)
    if s_date != s:
        return s_date
    if re.fullmatch(r'-?(?:0|[1-9]\d*|[1-9]\d{0,2}(?:,\d{3})+)(?:\.\d+)?', s):
        numeric = format(Decimal(s.replace(',', '')), 'f')
        return numeric.rstrip('0').rstrip('.') if '.' in numeric else numeric
    return low


def classify_prediction_errors(
    gold_csv: Path,
    pred_csv: Path,
    *,
    course_score: float | None = None,
    official_passed: bool | None = None,
) -> dict[str, Any]:
    """Read-only multi-label error classifier separating structure, cardinality, order, and format."""
    causes: list[str] = []
    scorer_conflict = False
    if course_score is not None and official_passed is not None:
        scorer_conflict = official_passed != math.isclose(course_score, 100.0)

    def _read_table(path: Path) -> list[list[str]] | None:
        if not path.is_file():
            return None
        try:
            with path.open(encoding='utf-8-sig', newline='') as f:
                rows = list(csv.reader(f, strict=True))
            return rows if rows and rows[0] and all(len(row) == len(rows[0]) for row in rows) else None
        except (OSError, UnicodeError, csv.Error):
            return None

    gold_tbl = _read_table(Path(gold_csv))
    pred_tbl = _read_table(Path(pred_csv))
    if gold_tbl is None or pred_tbl is None:
        causes.append('missing_or_invalid')
        return {
            'causes': causes,
            'first_provable': 'missing_or_invalid',
            'scorer_conflict': scorer_conflict,
            'course_score': course_score,
            'official_passed': official_passed,
        }

    g_cols, p_cols = len(gold_tbl[0]), len(pred_tbl[0])
    g_rows, p_rows = gold_tbl[1:], pred_tbl[1:]
    if g_cols != p_cols:
        causes.append('column_mismatch')
    if len(g_rows) != len(p_rows):
        causes.append('row_count_mismatch')

    if g_cols == p_cols and len(g_rows) == len(p_rows):
        raw_g = [tuple(str(c).strip() for c in r) for r in g_rows]
        raw_p = [tuple(str(c).strip() for c in r) for r in p_rows]
        if raw_g != raw_p:
            norm_g = [tuple(_normalize_cell_for_format(c) for c in r) for r in g_rows]
            norm_p = [tuple(_normalize_cell_for_format(c) for c in r) for r in p_rows]
            if Counter(raw_g) == Counter(raw_p):
                causes.append('order_mismatch')
            elif Counter(norm_g) == Counter(norm_p):
                if norm_g != norm_p:
                    causes.append('order_mismatch')
                causes.append('format_mismatch')
            elif all(Counter(left) == Counter(right) for left, right in zip(zip(*norm_g), zip(*norm_p))):
                causes.append('duplicate_or_pairing_mismatch')
            else:
                causes.append('unresolved_relation_mismatch')

    return {
        'causes': causes,
        'first_provable': causes[0] if causes else ('scorer_conflict_only' if scorer_conflict else 'none'),
        'scorer_conflict': scorer_conflict,
        'course_score': course_score,
        'official_passed': official_passed,
        'gold_shape': [len(g_rows), g_cols],
        'pred_shape': [len(p_rows), p_cols],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base_run', type=Path)
    parser.add_argument('cand_run', type=Path)
    parser.add_argument('--out-dir', type=Path, required=True)
    parser.add_argument('--allow-scope-mismatch', action='store_true')
    args = parser.parse_args()
    try:
        summary = compare_runs(
            args.base_run,
            args.cand_run,
            args.out_dir,
            allow_scope_mismatch=args.allow_scope_mismatch,
        )
    except ValueError as err:
        raise SystemExit(str(err))
    print(json.dumps({
        'compared_task_count': summary['compared_task_count'],
        'metrics': summary['metrics'],
        'warnings': summary['comparability']['warnings'],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
