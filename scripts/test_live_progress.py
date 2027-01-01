"""Offline tests for simplified run_tasks.sh CLI presets, MMDD_HHMM naming, and live_progress dashboard."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import live_progress


class RunCliAndLiveProgressTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def _run_dry(self, args, **overrides):
        env = {k: v for k, v in os.environ.items() if not k.startswith(('KDD_', 'MODEL_'))}
        env.pop('MAX_PARALLEL', None)
        env.update(overrides)
        env['KDD_ENV_FILE'] = str(ROOT / '.env.example')
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        return subprocess.run(
            ['bash', str(ROOT / 'scripts/run_tasks.sh'), *args],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
        )

    def test_alpha_defaults_and_explicit_overrides(self):
        for preset in ([], ['--lite']):
            result = self._run_dry([*preset, '--all', '--refine', '--dry-run'])
            self.assertEqual(result.returncode, 0, result.stderr)
            config = json.loads(result.stdout)
            for key, value in {
                'preset': 'lite', 'model_routing': 'roles', 'model': 'ecnu-plus',
                'reasoning_model': 'ecnu-max', 'execution_model': 'ecnu-plus',
                'video_model': 'ecnu-max', 'solver_prompt': 'p14', 'join_diagnostics': False,
                'solver_request_limit': 80, 'max_stage_requests': 5000, 'task_wall_seconds': '5400',
                'task_parallel': 4, 'request_concurrency': 2, 'refine_case': 'single',
                'with_finalize': False, 'solver_thinking': 'disabled', 'document_cache': 'readwrite',
            }.items():
                self.assertEqual(config[key], value, key)
        result = self._run_dry(['--lite', '--all', '--dry-run'], KDD_MODEL_ROUTING='task',
                               KDD_MAX_STAGE_REQUESTS='0', KDD_SOLVER_PROMPT='champion', KDD_RUN_TIMEOUT='6h')
        self.assertEqual(result.returncode, 0, result.stderr)
        cfg = json.loads(result.stdout)
        self.assertEqual(cfg['run_timeout'], '6h')
        self.assertEqual((cfg['model_routing'], cfg['max_stage_requests'], cfg['solver_prompt']),
                         ('task', 0, 'champion'))
        self.assertIsNone(cfg['reasoning_model'])
        self.assertIsNone(cfg['execution_model'])

    def test_full_refine_independent_of_solver_prompt(self):
        for prompt in ('p14', 'p17'):
            for extra, expected in [([], None), (['--refine'], 'single'),
                                    (['--refine', '--with-finalize'], 'finalized')]:
                with self.subTest(prompt=prompt, extra=extra):
                    result = self._run_dry(['--lite', '--all', '--dry-run', *extra],
                                           KDD_SOLVER_PROMPT=prompt)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    config = json.loads(result.stdout)
                    self.assertEqual(config['solver_prompt'], prompt)
                    self.assertEqual(config['run_timeout'], '24h')
                    self.assertEqual(config['refine_case'], expected)
                    self.assertEqual(config['with_finalize'], expected == 'finalized')
                    self.assertEqual(config['refine'], bool(extra))
                    self.assertIsNone(config['resume_from'])
                    self.assertEqual(config['task_count'], 60)

    def test_finalize_requires_full_refine(self):
        for args in (['--all'], ['--refine', '--smoke6'], ['--refine', 'task_18']):
            result = self._run_dry([*args, '--with-finalize', '--dry-run'])
            self.assertEqual(result.returncode, 2)
            self.assertIn('--all', result.stderr)

    def test_removed_and_conflicting_presets(self):
        for flags in (['--b5'], ['--lite', '--b5'], ['--lite', '--b0'], ['--b0', '--lite']):
            with self.subTest(flags=flags):
                self.assertEqual(self._run_dry([*flags, '--all', '--dry-run']).returncode, 2)

    def test_simplified_presets_and_mmdd_hhmm_naming(self):
        # 1. --lite --all --live-score --dry-run
        r_lite = self._run_dry(['--lite', '--all', '--live-score', '--dry-run'])
        self.assertEqual(r_lite.returncode, 0, r_lite.stderr)
        p_lite = json.loads(r_lite.stdout)
        self.assertEqual(p_lite['preset'], 'lite')
        self.assertEqual(p_lite['task_set'], 'all')
        self.assertEqual(p_lite['task_count'], 60)
        self.assertEqual(p_lite['quality_features'], ['lite'])
        self.assertEqual(p_lite['repair_limit'], 0)
        self.assertTrue(p_lite['live'])
        self.assertTrue(p_lite['live_score'])
        self.assertRegex(p_lite['run_id_preview'], r'^baseline_lite_\d{4}_\d{4}_\d+$')
        self.assertIn(p_lite['run_id_preview'], p_lite['cache_dir'])

        # 2. --lite --focus14 --dry-run (exact 14 tasks & MMDD_HHMM name)
        r_f14 = self._run_dry(['--lite', '--focus14', '--dry-run'])
        self.assertEqual(r_f14.returncode, 0, r_f14.stderr)
        p_f14 = json.loads(r_f14.stdout)
        self.assertEqual(p_f14['task_set'], 'focus14')
        self.assertEqual(p_f14['task_count'], 14)
        self.assertEqual(len(set(p_f14['tasks'])), 14)
        self.assertRegex(p_f14['run_id_preview'], r'^subset_lite_focus14_\d{4}_\d{4}_\d+$')

        # 3. --b0 --smoke6 --name trial1 --dry-run
        r_b0 = self._run_dry(['--b0', '--smoke6', '--name', 'trial-1', '--dry-run'])
        self.assertEqual(r_b0.returncode, 0, r_b0.stderr)
        p_b0 = json.loads(r_b0.stdout)
        self.assertEqual(p_b0['preset'], 'b0')
        self.assertEqual(p_b0['task_count'], 6)
        self.assertEqual(p_b0['quality_features'], [])
        self.assertEqual(p_b0['repair_limit'], 0)
        self.assertEqual(p_b0['max_stage_requests'], 0)
        self.assertRegex(p_b0['run_id_preview'], r'^trial-1_\d{4}_\d{4}_\d+$')

        # 4. Invalid --name and --refine with --focus14 both fail cleanly with exit 2
        self.assertEqual(self._run_dry(['--name', 'bad/name', '--all', '--dry-run']).returncode, 2)
        r_ref = self._run_dry(['--refine', '--focus14', '--dry-run'])
        self.assertEqual(r_ref.returncode, 2)
        self.assertIn('--all', r_ref.stderr)

    def test_live_progress_readonly_dashboard_and_score_counts(self):
        # Build synthetic 5-task benchmark: 1 full (100), 1 partial (45), 1 zero (0), 1 running, 1 pending
        tids = ['task_10', 'task_18', 'task_23', 'task_24', 'task_33']
        bench = self.root / 'bench'
        (bench / 'evaluation/configs').mkdir(parents=True)
        for tid in tids:
            gdir = bench / 'output' / tid
            gdir.mkdir(parents=True)
            (gdir / 'gold.csv').write_text('a,b\n1,2\n', encoding='utf-8')
            (bench / 'evaluation/configs' / f'{tid}.json').write_text(
                json.dumps({
                    'schema_version': '1.0',
                    'task_id': tid,
                    'order_sensitive': False,
                    'columns': [
                        {'gold_index': 0, 'gold_name': 'a', 'type': 'text'},
                        {'gold_index': 1, 'gold_name': 'b', 'type': 'text'},
                    ],
                }),
                encoding='utf-8',
            )

        run_dir = self.root / 'runs/baseline_lite_1214_0325_999'
        (run_dir / 'temp/logs').mkdir(parents=True)
        (run_dir / 'versions.txt').write_text('2026-12-14T03:20:00+08:00\n', encoding='utf-8')
        (run_dir / 'run_manifest.json').write_text(json.dumps({'tasks': tids}), encoding='utf-8')
        (run_dir / 'console.log').write_text(
            '03:20:01 | DEBUG   | task_10 | Now process task_10 | q1\n'
            '03:20:05 | DEBUG   | task_18 | Now process task_18 | q2\n'
            '03:20:10 | DEBUG   | task_23 | Now process task_23 | q3\n'
            '03:20:15 | DEBUG   | task_24 | Now process task_24 | q4\n'
            '03:21:00 | INFO    | task_24 | __main__:64 - [task_24] 🔄 agent round #2 (messages_in_context=5)\n',
            encoding='utf-8',
        )
        (run_dir / 'temp/logs/model_requests.jsonl').write_text(
            '\n'.join([
                json.dumps({'status': 200, 'is_retry': False, 'requested_model': 'ecnu-plus', 'response_model': 'qwen4'}),
                json.dumps({'status': 429, 'is_retry': False, 'requested_model': 'ecnu-plus', 'response_model': ''}),
                json.dumps({'status': 200, 'is_retry': True, 'requested_model': 'ecnu-plus', 'response_model': 'qwen4'}),
            ]) + '\n',
            encoding='utf-8',
        )

        # Write 3 verified predictions: exact full match (1.0), partial (missing col -> recall=0.5), wrong (0.0)
        preds = {
            'task_10': 'a,b\n1,2\n',          # 100%, official PASS
            'task_18': 'a\n1\n',              # partial (0.50), official FAIL
            'task_23': 'x\n99\n',             # zero (0.00), official FAIL
        }
        for tid, content in preds.items():
            pdir = run_dir / 'predictions' / tid
            pdir.mkdir(parents=True)
            pfile = pdir / 'prediction.csv'
            pfile.write_text(content, encoding='utf-8')
            sha = hashlib.sha256(pfile.read_bytes()).hexdigest()
            (pdir / 'completion.json').write_text(
                json.dumps({'success': True, 'prediction_sha256': sha}),
                encoding='utf-8',
            )
            (run_dir / 'temp/logs' / tid).mkdir(parents=True, exist_ok=True)
            (run_dir / 'temp/logs' / tid / 'timing.json').write_text('{"wall_s": 10}', encoding='utf-8')

        before_files = sorted(str(p.relative_to(run_dir)) for p in run_dir.rglob('*'))
        scorer = live_progress.LiveScoreCache(root=ROOT, bench_dir=bench)
        snap = live_progress.collect_snapshot(run_dir, root=ROOT, live_score=True, scorer=scorer)
        after_files = sorted(str(p.relative_to(run_dir)) for p in run_dir.rglob('*'))

        # Strictly read-only observer: zero files added/removed inside run_dir
        self.assertEqual(before_files, after_files)
        self.assertFalse((run_dir / 'evaluation.json').exists())

        self.assertEqual(snap['expected'], 5)
        self.assertEqual(snap['completed'], 3)
        self.assertEqual(snap['active'], ['task_24'])
        self.assertEqual(snap['pending'], 1)
        self.assertEqual(snap['http']['total'], 3)
        self.assertEqual(snap['http']['retries'], 1)
        self.assertEqual(snap['http']['rate_429'], 1)

        sc = snap['scores']
        self.assertIsNotNone(sc)
        self.assertEqual(sc['mode'], 'live_readonly_observation')
        self.assertEqual(sc['scored_count'], 3)
        self.assertEqual(sc['full_count'], 1)
        self.assertEqual(sc['partial_count'], 1)
        self.assertEqual(sc['zero_count'], 1)
        self.assertEqual(sc['official_pass'], 1)
        self.assertAlmostEqual(sc['total_score_100'], (1.0 + 0.5 + 0.0) / 5.0 * 100.0, places=2)
        self.assertAlmostEqual(sc['completed_avg_100'], (1.0 + 0.5 + 0.0) / 3.0 * 100.0, places=2)

        rendered = live_progress.render_dashboard(snap, color=False)
        self.assertIn('总进度 [', rendered)
        self.assertIn('3/5 ( 60.0%)', rendered)
        self.assertIn('满分=1', rendered)
        self.assertIn('部分分=1', rendered)
        self.assertIn('零分=1', rendered)
        self.assertIn('只读实时观测·不参与求解', rendered)

        # Incremental cache hit check (second call reuses cached tuples)
        snap2 = live_progress.collect_snapshot(run_dir, root=ROOT, live_score=True, scorer=scorer)
        self.assertEqual(snap2['scores']['total_score_100'], snap['scores']['total_score_100'])


if __name__ == '__main__':
    unittest.main()
