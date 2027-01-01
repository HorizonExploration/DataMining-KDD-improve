"""Offline tests for scripts/compare_runs.py (S0-02)."""
from __future__ import annotations

import csv
import json
import math
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

import sys
sys.path.insert(0, str(ROOT / 'scripts'))
from compare_runs import compare_runs
import evaluate_run


def _write_eval(run_dir: Path, course_rows: list[dict], official_rows: list[dict], *, scope: str = 'public60', lam: float = 0.1):
    run_dir.mkdir(parents=True, exist_ok=True)
    n = len(course_rows)
    payload = {
        'scope': scope,
        'task_count': n,
        'lambda': lam,
        'course_score_100': sum(r['score'] for r in course_rows) / n * 100.0,
        'official_task_accuracy': sum(r['score'] for r in official_rows) / n,
        'course_results': course_rows,
        'official_results': official_rows,
    }
    (run_dir / 'evaluation.json').write_text(json.dumps(payload, indent=2), encoding='utf-8')


class CompareRunsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_self_comparison_and_out_of_order_alignment(self):
        base = self.root / 'base'
        cand = self.root / 'cand'
        _write_eval(
            base,
            [{'task_id': 'task_10', 'score': 0.5, 'pred_csv': ''}, {'task_id': 'task_2', 'score': 1.0, 'pred_csv': ''}],
            [{'task_id': 'task_2', 'score': 1, 'passed': True}, {'task_id': 'task_10', 'score': 0, 'passed': False}],
        )
        _write_eval(
            cand,
            [{'task_id': 'task_2', 'score': 1.0, 'pred_csv': ''}, {'task_id': 'task_10', 'score': 0.5, 'pred_csv': ''}],
            [{'task_id': 'task_10', 'score': 0, 'passed': False}, {'task_id': 'task_2', 'score': 1, 'passed': True}],
        )
        out = self.root / 'out_self'
        summary = compare_runs(base, cand, out)
        self.assertEqual(summary['metrics']['course_delta_mean'], 0.0)
        self.assertEqual(summary['metrics']['official_delta_mean'], 0.0)
        self.assertEqual(summary['task_changes']['improved'], [])
        self.assertEqual(summary['task_changes']['regressed'], [])
        self.assertEqual(len(summary['task_changes']['unchanged']), 2)
        with (out / 'comparison.csv').open(encoding='utf-8') as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([r['task_id'] for r in rows], ['task_10', 'task_2'])
        self.assertTrue(all(float(r['course_delta']) == 0.0 for r in rows))

    def test_duplicate_and_missing_entries_rejected(self):
        base = self.root / 'base_dup'
        cand = self.root / 'cand_dup'
        _write_eval(
            base,
            [{'task_id': 'task_1', 'score': 1.0}, {'task_id': 'task_1', 'score': 0.0}],
            [{'task_id': 'task_1', 'score': 1, 'passed': True}, {'task_id': 'task_1', 'score': 0, 'passed': False}],
        )
        _write_eval(cand, [{'task_id': 'task_1', 'score': 1.0}], [{'task_id': 'task_1', 'score': 1, 'passed': True}])
        with self.assertRaises(ValueError):
            compare_runs(base, cand, self.root / 'out_dup')

        base2 = self.root / 'base_miss'
        _write_eval(
            base2,
            [{'task_id': 'task_1', 'score': 1.0}, {'task_id': 'task_2', 'score': 0.0}],
            [{'task_id': 'task_1', 'score': 1, 'passed': True}],
        )
        with self.assertRaises(ValueError):
            compare_runs(base2, cand, self.root / 'out_miss')

    def test_scope_mismatch_and_cancelling_deltas_unrounded_mean(self):
        base = self.root / 'base_full'
        cand = self.root / 'cand_sub'
        _write_eval(
            base,
            [{'task_id': 'task_1', 'score': 0.0}, {'task_id': 'task_2', 'score': 1.0}, {'task_id': 'task_3', 'score': 0.333333333}],
            [{'task_id': 'task_1', 'score': 0, 'passed': False}, {'task_id': 'task_2', 'score': 1, 'passed': True}, {'task_id': 'task_3', 'score': 0, 'passed': False}],
        )
        _write_eval(
            cand,
            [{'task_id': 'task_1', 'score': 1.0}, {'task_id': 'task_2', 'score': 0.0}],
            [{'task_id': 'task_1', 'score': 1, 'passed': True}, {'task_id': 'task_2', 'score': 0, 'passed': False}],
            scope='selected_tasks_only',
        )
        with self.assertRaises(ValueError):
            compare_runs(base, cand, self.root / 'out_fail_scope')

        summary = compare_runs(base, cand, self.root / 'out_allow_scope', allow_scope_mismatch=True)
        self.assertTrue(summary['comparability']['scope_mismatch'])
        self.assertFalse(summary['comparability']['comparable_full_60'])
        self.assertEqual(summary['compared_task_count'], 2)
        self.assertTrue(math.isclose(summary['metrics']['course_delta_mean'], 0.0, abs_tol=1e-9))
        self.assertEqual(summary['task_changes']['improved'], ['task_1'])
        self.assertEqual(summary['task_changes']['regressed'], ['task_2'])
        self.assertEqual(summary['only_in_base'], ['task_3'])

    def test_real_shared_public60_self_comparison(self):
        shared = ROOT / 'runs/shared_public60_20261026'
        out = self.root / 'shared_self'
        summary = compare_runs(shared, shared, out)
        self.assertEqual(summary['compared_task_count'], 60)
        self.assertEqual(summary['metrics']['course_delta_mean'], 0.0)
        self.assertEqual(summary['metrics']['official_delta_mean'], 0.0)
        self.assertTrue(math.isclose(summary['metrics']['base_course_score_100'], 78.90266666666666, abs_tol=1e-9))
        # shared_public60 contains historical reuse/migrations, so formal_comparable must be False
        self.assertFalse(summary['comparability']['formal_comparable'])
        self.assertEqual(summary['comparability']['comparison_mode'], 'diagnostic_only')

    def test_r5_formal_comparability_gates(self):
        import hashlib

        public_ids = json.loads((ROOT / 'data/public_reference_tasks.json').read_text(encoding='utf-8'))['task_ids']
        canon_course = hashlib.sha256((ROOT / 'champion/src/data_agent_baseline/run_compare_to_gt.py').read_bytes()).hexdigest()
        canon_official = hashlib.sha256((ROOT / 'DataSpace/evaluation/evaluate.py').read_bytes()).hexdigest()

        def _digest(v):
            return hashlib.sha256(json.dumps(v, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()

        def _make_full60(
            rdir: Path,
            *,
            quality: str = '',
            src_hash: str = 'abc',
            with_manifest: bool = True,
            with_reuse: bool = False,
            task_ids: list[str] | None = None,
            empty_identity: bool = False,
            drop_cfg_key: str | None = None,
            eval_hashes: dict | None = None,
            break_artifact: bool = False,
            data_quality: dict | None = None,
        ):
            tids = list(task_ids or public_ids)
            crs = [{'task_id': tid, 'score': 1.0, 'pred_csv': str(rdir / 'predictions' / tid / 'prediction.csv')} for tid in tids]
            ofs = [{'task_id': tid, 'score': 1, 'passed': True} for tid in tids]
            _write_eval(rdir, crs, ofs, scope='public60')
            ev_data = json.loads((rdir / 'evaluation.json').read_text(encoding='utf-8'))
            ev_obj = {'course_sha256': canon_course, 'official_sha256': canon_official} if eval_hashes is None else eval_hashes
            if ev_obj:
                ev_data['evaluators'] = ev_obj
            (rdir / 'exit-code.txt').write_text('0\n', encoding='utf-8')
            if with_manifest:
                if empty_identity:
                    ident = {}
                else:
                    cfg = {
                        'MODEL_NAME': 'ecnu-plus',
                        'MODEL_API_PROFILE': 'openai',
                        'MODEL_THINKING_FORMAT': 'ecnu',
                        'MODEL_SOLVER_THINKING': 'disabled',
                        'ASR_BACKEND': 'local',
                        'KDD_DOC_CACHE_MODE': 'readwrite',
                        'MAX_PARALLEL': '4',
                        'MODEL_MAX_CONCURRENCY': '2',
                        'KDD_QUALITY_FEATURES': quality,
                        'KDD_SOLVER_PROMPT': 'champion',
                        'KDD_JOIN_DIAGNOSTICS': '0',
                        'KDD_REPAIR_LIMIT': '2' if 'repair' in quality else '0',
                        'KDD_QUALITY_POLICY_VERSION': 's0-v1',
                        'KDD_SOLVER_REQUEST_LIMIT': '80',
                        'KDD_MAX_STAGE_REQUESTS': '0',
                    }
                    cfg.update(data_quality or {})
                    if drop_cfg_key:
                        cfg.pop(drop_cfg_key, None)
                    ident = {
                        'schema': 1,
                        'source': {'champion/src/data_agent_baseline/zz_agent_v2.py': src_hash},
                        'inputs': {tid: f'in_{tid}' for tid in public_ids},
                        'asr_weights': {'tiny/model.bin': 'w0'},
                        'evaluators': ev_obj,
                        'endpoint_sha256': 'ep0',
                        'configuration': cfg,
                    }
                id_sha = _digest(ident)
                (rdir / 'run_manifest.json').write_text(
                    json.dumps({'identity': ident, 'identity_sha256': id_sha, 'tasks': tids, 'evaluators': ev_obj}),
                    encoding='utf-8',
                )
                if not empty_identity:
                    ev_data['manifest_identity_sha256'] = id_sha
            else:
                id_sha = 'none'

            pred_hashes: dict[str, str] = {}
            for idx, tid in enumerate(tids):
                pdir = rdir / 'predictions' / tid
                pdir.mkdir(parents=True, exist_ok=True)
                pfile = pdir / 'prediction.csv'
                pfile.write_text('val\n1\n', encoding='utf-8')
                pred_hashes[tid] = hashlib.sha256(pfile.read_bytes()).hexdigest()
                if break_artifact and idx == 0:
                    continue
                comp = {
                    'success': True,
                    'run_identity': id_sha,
                    'prediction_sha256': pred_hashes[tid],
                }
                if quality:
                    report = json.dumps({'prediction_sha256': pred_hashes[tid]}).encode()
                    (pdir / 'validation.json').write_bytes(report)
                    comp['validation_sha256'] = hashlib.sha256(report).hexdigest()
                (pdir / 'completion.json').write_text(json.dumps(comp), encoding='utf-8')

            ev_data['prediction_hashes'] = pred_hashes
            ev_data['predictions_sha256'] = _digest(pred_hashes)
            (rdir / 'evaluation.json').write_text(json.dumps(ev_data, indent=2), encoding='utf-8')

            if with_reuse:
                (rdir / 'resume.json').write_text(json.dumps({'reused_tasks': [tids[0]], 'metric_scope': 'resumed_predictions_plus_new_tasks'}), encoding='utf-8')

        p20_base = self.root / 'p20_off'
        p20_test = self.root / 'p20_test'
        _make_full60(p20_base, data_quality={'KDD_COLUMN_FIDELITY': 'off', 'KDD_SOURCE_RECOVERY': 'off'})
        _make_full60(p20_test, data_quality={'KDD_COLUMN_FIDELITY': 'apply', 'KDD_SOURCE_RECOVERY': 'audit'})
        p20 = compare_runs(p20_base, p20_test, self.root / 'out_p20')['comparability']
        self.assertTrue(p20['formal_comparable'])
        self.assertEqual(set(p20['known_experiment_variables']), {'KDD_COLUMN_FIDELITY', 'KDD_SOURCE_RECOVERY'})
        invalid = self.root / 'p20_invalid'
        _make_full60(invalid, data_quality={'KDD_COLUMN_FIDELITY': 'unknown', 'KDD_SOURCE_RECOVERY': 'audit'})
        rejected = compare_runs(p20_base, invalid, self.root / 'out_invalid')['comparability']
        self.assertFalse(rejected['formal_comparable'])
        self.assertIn('cand_invalid_data_quality_settings', rejected['non_comparable_reasons'])

        b0 = self.root / 'r5_b0'
        b5 = self.root / 'r5_b5'
        _make_full60(b0, quality='')
        _make_full60(b5, quality='projection,logic,repair')
        s_ok = compare_runs(b0, b5, self.root / 'out_r5_ok')
        self.assertTrue(s_ok['comparability']['formal_comparable'])
        self.assertTrue(s_ok['comparability']['comparable_full_60'])
        report = b5 / 'predictions' / public_ids[0] / 'validation.json'
        original = report.read_bytes()
        report.unlink()
        invalid = compare_runs(b0, b5, self.root / 'out_missing_validation')
        self.assertFalse(invalid['comparability']['formal_comparable'])
        report.write_bytes(original)
        self.assertEqual(s_ok['comparability']['comparison_mode'], 'formal')

        # 1. Missing manifest -> diagnostic_only
        b_noman = self.root / 'r5_noman'
        _make_full60(b_noman, with_manifest=False)
        s_noman = compare_runs(b_noman, b5, self.root / 'out_r5_noman')
        self.assertFalse(s_noman['comparability']['formal_comparable'])
        self.assertFalse(s_noman['comparability']['comparable_full_60'])
        self.assertEqual(s_noman['comparability']['comparison_mode'], 'diagnostic_only')

        # 2. Source mismatch -> diagnostic_only
        b_src = self.root / 'r5_src'
        _make_full60(b_src, quality='projection', src_hash='DIFF_HASH')
        s_src = compare_runs(b0, b_src, self.root / 'out_r5_src')
        self.assertFalse(s_src['comparability']['formal_comparable'])
        self.assertFalse(s_src['comparability']['comparable_full_60'])
        self.assertIn('source_fingerprint_mismatch', s_src['comparability']['non_comparable_reasons'])

        # 3. Prediction reuse -> diagnostic_only
        b_reuse = self.root / 'r5_reuse'
        _make_full60(b_reuse, quality='projection', with_reuse=True)
        s_reuse = compare_runs(b0, b_reuse, self.root / 'out_r5_reuse')
        self.assertFalse(s_reuse['comparability']['formal_comparable'])
        self.assertFalse(s_reuse['comparability']['comparable_full_60'])
        self.assertIn('cand_prediction_reuse', s_reuse['comparability']['non_comparable_reasons'])

        # 4. T4 counterexamples: fake_0..fake_59 + identity={} + valid sha -> MUST BE diagnostic_only
        fake_ids = [f'fake_{i}' for i in range(60)]
        f_a = self.root / 't4_fake_a'
        f_b = self.root / 't4_fake_b'
        _make_full60(f_a, task_ids=fake_ids, empty_identity=True, eval_hashes={})
        _make_full60(f_b, task_ids=fake_ids, empty_identity=True, eval_hashes={})
        s_fake = compare_runs(f_a, f_b, self.root / 'out_t4_fake')
        self.assertFalse(s_fake['comparability']['formal_comparable'])
        self.assertFalse(s_fake['comparability']['comparable_full_60'])
        self.assertEqual(s_fake['comparability']['comparison_mode'], 'diagnostic_only')
        self.assertIn('task_set_not_public60', s_fake['comparability']['non_comparable_reasons'])

        # 5. Both missing required config field (KDD_DOC_CACHE_MODE) -> cannot pass as matching
        mc_a = self.root / 't4_missing_cfg_a'
        mc_b = self.root / 't4_missing_cfg_b'
        _make_full60(mc_a, quality='', drop_cfg_key='KDD_DOC_CACHE_MODE')
        _make_full60(mc_b, quality='projection', drop_cfg_key='KDD_DOC_CACHE_MODE')
        s_mc = compare_runs(mc_a, mc_b, self.root / 'out_t4_mc')
        self.assertFalse(s_mc['comparability']['formal_comparable'])

        # 6. Mismatched or missing evaluator fingerprints -> diagnostic_only
        ev_bad = self.root / 't4_ev_bad'
        _make_full60(ev_bad, quality='projection', eval_hashes={'course_sha256': 'tampered', 'official_sha256': canon_official})
        s_ev = compare_runs(b0, ev_bad, self.root / 'out_t4_ev')
        self.assertFalse(s_ev['comparability']['formal_comparable'])

        # 7. Broken completion/prediction artifact linkage -> diagnostic_only
        brk = self.root / 't4_brk'
        _make_full60(brk, quality='projection', break_artifact=True)
        s_brk = compare_runs(b0, brk, self.root / 'out_t4_brk')
        self.assertFalse(s_brk['comparability']['formal_comparable'])

        # 8. Same directory comparison -> diagnostic_only
        s_same = compare_runs(b0, b0, self.root / 'out_t4_same')
        self.assertFalse(s_same['comparability']['formal_comparable'])
        self.assertIn('same_run_directory', s_same['comparability']['non_comparable_reasons'])

        # 9. C4-1: Modify prediction + completion.json after evaluation (stale evaluation.json) -> diagnostic_only
        b_stale = self.root / 'c4_stale'
        _make_full60(b_stale, quality='projection')
        target_tid = public_ids[0]
        stale_pred = b_stale / 'predictions' / target_tid / 'prediction.csv'
        stale_pred.write_text('val\n999\n', encoding='utf-8')
        stale_comp = b_stale / 'predictions' / target_tid / 'completion.json'
        comp_obj = json.loads(stale_comp.read_text(encoding='utf-8'))
        comp_obj['prediction_sha256'] = hashlib.sha256(stale_pred.read_bytes()).hexdigest()
        stale_comp.write_text(json.dumps(comp_obj), encoding='utf-8')
        s_stale = compare_runs(b0, b_stale, self.root / 'out_c4_stale')
        self.assertFalse(s_stale['comparability']['formal_comparable'])
        self.assertEqual(s_stale['comparability']['comparison_mode'], 'diagnostic_only')
        self.assertIn(f'cand_stale_evaluation_prediction_changed:{target_tid}', s_stale['comparability']['non_comparable_reasons'])

        # 10. C4-2: Strip manifest_identity_sha256 & evaluators from evaluation.json -> diagnostic_only
        b_strip = self.root / 'c4_strip'
        _make_full60(b_strip, quality='projection')
        ev_strip_p = b_strip / 'evaluation.json'
        ev_strip = json.loads(ev_strip_p.read_text(encoding='utf-8'))
        ev_strip.pop('manifest_identity_sha256', None)
        ev_strip.pop('evaluators', None)
        ev_strip_p.write_text(json.dumps(ev_strip), encoding='utf-8')
        s_strip = compare_runs(b0, b_strip, self.root / 'out_c4_strip')
        self.assertFalse(s_strip['comparability']['formal_comparable'])
        self.assertIn('cand_eval_missing_manifest_identity', s_strip['comparability']['non_comparable_reasons'])
        self.assertIn('cand_eval_missing_evaluator_fingerprints', s_strip['comparability']['non_comparable_reasons'])

    def test_d4_2_snapshot_evaluation_and_drift_protection(self):
        import hashlib
        public_ids = json.loads((ROOT / 'data/public_reference_tasks.json').read_text(encoding='utf-8'))['task_ids']
        tid = public_ids[0]
        bench = self.root / 'bench'
        (bench / 'output' / tid).mkdir(parents=True)
        (bench / 'evaluation/configs').mkdir(parents=True)
        (bench / 'output' / tid / 'gold.csv').write_text('cnt\n3\n', encoding='utf-8')
        (bench / 'evaluation/configs' / f'{tid}.json').write_text(json.dumps({
            'schema_version': '1.0',
            'task_id': tid,
            'order_sensitive': False,
            'columns': [{
                'gold_index': 0,
                'gold_name': 'cnt',
                'type': 'number',
                'comparison': {'mode': 'integer'},
            }],
        }), encoding='utf-8')

        def _make_run(name: str, val: str) -> Path:
            r = self.root / name
            (r / 'predictions' / tid).mkdir(parents=True)
            (r / 'predictions' / tid / 'prediction.csv').write_text(f'cnt\n{val}\n', encoding='utf-8')
            (r / 'exit-code.txt').write_text('0\n', encoding='utf-8')
            (r / 'run_manifest.json').write_text(json.dumps({'identity_sha256': f'id_{name}'}), encoding='utf-8')
            return r

        # 1. Normal static prediction evaluates cleanly via frozen snapshot
        r_ok = _make_run('eval_ok', '3')
        rep_ok = evaluate_run.evaluate_run_dir(r_ok, tasks=[tid], root=ROOT, bench_dir=bench)
        self.assertTrue(rep_ok['snapshot_verified'])
        self.assertEqual(rep_ok['course_score_100'], 100.0)
        self.assertEqual(rep_ok['official_task_accuracy'], 1.0)
        self.assertTrue((r_ok / 'evaluation.json').is_file())
        expected_sha = hashlib.sha256((r_ok / 'predictions' / tid / 'prediction.csv').read_bytes()).hexdigest()
        self.assertEqual(rep_ok['prediction_hashes'][tid], expected_sha)

        # 2a. Prediction modified and left altered mid-scoring -> raises RuntimeError & writes NO evaluation.json
        r_mod = _make_run('eval_mod', '3')
        pred_mod = r_mod / 'predictions' / tid / 'prediction.csv'

        def _mutate_mid_eval(run_dir, snap_preds):
            pred_mod.write_text('cnt\n999\n', encoding='utf-8')

        with self.assertRaises(RuntimeError):
            evaluate_run.evaluate_run_dir(
                r_mod, tasks=[tid], root=ROOT, bench_dir=bench, post_freeze_hook=_mutate_mid_eval,
            )
        self.assertFalse((r_mod / 'evaluation.json').exists())

        # 2b. Even if prediction is modified then restored mid-scoring, scores & hashes BOTH strictly match snapshot!
        r_flip = _make_run('eval_flip', '3')
        pred_flip = r_flip / 'predictions' / tid / 'prediction.csv'
        orig_bytes = pred_flip.read_bytes()

        def _flip_and_restore(run_dir, snap_preds):
            pred_flip.write_text('cnt\n999\n', encoding='utf-8')
            pred_flip.write_bytes(orig_bytes)

        rep_flip = evaluate_run.evaluate_run_dir(
            r_flip, tasks=[tid], root=ROOT, bench_dir=bench, post_freeze_hook=_flip_and_restore,
        )
        self.assertEqual(rep_flip['course_score_100'], 100.0)
        self.assertEqual(rep_flip['prediction_hashes'][tid], hashlib.sha256(orig_bytes).hexdigest())

        # 3. Prediction deleted mid-scoring -> raises RuntimeError & writes NO evaluation.json
        r_del = _make_run('eval_del', '3')
        pred_del = r_del / 'predictions' / tid / 'prediction.csv'

        def _delete_mid_eval(run_dir, snap_preds):
            pred_del.unlink()

        with self.assertRaises(RuntimeError):
            evaluate_run.evaluate_run_dir(
                r_del, tasks=[tid], root=ROOT, bench_dir=bench, post_freeze_hook=_delete_mid_eval,
            )
        self.assertFalse((r_del / 'evaluation.json').exists())

    def test_p14_07_error_classifier_hierarchy_coexistence_and_scorer_conflict(self):
        from compare_runs import classify_prediction_errors
        g_dir = self.root / 'err_cls'
        g_dir.mkdir()
        gold = g_dir / 'gold.csv'
        gold.write_text('code,name,amt\n001,Alpha,100\n001,Alpha,100\n002,Beta,200\n', encoding='utf-8')

        # 1. Missing prediction
        r_miss = classify_prediction_errors(gold, g_dir / 'absent.csv', course_score=0.0, official_passed=False)
        self.assertEqual(r_miss['first_provable'], 'missing_or_invalid')

        # 2. Both column_mismatch and row_count_mismatch coexist cleanly
        p_both = g_dir / 'p_both.csv'
        p_both.write_text('id,code,name,amt\n1,001,Alpha,100\n', encoding='utf-8')
        r_both = classify_prediction_errors(gold, p_both, course_score=90.0, official_passed=False)
        self.assertEqual(r_both['causes'], ['column_mismatch', 'row_count_mismatch'])

        # 3. Format mismatch with scorer conflict (official=True, course=0.0 like task_87)
        g_bool = g_dir / 'gold_bool.csv'
        g_bool.write_text('ans\nYes\n', encoding='utf-8')
        p_bool = g_dir / 'pred_bool.csv'
        p_bool.write_text('ans\nyes\n', encoding='utf-8')
        r_bool = classify_prediction_errors(g_bool, p_bool, course_score=0.0, official_passed=True)
        self.assertEqual(r_bool['causes'], ['format_mismatch'])
        self.assertTrue(r_bool['scorer_conflict'])

        # 4. Order mismatch with scorer conflict (course=100, official=False like task_103)
        p_ord = g_dir / 'p_ord.csv'
        p_ord.write_text('code,name,amt\n002,Beta,200\n001,Alpha,100\n001,Alpha,100\n', encoding='utf-8')
        r_ord = classify_prediction_errors(gold, p_ord, course_score=100.0, official_passed=False)
        self.assertEqual(r_ord['causes'], ['order_mismatch'])
        self.assertTrue(r_ord['scorer_conflict'])

        # 5. Duplicate/pairing mismatch (wrong dedup drops duplicate row -> row_count_mismatch; wrong pairing -> duplicate_or_pairing_mismatch)
        p_pair = g_dir / 'p_pair.csv'
        p_pair.write_text('code,name,amt\n001,Beta,100\n001,Alpha,100\n002,Alpha,200\n', encoding='utf-8')
        r_pair = classify_prediction_errors(gold, p_pair, course_score=100.0, official_passed=False)
        self.assertEqual(r_pair['causes'], ['duplicate_or_pairing_mismatch'])
        for left, right in [('12345678901', '12345678902'), ('001', '1'), ('1,23', '123'), ('NA', 'NULL')]:
            gold.write_text(f'v\n"{left}"\n')
            p_pair.write_text(f'v\n"{right}"\n')
            self.assertEqual(classify_prediction_errors(gold, p_pair)['causes'], ['unresolved_relation_mismatch'])

    def test_input_comparison_and_physical_requests(self):
        for label in ('base', 'candidate'):
            directory = self.root / label
            _write_eval(directory, [{'task_id': 'task_1', 'score': 1.0}],
                        [{'task_id': 'task_1', 'score': 1, 'passed': True}])
            logs = directory / 'temp/logs'
            logs.mkdir(parents=True)
            item = {'task_id': 'task_1', 'requests': 2, 'total_http_attempts': 9,
                    'solver_evidence': {'data': label, 'selection': 'a', 'video': 'b', 'context': 'c'}}
            (logs / 'token_summary.json').write_text(json.dumps({'per_task': [item]}))
        report = compare_runs(self.root / 'base', self.root / 'candidate', self.root / 'report')
        self.assertEqual(report['solver_input_match'], {'different': 1})
        with (self.root / 'report/comparison.csv').open() as handle:
            row = next(csv.DictReader(handle))
        self.assertEqual(row['solver_input_differences'], 'data')
        self.assertEqual(row['cand_http_attempts'], '9')
        self.assertEqual(row['base_requests'], '2')
        self.assertEqual(row['cand_scorer_conflict'], 'False')


if __name__ == '__main__':
    unittest.main()
