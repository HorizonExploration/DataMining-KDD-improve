"""Online solver selection. Keep the zero repair field for historical manifests."""
from __future__ import annotations

import os
from typing import Mapping

QUALITY_POLICY_VERSION = 'p14-v1'
DEFAULT_SOLVER_PROMPT = 'p14'
DATA_QUALITY_KEYS = {
    'KDD_COLUMN_FIDELITY': 'column_fidelity',
    'KDD_SOURCE_RECOVERY': 'source_recovery',
    'KDD_DOC_PROFILE': 'doc_profile',
}
DATA_QUALITY_DEFAULTS = {key: 'off' for key in DATA_QUALITY_KEYS}
DATA_QUALITY_DEFAULTS['KDD_DOC_PROFILE'] = 'apply'


def resolve_data_quality(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Independent document preprocessing modes, unaffected by the solver preset."""
    source = os.environ if env is None else env
    modes = {}
    for key, field in DATA_QUALITY_KEYS.items():
        mode = source.get(key, DATA_QUALITY_DEFAULTS[key]).strip().lower()
        if mode not in ('off', 'audit', 'apply'):
            raise ValueError(f'{key} 只接受 off、audit 或 apply')
        modes[field] = mode
    return modes


def parse_quality_features(raw: str | None) -> tuple[str, ...]:
    mode = (raw or '').strip().lower()
    if mode not in ('', 'lite'):
        raise ValueError('KDD_QUALITY_FEATURES 只接受空值或 lite，旧 B5 已移除')
    return (mode,) if mode else ()


# Transition modes are explicit in manifests, previews, cache identity and resume.
DOC_OPTIONS = {
    'KDD_DOC_BUDGET': ('doc_budget', 'solver'),
    'KDD_LOCAL_PERCENT': ('local_percent', 'apply'),
    'KDD_DOC_WINDOW': ('doc_window', 'off'),
    'KDD_DOC_DEMAND': ('doc_demand', 'off'),
}
DOC_DEFAULTS = {key: default for key, (_, default) in DOC_OPTIONS.items()}


def document_settings(env: Mapping[str, str] | None = None) -> dict[str, str]:
    source = os.environ if env is None else env
    modes = {}
    for key, (field, default) in DOC_OPTIONS.items():
        mode = source.get(key, default).strip().lower()
        enabled = 'solver' if key == 'KDD_DOC_BUDGET' else 'apply'
        if mode not in ('off', enabled):
            raise ValueError(f'{key} must be off or {enabled}')
        modes[field] = mode
    return modes


def doc_budget_mode(env: Mapping[str, str] | None = None) -> str:
    return document_settings(env)['doc_budget']


def resolve_quality_settings(env: Mapping[str, str] | None = None) -> dict:
    source = os.environ if env is None else env
    features = parse_quality_features(source.get('KDD_QUALITY_FEATURES'))
    prompt = source.get('KDD_SOLVER_PROMPT', DEFAULT_SOLVER_PROMPT).strip().lower()
    diagnostics = source.get('KDD_JOIN_DIAGNOSTICS', '0').strip()
    if prompt not in ('champion', 'p13', 'p14', 'p17'):
        raise ValueError('KDD_SOLVER_PROMPT 只接受 champion、p13、p14 或 p17')
    if diagnostics not in ('0', '1'):
        raise ValueError('KDD_JOIN_DIAGNOSTICS 只接受 0 或 1')
    if str(source.get('KDD_REPAIR_LIMIT', '')).strip() not in ('', '0'):
        raise ValueError('自动修正已移除，请清除 KDD_REPAIR_LIMIT 或设为 0')
    return {
        **resolve_data_quality(source),
        **document_settings(source),
        'mode': 'lite' if features else 'b0',
        'features': features,
        'features_str': ','.join(features),
        'solver_prompt': prompt,
        'join_diagnostics': diagnostics == '1',
        'repair_limit': 0,
        'policy_version': QUALITY_POLICY_VERSION,
    }
