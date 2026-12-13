"""Shared HTTP request limit, stage budget enforcement, and ledger across clients (T3)."""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import math
import os
import threading
import time
import weakref
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import httpx
from loguru import logger

_limits: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
_pacers: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
_now = time.monotonic
_sleep = asyncio.sleep

_current_stage_ctx: contextvars.ContextVar[str] = contextvars.ContextVar('kdd_model_stage', default='other')
_http_budget_charged_ctx: contextvars.ContextVar[bool] = contextvars.ContextVar('kdd_http_budget_charged', default=False)


class BudgetExhaustedError(RuntimeError):
    """Raised when the process-wide stage HTTP request ceiling is exhausted."""


class StageRequestBudget:
    """Thread- and asyncio-safe shared HTTP request budget across all tasks, retries, and model stages."""

    def __init__(self, max_requests: int | None = None):
        if max_requests is not None and int(max_requests) <= 0:
            max_requests = None
        self.max_requests: int | None = int(max_requests) if max_requests is not None else None
        self._lock = threading.Lock()
        self.total_http_attempts: int = 0
        self.http_retries: int = 0
        self.by_stage: dict[str, int] = {}
        self.by_task: dict[str, dict[str, int]] = {}
        self.exhausted: bool = False

    def remaining(self) -> int | None:
        if self.max_requests is None:
            return None
        with self._lock:
            return max(0, self.max_requests - self.total_http_attempts)

    def consume_or_raise(self, *, stage: str = 'other', is_retry: bool = False, task_id: str = '-') -> int:
        with self._lock:
            if self.max_requests is not None and self.total_http_attempts >= self.max_requests:
                self.exhausted = True
                raise BudgetExhaustedError(
                    f'stage_request_budget_exhausted:{self.total_http_attempts}/{self.max_requests}'
                )
            self.total_http_attempts += 1
            if is_retry:
                self.http_retries += 1
            st = stage or 'other'
            self.by_stage[st] = self.by_stage.get(st, 0) + 1
            tid = task_id or '-'
            tentry = self.by_task.setdefault(tid, {'attempts': 0, 'retries': 0})
            tentry['attempts'] += 1
            if is_retry:
                tentry['retries'] += 1
            if st not in tentry:
                tentry[st] = 0
            tentry[st] += 1
            return self.total_http_attempts

    def snapshot(self, task_id: str | None = None) -> dict:
        with self._lock:
            base = {
                'max_requests': self.max_requests,
                'total_http_attempts': self.total_http_attempts,
                'http_retries': self.http_retries,
                'by_stage': dict(self.by_stage),
                'exhausted': self.exhausted,
            }
            if task_id is not None:
                t = dict(self.by_task.get(task_id) or {})
                attempts = int(t.get('attempts', 0))
                retries = int(t.get('retries', 0))
                solver_att = int(t.get('solver', 0))
                repair_att = int(t.get('repair', 0))
                aux_att = max(0, attempts - solver_att - repair_att)
                base['task'] = {
                    'task_id': task_id,
                    'http_attempts': attempts,
                    'http_retries': retries,
                    'solver_http_attempts': solver_att,
                    'repair_http_attempts': repair_att,
                    'auxiliary_http_attempts': aux_att,
                }
            return base


_stage_budget: StageRequestBudget | None = None
_stage_budget_env_limit: int | None = None
_stage_budget_pinned: bool = False
_stage_budget_lock = threading.Lock()


def _parse_env_stage_limit() -> int | None:
    raw = os.environ.get('KDD_MAX_STAGE_REQUESTS', '').strip()
    if not raw:
        return None
    try:
        val = int(raw)
        return val if val > 0 else None
    except ValueError:
        return None


def configure_stage_budget(max_requests: int | None = None, *, pinned: bool = True) -> StageRequestBudget:
    global _stage_budget, _stage_budget_env_limit, _stage_budget_pinned
    with _stage_budget_lock:
        eff = max_requests if max_requests is not None else _parse_env_stage_limit()
        _stage_budget = StageRequestBudget(eff)
        _stage_budget_env_limit = eff
        _stage_budget_pinned = pinned
        return _stage_budget


