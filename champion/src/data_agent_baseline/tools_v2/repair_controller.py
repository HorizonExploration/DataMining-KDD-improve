"""Bounded, exception-safe targeted semantic repair controller with cumulative budgets and rollback (S3-02, R3, T2)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Awaitable, Callable
from zoneinfo import ZoneInfo

from tools_v2.artifact_cache import digest_json
from tools_v2.output_contract import OutputContract
from tools_v2.output_validate import validate_prediction
from tools_v2.run_state import valid_csv


@dataclass
class RepairBudget:
    """Shared repair budget across all attempts of a single task (rounds, requests, wall clock)."""

    max_repairs: int = 2
    max_wall_seconds: float | None = None
    max_requests: int | None = None
    rounds_used: int = 0
    requests_used: int = 0
    started_monotonic: float = field(default_factory=time.monotonic)

    def remaining(self) -> int:
        return max(0, int(self.max_repairs) - int(self.rounds_used))

    def remaining_requests(self) -> int | None:
        if self.max_requests is None:
            return None
        return max(0, int(self.max_requests) - int(self.requests_used))

    def remaining_wall_seconds(self) -> float | None:
        if self.max_wall_seconds is None:
            return None
        return float(self.max_wall_seconds) - (time.monotonic() - self.started_monotonic)

    def wall_exhausted(self) -> bool:
        rem = self.remaining_wall_seconds()
        return rem is not None and rem <= 0.0

    def can_repair(self) -> tuple[bool, str]:
        if self.remaining() <= 0:
            return False, 'budget_exhausted'
        rem_req = self.remaining_requests()
        if rem_req is not None and rem_req <= 0:
            return False, 'request_budget_exhausted'
        if self.wall_exhausted():
            return False, 'wall_clock_exhausted'
        return True, ''


@dataclass
class CandidateSnapshot:
    csv_bytes: bytes
    sha256: str
    csv_valid: bool
    hard_fail_count: int
    source_kind: str
    round_idx: int
    companion_state: dict[Path, bytes | None] = field(default_factory=dict)
    report: dict[str, Any] = field(default_factory=dict)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode='wb', dir=path.parent, delete=False) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(data)
        tmp_path.replace(path)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def _capture_companions(companion_paths: list[Path] | None) -> dict[Path, bytes | None]:
    state: dict[Path, bytes | None] = {}
    for p in (companion_paths or []):
        if p is None:
            continue
        pp = Path(p)
        state[pp] = pp.read_bytes() if pp.is_file() else None
    return state


def _archive_candidate(directory: Path, snap: CandidateSnapshot) -> None:
    target = directory / f'round_{snap.round_idx}'
    _atomic_write_bytes(target / 'prediction.csv', snap.csv_bytes)
    for path, data in snap.companion_state.items():
        if data is not None:
            _atomic_write_bytes(target / path.name, data)
    _atomic_write_bytes(target / 'validation.json', json.dumps(snap.report, ensure_ascii=False).encode())


def _restore_snapshot(pred_path: Path, snap: CandidateSnapshot | None) -> bool:
    if snap is None or not snap.csv_valid:
        return False
    _atomic_write_bytes(pred_path, snap.csv_bytes)
    for cpath, raw in snap.companion_state.items():
        if raw is None:
            cpath.unlink(missing_ok=True)
        else:
            _atomic_write_bytes(cpath, raw)
    return True


def _conflict_signature(report: dict[str, Any]) -> tuple[tuple[str, str], ...]:
    items = []
    for chk in report.get('checks', []):
        if chk.get('status') == 'fail' and chk.get('severity') == 'hard':
            items.append((str(chk.get('rule_id', '')), json.dumps(chk.get('observed', ''), sort_keys=True, ensure_ascii=False)))
    return tuple(sorted(items))


def route_repair_action(report: dict[str, Any]) -> dict[str, Any] | None:
    """Select targeted repair action for hard conflicts; return None when only pass/unknown."""
    hard_checks = [
        chk for chk in report.get('checks', [])
        if chk.get('status') == 'fail' and chk.get('severity') == 'hard'
    ]
    if not hard_checks:
        return None
    rules = [str(c.get('rule_id', '')) for c in hard_checks]

    if 'target_column_projection' in rules:
        action = 'reproject'
    elif any(r in rules for r in (
        'scalar_count_shape', 'scalar_count_recompute', 'scalar_count_value',
        'entity_deduplication', 'entity_record_upper_bound',
        'negation_unknown_leakage', 'ranking_top_n_bound', 'query_output_consistency',
        'numeric_format_pollution',
    )):
        action = 'local_sql_patch'
    elif any(r in rules for r in ('entity_display_pairing', 'field_selection_mismatch', 'field_ambiguity')):
        action = 'probe_candidates'
    elif any(r.startswith('metric_') or r in (
        'missing_coerced_to_zero', 'video_scope_conflict', 'video_entity_scope_conflict',
        'video_time_window_conflict', 'video_rules_only_direct_write',
    ) for r in rules):
        action = 'recheck_local_evidence'
    else:
        action = 'local_sql_patch'

    return {
        'action': action,
        'trigger_rules': rules,
        'hard_checks': hard_checks,
    }


def _append_repair_history(history_path: Path, entry: dict[str, Any]) -> None:
    history_path.parent.mkdir(parents=True, exist_ok=True)
    with history_path.open('a', encoding='utf-8') as handle:
        handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + '\n')


def _snapshot_from_file(
    pred_path: Path,
    report: dict[str, Any],
    *,
    source_kind: str,
    round_idx: int,
    companion_paths: list[Path] | None = None,
) -> CandidateSnapshot | None:
    if not pred_path.is_file():
        return None
    raw = pred_path.read_bytes()
    return CandidateSnapshot(
        csv_bytes=raw,
        sha256=hashlib.sha256(raw).hexdigest(),
        csv_valid=bool(raw.strip()) and valid_csv(pred_path),
        hard_fail_count=int(report.get('hard_fail_count', 0)),
        source_kind=source_kind,
        round_idx=round_idx,
        companion_state=_capture_companions(companion_paths),
        report=dict(report),
    )


def _is_strictly_better(cand: CandidateSnapshot | None, best: CandidateSnapshot | None) -> bool:
    if cand is None or not cand.csv_valid:
        return False
    if best is None or not best.csv_valid:
        return True
    return cand.hard_fail_count < best.hard_fail_count


def _is_worse(cand: CandidateSnapshot | None, best: CandidateSnapshot | None) -> bool:
    if best is None:
        return False
    if cand is None or not cand.csv_valid:
        return best.csv_valid
    return cand.hard_fail_count > best.hard_fail_count


async def run_bounded_repair_loop(
    *,
    task_id: str,
    attempt: int,
    prediction_file: Path,
    log_dir: Path,
    contract: OutputContract | None,
    budget: RepairBudget,
    repair_executor: Callable[[dict[str, Any], int], Awaitable[dict[str, Any]]],
    stats_provider: Callable[[], dict[str, Any] | None] | None = None,
    extra_checks_provider: Callable[[], list[dict[str, Any]] | None] | None = None,
    companion_paths: list[Path] | None = None,
    source_kind: str = 'sql_solver',
    enabled_features: set[str] | None = None,
) -> dict[str, Any]:
    """Run exception-safe bounded targeted repairs covering execution, stats, validation, and coupled rollbacks."""
    history_path = log_dir / 'repair_history.jsonl'
    stats = stats_provider() if stats_provider else None
    extra = extra_checks_provider() if extra_checks_provider else None
    report = validate_prediction(
        prediction_file, contract, independent_stats=stats, extra_checks=extra,
        task_id=task_id, enabled_features=enabled_features,
    )

    best = _snapshot_from_file(
        prediction_file, report, source_kind=source_kind, round_idx=budget.rounds_used,
        companion_paths=companion_paths,
    )
    archive = log_dir / 'repair' / f'attempt_{attempt}'
    before_evidence_digest = digest_json({'stats': stats, 'extra': extra})
    stop_reason = ''
    rollback_applied = False
    rounds_this_attempt = 0

    while True:
        plan = route_repair_action(report)
        if plan is None:
            stop_reason = 'no_hard_conflict'
            break

        can_run, why_not = budget.can_repair()
        if not can_run:
            stop_reason = why_not
            break

        if rounds_this_attempt == 0 and best is not None:
            _archive_candidate(archive, best)
        before_sha = best.sha256 if best and prediction_file.is_file() else (
            hashlib.sha256(prediction_file.read_bytes()).hexdigest() if prediction_file.is_file() else ''
        )
        before_status = report.get('status', 'unknown')
        before_hard = int(report.get('hard_fail_count', 0))
        t0 = time.monotonic()
        budget.rounds_used += 1
        rounds_this_attempt += 1
        round_idx = budget.rounds_used
        round_requests = 0
        phase = 'repair_executor'

        try:
            rem_wall = budget.remaining_wall_seconds()
            if rem_wall is not None:
                if rem_wall <= 0.0:
                    raise asyncio.TimeoutError('wall_clock_exhausted')
                exec_info = await asyncio.wait_for(repair_executor(plan, round_idx), timeout=rem_wall)
            else:
                exec_info = await repair_executor(plan, round_idx)

            exec_info = exec_info if isinstance(exec_info, dict) else {}
            round_requests = max(0, int(exec_info.get('requests_used', 0) or 0))
            budget.requests_used += round_requests

            if exec_info.get('timed_out') or exec_info.get('cancelled'):
                elapsed_s = round(time.monotonic() - t0, 4)
                restored = _restore_snapshot(prediction_file, best)
                if restored:
                    rollback_applied = True
                    report = dict(best.report) if best and best.report else report
                stop_reason = 'timed_out_or_cancelled'
                _append_repair_history(history_path, {
                    'task_id': task_id, 'attempt': attempt, 'round': round_idx,
                    'action': plan['action'], 'trigger_rules': plan['trigger_rules'],
                    'before_sha256': before_sha, 'after_sha256': best.sha256 if best else '',
                    'before_status': before_status, 'after_status': before_status,
                    'before_hard_fails': before_hard, 'after_hard_fails': before_hard,
                    'elapsed_s': elapsed_s, 'requests_used': round_requests,
                    'total_requests_used': budget.requests_used,
                    'new_evidence': False, 'outcome': 'aborted',
                    'rollback_applied': restored, 'stop_reason': stop_reason,
                    'recorded_at': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
                })
                break

            phase = 'stats_provider'
            stats = stats_provider() if stats_provider else None
            phase = 'extra_checks_provider'
            extra = extra_checks_provider() if extra_checks_provider else None
            after_evidence_digest = digest_json({'stats': stats, 'extra': extra})

            phase = 'validate_prediction'
            new_report = validate_prediction(
                prediction_file, contract, independent_stats=stats, extra_checks=extra,
                task_id=task_id, enabled_features=enabled_features,
            )
            phase = 'snapshot_and_compare'
            cand = _snapshot_from_file(
                prediction_file, new_report, source_kind=f"repair:{plan['action']}", round_idx=round_idx,
                companion_paths=companion_paths,
            )
            after_sha = cand.sha256 if cand else ''
            if cand is not None:
                _archive_candidate(archive, cand)

            # Strictly measure independent business/query evidence change — NEVER raw CSV byte hash change
            if 'new_evidence' in exec_info:
                has_new_evidence = bool(exec_info['new_evidence'])
            else:
                has_new_evidence = (
                    (after_evidence_digest != before_evidence_digest)
                    or bool(exec_info.get('evidence_changed'))
                )
            before_evidence_digest = after_evidence_digest
            elapsed_s = round(time.monotonic() - t0, 4)

            candidate_sha = after_sha
            if _is_strictly_better(cand, best) and after_sha != before_sha:
                best, report = cand, new_report
                if route_repair_action(report) is None:
                    stop_reason, outcome = 'no_hard_conflict', 'resolved'
                elif not has_new_evidence:
                    stop_reason, outcome = 'no_new_evidence', 'stalled'
                else:
                    stop_reason, outcome = '', 'progressed'
            else:
                if _is_worse(cand, best):
                    stop_reason, outcome = 'rollback_worse_candidate', 'worse_rolled_back'
                elif not has_new_evidence:
                    stop_reason, outcome = 'no_new_evidence', 'stalled'
                elif after_sha == before_sha:
                    stop_reason, outcome = 'unchanged_prediction_hash', 'unchanged'
                elif _conflict_signature(new_report) == _conflict_signature(report):
                    stop_reason, outcome = 'repeated_conflict_signature', 'repeated_conflict'
                else:
                    stop_reason, outcome = 'no_improvement', 'stalled'
                rollback_applied = _restore_snapshot(prediction_file, best)
                if rollback_applied:
                    after_sha = before_sha

            _append_repair_history(history_path, {
                'task_id': task_id, 'attempt': attempt, 'round': round_idx,
                'action': plan['action'], 'trigger_rules': plan['trigger_rules'],
                'before_sha256': before_sha, 'after_sha256': after_sha,
                'before_status': before_status, 'after_status': new_report.get('status', 'unknown'),
                'before_hard_fails': before_hard, 'after_hard_fails': int(new_report.get('hard_fail_count', 0)),
                'elapsed_s': elapsed_s, 'requests_used': round_requests,
                'total_requests_used': budget.requests_used,
                'new_evidence': has_new_evidence, 'outcome': outcome,
                'candidate_sha256': candidate_sha,
                'rollback_applied': rollback_applied, 'stop_reason': stop_reason or 'continue',
                'recorded_at': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
            })
            if stop_reason:
                break

        except asyncio.CancelledError:
            elapsed_s = round(time.monotonic() - t0, 4)
            restored = _restore_snapshot(prediction_file, best)
            if restored:
                rollback_applied = True
                report = dict(best.report) if best and best.report else report
            _append_repair_history(history_path, {
                'task_id': task_id, 'attempt': attempt, 'round': round_idx,
                'action': plan['action'], 'trigger_rules': plan['trigger_rules'],
                'failed_phase': phase,
                'before_sha256': before_sha, 'after_sha256': best.sha256 if best else '',
                'before_status': before_status, 'after_status': before_status,
                'before_hard_fails': before_hard, 'after_hard_fails': before_hard,
                'elapsed_s': elapsed_s, 'requests_used': round_requests, 'total_requests_used': budget.requests_used,
                'new_evidence': False, 'outcome': 'cancelled',
                'rollback_applied': restored, 'stop_reason': 'cancelled',
                'recorded_at': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
            })
            raise
        except asyncio.TimeoutError:
            elapsed_s = round(time.monotonic() - t0, 4)
            restored = _restore_snapshot(prediction_file, best)
            if restored:
                rollback_applied = True
                report = dict(best.report) if best and best.report else report
            stop_reason = 'wall_clock_exhausted'
            _append_repair_history(history_path, {
                'task_id': task_id, 'attempt': attempt, 'round': round_idx,
                'action': plan['action'], 'trigger_rules': plan['trigger_rules'],
                'failed_phase': phase,
                'before_sha256': before_sha, 'after_sha256': best.sha256 if best else '',
                'before_status': before_status, 'after_status': before_status,
                'before_hard_fails': before_hard, 'after_hard_fails': before_hard,
                'elapsed_s': elapsed_s, 'requests_used': round_requests, 'total_requests_used': budget.requests_used,
                'new_evidence': False, 'outcome': 'timed_out',
                'rollback_applied': restored, 'stop_reason': stop_reason,
                'recorded_at': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
            })
            break
        except Exception as exc:  # noqa: BLE001
            elapsed_s = round(time.monotonic() - t0, 4)
            restored = _restore_snapshot(prediction_file, best)
            if restored:
                rollback_applied = True
                report = dict(best.report) if best and best.report else report
            outcome_name = 'executor_exception' if phase == 'repair_executor' else 'evaluation_exception'
            stop_reason = outcome_name
            _append_repair_history(history_path, {
                'task_id': task_id, 'attempt': attempt, 'round': round_idx,
                'action': plan['action'], 'trigger_rules': plan['trigger_rules'],
                'failed_phase': phase,
                'before_sha256': before_sha, 'after_sha256': best.sha256 if best else '',
                'before_status': before_status, 'after_status': before_status,
                'before_hard_fails': before_hard, 'after_hard_fails': before_hard,
                'elapsed_s': elapsed_s, 'requests_used': round_requests, 'total_requests_used': budget.requests_used,
                'new_evidence': False, 'outcome': outcome_name,
                'error': f'{type(exc).__name__}: {exc}',
                'rollback_applied': restored, 'stop_reason': stop_reason,
                'recorded_at': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
            })
            break

    return {
        'task_id': task_id,
        'rounds_this_attempt': rounds_this_attempt,
        'total_rounds_used': budget.rounds_used,
        'total_requests_used': budget.requests_used,
        'stop_reason': stop_reason,
        'rollback_applied': rollback_applied,
        'final_report': report,
    }
