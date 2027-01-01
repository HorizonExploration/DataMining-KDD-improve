"""Strict resume receipts; only verified successful predictions can be reused."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from tools_v2.artifact_cache import atomic_json, digest_json, file_digest
from tools_v2.quality_config import DOC_OPTIONS, DATA_QUALITY_KEYS, resolve_quality_settings
from tools_v2.runtime_config import model_routing_config


@dataclass(frozen=True)
class VerifiedPrediction:
    table: list[list[str]]
    sha256: str
    files: dict[str, bytes]


def read_verified_prediction(folder: Path, identity: str, *, require_validation: bool = False) -> VerifiedPrediction:
    raw = (folder / 'prediction.csv').read_bytes()
    files = {'prediction.csv': raw}
    checksum = hashlib.sha256(raw).hexdigest()
    receipt_data = (folder / 'completion.json').read_bytes()
    receipt = json.loads(receipt_data)
    if (not isinstance(receipt, dict) or receipt.get('success') is not True
            or receipt.get('run_identity') != identity or receipt.get('prediction_sha256') != checksum):
        raise ValueError(f'Invalid prediction receipt: {folder}')
    if require_validation or 'validation_sha256' in receipt or 'validation_summary' in receipt:
        report = folder / 'validation.json'
        if not report.is_file() or not receipt.get('validation_sha256'):
            raise ValueError(f'Missing validation binding: {folder}')
        data = files['validation.json'] = report.read_bytes()
        if hashlib.sha256(data).hexdigest() != receipt['validation_sha256']:
            raise ValueError(f'Invalid validation digest: {folder}')
        validation = json.loads(data)
        if not isinstance(validation, dict) or validation.get('prediction_sha256') != checksum:
            raise ValueError(f'Stale validation: {folder}')
    table = list(csv.reader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True))
    if not table or not table[0] or any(len(row) != len(table[0]) for row in table):
        raise ValueError(f'Invalid CSV: {folder}')
    files['completion.json'] = receipt_data
    return VerifiedPrediction(table, checksum, files)


def valid_csv(path: Path) -> bool:
    try:
        with path.open(encoding='utf-8-sig', newline='') as source:
            reader = csv.reader(source, strict=True)
            header = next(reader)
            return bool(header) and all(len(row) == len(header) for row in reader)
    except (OSError, UnicodeError, StopIteration, csv.Error):
        return False


def validate_prediction_structural(
    prediction_path: Path,
    val_path: Path,
    *,
    task_id: str = '',
    source_info: dict | None = None,
) -> tuple[dict, str]:
    """Lightweight structural CSV validation for *lite* mode with zero semantic/NLP dependencies.

    Checks strict CSV readability, non-empty header, consistent column widths, and binds
    the prediction SHA-256 into ``val_path``. Zero data rows and literal ``0`` counts are valid.
    Never claims semantic validation pass (uses ``structural_pass`` / ``structural_fail``).
    """
    raw = b''
    sha256 = ''
    csv_ok = False
    columns: list[str] = []
    row_count = 0
    col_count = 0
    error_msg = ''
    try:
        raw = Path(prediction_path).read_bytes()
        sha256 = hashlib.sha256(raw).hexdigest()
        table = list(csv.reader(io.StringIO(raw.decode('utf-8-sig'), newline=''), strict=True))
        if not table or not table[0]:
            error_msg = 'empty_csv_or_missing_header'
        else:
            header = [str(c) for c in table[0]]
            col_count = len(header)
            if any(len(r) != col_count for r in table[1:]):
                error_msg = 'inconsistent_column_count'
            else:
                csv_ok = True
                columns = header
                row_count = len(table) - 1
    except (OSError, UnicodeError, csv.Error) as err:
        error_msg = f'{type(err).__name__}: {err}'

    report = {
        'schema_version': 2,
        'mode': 'lite',
        'task_id': task_id,
        'prediction_sha256': sha256,
        'status': 'structural_pass' if csv_ok else 'structural_fail',
        'csv_valid': csv_ok,
        'row_count': row_count,
        'col_count': col_count,
        'columns': columns,
        'source_info': dict(source_info or {}),
        'hard_fail_count': 0 if csv_ok else 1,
        'unknown_count': 0,
        'unresolved': not csv_ok,
        'error': error_msg,
    }
    atomic_json(val_path, report)
    return report, file_digest(val_path)


def run_identity(root: Path) -> dict:
    source = root / 'champion/src'
    files = sorted(source.rglob('*.py'))
    files += [root / 'champion' / name for name in ('uv.lock', 'uv.toml', 'pyproject.toml')]
    files += [root / 'scripts' / name for name in (
        'run_tasks.sh', 'env.sh', 'prepare_run.py', 'check_run_outputs.py',
        'evaluate_run.py', 'compare_runs.py', 'resume_current_run.py',
    )]
    task_ids = json.loads((root / 'data/public_reference_tasks.json').read_text())['task_ids']
    inputs = {}
    for task in task_ids:
        directory = root / 'data/input60' / task
        inputs[task] = digest_json({str(p.relative_to(directory)): file_digest(p)
                                   for p in sorted(directory.rglob('*')) if p.is_file()})
    asr = {}
    if os.environ.get('ASR_BACKEND', 'local') == 'local':
        for name in ('tiny', 'medium'):
            for filename in ('model.bin', 'config.json', 'tokenizer.json', 'vocabulary.txt'):
                path = root / 'champion/asr_models' / name / filename
                asr[f'{name}/{filename}'] = file_digest(path)
    keys = ('MODEL_NAME', 'MODEL_VIDEO_NAME', 'MODEL_VERSION_LABEL', 'MODEL_API_PROFILE', 'MODEL_THINKING_FORMAT',
            'MODEL_SOLVER_THINKING', 'ASR_BACKEND', 'KDD_DOC_CACHE_MODE', 'MAX_PARALLEL',
            'MODEL_MAX_CONCURRENCY', 'MODEL_RPM', 'MODEL_HTTP_TIMEOUT',
            'MODEL_HTTP_CONNECT_TIMEOUT', 'MODEL_HTTP_429_RETRIES', 'MODEL_HTTP_TRANSPORT_RETRIES')
    quality = resolve_quality_settings(os.environ)
    configuration = {k: os.environ.get(k, '') for k in keys}
    configuration.update(model_routing_config(os.environ))
    configuration.update({key: quality[field] for key, (field, _) in DOC_OPTIONS.items()})
    configuration.update({key: quality[field] for key, field in DATA_QUALITY_KEYS.items()})
    configuration['KDD_QUALITY_FEATURES'] = quality['features_str']
    configuration['KDD_SOLVER_PROMPT'] = quality['solver_prompt']
    configuration['KDD_JOIN_DIAGNOSTICS'] = str(int(quality['join_diagnostics']))
    configuration['KDD_REPAIR_LIMIT'] = str(quality['repair_limit'])
    configuration['KDD_QUALITY_POLICY_VERSION'] = quality['policy_version']
    configuration['KDD_SOLVER_REQUEST_LIMIT'] = os.environ.get('KDD_SOLVER_REQUEST_LIMIT', '80').strip() or '80'
    configuration['KDD_MAX_STAGE_REQUESTS'] = os.environ.get('KDD_MAX_STAGE_REQUESTS', '0').strip() or '0'
    configuration['KDD_TASK_WALL_SECONDS'] = os.environ.get('KDD_TASK_WALL_SECONDS', '').strip()
    configuration['KDD_RUN_TIMEOUT'] = os.environ.get('KDD_RUN_TIMEOUT', '').strip()
    evaluators = {
        'course_sha256': file_digest(root / 'champion/src/data_agent_baseline/run_compare_to_gt.py'),
        'official_sha256': file_digest(root / 'DataSpace/evaluation/evaluate.py'),
    }
    return {
        'schema': 1, 'source': {str(p.relative_to(root)): file_digest(p) for p in files},
        'inputs': inputs, 'asr_weights': asr,
        'evaluators': evaluators,
        'configuration': configuration,
        'endpoint_sha256': digest_json(os.environ.get('MODEL_API_URL', '')),
    }


def write_completion(
    task_output: Path,
    identity: str,
    *,
    validation_summary: dict | None = None,
    validation_sha256: str | None = None,
) -> bool:
    prediction = task_output / 'prediction.csv'
    if not identity or not valid_csv(prediction):
        return False
    payload = {
        'success': True, 'run_identity': identity, 'prediction_sha256': file_digest(prediction),
        'completed_at': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
    }
    if validation_summary is not None:
        payload['validation_summary'] = validation_summary
    if validation_sha256 is not None:
        payload['validation_sha256'] = validation_sha256
    atomic_json(task_output / 'completion.json', payload)
    return True


def reuse_predictions(run_dir: Path, source: Path, identity: dict, tasks: list[str]) -> list[str]:
    manifest = json.loads((source / 'run_manifest.json').read_text())
    fingerprint = digest_json(identity)
    if not isinstance(manifest, dict) or manifest.get('identity') != identity or manifest.get('identity_sha256') != fingerprint:
        raise ValueError('续跑来源的源码、输入、模型或实验设置不同；请创建独立实验')
    reused = []
    required = bool(identity.get('configuration', {}).get('KDD_QUALITY_FEATURES'))
    for task in tasks:
        parent = source / 'predictions' / task
        try:
            verified = read_verified_prediction(parent, fingerprint, require_validation=required)
        except (OSError, ValueError, csv.Error):
            continue
        target = run_dir / 'predictions' / task
        target.mkdir(parents=True, exist_ok=True)
        for name, content in verified.files.items():
            (target / name).write_bytes(content)
        reused.append(task)
    return reused
