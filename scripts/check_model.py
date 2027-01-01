"""验证文本与多模态工具往返能力；支持 --dry-run 离线预览，严格限制单次最多4次物理HTTP发送 (T5, T6, A1, A2, D1, D2, D4.1)."""
from __future__ import annotations

import argparse
import base64
import inspect
import json
import os
import re
import secrets
import struct
import sys
import time
import zlib
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'champion/src/data_agent_baseline') not in sys.path:
    sys.path.insert(0, str(ROOT / 'champion/src/data_agent_baseline'))
from tools_v2.artifact_cache import atomic_json
from tools_v2.runtime_config import build_config_preview, model_routing_config, resolve_runtime_env

_COLOR_RGB: dict[str, tuple[int, int, int]] = {
    'RED': (255, 0, 0),
    'GREEN': (0, 255, 0),
    'BLUE': (0, 0, 255),
}
MULTIMODAL_COLOR_VOCAB: tuple[str, ...] = tuple(_COLOR_RGB.keys())
SYNTHETIC_IMAGE_SIZE: tuple[int, int] = (128, 128)

DEFAULT_ALLOWED_HOSTS: tuple[str, ...] = ('chat.ecnu.edu.cn',)
ROUTE_POLICY_VERSION = 'p10.1'
DEFAULT_CONFIRMED_MODEL_ALIASES: dict[str, tuple[str, ...]] = {
    'ecnu-plus': ('qwen4', 'qwen4-35b-a3b'),
    'ecnu-max': ('deepseek-flash',),
}
CANDIDATE_MODEL_ALIASES = DEFAULT_CONFIRMED_MODEL_ALIASES.copy()

_SECRET_MASK_RE = re.compile(
    r'(?i)(?:bearer\s+\S+|(?:api[_-]?key|token|secret|password|authorization|cookie)\s*[:=]\s*\S+|sk-[A-Za-z0-9_-]{8,})'
)


def _sanitize_error_text(
    text: str,
    *,
    secrets_to_mask: tuple[str, ...] = (),
    max_len: int = 160,
) -> str:
    cleaned = str(text or '').replace('\r', ' ').replace('\n', ' ').strip()
    for sec in secrets_to_mask:
        if sec:
            cleaned = cleaned.replace(sec, '[REDACTED]')
    cleaned = _SECRET_MASK_RE.sub('[REDACTED]', cleaned)
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len] + '...(truncated)'
    return cleaned


class _PreflightBudget:
    """Hard per-run preflight HTTP request budget checked before every physical send."""

    def __init__(self, *, total_limit: int = 4, per_capability_limit: int = 2):
        self.total_limit = int(total_limit)
        self.per_capability_limit = int(per_capability_limit)
        self.total_used = 0
        self.total_responded = 0
        self.per_used: dict[str, int] = {}
        self.per_responded: dict[str, int] = {}

    def consume(self, capability_key: str) -> tuple[bool, str]:
        cap_used = self.per_used.get(capability_key, 0)
        if cap_used >= self.per_capability_limit:
            return False, f'{capability_key} 请求预算耗尽 ({cap_used}/{self.per_capability_limit})'
        if self.total_used >= self.total_limit:
            return False, f'预检总请求预算耗尽 ({self.total_used}/{self.total_limit})'
        self.per_used[capability_key] = cap_used + 1
        self.total_used += 1
        return True, ''

    def record_response(self, capability_key: str) -> None:
        self.per_responded[capability_key] = self.per_responded.get(capability_key, 0) + 1
        self.total_responded += 1


def _validate_authorized_endpoint(
    api_url: str,
    allowed_hosts: tuple[str, ...] = DEFAULT_ALLOWED_HOSTS,
) -> tuple[bool, str]:
    raw = (api_url or '').strip()
    if not raw or any(ch.isspace() for ch in raw):
        return False, '模型端点 URL 不能为空或包含空白字符'
    if '?' in raw or '#' in raw:
        return False, '禁止模型端点包含 query 或 fragment'
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return False, '模型端点 URL 格式非法'
    if parsed.scheme.lower() != 'https':
        return False, f'仅允许 HTTPS 正式端点，当前 scheme={parsed.scheme!r}'
    if parsed.username is not None or parsed.password is not None:
        return False, '禁止模型端点包含用户信息字段 (userinfo)'
    try:
        port = parsed.port
    except ValueError:
        return False, '模型端点端口格式非法'
    if port is not None and port != 443:
        return False, f'未授权模型端点端口: {port}（仅允许默认 HTTPS 443）'
    host = (parsed.hostname or '').lower()
    if host not in {h.lower() for h in allowed_hosts}:
        return False, '未授权模型端点主机'
    if parsed.query or parsed.fragment:
        return False, '禁止模型端点包含 query 或 fragment'
    path = parsed.path.rstrip('/')
    if host == 'chat.ecnu.edu.cn' and path != '/open/api/v1':
        return False, 'ECNU 端点路径必须严格为 /open/api/v1'
    return True, ''


def _safe_report(value: Any, *secrets_to_mask: str) -> Any:
    if isinstance(value, dict):
        return {key: _safe_report(item, *secrets_to_mask) for key, item in value.items()}
    if isinstance(value, list):
        return [_safe_report(item, *secrets_to_mask) for item in value]
    if not isinstance(value, str):
        return value
    for secret in secrets_to_mask:
        if secret and (len(secret) >= 8 or value == secret):
            value = value.replace(secret, '[REDACTED]')
    value = re.sub(r'ECHO_(?:IMG|OK)_[0-9A-F]{12}', '[REDACTED]', value, flags=re.I)
    return _sanitize_error_text(value, max_len=256)


def _build_strict_session() -> requests.Session:
    """Create a requests.Session with 0 retries and 0 redirects at transport/adapter layer."""
    sess = requests.Session()
    sess.max_redirects = 0
    no_retry = Retry(
        total=0,
        connect=0,
        read=0,
        redirect=0,
        status=0,
        other=0,
        allowed_methods=False,
        raise_on_redirect=False,
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=no_retry)
    sess.mount('https://', adapter)
    sess.mount('http://', adapter)
    return sess


