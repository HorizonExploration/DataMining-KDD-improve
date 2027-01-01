"""solver_progress.py — Trajectory-calibrated convergence control for lite Solver (P12 L2).

Tracks per-task Solver progress across attempts without hardcoding a fixed 15/20-explore
cutoff and without changing serialized tool definitions sent to the model.
"""
from __future__ import annotations

import hashlib
import re
import threading
import time as _time_mod
from pathlib import Path
from typing import Any


class SolverConvergenceStop(RuntimeError):
    """Raised before a Solver model request when bounded no-progress stop triggers."""

    def __init__(self, reason: str, detail: str = ''):
        self.reason = reason
        self.detail = detail
        super().__init__(f'{reason}: {detail}' if detail else reason)


_SCHEMA_RECOVERY_ERROR_RE = re.compile(
    r'(?i)(?:no\s+such\s+table|no\s+such\s+column|binder\s+error|catalog\s+error|'
    r'table\s+with\s+name\b|does\s+not\s+have\s+a\s+column|referenced\s+column|column\s+.+\s+not\s+found)',
)


def normalize_explore_template(sql: str) -> str:
    """Normalize SQL / pseudo-command for duplicate-exploration detection."""
    s = str(sql or '').strip()
    if s.startswith('\\'):
        return ' '.join(s.casefold().split())
    tpl = re.sub(r"'(?:''|[^'])*'|\b\d+(?:\.\d+)?\b", '?', s)
    return ' '.join(tpl.casefold().split())


def _is_schema_recovery_error(text: str) -> bool:
    return bool(_SCHEMA_RECOVERY_ERROR_RE.search(text or ''))


def _normalize_run_error_sig(text: str) -> str:
    lines = [ln.strip() for ln in str(text or '').splitlines() if ln.strip()]
    err_lines = [
        ln for ln in lines
        if any(tok in ln for tok in ('Error:', 'FAILED:', 'Exception', 'Binder Error', 'Catalog Error', 'no such'))
    ]
    core = err_lines[-1] if err_lines else (lines[-1] if lines else '')
    core = re.sub(r'\d+', '#', core)
    return core[:180]


