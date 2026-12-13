"""Offline tests for quality feature switches, identity isolation, and doc cache boundary (S0-03)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from dataclasses import dataclass, field
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'champion/src/data_agent_baseline'))
sys.path.insert(0, str(ROOT / 'scripts'))

from tools_v2.artifact_cache import atomic_json, digest_json, document_identity, file_digest
from tools_v2.quality_config import feature_enabled, parse_quality_features, resolve_quality_settings
from tools_v2.run_state import reuse_predictions, run_identity, write_completion
import resume_current_run


@dataclass
class _Model:
    model_name: str = 'offline-model'
    base_url: str = 'https://offline.test/v1'
    system: str = 'openai'
    settings: dict = field(default_factory=lambda: {'temperature': 0})


class QualityIdentityTests(unittest.TestCase):
    def test_parse_and_resolve_defaults_and_validation(self):
        self.assertEqual(parse_quality_features(''), ())
        self.assertEqual(parse_quality_features(' logic, PROJECTION, logic '), ('projection', 'logic'))
        with self.assertRaises(ValueError):
            parse_quality_features('projection,unknown_flag')
        # repair without check/evidence must be rejected
        with self.assertRaises(ValueError):
            resolve_quality_settings({'KDD_QUALITY_FEATURES': 'repair'})
        # negative repair limit rejected
        with self.assertRaises(ValueError):
            resolve_quality_settings({'KDD_QUALITY_FEATURES': 'projection,repair', 'KDD_REPAIR_LIMIT': '-1'})

        off = resolve_quality_settings({})
        self.assertEqual(off['features'], ())
        self.assertEqual(off['features_str'], '')
        self.assertEqual(off['repair_limit'], 0)

        on = resolve_quality_settings({'KDD_QUALITY_FEATURES': 'repair,logic,projection'})
        self.assertEqual(on['features'], ('projection', 'logic', 'repair'))
        self.assertEqual(on['features_str'], 'projection,logic,repair')
        self.assertEqual(on['repair_limit'], 2)

        with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': '', 'KDD_REPAIR_LIMIT': ''}):
            self.assertFalse(feature_enabled('projection'))
            self.assertFalse(feature_enabled('repair'))

    def test_run_identity_and_reuse_reject_switch_mismatch(self):
        with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': '', 'KDD_REPAIR_LIMIT': '', 'ASR_BACKEND': 'mock'}):
            id_off = run_identity(ROOT)
        with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': 'projection', 'KDD_REPAIR_LIMIT': '', 'ASR_BACKEND': 'mock'}):
            id_proj = run_identity(ROOT)
        with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': 'projection,repair', 'KDD_REPAIR_LIMIT': '2', 'ASR_BACKEND': 'mock'}):
            id_rep2 = run_identity(ROOT)
        with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': 'projection,repair', 'KDD_REPAIR_LIMIT': '1', 'ASR_BACKEND': 'mock'}):
            id_rep1 = run_identity(ROOT)

        self.assertNotEqual(digest_json(id_off), digest_json(id_proj))
        self.assertNotEqual(digest_json(id_proj), digest_json(id_rep2))
        self.assertNotEqual(digest_json(id_rep2), digest_json(id_rep1))

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = tmp / 'src_run'
            dst = tmp / 'dst_run'
            pred = src / 'predictions/task_10/prediction.csv'
            pred.parent.mkdir(parents=True, exist_ok=True)
            pred.write_text('a\n1\n', encoding='utf-8')
            write_completion(pred.parent, digest_json(id_off))
            atomic_json(src / 'run_manifest.json', {'identity': id_off, 'identity_sha256': digest_json(id_off), 'tasks': ['task_10']})
            # Same identity succeeds
            reused = reuse_predictions(dst, src, id_off, ['task_10'])
            self.assertEqual(reused, ['task_10'])
            # Different quality switch fails strict reuse
            with self.assertRaises(ValueError):
                reuse_predictions(dst, src, id_proj, ['task_10'])

    def test_import_equivalent_trial_rejects_quality_switch_mismatch(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            run = tmp / 'run'
            trial = run / 'model_trials/t1'
            (trial / 'predictions/task_44').mkdir(parents=True)
            pred = trial / 'predictions/task_44/prediction.csv'
            pred.write_text('x\n1\n', encoding='utf-8')

            with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': '', 'KDD_REPAIR_LIMIT': '', 'ASR_BACKEND': 'mock'}):
                id_off = run_identity(ROOT)
            with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': 'projection', 'KDD_REPAIR_LIMIT': '', 'ASR_BACKEND': 'mock'}):
                id_proj = run_identity(ROOT)

            write_completion(pred.parent, digest_json(id_off))
            atomic_json(trial / 'run_manifest.json', {'identity': id_off, 'identity_sha256': digest_json(id_off), 'tasks': ['task_44']})
            history = run / 'sessions/s1'
            history.mkdir(parents=True)
            with self.assertRaises(ValueError):
                resume_current_run.import_equivalent_trial(trial, run, id_proj, digest_json(id_proj), [], history)

    def test_doc_cache_identity_stable_for_projection_changes_for_document(self):
        with tempfile.TemporaryDirectory() as td:
            doc = Path(td) / 'doc.md'
            doc.write_text('hello', encoding='utf-8')
            with patch.dict(os.environ, {'MODEL_VERSION_LABEL': 'v1', 'KDD_QUALITY_FEATURES': ''}):
                d_off = document_identity(doc, None, _Model(), _Model(), 'v1')
            with patch.dict(os.environ, {'MODEL_VERSION_LABEL': 'v1', 'KDD_QUALITY_FEATURES': 'projection,logic,fields'}):
                d_proj = document_identity(doc, None, _Model(), _Model(), 'v1')
            with patch.dict(os.environ, {'MODEL_VERSION_LABEL': 'v1', 'KDD_QUALITY_FEATURES': 'document'}):
                d_doc = document_identity(doc, None, _Model(), _Model(), 'v1')

            self.assertEqual(digest_json(d_off), digest_json(d_proj))
            self.assertNotEqual(digest_json(d_off), digest_json(d_doc))

    def test_r5_env_precedence_b0_override_and_validation_reuse_consistency(self):
        import subprocess
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # 1. Explicit KDD_QUALITY_FEATURES="" overrides .env setting KDD_QUALITY_FEATURES=projection
            fake_env = tmp / 'test.env'
            fake_env.write_text(
                'MODEL_API_URL=https://chat.ecnu.edu.cn/open/api/v1\n'
                'MODEL_NAME=ecnu-plus\n'
                'KDD_QUALITY_FEATURES=projection,logic\n'
                'KDD_REPAIR_LIMIT=0\n',
                encoding='utf-8',
            )
            env = dict(os.environ, KDD_ENV_FILE=str(fake_env), KDD_QUALITY_FEATURES='')
            proc = subprocess.run(
                ['bash', str(ROOT / 'scripts/run_tasks.sh'), '--dry-run', 'task_18'],
                cwd=str(ROOT), env=env, capture_output=True, text=True, check=True,
            )
            dry = json.loads(proc.stdout)
            self.assertEqual(dry['quality_features'], [])
            self.assertEqual(dry['repair_limit'], 0)

            # 1b. Sourcing env.sh first must NOT clobber .env.example's 4/2/readwrite/disabled
            proc_envsh = subprocess.run(
                ['bash', '-c', f'source "{ROOT}/scripts/env.sh" && KDD_ENV_FILE="{ROOT}/.env.example" bash "{ROOT}/scripts/run_tasks.sh" --dry-run task_18'],
                cwd=str(ROOT), capture_output=True, text=True, check=True,
            )
            dry_ex = json.loads(proc_envsh.stdout)
            self.assertEqual(dry_ex['task_parallel'], 4)
            self.assertEqual(dry_ex['request_concurrency'], 2)
            self.assertEqual(dry_ex['document_cache'], 'readwrite')
            self.assertEqual(dry_ex['solver_thinking'], 'disabled')

            # 2. reuse_predictions checks validation_sha256 & prediction_sha256 consistency
            with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': 'projection', 'ASR_BACKEND': 'mock'}):
                ident = run_identity(ROOT)
            fp = digest_json(ident)
            src = tmp / 'src'
            dst = tmp / 'dst'
            pred_dir = src / 'predictions/task_18'
            pred_dir.mkdir(parents=True)
            pred_file = pred_dir / 'prediction.csv'
            pred_file.write_text('a\n1\n', encoding='utf-8')
            val_file = pred_dir / 'validation.json'
            val_file.write_text(json.dumps({'status': 'pass', 'prediction_sha256': file_digest(pred_file)}), encoding='utf-8')
            val_sha = file_digest(val_file)
            write_completion(pred_dir, fp, validation_summary={'status': 'pass'}, validation_sha256=val_sha)
            atomic_json(src / 'run_manifest.json', {'identity': ident, 'identity_sha256': fp, 'tasks': ['task_18']})

            reused = reuse_predictions(dst, src, ident, ['task_18'])
            self.assertEqual(reused, ['task_18'])
            self.assertTrue((dst / 'predictions/task_18/validation.json').is_file())

            # Tampered validation.json must reject reuse
            val_file.write_text(json.dumps({'status': 'pass', 'prediction_sha256': 'TAMPERED'}), encoding='utf-8')
            self.assertEqual(reuse_predictions(tmp / 'dst2', src, ident, ['task_18']), [])

    def test_t5_explicit_same_value_override_and_cross_entrypoint_consistency(self):
        import subprocess
        # T5-A: After sourcing env.sh with KDD_ENV_FILE=.env.example, explicit MAX_PARALLEL=1
        # and KDD_DOC_CACHE_MODE=off must NOT be overwritten by .env.example (4 / readwrite)
        cmd_t5a = (
            f'source "{ROOT}/scripts/env.sh" && '
            f'export KDD_ENV_FILE="{ROOT}/.env.example" && '
            f'MAX_PARALLEL=1 KDD_DOC_CACHE_MODE=off MODEL_NAME=offline-test '
            f'bash "{ROOT}/scripts/run_tasks.sh" --dry-run task_18'
        )
        p_t5a = subprocess.run(['bash', '-c', cmd_t5a], cwd=str(ROOT), capture_output=True, text=True, check=True)
        d_t5a = json.loads(p_t5a.stdout)
        self.assertEqual(d_t5a['task_parallel'], 1)
        self.assertEqual(d_t5a['document_cache'], 'off')
        self.assertEqual(d_t5a['model'], 'offline-test')

        # T5-B: check_model.py, run_tasks.sh, and resume_current_run.py agree on effective model/config
        env_t5b = dict(
            os.environ,
            KDD_ENV_FILE=str(ROOT / '.env.example'),
            MODEL_NAME='offline-test',
            KDD_DOC_CACHE_MODE='off',
            MAX_PARALLEL='1',
            KDD_QUALITY_FEATURES='',
        )
        p_chk = subprocess.run(
            [sys.executable, str(ROOT / 'scripts/check_model.py'), '--dry-run'],
            cwd=str(ROOT), env=env_t5b, capture_output=True, text=True, check=True,
        )
        p_run = subprocess.run(
            ['bash', str(ROOT / 'scripts/run_tasks.sh'), '--dry-run', 'task_18'],
            cwd=str(ROOT), env=env_t5b, capture_output=True, text=True, check=True,
        )
        p_res = subprocess.run(
            [sys.executable, str(ROOT / 'scripts/resume_current_run.py'), 'runs/nonexistent_preview', '--dry-run'],
            cwd=str(ROOT), env=env_t5b, capture_output=True, text=True, check=True,
        )
        d_chk = json.loads(p_chk.stdout)
        d_run = json.loads(p_run.stdout)
        d_res = json.loads(p_res.stdout)
        for k in (
            'model', 'video_model', 'api_url', 'solver_thinking', 'profile',
            'nothink_format', 'task_parallel', 'request_concurrency',
            'document_cache', 'quality_features', 'repair_limit',
            'solver_request_limit', 'max_stage_requests',
        ):
            self.assertEqual(d_chk[k], d_run[k], f'mismatch on {k} between check_model & run_tasks')
            self.assertEqual(d_run[k], d_res[k], f'mismatch on {k} between run_tasks & resume')
        self.assertEqual(d_chk['text_model'], 'offline-test')

    def test_c2_resume_timeout_resolution_and_local_subprocess(self):
        import subprocess
        from tools_v2.runtime_config import resolve_run_timeout, resolve_runtime_env

        self.assertEqual(resolve_run_timeout(None), '24h')
        self.assertEqual(resolve_run_timeout(''), '24h')
        self.assertEqual(resolve_run_timeout('   '), '24h')
        self.assertEqual(resolve_run_timeout('15m'), '15m')
        with self.assertRaises(ValueError):
            resolve_run_timeout('not_a_timeout')

        with tempfile.TemporaryDirectory() as td:
            res_env = resolve_runtime_env(Path(td), {'KDD_RUN_TIMEOUT': ''})
            self.assertEqual(res_env['KDD_RUN_TIMEOUT'], '')
            resolved_empty = resolve_run_timeout(res_env.get('KDD_RUN_TIMEOUT'), default='24h')
            self.assertEqual(resolved_empty, '24h')
            # Local subprocess verifies timeout accepts resolved value and does NOT exit 125
            proc = subprocess.run(
                ['timeout', resolved_empty, sys.executable, '-c', 'print("timeout_ok")'],
                capture_output=True, text=True, check=True,
            )
            self.assertEqual(proc.stdout.strip(), 'timeout_ok')

    def test_d5_b5_default_repair_limit_is_two(self):
        from tools_v2.runtime_config import resolve_runtime_env
        with tempfile.TemporaryDirectory() as td:
            res_b5 = resolve_runtime_env(
                Path(td),
                {'KDD_QUALITY_FEATURES': 'projection,logic,fields,document,video,repair'},
            )
            self.assertEqual(res_b5['KDD_REPAIR_LIMIT'], '2')
            res_b0 = resolve_runtime_env(Path(td), {'KDD_QUALITY_FEATURES': ''})
            self.assertEqual(res_b0['KDD_REPAIR_LIMIT'], '0')


if __name__ == '__main__':
    unittest.main()