def reset_stage_budget() -> StageRequestBudget:
    global _stage_budget, _stage_budget_env_limit, _stage_budget_pinned
    with _stage_budget_lock:
        _stage_budget_pinned = False
        _stage_budget_env_limit = _parse_env_stage_limit()
        _stage_budget = StageRequestBudget(_stage_budget_env_limit)
        return _stage_budget


def get_stage_budget() -> StageRequestBudget:
    global _stage_budget, _stage_budget_env_limit
    with _stage_budget_lock:
        if _stage_budget is None:
            _stage_budget_env_limit = _parse_env_stage_limit()
            _stage_budget = StageRequestBudget(_stage_budget_env_limit)
        elif not _stage_budget_pinned:
            cur_env = _parse_env_stage_limit()
            if cur_env != _stage_budget_env_limit:
                _stage_budget_env_limit = cur_env
                _stage_budget = StageRequestBudget(cur_env)
        return _stage_budget


@contextlib.contextmanager
def model_stage(stage: str):
    tok = _current_stage_ctx.set(stage or 'other')
    try:
        yield
    finally:
        _current_stage_ctx.reset(tok)


def _current_task_id() -> str:
    task_context = getattr(logger, '_zz_task_id_ctx', None)
    return task_context.get() if task_context else '-'


async def _pace_request() -> None:
    """Smooth request starts across clients; RPM=0 leaves throughput unchanged."""
    rpm = float(os.environ.get('MODEL_RPM', '0'))
    if not math.isfinite(rpm) or rpm < 0:
        raise ValueError('MODEL_RPM must be finite and nonnegative')
    if rpm == 0:
        return
    loop = asyncio.get_running_loop()
    if loop not in _pacers:
        _pacers[loop] = (asyncio.Lock(), [0.0])
    lock, next_start = _pacers[loop]
    async with lock:
        delay = next_start[0] - _now()
        if delay > 0:
            await _sleep(delay)
        next_start[0] = _now() + 60.0 / rpm


def _retry_delay(value: str, attempt: int) -> float:
    try:
        delay = float(value)
        if math.isfinite(delay):
            return max(0.0, delay)
    except ValueError:
        pass
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        return max(0.0, (date - datetime.now(timezone.utc)).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return min(5.0 * 2**attempt, 60.0)


def _record_request(response, *, attempt, elapsed, queue_wait, stream):
    """Record timing, stage, retry flag, and provider usage for all stages, never prompts or headers."""
    directory = os.environ.get('TEMP_DIR')
    if not directory:
        return
    try:
        try:
            payload = {} if stream else response.json()
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        usage = payload.get('usage') or {}
        if not isinstance(usage, dict):
            usage = {}
        safe_usage = {k: usage[k] for k in (
            'prompt_tokens', 'completion_tokens', 'total_tokens',
            'prompt_cache_hit_tokens', 'prompt_cache_miss_tokens',
        ) if isinstance(usage.get(k), (int, float))}
        details = usage.get('prompt_tokens_details') or {}
        if isinstance(details, dict) and isinstance(details.get('cached_tokens'), (int, float)):
            safe_usage['cached_prompt_tokens'] = details['cached_tokens']
        try:
            requested_model = json.loads(response.request.content).get('model')
        except (ValueError, TypeError, AttributeError, httpx.RequestNotRead):
            requested_model = os.environ.get('MODEL_NAME')
        record = {
            'timestamp': datetime.now(timezone.utc).isoformat(),
            'task_id': _current_task_id(),
            'stage': _current_stage_ctx.get(),
            'is_retry': bool(attempt > 0),
            'requested_model': requested_model,
            'response_model': str(payload.get('model', ''))[:128],
            'host': response.request.url.host,
            'status': response.status_code, 'retry_attempt': attempt,
            'service_seconds': round(elapsed, 6),
            'queue_seconds': round(queue_wait, 6), 'stream': stream,
            'usage': safe_usage,
        }
        destination = Path(directory) / 'logs/model_requests.jsonl'
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open('a', encoding='utf-8') as output:
            output.write(json.dumps(record, ensure_ascii=False) + '\n')
    except (OSError, ValueError, TypeError, AttributeError):
        logger.warning('模型请求统计未能写入；不影响求解。')


def _semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    if loop not in _limits:
        limit = int(os.environ.get('MODEL_MAX_CONCURRENCY', '3'))
        if limit < 1:
            raise ValueError('MODEL_MAX_CONCURRENCY must be positive')
        _limits[loop] = asyncio.Semaphore(limit)
    return _limits[loop]


class _LimitedStream(httpx.AsyncByteStream):
    def __init__(self, stream: httpx.AsyncByteStream, semaphore: asyncio.Semaphore):
        self.stream = stream
        self.semaphore = semaphore
        self.closed = False

    async def __aiter__(self):
        try:
            async for chunk in self.stream:
                yield chunk
        finally:
            await self.aclose()

    async def aclose(self):
        if not self.closed:
            self.closed = True
            try:
                await self.stream.aclose()
            finally:
                self.semaphore.release()


_TRANSIENT_TRANSPORT_ERRORS = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.ReadTimeout,
    httpx.RemoteProtocolError,
    httpx.ReadError,
    httpx.PoolTimeout,
)