def make_synthetic_png_data_url(
    color: str = 'RED',
    *,
    width: int = SYNTHETIC_IMAGE_SIZE[0],
    height: int = SYNTHETIC_IMAGE_SIZE[1],
) -> str:
    """Generate a solid 128x128 RGB PNG data URL in memory (color exists only in pixels)."""
    key = color.upper()
    if key not in _COLOR_RGB:
        raise ValueError(f'合成探针颜色必须属于 {MULTIMODAL_COLOR_VOCAB}: {color!r}')
    rgb = _COLOR_RGB[key]

    def _chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data) & 0xFFFFFFFF)

    w, h = int(width), int(height)
    ihdr = struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)
    row = b'\x00' + bytes(rgb) * w
    idat = zlib.compress(row * h)
    png_bytes = b'\x89PNG\r\n\x1a\n' + _chunk(b'IHDR', ihdr) + _chunk(b'IDAT', idat) + _chunk(b'IEND', b'')
    return 'data:image/png;base64,' + base64.b64encode(png_bytes).decode('ascii')


def _build_body(
    model: str,
    messages: list[dict[str, Any]],
    thinking: str,
    *,
    text_enum: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    text_schema: dict[str, Any] = {'type': 'string'}
    if text_enum:
        text_schema['enum'] = list(text_enum)
    body: dict[str, Any] = {
        'model': model,
        'messages': messages,
        'tools': [{
            'type': 'function',
            'function': {
                'name': 'echo',
                'description': '提交指定文本以获取本次验证令牌。只有调用此工具才能取得令牌。',
                'parameters': {
                    'type': 'object',
                    'properties': {'text': text_schema},
                    'required': ['text'],
                },
            },
        }],
        'tool_choice': 'auto',
        'stream': False,
    }
    if thinking in {'enabled', 'disabled'}:
        body['thinking'] = {'type': thinking}
    elif thinking != 'default':
        raise ValueError('MODEL_SOLVER_THINKING 必须为 default/enabled/disabled')
    return body


def _normalize_confirmed_aliases(
    confirmed_aliases: Mapping[str, tuple[str, ...] | list[str]] | None,
) -> dict[str, tuple[str, ...]]:
    src = DEFAULT_CONFIRMED_MODEL_ALIASES if confirmed_aliases is None else confirmed_aliases
    out: dict[str, tuple[str, ...]] = {}
    for k, vals in src.items():
        k_norm = str(k).strip().lower()
        if not k_norm:
            continue
        cleaned = tuple(str(v).strip().lower() for v in vals if str(v).strip())
        if cleaned:
            out[k_norm] = cleaned
    return out


def classify_response_model(requested: str, response: object, aliases=DEFAULT_CONFIRMED_MODEL_ALIASES) -> str:
    if not isinstance(response, str) or not response.strip():
        return 'missing'
    request_name = requested.strip().lower()
    response_name = response.strip().lower()
    if response_name == request_name:
        return 'verified_exact'
    return 'verified_alias' if response_name in aliases.get(request_name, ()) else 'unverified'


def _classify_step_route(
    requested_model: str,
    response_data: dict[str, Any] | None,
    *,
    confirmed_aliases: dict[str, tuple[str, ...]],
) -> tuple[str, str, bool]:
    """Classify a single step response model field strictly without substring/prefix matching."""
    if not isinstance(response_data, dict):
        return '', 'missing', False
    raw_model = response_data.get('model')
    if not isinstance(raw_model, str) or not raw_model.strip():
        return '', 'missing', False
    resp_model = raw_model.strip()
    req_l = requested_model.strip().lower()
    status = classify_response_model(req_l, resp_model, confirmed_aliases)
    is_candidate = status == 'unverified' and resp_model.lower() in CANDIDATE_MODEL_ALIASES.get(req_l, ())
    return resp_model, status, is_candidate


def _combine_capability_route(
    *,
    requested_model: str,
    step1_data: dict[str, Any] | None,
    step2_data: dict[str, Any] | None,
    step2_attempted: bool,
    confirmed_aliases: dict[str, tuple[str, ...]],
) -> dict[str, Any]:
    s1_model, s1_status, s1_cand = _classify_step_route(
        requested_model, step1_data, confirmed_aliases=confirmed_aliases,
    )
    if not step2_attempted:
        return {
            'step1_response_model': s1_model,
            'step2_response_model': '',
            'step1_route_status': s1_status,
            'step2_route_status': 'unobserved',
            'route_consistency': 'single_step' if step1_data is not None else 'unobserved',
            'route_status': s1_status,
            'response_model': s1_model,
            'candidate_alias_match': s1_cand,
        }

    s2_model, s2_status, s2_cand = _classify_step_route(
        requested_model, step2_data, confirmed_aliases=confirmed_aliases,
    )
    if s1_status == 'missing' and s2_status == 'missing':
        consistency = 'missing'
        route_status = 'missing'
        summary_model = ''
    elif s1_model.lower() != s2_model.lower() or s1_status == 'missing' or s2_status == 'missing':
        consistency = 'inconsistent'
        route_status = 'inconsistent'
        summary_model = f'{s1_model or "<missing>"} -> {s2_model or "<missing>"}'
    else:
        consistency = 'consistent'
        route_status = s1_status
        summary_model = s2_model

    return {
        'step1_response_model': s1_model,
        'step2_response_model': s2_model,
        'step1_route_status': s1_status,
        'step2_route_status': s2_status,
        'route_consistency': consistency,
        'route_status': route_status,
        'response_model': summary_model,
        'candidate_alias_match': bool(s1_cand or s2_cand),
    }


def _safe_role_repr(role: Any) -> str | None:
    if role is None:
        return None
    if isinstance(role, str):
        r = role.strip()
        return r[:32] if len(r) <= 32 else f'str(len={len(r)})'
    return f'non_str({type(role).__name__})'


def _safe_observed_value(val: str, *, vocab: tuple[str, ...] | None) -> str:
    up = val.strip().upper()
    if vocab and up in vocab:
        return up
    if re.fullmatch(r'[A-Za-z0-9_-]{1,24}', up):
        return f'non_vocabulary:{up}'
    return f'non_vocabulary_text(len={len(val)})'


def _parse_first_choice_message(
    resp: Any,
    step_name: str,
    *,
    allowed_finish_reasons: set[str],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str | None, str | None, str, str]:
    try:
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        return None, None, None, None, f'{step_name} 返回非合法 JSON: {type(exc).__name__}', 'invalid_json'
    if not isinstance(data, dict):
        return None, None, None, None, f'{step_name} 响应体不是 JSON 对象', 'invalid_response_structure'
    choices = data.get('choices')
    if not isinstance(choices, list) or not choices:
        return None, data, None, None, f'{step_name} choices 为空或缺失', 'invalid_response_structure'
    first = choices[0]
    if not isinstance(first, dict) or not isinstance(first.get('message'), dict):
        return None, data, None, None, f'{step_name} choices[0].message 缺失或格式错误', 'invalid_response_structure'

    msg = first['message']
    role_repr = _safe_role_repr(msg.get('role'))
    finish_reason = first.get('finish_reason')
    fin_repr = finish_reason if isinstance(finish_reason, str) else (
        None if finish_reason is None else f'non_str({type(finish_reason).__name__})'
    )
    if not isinstance(finish_reason, str) or finish_reason not in allowed_finish_reasons:
        return (
            msg,
            data,
            fin_repr,
            role_repr,
            f'{step_name} finish_reason={fin_repr!r} 非法（允许 {sorted(allowed_finish_reasons)}）',
            'invalid_finish_reason',
        )
    if msg.get('role') != 'assistant':
        return (
            msg,
            data,
            fin_repr,
            role_repr,
            f'{step_name} message.role={role_repr!r} 必须为 assistant',
            'invalid_assistant_role',
        )
    return msg, data, fin_repr, role_repr, '', ''


def _inspect_step1_tool_calls(
    msg1: dict[str, Any],
    *,
    expected_arg_text: str,
    color_vocab: tuple[str, ...] | None,
) -> tuple[dict[str, Any] | None, dict[str, Any], str, str]:
    """Parse and diagnose step1 tool_calls with fine-grained, non-collapsing error categories."""
    diag: dict[str, Any] = {
        'tool_call_count': None,
        'tool_name_matched': None,
        'tool_id_present': None,
        'arguments_valid_json': None,
        'text_argument_present': None,
        'expected_color': expected_arg_text if color_vocab else None,
        'observed_color_category': None,
        'color_matched': None,
    }
    if 'tool_calls' not in msg1 or msg1.get('tool_calls') is None:
        diag['tool_call_count'] = 0
        return None, diag, 'step1 未返回 tool_calls', 'missing_tool_calls'
    calls = msg1.get('tool_calls')
    if not isinstance(calls, list):
        return None, diag, f'step1 tool_calls 类型非法: {type(calls).__name__}', 'invalid_tool_calls_type'
    diag['tool_call_count'] = len(calls)
    if not calls:
        return None, diag, 'step1 tool_calls 为空列表', 'missing_tool_calls'
    if len(calls) != 1:
        return None, diag, f'step1 期望 1 个工具调用，实际返回 {len(calls)} 个', 'invalid_tool_call_count'

    call = calls[0]
    if not isinstance(call, dict) or call.get('type') not in (None, 'function'):
        return None, diag, 'step1 tool_calls[0] 结构或 type 非法', 'invalid_response_structure'
    fn = call.get('function')
    if not isinstance(fn, dict):
        return None, diag, 'step1 tool_calls[0].function 缺失或非对象', 'invalid_response_structure'

    call_id = call.get('id')
    id_ok = isinstance(call_id, str) and bool(call_id.strip())
    diag['tool_id_present'] = id_ok

    fn_name = fn.get('name')
    name_ok = (fn_name == 'echo')
    diag['tool_name_matched'] = name_ok

    # Inspect arguments independently so partial failure metadata is preserved in report
    raw_args = fn.get('arguments')
    parsed_args: Any = None
    arg_err: tuple[str, str] | None = None
    if not isinstance(raw_args, str) or not raw_args.strip():
        diag['arguments_valid_json'] = False
        arg_err = ('invalid_arguments_json', 'step1 tool arguments 缺失或非 JSON 字符串')
    else:
        try:
            parsed_args = json.loads(raw_args)
            diag['arguments_valid_json'] = True
        except (ValueError, TypeError):
            diag['arguments_valid_json'] = False
            arg_err = ('invalid_arguments_json', 'step1 tool arguments 不是合法 JSON')

    if arg_err is None and not isinstance(parsed_args, dict):
        arg_err = ('invalid_arguments_type', f'step1 tool arguments 解析结果非 JSON 对象 ({type(parsed_args).__name__})')

    if arg_err is None and isinstance(parsed_args, dict):
        if 'text' not in parsed_args or parsed_args.get('text') is None:
            diag['text_argument_present'] = False
            arg_err = ('missing_text_argument', 'step1 echo 参数缺少 text 字段')
        elif not isinstance(parsed_args.get('text'), str):
            diag['text_argument_present'] = True
            arg_err = ('invalid_text_argument_type', f'step1 echo.text 类型非法: {type(parsed_args.get("text")).__name__}')
        else:
            raw_text = parsed_args['text'].strip()
            if not raw_text:
                diag['text_argument_present'] = False
                arg_err = ('missing_text_argument', 'step1 echo.text 为空字符串')
            else:
                diag['text_argument_present'] = True
                obs_up = raw_text.upper()
                if color_vocab is not None:
                    diag['observed_color_category'] = _safe_observed_value(raw_text, vocab=color_vocab)
                    if obs_up not in color_vocab:
                        diag['color_matched'] = False
                        arg_err = ('invalid_color_vocabulary', f'step1 返回颜色不在候选集 {list(color_vocab)} 内')
                    elif obs_up != expected_arg_text.upper():
                        diag['color_matched'] = False
                        arg_err = ('color_mismatch', f'step1 颜色识别不匹配 (expected={expected_arg_text}, observed={obs_up})')
                    else:
                        diag['color_matched'] = True
                elif obs_up != expected_arg_text.upper():
                    arg_err = ('tool_argument_mismatch', 'step1 echo.text 未匹配期望值')

    if not name_ok:
        safe_fn = fn_name if isinstance(fn_name, str) and re.fullmatch(r'[A-Za-z0-9_.-]{1,40}', fn_name) else type(fn_name).__name__
        return None, diag, f'step1 调用了错误工具: {safe_fn!r}', 'wrong_tool_name'
    if not id_ok:
        return None, diag, 'step1 tool_call 缺少非空 id', 'missing_tool_call_id'
    if arg_err is not None:
        return None, diag, arg_err[1], arg_err[0]
    return call, diag, '', ''


def _classify_http_status(status_code: int) -> tuple[str, str]:
    if 300 <= status_code < 400:
        return 'http_redirect', 'redirect_blocked'
    if status_code in (401, 403):
        return 'auth_error', 'auth_failed'
    if status_code == 429:
        return 'rate_limited', 'rate_limited'
    if status_code >= 500:
        return 'server_error', 'server_error'
    return 'http_error', 'http_error'


def _supports_kwarg(fn: Any, kwarg: str) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for p in sig.parameters.values():
        if p.kind == inspect.Parameter.VAR_KEYWORD or p.name == kwarg:
            return True
    return False


def _send_single_request(
    *,
    capability_key: str,
    step_name: str,
    url: str,
    body: dict[str, Any],
    headers: dict[str, str],
    budget: _PreflightBudget,
    session: requests.Session | None,
    post_fn: Any,
) -> tuple[Any | None, dict[str, Any] | None]:
    """Consume budget BEFORE physical send; block redirects/retries strictly."""
    ok_budget, budget_msg = budget.consume(capability_key)
    if not ok_budget:
        return None, {
            'failed_step': step_name,
            'sent': False,
            'responded': False,
            'error_type': 'budget_exhausted',
            'stop_reason': 'budget_exhausted',
            'error': budget_msg,
        }

    try:
        if post_fn is not None:
            kwargs: dict[str, Any] = {'json': body, 'headers': headers, 'timeout': (15, 60)}
            if _supports_kwarg(post_fn, 'allow_redirects'):
                kwargs['allow_redirects'] = False
            resp = post_fn(url, **kwargs)
        else:
            assert session is not None
            resp = session.post(url, json=body, headers=headers, timeout=(15, 60), allow_redirects=False)
    except requests.TooManyRedirects as exc:
        resp_obj = getattr(exc, 'response', None)
        code = getattr(resp_obj, 'status_code', None)
        if code is not None:
            budget.record_response(capability_key)
        out_err: dict[str, Any] = {
            'failed_step': step_name,
            'sent': True,
            'responded': code is not None,
            'error_type': 'http_redirect',
            'stop_reason': 'redirect_blocked',
            'error': f'{step_name} 触发重定向拦截: {type(exc).__name__}',
        }
        if code is not None:
            out_err['http_status'] = int(code)
        return None, out_err
    except requests.Timeout as exc:
        return None, {
            'failed_step': step_name,
            'sent': True,
            'responded': False,
            'error_type': 'timeout',
            'stop_reason': 'request_timeout',
            'error': f'{step_name} 请求超时: {type(exc).__name__}',
        }
    except requests.ConnectionError as exc:
        return None, {
            'failed_step': step_name,
            'sent': True,
            'responded': False,
            'error_type': 'connection_error',
            'stop_reason': 'connection_error',
            'error': f'{step_name} 连接失败: {type(exc).__name__}',
        }
    except requests.RequestException as exc:
        return None, {
            'failed_step': step_name,
            'sent': True,
            'responded': False,
            'error_type': 'request_exception',
            'stop_reason': 'request_exception',
            'error': f'{step_name} 请求异常: {type(exc).__name__}',
        }

    budget.record_response(capability_key)
    code = int(getattr(resp, 'status_code', 0) or 0)
    if code != 200:
        err_type, stop_reason = _classify_http_status(code)
        return None, {
            'failed_step': step_name,
            'sent': True,
            'responded': True,
            'http_status': code,
            'error_type': err_type,
            'stop_reason': stop_reason,
            'error': f'{step_name} HTTP {code} ({stop_reason})',
        }
    return resp, None


def _run_tool_roundtrip(
    *,
    capability_key: str,
    api_url: str,
    api_key: str,
    model: str,
    thinking: str,
    user_content: Any,
    expected_arg_text: str,
    tool_return_token: str,
    budget: _PreflightBudget,
    confirmed_aliases: dict[str, tuple[str, ...]],
    color_vocab: tuple[str, ...] | None = None,
    session: requests.Session | None = None,
    post_fn: Any = None,
) -> dict[str, Any]:
    """Execute strict 2-step tool-call + tool-result roundtrip without retries or redirects."""
    url = api_url.strip().rstrip('/') + '/chat/completions'
    headers = {'Authorization': f'Bearer {api_key}'}
    messages: list[dict[str, Any]] = [
        {'role': 'system', 'content': (
            '第一步必须通过函数调用接口调用一次 echo，不能用普通文本代替。'
            '收到工具结果后停止调用工具，仅原样输出工具返回的令牌。'
        )},
        {'role': 'user', 'content': user_content},
    ]
    t0 = time.monotonic()
    requests_attempted = 0
    responses_received = 0
    data1: dict[str, Any] | None = None
    data2: dict[str, Any] | None = None
    step2_attempted = False
    step1_http_status: int | None = None
    step2_http_status: int | None = None
    step1_fin: str | None = None
    step2_fin: str | None = None
    step1_role: str | None = None
    step2_role: str | None = None
    step2_token_matched: bool | None = None
    step1_diag: dict[str, Any] = {
        'tool_call_count': None,
        'tool_name_matched': None,
        'tool_id_present': None,
        'arguments_valid_json': None,
        'text_argument_present': None,
        'expected_color': expected_arg_text if color_vocab else None,
        'observed_color_category': None,
        'color_matched': None,
    }

    def _build_cap_result(
        *,
        capability_status: str,
        failed_step: str | None,
        error_type: str | None,
        stop_reason: str,
        error: str | None = None,
    ) -> dict[str, Any]:
        route_info = _combine_capability_route(
            requested_model=model,
            step1_data=data1,
            step2_data=data2,
            step2_attempted=step2_attempted,
            confirmed_aliases=confirmed_aliases,
        )
        route_status = route_info['route_status']
        if capability_status != 'PASS':
            admission_status = 'FAIL'
        elif route_status in ('verified_exact', 'verified_alias') and route_info['route_consistency'] == 'consistent':
            admission_status = 'PASS'
        else:
            admission_status = 'BLOCKED'

        http_status = step2_http_status if step2_http_status is not None else step1_http_status
        finish_reason = step2_fin if step2_fin is not None else step1_fin
        assistant_role = step2_role if step2_role is not None else step1_role
        out: dict[str, Any] = {
            'status': admission_status,
            'capability_status': capability_status,
            'route_status': route_status,
            'admission_status': admission_status,
            'requested_model': model,
            'step1_response_model': route_info['step1_response_model'],
            'step2_response_model': route_info['step2_response_model'],
            'step1_route_status': route_info['step1_route_status'],
            'step2_route_status': route_info['step2_route_status'],
            'route_consistency': route_info['route_consistency'],
            'response_model': route_info['response_model'],
            'candidate_alias_match': route_info['candidate_alias_match'],
            'failed_step': failed_step,
            'requests_used': requests_attempted,
            'requests_attempted': requests_attempted,
            'responses_received': responses_received,
            'http_status': http_status,
            'step1_http_status': step1_http_status,
            'step2_http_status': step2_http_status,
            'finish_reason': finish_reason,
            'step1_finish_reason': step1_fin,
            'step2_finish_reason': step2_fin,
            'assistant_role': assistant_role,
            'step1_assistant_role': step1_role,
            'step2_assistant_role': step2_role,
            **step1_diag,
            'step2_token_matched': step2_token_matched,
            'elapsed_s': round(time.monotonic() - t0, 3),
            'error_type': error_type,
            'stop_reason': stop_reason,
        }
        if error:
            out['error'] = _sanitize_error_text(error, secrets_to_mask=(api_key, tool_return_token))
        if route_info['candidate_alias_match']:
            out['candidate_alias_note'] = (
                f'requested={model!r}, observed={route_info["response_model"]!r} '
                '(matches official series hint; unconfirmed for admission)'
            )
        elif route_status in ('unverified', 'inconsistent') and route_info['response_model']:
            out['model_alias_note'] = f'requested={model!r}, response={route_info["response_model"]!r}'
        return out

    resp1, send_err1 = _send_single_request(
        capability_key=capability_key,
        step_name='step1',
        url=url,
        body=_build_body(model, messages, thinking, text_enum=color_vocab),
        headers=headers,
        budget=budget,
        session=session,
        post_fn=post_fn,
    )
    if send_err1 is not None:
        if send_err1.get('sent'):
            requests_attempted += 1
        if send_err1.get('responded'):
            responses_received += 1
        step1_http_status = send_err1.get('http_status')
        return _build_cap_result(
            capability_status='FAIL',
            failed_step='step1',
            error_type=send_err1['error_type'],
            stop_reason=send_err1['stop_reason'],
            error=send_err1['error'],
        )
    requests_attempted += 1
    responses_received += 1
    step1_http_status = int(getattr(resp1, 'status_code', 200))

    msg1, data1, step1_fin, step1_role, err1, err_type1 = _parse_first_choice_message(
        resp1, 'step1', allowed_finish_reasons={'tool_calls'},
    )
    if msg1 is not None:
        matched_call, step1_diag, call_err, call_err_type = _inspect_step1_tool_calls(
            msg1, expected_arg_text=expected_arg_text, color_vocab=color_vocab,
        )
        content = msg1.get('content')
        step1_diag['step1_has_text'] = isinstance(content, str) and bool(content.strip())
        step1_diag['step1_tool_error'] = call_err_type or None
        step1_diag['step1_tool_valid'] = matched_call is not None
    if err1 or msg1 is None:
        return _build_cap_result(
            capability_status='FAIL',
            failed_step='step1',
            error_type=err_type1 or 'invalid_response_structure',
            stop_reason=err_type1 or 'invalid_response_structure',
            error=err1,
        )
    if call_err or matched_call is None:
        return _build_cap_result(
            capability_status='FAIL',
            failed_step='step1',
            error_type=call_err_type or 'invalid_response_structure',
            stop_reason='tool_validation_failed',
            error=call_err,
        )

    # Step 2: send tool result token back and verify clean finish_reason='stop' consuming it
    messages.append(msg1)
    messages.append({
        'role': 'tool',
        'tool_call_id': matched_call['id'],
        'content': tool_return_token,
    })
    step2_attempted = True
    resp2, send_err2 = _send_single_request(
        capability_key=capability_key,
        step_name='step2',
        url=url,
        body=_build_body(model, messages, thinking, text_enum=color_vocab),
        headers=headers,
        budget=budget,
        session=session,
        post_fn=post_fn,
    )
    if send_err2 is not None:
        if send_err2.get('sent'):
            requests_attempted += 1
        if send_err2.get('responded'):
            responses_received += 1
        step2_http_status = send_err2.get('http_status')
        return _build_cap_result(
            capability_status='FAIL',
            failed_step='step2',
            error_type=send_err2['error_type'],
            stop_reason=send_err2['stop_reason'],
            error=send_err2['error'],
        )
    requests_attempted += 1
    responses_received += 1
    step2_http_status = int(getattr(resp2, 'status_code', 200))

    msg2, data2, step2_fin, step2_role, err2, err_type2 = _parse_first_choice_message(
        resp2, 'step2', allowed_finish_reasons={'stop'},
    )
    if err2 or msg2 is None:
        return _build_cap_result(
            capability_status='FAIL',
            failed_step='step2',
            error_type=err_type2 or 'invalid_response_structure',
            stop_reason=err_type2 or 'invalid_response_structure',
            error=err2,
        )

    if msg2.get('tool_calls'):
        return _build_cap_result(
            capability_status='FAIL',
            failed_step='step2',
            error_type='unexpected_second_tool_call',
            stop_reason='tool_validation_failed',
            error='step2 未结束而是继续返回 tool_calls（疑似工具死循环）',
        )

    content2 = msg2.get('content')
    if not isinstance(content2, str) or not content2.strip():
        return _build_cap_result(
            capability_status='FAIL',
            failed_step='step2',
            error_type='empty_final_content',
            stop_reason='tool_validation_failed',
            error='step2 assistant content 为空',
        )

    step2_token_matched = (tool_return_token in content2)
    if not step2_token_matched:
        return _build_cap_result(
            capability_status='FAIL',
            failed_step='step2',
            error_type='missing_tool_return_token',
            stop_reason='tool_validation_failed',
            error='step2 终答未包含工具返回随机令牌',
        )

    res = _build_cap_result(
        capability_status='PASS',
        failed_step=None,
        error_type=None,
        stop_reason='passed',
    )
    if res['admission_status'] == 'BLOCKED':
        res['stop_reason'] = f"route_admission_blocked:{res['route_status']}"
    return res


def _skipped_capability(model: str, stop_reason: str) -> dict[str, Any]:
    return {
        'status': 'skipped',
        'capability_status': 'skipped',
        'route_status': 'unobserved',
        'admission_status': 'skipped',
        'requested_model': model,
        'step1_response_model': '',
        'step2_response_model': '',
        'step1_route_status': 'unobserved',
        'step2_route_status': 'unobserved',
        'route_consistency': 'unobserved',
        'response_model': '',
        'candidate_alias_match': False,
        'failed_step': None,
        'requests_used': 0,
        'requests_attempted': 0,
        'responses_received': 0,
        'http_status': None,
        'finish_reason': None,
        'assistant_role': None,
        'elapsed_s': 0.0,
        'error_type': None,
        'stop_reason': stop_reason,
    }


def _aggregate_overall_route(results: dict[str, Any]) -> tuple[str, str]:
    ran = [c for c in results.values() if c.get('capability_status') != 'skipped']
    if not ran:
        return 'unobserved', 'unobserved'
    statuses = [str(c.get('route_status', 'unverified')) for c in ran]
    consistencies = [str(c.get('route_consistency', 'unobserved')) for c in ran]
    if 'inconsistent' in statuses or 'inconsistent' in consistencies:
        return 'inconsistent', 'inconsistent'
    if 'missing' in statuses:
        return 'missing', 'missing'
    if 'unverified' in statuses:
        overall_cons = 'consistent' if all(x == 'consistent' for x in consistencies) else 'partial'
        return 'unverified', overall_cons
    if all(s == 'verified_exact' for s in statuses):
        overall_cons = 'consistent' if all(x == 'consistent' for x in consistencies) else 'partial'
        return 'verified_exact', overall_cons
    if all(s in ('verified_exact', 'verified_alias') for s in statuses):
        overall_cons = 'consistent' if all(x == 'consistent' for x in consistencies) else 'partial'
        return 'verified_alias', overall_cons
    return 'unverified', 'partial'


def _route_policy_metadata(confirmed_aliases: dict[str, tuple[str, ...]]) -> dict[str, Any]:
    return {
        'policy_version': ROUTE_POLICY_VERSION,
        'confirmed_aliases': {k: list(v) for k, v in sorted(confirmed_aliases.items())},
        'candidate_aliases': {k: list(v) for k, v in sorted(CANDIDATE_MODEL_ALIASES.items())},
    }


def run_preflight_checks(
    *,
    api_url: str,
    api_key: str,
    text_model: str,
    video_model: str,
    thinking: str,
    post_fn: Any = None,
    session: requests.Session | None = None,
    image_color: str | None = None,
    allowed_hosts: tuple[str, ...] = DEFAULT_ALLOWED_HOSTS,
    budget: _PreflightBudget | None = None,
    confirmed_aliases: Mapping[str, tuple[str, ...] | list[str]] | None = None,
) -> dict[str, Any]:
    """Run fail-fast bounded text+tool and multimodal+tool roundtrip checks (<= 4 total requests)."""
    t_total0 = time.monotonic()
    img_model = video_model.strip() or text_model
    req_models = {'text': text_model, 'video': img_model}
    norm_aliases = _normalize_confirmed_aliases(confirmed_aliases)
    route_policy = _route_policy_metadata(norm_aliases)

    ok_endpoint, ep_err = _validate_authorized_endpoint(api_url, allowed_hosts=allowed_hosts)
    if not ok_endpoint:
        return {
            'checked_at': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
            'status': 'FAIL',
            'capability_status': 'FAIL',
            'route_status': 'unobserved',
            'route_consistency': 'unobserved',
            'admission_status': 'FAIL',
            'route_policy': route_policy,
            'requested_model': req_models,
            'response_model': {'text': '', 'video': ''},
            'failed_step': 'endpoint_validation',
            'requests_used': {'text': 0, 'video': 0},
            'requests_attempted': {'text': 0, 'video': 0},
            'responses_received': {'text': 0, 'video': 0},
            'total_requests_used': 0,
            'total_requests_attempted': 0,
            'total_responses_received': 0,
            'elapsed_s': round(time.monotonic() - t_total0, 3),
            'error_type': 'unauthorized_endpoint',
            'stop_reason': 'unauthorized_endpoint',
            'error': _sanitize_error_text(ep_err, secrets_to_mask=(api_key,)),
            'api_url': '[REJECTED]',
            'text_model': text_model,
            'video_model': img_model,
            'solver_thinking': thinking,
            'capabilities': {
                'text_tool_roundtrip': _skipped_capability(text_model, 'unauthorized_endpoint'),
                'multimodal_tool_roundtrip': _skipped_capability(img_model, 'unauthorized_endpoint'),
            },
        }

    text_token = f'ECHO_OK_{secrets.token_hex(6).upper()}'
    img_token = f'ECHO_IMG_{secrets.token_hex(6).upper()}'
    chosen_color = (image_color or secrets.choice(MULTIMODAL_COLOR_VOCAB)).upper()
    if chosen_color not in _COLOR_RGB:
        raise ValueError(f'合成探针颜色必须属于 {MULTIMODAL_COLOR_VOCAB}: {chosen_color!r}')
    active_budget = budget or _PreflightBudget(total_limit=4, per_capability_limit=2)

    owns_session = (post_fn is None and session is None)
    active_session = _build_strict_session() if owns_session else session

    results: dict[str, Any] = {}
    try:
        text_res = _run_tool_roundtrip(
            capability_key='text_tool_roundtrip',
            api_url=api_url,
            api_key=api_key,
            model=text_model,
            thinking=thinking,
            user_content='请调用 echo 工具，参数 text 为 OK；收到工具返回后，在最终回复中原样包含工具返回的令牌。',
            expected_arg_text='OK',
            tool_return_token=text_token,
            budget=active_budget,
            confirmed_aliases=norm_aliases,
            session=active_session,
            post_fn=post_fn,
        )
        results['text_tool_roundtrip'] = text_res

        # Fail fast (A2): never send multimodal request when text preflight failed
        if text_res.get('capability_status') != 'PASS':
            results['multimodal_tool_roundtrip'] = _skipped_capability(
                img_model, f"skipped_after_text_failure:{text_res.get('stop_reason', 'failed')}",
            )
        else:
            results['multimodal_tool_roundtrip'] = _run_tool_roundtrip(
                capability_key='multimodal_tool_roundtrip',
                api_url=api_url,
                api_key=api_key,
                model=img_model,
                thinking=thinking,
                user_content=[
                    {
                        'type': 'text',
                        'text': (
                            '请观察附图的主色调。'
                            '仅从 RED、GREEN、BLUE 三个候选值中选择一个。'
                            '调用 echo 工具，将 text 参数设置为选中的大写英文颜色词。'
                            '收到工具返回后，在最终回复中原样返回工具提供的令牌。'
                        ),
                    },
                    {'type': 'image_url', 'image_url': {'url': make_synthetic_png_data_url(chosen_color)}},
                ],
                expected_arg_text=chosen_color,
                tool_return_token=img_token,
                budget=active_budget,
                confirmed_aliases=norm_aliases,
                color_vocab=MULTIMODAL_COLOR_VOCAB,
                session=active_session,
                post_fn=post_fn,
            )
    finally:
        if owns_session and active_session is not None:
            active_session.close()

    img_res = results['multimodal_tool_roundtrip']
    cap_pass = (
        text_res.get('capability_status') == 'PASS'
        and img_res.get('capability_status') == 'PASS'
    )
    overall_route, overall_consistency = _aggregate_overall_route(results)
    if not cap_pass:
        admission_status = 'FAIL'
    elif (
        text_res.get('admission_status') == 'PASS'
        and img_res.get('admission_status') == 'PASS'
    ):
        admission_status = 'PASS'
    else:
        admission_status = 'BLOCKED'

    first_fail = next(
        ((cap_name, cap) for cap_name, cap in results.items() if cap.get('capability_status') == 'FAIL'),
        None,
    )
    first_blocked = next(
        ((cap_name, cap) for cap_name, cap in results.items() if cap.get('admission_status') == 'BLOCKED'),
        None,
    )
    if first_fail:
        failed_step = f"{first_fail[0]}:{first_fail[1].get('failed_step')}"
        error_type = first_fail[1].get('error_type')
        stop_reason = first_fail[1].get('stop_reason') or 'failed'
    elif admission_status == 'BLOCKED':
        failed_step = f"{first_blocked[0]}:route_admission" if first_blocked else 'route_admission'
        error_type = 'route_not_admitted'
        stop_reason = f'route_admission_blocked:{overall_route}'
    else:
        failed_step = None
        error_type = None
        stop_reason = 'all_passed'

    alias_notes = {
        k: c.get('candidate_alias_note') or c.get('model_alias_note')
        for k, c in results.items()
        if c.get('candidate_alias_note') or c.get('model_alias_note')
    }
    report: dict[str, Any] = {
        'checked_at': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
        'status': admission_status,
        'capability_status': 'PASS' if cap_pass else 'FAIL',
        'route_status': overall_route,
        'route_consistency': overall_consistency,
        'admission_status': admission_status,
        'route_policy': route_policy,
        'requested_model': req_models,
        'response_model': {
            'text': text_res.get('response_model', ''),
            'video': img_res.get('response_model', ''),
        },
        'failed_step': failed_step,
        'requests_used': {
            'text': int(text_res.get('requests_used', 0)),
            'video': int(img_res.get('requests_used', 0)),
        },
        'requests_attempted': {
            'text': int(text_res.get('requests_attempted', 0)),
            'video': int(img_res.get('requests_attempted', 0)),
        },
        'responses_received': {
            'text': int(text_res.get('responses_received', 0)),
            'video': int(img_res.get('responses_received', 0)),
        },
        'total_requests_used': int(text_res.get('requests_used', 0)) + int(img_res.get('requests_used', 0)),
        'total_requests_attempted': int(text_res.get('requests_attempted', 0)) + int(img_res.get('requests_attempted', 0)),
        'total_responses_received': int(text_res.get('responses_received', 0)) + int(img_res.get('responses_received', 0)),
        'elapsed_s': round(time.monotonic() - t_total0, 3),
        'error_type': error_type,
        'stop_reason': stop_reason,
        'api_url': api_url,
        'text_model': text_model,
        'video_model': img_model,
        'solver_thinking': thinking,
        'probe_spec': {
            'image_size': list(SYNTHETIC_IMAGE_SIZE),
            'color_candidates': list(MULTIMODAL_COLOR_VOCAB),
            'probe_note': '单次三选一纯色探针存在 1/3 随机猜中概率，仅作基础能力门槛，不作为完整视觉可靠性证明。',
        },
        'capabilities': results,
    }
    if alias_notes:
        report['model_alias_notes'] = alias_notes
    return _safe_report(report, api_key, text_token, img_token)


def _save_preflight_reports(report: dict[str, Any], *, root: Path = ROOT) -> Path:
    stamp = datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d_%H%M%S_%f')
    uniq = secrets.token_hex(3)
    archive_dir = root / 'docs/optimization/preflight_reports'
    archive_dir.mkdir(parents=True, exist_ok=True)
    stamped_path = archive_dir / f'model-check-{stamp}_{uniq}.json'
    latest_path = root / 'docs/model-check.json'
    report_with_path = {**report, 'report_path': str(stamped_path.relative_to(root))}
    atomic_json(stamped_path, report_with_path)
    atomic_json(latest_path, report_with_path)
    return stamped_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry-run', action='store_true', help='仅预览将检查的路由模型与能力，不发送真实请求')
    parser.add_argument('--stdout-only', action='store_true', help='交由调用者保存预检报告')
    args = parser.parse_args(argv)

    try:
        resolved = resolve_runtime_env(ROOT, os.environ)
    except ValueError as err:
        raise SystemExit(str(err))

    api_url = resolved['MODEL_API_URL']
    route = model_routing_config(resolved)
    # Keep the existing four-request ceiling: one text tool roundtrip on the
    # executor and one multimodal tool roundtrip on the reasoning model.
    text_model = route.get('MODEL_EXECUTION_NAME', resolved['MODEL_NAME'])
    video_model = route.get('MODEL_REASONING_NAME', resolved.get('MODEL_VIDEO_NAME', ''))
    thinking = resolved['MODEL_SOLVER_THINKING']
    route_policy = _route_policy_metadata(_normalize_confirmed_aliases(None))

    if args.dry_run:
        preview = build_config_preview(resolved, root=ROOT)
        if not _validate_authorized_endpoint(api_url)[0]:
            preview['api_url'] = '[REJECTED]'
        print(json.dumps(_safe_report({
            'dry_run': True,
            **preview,
            'text_model': text_model,
            'video_model': video_model or text_model,
            'planned_capabilities': ['text_tool_roundtrip', 'multimodal_tool_roundtrip'],
            'route_policy': route_policy,
        }, resolved.get('MODEL_API_KEY', '')), ensure_ascii=False, indent=2))
        return 0

    key = resolved.get('MODEL_API_KEY', '').strip()
    if not key:
        raise SystemExit('未配置 MODEL_API_KEY。请在本机 .env 或终端设置真实令牌后重试。')

    budget = _PreflightBudget(total_limit=4, per_capability_limit=2)
    t_start = time.monotonic()
    try:
        report = run_preflight_checks(
            api_url=api_url,
            api_key=key,
            text_model=text_model,
            video_model=video_model,
            thinking=thinking,
            budget=budget,
        )
    except Exception as exc:  # noqa: BLE001
        img_model = video_model.strip() or text_model
        text_att = int(budget.per_used.get('text_tool_roundtrip', 0))
        img_att = int(budget.per_used.get('multimodal_tool_roundtrip', 0))
        text_resp = int(budget.per_responded.get('text_tool_roundtrip', 0))
        img_resp = int(budget.per_responded.get('multimodal_tool_roundtrip', 0))
        report = {
            'checked_at': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
            'status': 'FAIL',
            'capability_status': 'FAIL',
            'route_status': 'unobserved',
            'route_consistency': 'unobserved',
            'admission_status': 'FAIL',
            'route_policy': route_policy,
            'requested_model': {'text': text_model, 'video': img_model},
            'response_model': {'text': '', 'video': ''},
            'failed_step': 'preflight_runner',
            'requests_used': {'text': text_att, 'video': img_att},
            'requests_attempted': {'text': text_att, 'video': img_att},
            'responses_received': {'text': text_resp, 'video': img_resp},
            'total_requests_used': int(budget.total_used),
            'total_requests_attempted': int(budget.total_used),
            'total_responses_received': int(budget.total_responded),
            'elapsed_s': round(time.monotonic() - t_start, 3),
            'error_type': type(exc).__name__,
            'stop_reason': 'unhandled_exception',
            'error': type(exc).__name__,
            'api_url': api_url if _validate_authorized_endpoint(api_url)[0] else '[REJECTED]',
            'text_model': text_model,
            'video_model': img_model,
            'solver_thinking': thinking,
            'capabilities': {
                'text_tool_roundtrip': _skipped_capability(text_model, 'unhandled_exception'),
                'multimodal_tool_roundtrip': _skipped_capability(img_model, 'unhandled_exception'),
            },
        }

    report['model_routing'] = route['KDD_MODEL_ROUTING']
    if route['KDD_MODEL_ROUTING'] == 'roles':
        report.update(reasoning_model=video_model, execution_model=text_model)
    report = _safe_report(report, key)
    if not args.stdout_only:
        saved = _save_preflight_reports(report, root=ROOT)
        report = {**report, 'report_path': str(saved.relative_to(ROOT))}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report.get('admission_status') != 'PASS':
        if report.get('admission_status') == 'BLOCKED':
            raise SystemExit(
                f"模型预检能力通过但实验准入被阻断 (route_status={report.get('route_status')})，禁止进入正式实验。"
            )
        raise SystemExit('模型预检未全链路通过（文本与多模态工具往返及实验准入均须 PASS）。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
