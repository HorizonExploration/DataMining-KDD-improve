"""Unified three-tier configuration resolution: explicit env > .env file > fallback defaults (T5)."""
from __future__ import annotations

import math
import os
import re
from pathlib import Path
from typing import Any, Mapping

from dotenv import dotenv_values

from tools_v2.quality_config import DOC_DEFAULTS, DOC_OPTIONS, DATA_QUALITY_DEFAULTS, DATA_QUALITY_KEYS, DEFAULT_SOLVER_PROMPT, resolve_quality_settings

ECNU_REASONING_MODEL = 'ecnu-max'
ECNU_EXECUTION_MODEL = 'ecnu-plus'
DEFAULT_ROUTING = 'auto'

MANAGED_CONFIG_KEYS = (
    'MODEL_API_URL',
    'MODEL_NAME',
    'MODEL_VIDEO_NAME',
    'KDD_MODEL_ROUTING',
    'MODEL_REASONING_NAME',
    'MODEL_EXECUTION_NAME',
    'MODEL_API_KEY',
    'ASR_BACKEND',
    'MAX_PARALLEL',
    'MODEL_MAX_CONCURRENCY',
    'MODEL_RPM',
    'MODEL_HTTP_429_RETRIES',
    'MODEL_HTTP_TRANSPORT_RETRIES',
    'MODEL_HTTP_TIMEOUT',
    'MODEL_HTTP_CONNECT_TIMEOUT',
    'MODEL_THINKING_FORMAT',
    'MODEL_API_PROFILE',
    'MODEL_SOLVER_THINKING',
    'MODEL_VERSION_LABEL',
    'KDD_DOC_CACHE_MODE',
    'KDD_DOC_CACHE_DIR',
    'KDD_QUALITY_FEATURES',
    'KDD_SOLVER_PROMPT',
    'KDD_JOIN_DIAGNOSTICS',
    *DATA_QUALITY_KEYS,
    *DOC_OPTIONS,
    'KDD_REPAIR_LIMIT',
    'KDD_SOLVER_REQUEST_LIMIT',
    'KDD_MAX_STAGE_REQUESTS',
    'KDD_TASK_WALL_SECONDS',
    'KDD_RUN_TIMEOUT',
)


def fallback_defaults(root: Path) -> dict[str, str]:
    root = Path(root).resolve()
    return {
        'MODEL_API_URL': 'https://chat.ecnu.edu.cn/open/api/v1',
        'MODEL_NAME': 'ecnu-plus',
        'MODEL_VIDEO_NAME': '',
        'KDD_MODEL_ROUTING': DEFAULT_ROUTING,
        'MODEL_REASONING_NAME': ECNU_REASONING_MODEL,
        'MODEL_EXECUTION_NAME': ECNU_EXECUTION_MODEL,
        'MODEL_API_KEY': '',
        'ASR_BACKEND': 'local',
        'MAX_PARALLEL': '1',
        'MODEL_MAX_CONCURRENCY': '3',
        'MODEL_RPM': '0',
        'MODEL_HTTP_429_RETRIES': '5',
        'MODEL_HTTP_TRANSPORT_RETRIES': '5',
        'MODEL_HTTP_TIMEOUT': '300',
        'MODEL_HTTP_CONNECT_TIMEOUT': '5',
        'MODEL_THINKING_FORMAT': 'legacy',
        'MODEL_API_PROFILE': 'openai',
        'MODEL_SOLVER_THINKING': 'default',
        'MODEL_VERSION_LABEL': '',
        'KDD_DOC_CACHE_MODE': 'off',
        'KDD_DOC_CACHE_DIR': str(root / 'cache/doc_extract'),
        'KDD_QUALITY_FEATURES': '',
        'KDD_SOLVER_PROMPT': DEFAULT_SOLVER_PROMPT,
        'KDD_JOIN_DIAGNOSTICS': '0',
        **DATA_QUALITY_DEFAULTS,
        **DOC_DEFAULTS,
        'KDD_REPAIR_LIMIT': '',
        'KDD_SOLVER_REQUEST_LIMIT': '80',
        'KDD_MAX_STAGE_REQUESTS': '0',
        'KDD_TASK_WALL_SECONDS': '',
        'KDD_RUN_TIMEOUT': '',
    }