def solver_reserve(request_cap: int) -> int:
    """Lite allowance for reading, editing, running and submitting a solution."""
    if request_cap >= 8:
        return min(14, max(4, round(request_cap * 0.2)))
    return max(2, request_cap // 3)


class SolverProgressController:
    """Shared per-task convergence tracker used in *lite* mode across attempts."""

    def __init__(
        self,
        *,
        task_id: str,
        request_cap: int = 80,
        task_wall_cap: float | None = None,
        wall_deadline: float | None = None,
        reserve_requests: int | None = None,
        max_stalled_after_narrow: int = 4,
        max_no_progress_turns: int = 10,
        max_recovery_grants: int = 2,
    ):
        self.task_id = task_id
        self.request_cap = max(1, int(request_cap))
        self.task_wall_cap = float(task_wall_cap) if task_wall_cap is not None and task_wall_cap > 0 else None
        self.wall_deadline = wall_deadline
        if reserve_requests is not None:
            self.reserve_requests = max(1, int(reserve_requests))
        else:
            self.reserve_requests = solver_reserve(self.request_cap)
        if self.task_wall_cap is not None:
            self.reserve_wall_seconds = min(300.0, max(30.0, self.task_wall_cap * 0.15))
        else:
            self.reserve_wall_seconds = 0.0
        self.max_stalled_after_narrow = max(2, int(max_stalled_after_narrow))
        self.max_no_progress_turns = max(4, int(max_no_progress_turns))
        self.max_recovery_grants = max(0, int(max_recovery_grants))

        self._lock = threading.Lock()
        self.execution_lock = threading.Lock()
        self.execution_hashes: tuple[str, str] | None = None
        self.model_requests = 0
        self.tool_calls = 0
        self.explore_calls = 0
        self.valid_edits = 0
        self.run_count = 0
        self.has_valid_csv = False
        self.last_csv_sha256 = ''
        self.last_solver_sha256 = ''

        self._explore_templates: dict[str, int] = {}
        self.consecutive_no_progress_turns = 0
        self.consecutive_same_run_error = 0
        self._last_run_error_sig = ''

        self.soft_nudge_sent = False
        self.narrowed = False
        self.recovery_explore_budget = 0
        self.recovery_grants = 0
        self.rejected_explore_calls = 0
        self.stalled_turns_after_narrow = 0
        self.stop_reason = ''

        self._turn_pending = False
        self._turn_had_tools = False
        self._turn_valid_edit = False
        self._turn_valid_csv = False
        self._turn_unique_explore = False
        self._turn_dup_explore = False
        self._turn_edit_failed = False

    def _remaining_wall(self) -> float | None:
        if self.wall_deadline is None:
            return None
        return max(0.0, self.wall_deadline - _time_mod.monotonic())

    def _enter_narrow_if_needed(self) -> bool:
        """Must be called with self._lock held."""
        if self.has_valid_csv or self.recovery_explore_budget > 0:
            return False
        rem_req = max(0, self.request_cap - self.model_requests)
        rem_wall = self._remaining_wall()
        wall_low = (
            rem_wall is not None
            and self.reserve_wall_seconds > 0.0
            and rem_wall <= self.reserve_wall_seconds
        )
        req_low = rem_req <= self.reserve_requests and self.request_cap >= 4
        dup_stall = self.valid_edits == 0 and self.consecutive_no_progress_turns >= 6
        if req_low or wall_low or dup_stall:
            self.narrowed = True
        return self.narrowed

    def acquire_explore_slot(self) -> tuple[bool, str]:
        """Atomically check and consume recovery budget or reject explore_data before SQL runs."""
        with self._lock:
            if self.recovery_explore_budget > 0:
                self.recovery_explore_budget -= 1
                return True, ''
            if self._enter_narrow_if_needed():
                self.rejected_explore_calls += 1
                return False, (
                    f'requests={self.model_requests}/{self.request_cap}, '
                    f'edits={self.valid_edits}, runs={self.run_count}'
                )
            return True, ''

    def _finalize_pending_turn_locked(self) -> None:
        """Finalize previous turn's tool outcomes after all tools of that turn ran."""
        if not self._turn_pending:
            return
        had_progress = self._turn_valid_edit or self._turn_valid_csv
        if had_progress:
            self.consecutive_no_progress_turns = 0
            self.stalled_turns_after_narrow = 0
        else:
            stalled_explore = self._turn_dup_explore and not self._turn_unique_explore
            stalled_turn = (not self._turn_had_tools) or self._turn_edit_failed or stalled_explore
            if stalled_turn or self.narrowed:
                self.consecutive_no_progress_turns += 1
            if self.narrowed:
                self.stalled_turns_after_narrow += 1
        self._enter_narrow_if_needed()
        self._turn_pending = False
        self._turn_had_tools = False
        self._turn_valid_edit = False
        self._turn_valid_csv = False
        self._turn_unique_explore = False
        self._turn_dup_explore = False
        self._turn_edit_failed = False

    def before_model_request(self) -> None:
        with self._lock:
            self._finalize_pending_turn_locked()
            if self.stop_reason:
                raise SolverConvergenceStop(self.stop_reason)
            if self.narrowed and not self.has_valid_csv:
                if self.stalled_turns_after_narrow >= self.max_stalled_after_narrow:
                    self.stop_reason = 'convergence_no_progress'
                    raise SolverConvergenceStop(
                        self.stop_reason,
                        f'stalled {self.stalled_turns_after_narrow} turns after narrowing without valid prediction',
                    )
            if self.consecutive_same_run_error >= 4 and not self.has_valid_csv:
                self.stop_reason = 'convergence_repeated_error'
                raise SolverConvergenceStop(
                    self.stop_reason,
                    f'repeated run_solver error: {self._last_run_error_sig}',
                )
            if self.consecutive_no_progress_turns >= self.max_no_progress_turns and not self.has_valid_csv:
                self.stop_reason = 'convergence_stalled'
                raise SolverConvergenceStop(
                    self.stop_reason,
                    f'no progress for {self.consecutive_no_progress_turns} consecutive turns',
                )

    def after_model_request(self, raw_tool_names: list[str]) -> None:
        with self._lock:
            self.model_requests += 1
            self.tool_calls += len(raw_tool_names)
            self._turn_pending = True
            self._turn_had_tools = bool(raw_tool_names)

    def note_explore_call(self, sql: str, result_text: str) -> str:
        """Record an allowed explore_data call and return an optional one-time soft convergence note."""
        tpl = normalize_explore_template(sql)
        with self._lock:
            self.explore_calls += 1
            count = self._explore_templates.get(tpl, 0) + 1
            self._explore_templates[tpl] = count
            if count >= 2:
                self._turn_dup_explore = True
            else:
                self._turn_unique_explore = True

            rem_req = max(0, self.request_cap - self.model_requests)
            if (
                not self.has_valid_csv
                and not self.soft_nudge_sent
                and (count >= 4 or rem_req <= self.reserve_requests + 4 or self.consecutive_no_progress_turns >= 4)
            ):
                self.soft_nudge_sent = True
                return (
                    f"[收敛提示] 当前已消耗 {self.model_requests}/{self.request_cap} 轮请求且尚未产出 prediction.csv。"
                    "请尽快合并探查，用 edit_solver 写入 SQL 并调用 run_solver 验证可执行初稿。"
                )
            return ''

    def note_edit_result(self, *, success: bool, new_text: str | None = None) -> None:
        with self._lock:
            if success and new_text is not None:
                sha = hashlib.sha256(new_text.encode('utf-8')).hexdigest()
                if sha != self.last_solver_sha256:
                    self.last_solver_sha256 = sha
                    self.valid_edits += 1
                    self._turn_valid_edit = True
                else:
                    self._turn_edit_failed = True
            else:
                self._turn_edit_failed = True

    def note_run_result(self, *, status: str, output_text: str, pred_path: Path | None = None) -> str:
        """Record run_solver execution outcome and unlock one bounded schema check if needed."""
        note = ''
        with self._lock:
            self.run_count += 1
            if status == 'OK':
                self.consecutive_same_run_error = 0
                self._last_run_error_sig = ''
                self.has_valid_csv = True
                self.recovery_explore_budget = 0
                if pred_path is not None and pred_path.is_file():
                    try:
                        sha = hashlib.sha256(pred_path.read_bytes()).hexdigest()
                        if sha != self.last_csv_sha256:
                            self.last_csv_sha256 = sha
                            self._turn_valid_csv = True
                    except OSError:
                        self._turn_valid_csv = True
                else:
                    self._turn_valid_csv = True
                return note

            sig = 'NO_OUTPUT' if status == 'NO OUTPUT' else (_normalize_run_error_sig(output_text) or 'FAILED')
            if sig == self._last_run_error_sig:
                self.consecutive_same_run_error += 1
            else:
                self._last_run_error_sig = sig
                self.consecutive_same_run_error = 1

            rem_req = max(0, self.request_cap - self.model_requests)
            if (
                status == 'FAILED'
                and _is_schema_recovery_error(output_text)
                and self.narrowed
                and rem_req >= 2
                and self.recovery_grants < self.max_recovery_grants
                and self.recovery_explore_budget <= 0
            ):
                self.recovery_explore_budget = 1
                self.recovery_grants += 1
                self.stalled_turns_after_narrow = 0
                note = (
                    '[run_solver 收敛恢复] 检测到缺失表或列名错误，已临时允许 1 次定向 explore_data '
                    '核对真实 schema，核对后请立即用 edit_solver 修改并运行 run_solver。'
                )
        return note

    def summary(self) -> dict[str, Any]:
        with self._lock:
            self._finalize_pending_turn_locked()
            return {
                'request_cap': self.request_cap,
                'reserve_requests': self.reserve_requests,
                'model_requests': self.model_requests,
                'tool_calls': self.tool_calls,
                'explore_calls': self.explore_calls,
                'valid_edits': self.valid_edits,
                'run_count': self.run_count,
                'has_valid_csv': self.has_valid_csv,
                'narrowed': self.narrowed,
                'recovery_grants': self.recovery_grants,
                'rejected_explore_calls': self.rejected_explore_calls,
                'stalled_turns_after_narrow': self.stalled_turns_after_narrow,
                'consecutive_no_progress_turns': self.consecutive_no_progress_turns,
                'stop_reason': self.stop_reason,
            }
