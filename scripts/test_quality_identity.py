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
from tools_v2.quality_config import parse_quality_features, resolve_data_quality, resolve_quality_settings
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
        self.assertEqual(parse_quality_features(' LITE '), ('lite',))
        for removed in ('projection', 'logic', 'document', 'fields', 'video', 'repair', 'lite,logic'):
            with self.subTest(mode=removed), self.assertRaises(ValueError):
                parse_quality_features(removed)
        off = resolve_quality_settings({})
        self.assertEqual(off['features'], ())
        self.assertEqual(off['features_str'], '')
        self.assertEqual(off['repair_limit'], 0)

    def test_p20_modes_and_config_precedence(self):
        from tools_v2.runtime_config import resolve_runtime_env
        defaults = {'column_fidelity': 'off', 'source_recovery': 'off', 'doc_profile': 'apply'}
        self.assertEqual(resolve_data_quality({}), defaults)
        for key in ('KDD_COLUMN_FIDELITY', 'KDD_SOURCE_RECOVERY', 'KDD_DOC_PROFILE'):
            for value in ('enabled', '1', 'audit,apply', ''):
                with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, key):
                    resolve_data_quality({key: value})
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / '.env').write_text('KDD_COLUMN_FIDELITY=apply\nKDD_SOURCE_RECOVERY=AUDIT\n')
            for preset in ('', 'lite'):
                env = resolve_runtime_env(root, {'KDD_COLUMN_FIDELITY': ' Off ', 'KDD_QUALITY_FEATURES': preset})
                self.assertEqual(env['KDD_COLUMN_FIDELITY'], 'off')
                self.assertEqual(env['KDD_SOURCE_RECOVERY'], 'audit')
                self.assertEqual(env['KDD_DOC_PROFILE'], 'apply')
                self.assertEqual(env['KDD_QUALITY_FEATURES'], preset)

    def test_p20_identity_and_resume_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'data').mkdir()
            (root / 'data/public_reference_tasks.json').write_text('{"task_ids":[]}')
            trial = root / 'model_trials/t1'
            trial.mkdir(parents=True)
            fingerprints = set()
            # Keep inputs and source fixed to isolate only the modes.
            with patch('tools_v2.run_state.file_digest', return_value='fixed'):
                for column in ('off', 'audit', 'apply'):
                    for recovery in ('off', 'audit', 'apply'):
                        env = dict(KDD_COLUMN_FIDELITY=column, KDD_SOURCE_RECOVERY=recovery, ASR_BACKEND='mock')
                        with patch.dict(os.environ, env, clear=True):
                            ident = run_identity(root)
                        for key, expected in env.items():
                            self.assertEqual(ident['configuration'][key], expected)
                        fingerprint = digest_json(ident)
                        fingerprints.add(fingerprint)
                        if column == recovery == 'off':
                            atomic_json(trial / 'run_manifest.json', {
                                'identity': ident, 'identity_sha256': fingerprint, 'tasks': []})
                        else:
                            with self.assertRaises(ValueError):
                                reuse_predictions(root / 'new', trial, ident, [])
                            with self.assertRaisesRegex(ValueError, 'quality settings differ'):
                                resume_current_run.import_equivalent_trial(trial, root, ident, fingerprint, [], root)
            self.assertEqual(len(fingerprints), 9)

    def test_retired_prompts_are_rejected(self):
        for prompt in ('p24_prompt', 'p24'):
            with self.subTest(prompt=prompt), self.assertRaises(ValueError):
                resolve_quality_settings({'KDD_SOLVER_PROMPT': prompt})

    def test_p17_contribution_evidence(self):
        from tools_v2.query_evidence import mine_evidence
        from tools_v2.explore_tool import _state_cache
        from agents_v2.solver_agent import build_solver_system_instruction
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            context = root / 'context'
            context.mkdir()
            (root / 'workdir').mkdir()
            (context / 'members.csv').write_text('pk,city\n1,A\n2,B\n3,D\n4,E\n')
            (context / 'orders.csv').write_text('pk,city\n1,C\n1,C\n2,B\n3,Y\n3,Z\n4,\n5,H\n,I\n')
            (context / 'tickets.csv').write_text('status\n检验完成\n检验完成\n检验完成待复审\n检验完成已撤销\n')
            knowledge = '| members | pk | primary key |\n| members | city | preferred city |\n| orders | pk | references members |\n'
            question = 'Prefer the shipping city in case of conflicts'
            self.assertEqual(mine_evidence(root, question, knowledge.replace('members | pk | primary key','members | pk | not a primary key')), ('', ()))
            self.assertEqual(mine_evidence(root, question, knowledge.replace('references members','references exmembers')), ('', ()))
            self.assertEqual(mine_evidence(root, 'List cities', knowledge), ('', ()))
            note, kinds = mine_evidence(root, question, knowledge)
            join_doc = knowledge.replace('primary key', '业务主键，可用于跨表关联')
            self.assertEqual(mine_evidence(root, question, join_doc), (note, kinds))
            not_owner = knowledge.replace('primary key', '关联其他表的主键')
            self.assertEqual(mine_evidence(root, question, not_owner), ('', ()))
            self.assertEqual(kinds, ('key_conflict',))
            for marker in ['非空键 5 个', '共有 4 个', '2 个中有 1 个不同', '2/7']:
                self.assertIn(marker, note)
            state = _state_cache[str(root)]
            self.addCleanup(_state_cache.pop, str(root), None)
            self.addCleanup(state.conn.close)
            self.assertEqual(state.conn.execute('select count(*) from orders').fetchone()[0], 8)
            doc = '2:XY|| tickets | status | 状态精确匹配 |'
            note, kinds = mine_evidence(root, '状态为检验完成', doc)
            self.assertEqual(kinds, ('label_prefix',))
            self.assertIn("'检验完成'(2)", note)
            self.assertIn("'检验完成已撤销'(1)", note)
            self.assertEqual(mine_evidence(root, '统计日期', doc), ('', ()))
            p14 = build_solver_system_instruction(root, solver_prompt='p14')
            literal = build_solver_system_instruction(root, solver_prompt='p17', evidence_kinds=('label_prefix',))
            key = build_solver_system_instruction(root, solver_prompt='p17', evidence_kinds=('key_conflict',))
            self.assertEqual(p14, build_solver_system_instruction(root, solver_prompt='p17', evidence_kinds=()))
            self.assertIn('精确类别', literal)
            self.assertNotIn('不盲目删列', literal)
            self.assertIn('合法重复', key)
            self.assertNotIn('精确类别', key)

    def test_p14_orthogonal_settings_and_identity(self):
        identities = set()
        for mode in ('', 'lite'):
            for prompt in ('champion', 'p13', 'p14', 'p17'):
                for diagnostics in ('0', '1'):
                    settings = dict(KDD_QUALITY_FEATURES=mode, KDD_SOLVER_PROMPT=prompt,
                                    KDD_JOIN_DIAGNOSTICS=diagnostics, ASR_BACKEND='mock')
                    with patch.dict(os.environ, settings):
                        identity = run_identity(ROOT)
                    for key, expected in settings.items():
                        self.assertEqual(identity['configuration'][key], expected)
                    identities.add(digest_json(identity))
        self.assertEqual(len(identities), 16)
        for invalid in ({'KDD_SOLVER_PROMPT': 'lite'}, {'KDD_SOLVER_PROMPT': 'p15'}, {'KDD_JOIN_DIAGNOSTICS': '2'}):
            with self.assertRaises(ValueError):
                resolve_quality_settings(invalid)

    def test_run_identity_and_reuse_reject_switch_mismatch(self):
        with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': '', 'KDD_REPAIR_LIMIT': '', 'ASR_BACKEND': 'mock'}):
            id_off = run_identity(ROOT)
        with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': 'lite', 'KDD_REPAIR_LIMIT': '', 'ASR_BACKEND': 'mock'}):
            id_lite = run_identity(ROOT)
        self.assertNotEqual(digest_json(id_off), digest_json(id_lite))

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
                reuse_predictions(dst, src, id_lite, ['task_10'])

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
            with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': 'lite', 'KDD_REPAIR_LIMIT': '', 'ASR_BACKEND': 'mock'}):
                id_lite = run_identity(ROOT)

            write_completion(pred.parent, digest_json(id_off))
            atomic_json(trial / 'run_manifest.json', {'identity': id_off, 'identity_sha256': digest_json(id_off), 'tasks': ['task_44']})
            history = run / 'sessions/s1'
            history.mkdir(parents=True)
            with self.assertRaises(ValueError):
                resume_current_run.import_equivalent_trial(trial, run, id_lite, digest_json(id_lite), [], history)

    def test_doc_cache_identity_stable_across_solver_modes(self):
        with tempfile.TemporaryDirectory() as td:
            doc = Path(td) / 'doc.md'
            doc.write_text('hello', encoding='utf-8')
            with patch.dict(os.environ, {'MODEL_VERSION_LABEL': 'v1', 'KDD_QUALITY_FEATURES': ''}):
                d_off = document_identity(doc, None, _Model(), _Model(), 'v1')
            with patch.dict(os.environ, {'MODEL_VERSION_LABEL': 'v1', 'KDD_QUALITY_FEATURES': 'lite'}):
                d_lite = document_identity(doc, None, _Model(), _Model(), 'v1')
            self.assertEqual(digest_json(d_off), digest_json(d_lite))

    def test_r5_env_precedence_b0_override_and_validation_reuse_consistency(self):
        import subprocess
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            # 1. Explicit KDD_QUALITY_FEATURES="" overrides .env setting KDD_QUALITY_FEATURES=lite
            fake_env = tmp / 'test.env'
            fake_env.write_text(
                'MODEL_API_URL=https://chat.ecnu.edu.cn/open/api/v1\n'
                'MODEL_NAME=ecnu-plus\n'
                'KDD_QUALITY_FEATURES=lite\n'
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
            with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': 'lite', 'ASR_BACKEND': 'mock'}):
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
            KDD_SOLVER_PROMPT='p14',
            KDD_JOIN_DIAGNOSTICS='1',
            KDD_COLUMN_FIDELITY='apply',
            KDD_SOURCE_RECOVERY='audit',
            KDD_DOC_PROFILE='audit',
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
            'solver_prompt', 'join_diagnostics', 'column_fidelity', 'source_recovery', 'doc_profile',
            'doc_budget', 'local_percent', 'doc_window', 'doc_demand',
            'solver_request_limit', 'max_stage_requests',
        ):
            self.assertEqual(d_chk[k], d_run[k], f'mismatch on {k} between check_model & run_tasks')
            self.assertEqual(d_run[k], d_res[k], f'mismatch on {k} between run_tasks & resume')
        self.assertEqual(d_chk['text_model'], 'offline-test')
        self.assertEqual(d_chk['solver_prompt'], 'p14')
        self.assertIs(d_chk['join_diagnostics'], True)
        self.assertEqual(d_chk['column_fidelity'], 'apply')
        self.assertEqual(d_chk['source_recovery'], 'audit')
        self.assertEqual(d_chk['doc_profile'], 'audit')

    def test_alpha_roles_across_launch_preflight_and_resume(self):
        import subprocess
        with tempfile.TemporaryDirectory() as td:
            env = {k: v for k, v in os.environ.items() if not k.startswith(('KDD_', 'MODEL_'))}
            env.pop('MAX_PARALLEL', None)
            env['KDD_ENV_FILE'] = str(Path(td) / 'absent.env')
            for command in (['bash', 'scripts/run_tasks.sh', '--all'],
                            [sys.executable, 'scripts/check_model.py'],
                            [sys.executable, 'scripts/resume_current_run.py', 'runs/nonexistent_preview']):
                with self.subTest(command=command):
                    result = subprocess.run([*command, '--dry-run'], cwd=ROOT, env=env,
                                            text=True, capture_output=True, check=True)
                    cfg = json.loads(result.stdout)
                    for k, v in {'model_routing': 'roles', 'model': 'ecnu-plus', 'video_model': 'ecnu-max',
                                 'reasoning_model': 'ecnu-max', 'execution_model': 'ecnu-plus',
                                 'solver_prompt': 'p14', 'quality_mode': 'lite', 'join_diagnostics': False,
                                 'column_fidelity': 'off', 'source_recovery': 'off', 'doc_profile': 'apply',
                                 'max_stage_requests': 5000, 'task_parallel': 4, 'request_concurrency': 2}.items():
                        self.assertEqual(cfg[k], v, k)
                    if command[1] != 'scripts/check_model.py':
                        self.assertEqual(cfg['run_timeout'], '24h')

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


if __name__ == '__main__':
    unittest.main()