def model_routing_config(env: Mapping[str, str]) -> dict[str, str]:
    """Resolve role routing once for launch, direct clients and experiment identity."""
    mode = env.get('KDD_MODEL_ROUTING', DEFAULT_ROUTING).strip()
    if mode == 'auto':
        ecnu = (env.get('MODEL_API_PROFILE', 'openai') == 'openai'
                and env.get('MODEL_NAME') in {'ecnu-plus', 'ecnu-max'}
                and env.get('MODEL_VIDEO_NAME', '').strip() in {'', 'ecnu-max'})
        mode = 'roles' if ecnu else 'task'
    if mode == 'task':
        return {'KDD_MODEL_ROUTING': 'task'}
    if mode != 'roles':
        raise ValueError('KDD_MODEL_ROUTING must be auto, roles or task')
    reasoning = env.get('MODEL_REASONING_NAME', ECNU_REASONING_MODEL).strip()
    execution = env.get('MODEL_EXECUTION_NAME', ECNU_EXECUTION_MODEL).strip()
    if not reasoning or not execution:
        raise ValueError('roles requires MODEL_REASONING_NAME and MODEL_EXECUTION_NAME')
    if env.get('MODEL_API_PROFILE') == 'deepseek' and {reasoning, execution} & {'ecnu-max', 'ecnu-plus'}:
        raise ValueError('ECNU role models require MODEL_API_PROFILE=openai')
    return {'KDD_MODEL_ROUTING': mode, 'MODEL_REASONING_NAME': reasoning,
            'MODEL_EXECUTION_NAME': execution}


def role_label(config: Mapping[str, str]) -> str:
    """Describe a recorded role pair without reinterpreting old task manifests."""
    if config.get('KDD_MODEL_ROUTING') != 'roles':
        return ''
    return f"reasoning={config['MODEL_REASONING_NAME']}|execution={config['MODEL_EXECUTION_NAME']}"


def resolve_runtime_env(
    root: Path,
    caller_env: Mapping[str, str] | None = None,
    *,
    env_file: Path | str | None = None,
) -> dict[str, str]:
    """Resolve KDD config strictly: explicit caller env > KDD_ENV_FILE/.env > fallback defaults.

    Never guesses whether a value was caller-specified by comparing values against defaults.
    """
    root = Path(root).resolve()
    caller = dict(os.environ if caller_env is None else caller_env)
    cfg_file = Path(env_file) if env_file is not None else Path(caller.get('KDD_ENV_FILE', str(root / '.env')))
    file_vals = dotenv_values(cfg_file) if cfg_file.is_file() else {}
    defaults = fallback_defaults(root)
    # A blank video model or quality switch explicitly opts out of the ECNU preset.
    allow_blank = {'MODEL_API_KEY', 'MODEL_VIDEO_NAME', 'KDD_QUALITY_FEATURES'}
    overrides: dict[str, str] = {}
    for key in MANAGED_CONFIG_KEYS:
        value = file_vals.get(key)
        if key in caller:
            overrides[key] = str(caller[key])
        elif value is not None and (value or key in allow_blank):
            overrides[key] = value

    profile = overrides.get('MODEL_API_PROFILE', defaults['MODEL_API_PROFILE'])
    model = overrides.get('MODEL_NAME', defaults['MODEL_NAME'])
    ecnu = profile == 'openai' and model in ('ecnu-plus', 'ecnu-max')
    if ecnu:
        defaults.update(MODEL_VIDEO_NAME='ecnu-max', KDD_QUALITY_FEATURES='lite')
    if overrides.get('KDD_QUALITY_FEATURES', defaults['KDD_QUALITY_FEATURES']).strip().lower() == 'lite':
        defaults.update(KDD_MAX_STAGE_REQUESTS='5000', KDD_TASK_WALL_SECONDS='5400')
        if ecnu:
            defaults.update(MAX_PARALLEL='4', MODEL_MAX_CONCURRENCY='2', KDD_DOC_CACHE_MODE='readwrite',
                            MODEL_THINKING_FORMAT='ecnu', MODEL_SOLVER_THINKING='disabled')
    resolved = {**defaults, **overrides}

    resolved.update(model_routing_config(resolved))
    quality = resolve_quality_settings(resolved)
    resolved.update({key: quality[field] for key, (field, _) in DOC_OPTIONS.items()})
    resolved.update({key: quality[field] for key, field in DATA_QUALITY_KEYS.items()})
    resolved['KDD_QUALITY_FEATURES'] = quality['features_str']
    resolved['KDD_SOLVER_PROMPT'] = quality['solver_prompt']
    resolved['KDD_JOIN_DIAGNOSTICS'] = str(int(quality['join_diagnostics']))
    resolved['KDD_REPAIR_LIMIT'] = str(quality['repair_limit'])

    validate_runtime_env(resolved, root=root)
    return resolved


def resolve_run_timeout(raw: str | None, *, default: str = '24h') -> str:
    """Resolve KDD_RUN_TIMEOUT safely, falling back on None or blank strings and validating syntax."""
    val = str(raw or '').strip()
    if not val:
        return default
    if not re.fullmatch(r'\d+(?:\.\d+)?[smhd]?', val):
        raise ValueError(f'KDD_RUN_TIMEOUT 格式非法: {val!r}（示例: 30m, 2h, 24h）')
    return val