class RetryPolicy:
    def __init__(self):
        self.transport_limit = int(os.environ.get('MODEL_HTTP_TRANSPORT_RETRIES', '5'))
        self.rate_limit = int(os.environ.get('MODEL_HTTP_429_RETRIES', '5'))
        self.transport = self.rate = 0

    @property
    def attempt(self) -> int:
        return self.transport + self.rate

    def transport_delay(self, error: Exception) -> float | None:
        if self.transport >= self.transport_limit:
            return None
        delay = min(3.0 * 2 ** min(self.transport, 4), 45.0)
        self.transport += 1
        logger.warning('模型传输异常 {}，{} 秒后重试（{}/{}）',
                       type(error).__name__, delay, self.transport, self.transport_limit)
        return delay

    def response_delay(self, response: httpx.Response) -> float | None:
        if response.status_code != 429 or self.rate >= self.rate_limit:
            return None
        delay = _retry_delay(response.headers.get('Retry-After', ''), self.rate)
        self.rate += 1
        logger.warning('模型接口 HTTP 429，{} 秒后重试（{}/{}）', delay, self.rate, self.rate_limit)
        return delay


def limit_http_client(client: httpx.AsyncClient) -> httpx.AsyncClient:
    """Limit all requests, enforce shared stage budget across attempts, retain permits through bodies."""
    original_send = client.send

    async def send(request, *, stream=False, **kwargs):
        semaphore = _semaphore()
        policy = RetryPolicy()
        while True:
            queued_at = _now()
            await semaphore.acquire()
            handed_to_stream = False
            try:
                await _pace_request()
                get_stage_budget().consume_or_raise(stage=_current_stage_ctx.get(),
                                                    is_retry=policy.attempt > 0, task_id=_current_task_id())
                started_at = _now()
                tok = _http_budget_charged_ctx.set(True)
                try:
                    response = await original_send(request, stream=stream, **kwargs)
                except _TRANSIENT_TRANSPORT_ERRORS as exc:
                    delay = policy.transport_delay(exc)
                    if delay is None:
                        raise
                else:
                    _record_request(response, attempt=policy.attempt, elapsed=_now() - started_at,
                                    queue_wait=started_at - queued_at, stream=stream)
                    delay = policy.response_delay(response)
                    if delay is None:
                        if stream and not response.is_closed:
                            response.stream = _LimitedStream(response.stream, semaphore)
                            handed_to_stream = True
                        return response
                    await response.aclose()
                finally:
                    _http_budget_charged_ctx.reset(tok)
            finally:
                if not handed_to_stream:
                    semaphore.release()
            await _sleep(delay)

    client.send = send
    return client
