"""Quality feature switches, validation, and policy identity helpers (S0-03)."""
from __future__ import annotations

import os
from typing import Mapping

ALLOWED_QUALITY_FEATURES: tuple[str, ...] = (
    'projection',
    'logic',
    'fields',
    'document',
    'video',
    'repair',
)
CHECK_OR_EVIDENCE_FEATURES: frozenset[str] = frozenset({
    'projection',
    'logic',
    'fields',
    'document',
    'video',
})
CONTENT_AFFECTING_FEATURES: tuple[str, ...] = ('document',)
QUALITY_POLICY_VERSION = 's0-v1'
DEFAULT_REPAIR_LIMIT = 2


def parse_quality_features(raw: str | None) -> tuple[str, ...]:
    """Parse, normalize, deduplicate, and validate KDD_QUALITY_FEATURES."""
    if raw is None:
        return ()
    text = str(raw).strip()
    if not text:
        return ()
    requested = {item.strip().lower() for item in text.split(',') if item.strip()}
    unknown = sorted(requested - set(ALLOWED_QUALITY_FEATURES))
    if unknown:
        raise ValueError(
            f'KDD_QUALITY_FEATURES 包含未知项: {", ".join(unknown)}; '
            f'允许值: {", ".join(ALLOWED_QUALITY_FEATURES)}'
        )
    return tuple(name for name in ALLOWED_QUALITY_FEATURES if name in requested)


def resolve_quality_settings(env: Mapping[str, str] | None = None) -> dict:
    """Resolve normalized quality switches, effective repair budget, and policy version."""
    source = os.environ if env is None else env
    features = parse_quality_features(source.get('KDD_QUALITY_FEATURES', ''))
    repair_enabled = 'repair' in features
    if repair_enabled and not (set(features) & CHECK_OR_EVIDENCE_FEATURES):
        raise ValueError(
            '启用 repair 时必须至少同时启用一个检查或证据模块 '
            f'({", ".join(sorted(CHECK_OR_EVIDENCE_FEATURES))})'
        )
    raw_limit = str(source.get('KDD_REPAIR_LIMIT', '')).strip()
    if not repair_enabled:
        if raw_limit:
            try:
                parsed = int(raw_limit)
            except ValueError as err:
                raise ValueError('KDD_REPAIR_LIMIT 必须是非负整数') from err
            if parsed < 0:
                raise ValueError('KDD_REPAIR_LIMIT 不能为负数')
        effective_limit = 0
    else:
        if raw_limit == '':
            effective_limit = DEFAULT_REPAIR_LIMIT
        else:
            try:
                effective_limit = int(raw_limit)
            except ValueError as err:
                raise ValueError('KDD_REPAIR_LIMIT 必须是非负整数') from err
            if effective_limit < 0:
                raise ValueError('KDD_REPAIR_LIMIT 不能为负数')
    return {
        'features': features,
        'features_str': ','.join(features),
        'repair_limit': effective_limit,
        'policy_version': QUALITY_POLICY_VERSION,
    }


def feature_enabled(name: str, env: Mapping[str, str] | None = None) -> bool:
    """Return True if *name* is enabled in KDD_QUALITY_FEATURES."""
    if name not in ALLOWED_QUALITY_FEATURES:
        raise ValueError(f'Unknown quality feature: {name}')
    return name in resolve_quality_settings(env)['features']