def validate_runtime_env(env: Mapping[str, str], *, root: Path | None = None) -> None:
    for key in ('MODEL_HTTP_429_RETRIES', 'MODEL_HTTP_TRANSPORT_RETRIES'):
        if int(env[key]) < 0:
            raise ValueError(f'{key} 必须是非负整数')
    for key in ('MAX_PARALLEL', 'MODEL_MAX_CONCURRENCY', 'KDD_SOLVER_REQUEST_LIMIT'):
        if int(env[key]) < 1:
            raise ValueError(f'{key} 必须是正整数')
    if int(env.get('KDD_MAX_STAGE_REQUESTS', '0') or '0') < 0:
        raise ValueError('KDD_MAX_STAGE_REQUESTS 必须是非负整数')
    wall_raw = str(env.get('KDD_TASK_WALL_SECONDS', '')).strip()
    if wall_raw:
        w = float(wall_raw)
        if not math.isfinite(w) or w <= 0:
            raise ValueError('KDD_TASK_WALL_SECONDS 必须是正有限数')
    if str(env.get('KDD_RUN_TIMEOUT', '')).strip():
        resolve_run_timeout(env.get('KDD_RUN_TIMEOUT'))
    rpm = float(env['MODEL_RPM'])
    if not math.isfinite(rpm) or rpm < 0:
        raise ValueError('MODEL_RPM 必须是非负有限数，0 表示不额外限速')
    if env['MODEL_THINKING_FORMAT'] not in {'legacy', 'ecnu', 'deepseek', 'none'}:
        raise ValueError('MODEL_THINKING_FORMAT 必须为 legacy/ecnu/deepseek/none')
    if env['MODEL_API_PROFILE'] not in {'openai', 'deepseek'}:
        raise ValueError('MODEL_API_PROFILE 必须为 openai/deepseek')
    if env['MODEL_SOLVER_THINKING'] not in {'default', 'enabled', 'disabled'}:
        raise ValueError('MODEL_SOLVER_THINKING 必须为 default/enabled/disabled')
    if env['KDD_DOC_CACHE_MODE'] not in {'off', 'readwrite'}:
        raise ValueError('KDD_DOC_CACHE_MODE 必须为 off/readwrite')
    if root is not None:
        cache_p = Path(env['KDD_DOC_CACHE_DIR']).expanduser()
        cache_p = (cache_p if cache_p.is_absolute() else root / cache_p).resolve()
        if cache_p.is_relative_to(root / 'data'):
            raise ValueError('文档缓存不能放入原始数据或解题输入目录')


def build_config_preview(env: Mapping[str, str], *, root: Path) -> dict[str, Any]:
    """Safe non-credential summary matching dry-run fields across preflight, launch, and resume."""
    cache_p = Path(env['KDD_DOC_CACHE_DIR']).expanduser()
    cache_p = str((cache_p if cache_p.is_absolute() else Path(root).resolve() / cache_p).resolve())
    quality = resolve_quality_settings(env)
    route = model_routing_config(env)
    return {
        'model_routing': route['KDD_MODEL_ROUTING'],
        'reasoning_model': route.get('MODEL_REASONING_NAME'),
        'execution_model': route.get('MODEL_EXECUTION_NAME'),
        'model': route.get('MODEL_EXECUTION_NAME', env['MODEL_NAME']),
        'video_model': route.get('MODEL_REASONING_NAME', env.get('MODEL_VIDEO_NAME', '')),
        'api_url': env['MODEL_API_URL'],
        'api_key_configured': bool(str(env.get('MODEL_API_KEY', '')).strip()),
        'task_parallel': int(env['MAX_PARALLEL']),
        'request_concurrency': int(env['MODEL_MAX_CONCURRENCY']),
        'rpm': float(env['MODEL_RPM']),
        'transport_retries': int(env['MODEL_HTTP_TRANSPORT_RETRIES']),
        'profile': env['MODEL_API_PROFILE'],
        'nothink_format': env['MODEL_THINKING_FORMAT'],
        'solver_thinking': env['MODEL_SOLVER_THINKING'],
        'asr_backend': env['ASR_BACKEND'],
        'document_cache': env['KDD_DOC_CACHE_MODE'],
        'cache_dir': cache_p,
        'quality_mode': quality['mode'],
        **{field: quality[field] for field, _ in DOC_OPTIONS.values()},
        **{field: quality[field] for field in DATA_QUALITY_KEYS.values()},
        'solver_prompt': quality['solver_prompt'],
        'join_diagnostics': quality['join_diagnostics'],
        'quality_features': list(quality['features']),
        'repair_limit': int(quality['repair_limit']),
        'solver_request_limit': int(env.get('KDD_SOLVER_REQUEST_LIMIT', '80')),
        'max_stage_requests': int(env.get('KDD_MAX_STAGE_REQUESTS', '0') or '0'),
        'task_wall_seconds': env.get('KDD_TASK_WALL_SECONDS', '') or None,
        'run_timeout': env.get('KDD_RUN_TIMEOUT') or None,
    }
