"""Offline tests for S3-01..03: video evidence scope, bounded repair/rollback, and E2E isolation."""
from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'champion/src/data_agent_baseline'))

from agents_v2.video_result_agent import (
    VideoResultResult,
    build_video_evidence_bundle,
    save_video_evidence,
)
from tools_v2.output_contract import extract_minimal_contract
from tools_v2.repair_controller import RepairBudget, route_repair_action, run_bounded_repair_loop
import zz_agent_v2


class S3VideoAndRepairTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_s3_01_video_evidence_roles_divergence_and_db_guard(self):
        # 1. Threshold-only / rules-only video
        r_rule = VideoResultResult(
            task_id='tv_rule', has_video=True, has_displayed_answer=False,
            decision='RECOMPUTE', confidence=0.9, source_frames=['slide #3'],
            reason='视频仅给出门槛阈值 >= 100亿，需回表计算。',
        )
        b_rule = build_video_evidence_bundle(r_rule, [r_rule], timestamps=['00:42'])
        self.assertEqual(b_rule.role, 'rules_only')
        self.assertEqual(b_rule.coverage_scope, 'threshold_only')
        self.assertFalse(b_rule.db_alignment_checked['allow_full_db_replacement'])

        # 2. Majority voting on displayed data does NOT imply complete coverage without DB alignment verification
        v1 = VideoResultResult(
            task_id='tv_disp', has_video=True, has_displayed_answer=True,
            decision='ADOPT', confidence=0.85,
            claimed_values=[['Fund A', '10'], ['Fund A', '12']],
            source_frames=['slide #5'], reason='前五条记录列表',
        )
        v2 = VideoResultResult(
            task_id='tv_disp', has_video=True, has_displayed_answer=True,
            decision='ADOPT_AND_VERIFY', confidence=0.75,
            claimed_values=[['Fund A', '10']],
            source_frames=['slide #5'], distractor_notes='疑似缺页/跨页重叠',
            reason='展示部分样本',
        )
        b_mix = build_video_evidence_bundle(v1, [v1, v1, v2])
        self.assertEqual(b_mix.role, 'mixed')
        self.assertTrue(b_mix.candidate_divergence['has_divergence'])
        self.assertNotEqual(b_mix.coverage_scope, 'complete')
        self.assertFalse(b_mix.db_alignment_checked['allow_full_db_replacement'])

        # 3. Only explicit aligned verification permits full DB replacement
        b_aligned = build_video_evidence_bundle(
            v1, [v1, v1],
            db_alignment={'entity_aligned': True, 'time_aligned': True, 'unit_aligned': True, 'sample_scope_verified': True, 'coverage_complete': True},
        )
        self.assertEqual(b_aligned.coverage_scope, 'complete')
        self.assertTrue(b_aligned.db_alignment_checked['allow_full_db_replacement'])

        ev_path = save_video_evidence(self.root / 'logs_v', b_mix, task_identity='id_v')
        saved = json.loads(ev_path.read_text(encoding='utf-8'))
        self.assertEqual(saved['video_evidence']['role'], 'mixed')

    async def test_requested_format_survives_contract_roundtrip_and_repair(self):
        contract = extract_minimal_contract('请保留千分位，金额带单位输出。')
        path = self.root / 'prediction.csv'
        path.write_text('amount\n"2,365元"\n')
        result = await run_bounded_repair_loop(
            task_id='format', attempt=1, prediction_file=path, log_dir=self.root,
            contract=contract.from_dict(contract.to_dict()), budget=RepairBudget(),
            repair_executor=lambda *_: self.fail('explicit format must not trigger repair'),
            enabled_features={'projection', 'logic', 'repair'},
        )
        self.assertEqual(result['total_rounds_used'], 0)
        self.assertFalse((self.root / 'repair').exists())

    async def test_s3_02_first_pass_zero_repairs_and_single_round_success(self):
        contract = extract_minimal_contract('How many qualified items?', task_id='t_pass')

        # First-try pass -> 0 repair calls
        p_ok = self.root / 'ok/prediction.csv'
        p_ok.parent.mkdir(parents=True)
        p_ok.write_text('cnt\n3\n', encoding='utf-8')
        called = 0

        async def _never_called(plan, r_idx):
            nonlocal called
            called += 1
            return {'new_evidence': True}

        res_ok = await run_bounded_repair_loop(
            task_id='t_pass', attempt=1, prediction_file=p_ok,
            log_dir=self.root / 'log_ok', contract=contract,
            budget=RepairBudget(max_repairs=2),
            repair_executor=_never_called,
            stats_provider=lambda: {'scope_proven': True, 'detail_row_count': 3},
        )
        self.assertEqual(called, 0)
        self.assertEqual(res_ok['total_rounds_used'], 0)
        self.assertEqual(res_ok['stop_reason'], 'no_hard_conflict')

        # Single-round repair success (detail rows -> aggregated scalar count)
        p_fix = self.root / 'fix/prediction.csv'
        p_fix.parent.mkdir(parents=True)
        p_fix.write_text('id\n1\n2\n3\n', encoding='utf-8')

        async def _fix_exec(plan, r_idx):
            self.assertEqual(plan['action'], 'local_sql_patch')
            p_fix.write_text('cnt\n3\n', encoding='utf-8')
            return {'new_evidence': True}

        res_fix = await run_bounded_repair_loop(
            task_id='t_fix', attempt=1, prediction_file=p_fix,
            log_dir=self.root / 'log_fix', contract=contract,
            budget=RepairBudget(max_repairs=2),
            repair_executor=_fix_exec,
            stats_provider=lambda: {'scope_proven': True, 'detail_row_count': 3},
        )
        self.assertEqual(res_fix['total_rounds_used'], 1)
        self.assertEqual(res_fix['stop_reason'], 'no_hard_conflict')
        self.assertFalse(res_fix['rollback_applied'])
        hist = [json.loads(ln) for ln in (self.root / 'log_fix/repair_history.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]['outcome'], 'resolved')
        self.assertNotEqual(hist[0]['before_sha256'], hist[0]['after_sha256'])

    async def test_s3_02_rollback_worse_candidate_timeout_and_cross_attempt_budget(self):
        # Task requires single target col 'store' and no aux cols
        contract = extract_minimal_contract('只列 store', task_id='t_rb')
        p_rb = self.root / 'rb/prediction.csv'
        p_rb.parent.mkdir(parents=True)
        # Initial candidate: valid CSV with 1 extra column (1 hard fail: target_column_projection)
        initial_bytes = b'store,extra\nS1,1\n'
        p_rb.write_bytes(initial_bytes)
        initial_sha = hashlib.sha256(initial_bytes).hexdigest()

        async def _worse_exec(plan, r_idx):
            # Corrupts CSV structure -> strictly worse -> must roll back!
            p_rb.write_text('store,extra\nONLY_ONE_COL\n', encoding='utf-8')
            return {'new_evidence': True}

        res_rb = await run_bounded_repair_loop(
            task_id='t_rb', attempt=1, prediction_file=p_rb,
            log_dir=self.root / 'log_rb', contract=contract,
            budget=RepairBudget(max_repairs=2),
            repair_executor=_worse_exec,
        )
        self.assertTrue(res_rb['rollback_applied'])
        self.assertEqual(res_rb['stop_reason'], 'rollback_worse_candidate')
        self.assertEqual(hashlib.sha256(p_rb.read_bytes()).hexdigest(), initial_sha)
        hist_rb = [json.loads(ln) for ln in (self.root / 'log_rb/repair_history.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertTrue(hist_rb[0]['rollback_applied'])
        self.assertEqual(hist_rb[0]['after_sha256'], initial_sha)

        # Timeout/cancellation restores best prior candidate
        p_to = self.root / 'to/prediction.csv'
        p_to.parent.mkdir(parents=True)
        p_to.write_bytes(initial_bytes)
        res_to = await run_bounded_repair_loop(
            task_id='t_to', attempt=1, prediction_file=p_to,
            log_dir=self.root / 'log_to', contract=contract,
            budget=RepairBudget(max_repairs=2),
            repair_executor=lambda p, r: asyncio.sleep(0, result={'timed_out': True}),
        )
        self.assertTrue(res_to['rollback_applied'])
        self.assertEqual(res_to['stop_reason'], 'timed_out_or_cancelled')
        self.assertEqual(p_to.read_bytes(), initial_bytes)

        # Unchanged prediction hash stops immediately
        p_unch = self.root / 'unch/prediction.csv'
        p_unch.parent.mkdir(parents=True)
        p_unch.write_bytes(initial_bytes)
        res_unch = await run_bounded_repair_loop(
            task_id='t_unch', attempt=1, prediction_file=p_unch,
            log_dir=self.root / 'log_unch', contract=contract,
            budget=RepairBudget(max_repairs=2),
            repair_executor=lambda p, r: asyncio.sleep(0, result={'new_evidence': True}),
        )
        self.assertEqual(res_unch['stop_reason'], 'unchanged_prediction_hash')

        # Cross-attempt shared budget exhaustion (bytes change, conflict signature repeats)
        shared_budget = RepairBudget(max_repairs=2)
        p_sh = self.root / 'sh/prediction.csv'
        p_sh.parent.mkdir(parents=True)
        p_sh.write_bytes(initial_bytes)
        r1 = 1

        async def _diff_still_bad(plan, idx):
            nonlocal r1
            r1 += 1
            p_sh.write_text(f'store,extra\nS{r1},{r1}\n', encoding='utf-8')
            return {'new_evidence': True}

        res_a1 = await run_bounded_repair_loop(
            task_id='t_sh', attempt=1, prediction_file=p_sh,
            log_dir=self.root / 'log_sh', contract=contract,
            budget=shared_budget, repair_executor=_diff_still_bad,
        )
        # Repeated conflict signature stops after round 1, consuming 1 of 2 shared budget
        self.assertEqual(res_a1['stop_reason'], 'repeated_conflict_signature')
        self.assertEqual(shared_budget.rounds_used, 1)
        # Attempt 2 consumes the remaining 1 round and cannot exceed max_repairs=2
        res_a2 = await run_bounded_repair_loop(
            task_id='t_sh', attempt=2, prediction_file=p_sh,
            log_dir=self.root / 'log_sh', contract=contract,
            budget=shared_budget, repair_executor=_diff_still_bad,
        )
        self.assertEqual(shared_budget.rounds_used, 2)
        res_a3 = await run_bounded_repair_loop(
            task_id='t_sh', attempt=3, prediction_file=p_sh,
            log_dir=self.root / 'log_sh', contract=contract,
            budget=shared_budget, repair_executor=_diff_still_bad,
        )
        self.assertEqual(res_a3['stop_reason'], 'budget_exhausted')
        self.assertEqual(shared_budget.rounds_used, 2)

    async def test_r3_exception_safety_cancellation_empty_csv_and_request_budgets(self):
        contract = extract_minimal_contract('How many items?', task_id='t_r3')
        valid_bad = b'id\n1\n2\n'
        valid_bad_sha = hashlib.sha256(valid_bad).hexdigest()

        # 1. Executor overwrites prediction.csv with empty bytes and raises RuntimeError
        p1 = self.root / 'r3_exc/prediction.csv'
        l1 = self.root / 'r3_exc_log'
        p1.parent.mkdir(parents=True)
        p1.write_bytes(valid_bad)

        async def _overwrite_and_raise(plan, ridx):
            p1.write_bytes(b'')
            raise RuntimeError('simulated tool crash')

        res1 = await run_bounded_repair_loop(
            task_id='t_r3', attempt=1, prediction_file=p1, log_dir=l1,
            contract=contract, budget=RepairBudget(max_repairs=2),
            repair_executor=_overwrite_and_raise,
            stats_provider=lambda: {'scope_proven': True, 'detail_row_count': 2},
        )
        self.assertEqual(res1['stop_reason'], 'executor_exception')
        self.assertTrue(res1['rollback_applied'])
        self.assertEqual(p1.read_bytes(), valid_bad)
        self.assertEqual(hashlib.sha256(p1.read_bytes()).hexdigest(), valid_bad_sha)
        hist1 = [json.loads(ln) for ln in (l1 / 'repair_history.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(hist1[0]['outcome'], 'executor_exception')
        self.assertTrue(hist1[0]['rollback_applied'])

        # 2. CancelledError restores candidate, writes repair_history.jsonl, and propagates
        p2 = self.root / 'r3_cancel/prediction.csv'
        l2 = self.root / 'r3_cancel_log'
        p2.parent.mkdir(parents=True)
        p2.write_bytes(valid_bad)

        async def _cancel_exec(plan, ridx):
            p2.write_bytes(b'corrupted')
            raise asyncio.CancelledError()

        with self.assertRaises(asyncio.CancelledError):
            await run_bounded_repair_loop(
                task_id='t_r3', attempt=1, prediction_file=p2, log_dir=l2,
                contract=contract, budget=RepairBudget(max_repairs=2),
                repair_executor=_cancel_exec,
            )
        self.assertEqual(p2.read_bytes(), valid_bad)
        hist2 = [json.loads(ln) for ln in (l2 / 'repair_history.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(hist2[0]['outcome'], 'cancelled')
        self.assertTrue(hist2[0]['rollback_applied'])

        # 3. Empty CSV produced cleanly (0 bytes) -> rolls back to prior valid candidate
        p3 = self.root / 'r3_empty/prediction.csv'
        l3 = self.root / 'r3_empty_log'
        p3.parent.mkdir(parents=True)
        p3.write_bytes(valid_bad)

        async def _empty_csv_exec(plan, ridx):
            p3.write_bytes(b'')
            return {'requests_used': 1, 'evidence_changed': True}

        res3 = await run_bounded_repair_loop(
            task_id='t_r3', attempt=1, prediction_file=p3, log_dir=l3,
            contract=contract, budget=RepairBudget(max_repairs=2),
            repair_executor=_empty_csv_exec,
        )
        self.assertTrue(res3['rollback_applied'])
        self.assertEqual(res3['stop_reason'], 'rollback_worse_candidate')
        self.assertEqual(p3.read_bytes(), valid_bad)

        # 4. Repair increases hard conflicts -> rolls back
        c_proj = extract_minimal_contract('只列 store', task_id='t_inc')
        p4 = self.root / 'r3_inc/prediction.csv'
        l4 = self.root / 'r3_inc_log'
        p4.parent.mkdir(parents=True)
        p4.write_text('store,aux\nS1,1\n', encoding='utf-8')  # 1 hard fail

        async def _more_conflicts(plan, ridx):
            p4.write_text('store,aux\nBAD_ROW\n', encoding='utf-8')  # invalid csv -> worse
            return {'requests_used': 1}

        res4 = await run_bounded_repair_loop(
            task_id='t_inc', attempt=1, prediction_file=p4, log_dir=l4,
            contract=c_proj, budget=RepairBudget(max_repairs=2),
            repair_executor=_more_conflicts,
        )
        self.assertTrue(res4['rollback_applied'])
        self.assertEqual(p4.read_text(encoding='utf-8'), 'store,aux\nS1,1\n')

        # 5. No new evidence stops without looping
        p5 = self.root / 'r3_nonev/prediction.csv'
        l5 = self.root / 'r3_nonev_log'
        p5.parent.mkdir(parents=True)
        p5.write_bytes(valid_bad)
        res5 = await run_bounded_repair_loop(
            task_id='t_r3', attempt=1, prediction_file=p5, log_dir=l5,
            contract=contract, budget=RepairBudget(max_repairs=3),
            repair_executor=lambda p, r: asyncio.sleep(0, result={'requests_used': 1}),
        )
        self.assertEqual(res5['stop_reason'], 'no_new_evidence')
        self.assertEqual(res5['total_rounds_used'], 1)

        # 6. Cumulative request budget exhausted across attempts
        p6 = self.root / 'r3_req/prediction.csv'
        l6 = self.root / 'r3_req_log'
        p6.parent.mkdir(parents=True)
        p6.write_bytes(valid_bad)
        req_budget = RepairBudget(max_repairs=5, max_requests=2)
        n_calls = 0

        async def _spend_reqs(plan, ridx):
            nonlocal n_calls
            n_calls += 1
            p6.write_text(f'id\n{n_calls}\n{n_calls+1}\n', encoding='utf-8')
            return {'requests_used': 2, 'evidence_changed': True}

        res6a = await run_bounded_repair_loop(
            task_id='t_r3', attempt=1, prediction_file=p6, log_dir=l6,
            contract=contract, budget=req_budget, repair_executor=_spend_reqs,
        )
        self.assertEqual(req_budget.requests_used, 2)
        res6b = await run_bounded_repair_loop(
            task_id='t_r3', attempt=2, prediction_file=p6, log_dir=l6,
            contract=contract, budget=req_budget, repair_executor=_spend_reqs,
        )
        self.assertEqual(res6b['stop_reason'], 'request_budget_exhausted')
        self.assertEqual(n_calls, 1)

    async def test_s3_03_concurrent_task_isolation_and_exit_compatibility(self):
        async def _run_task(tid: str, start_val: str, target_val: str):
            wdir = self.root / tid / 'workdir'
            odir = self.root / tid / 'output'
            ldir = self.root / tid / 'logs'
            wdir.mkdir(parents=True)
            pfile = wdir / 'prediction.csv'
            pfile.write_text(f'id\n{start_val}\n', encoding='utf-8')
            contract = extract_minimal_contract('How many items?', task_id=tid)

            async def _fix(plan, idx):
                await asyncio.sleep(0.01)
                pfile.write_text(f'cnt\n{target_val}\n', encoding='utf-8')
                return {'new_evidence': True}

            await run_bounded_repair_loop(
                task_id=tid, attempt=1, prediction_file=pfile,
                log_dir=ldir, contract=contract,
                budget=RepairBudget(max_repairs=2),
                repair_executor=_fix,
                stats_provider=lambda: {'scope_proven': True, 'detail_row_count': int(target_val)},
            )
            return zz_agent_v2.commit_task_prediction(
                task_id=tid, task_work_dir=wdir, task_out_dir=odir,
                run_ok=True, fallback_ran=False, contract=contract,
                quality_features={'logic', 'repair'},
                independent_stats={'scope_proven': True, 'detail_row_count': int(target_val)},
                video_direct_write=(tid == 'task_b'),
            )

        res_a, res_b = await asyncio.gather(
            _run_task('task_a', '1\n2', '5'),
            _run_task('task_b', '1\n2\n3', '9'),
        )
        self.assertTrue(res_a['receipt_eligible'])
        self.assertTrue(res_b['receipt_eligible'])
        self.assertEqual(res_b['source_kind'], 'video_direct_write')
        self.assertIn('5', (self.root / 'task_a/output/prediction.csv').read_text(encoding='utf-8'))
        self.assertIn('9', (self.root / 'task_b/output/prediction.csv').read_text(encoding='utf-8'))
        self.assertEqual(json.loads((self.root / 'task_a/output/validation.json').read_text(encoding='utf-8'))['status'], 'pass')
        self.assertEqual(json.loads((self.root / 'task_b/output/validation.json').read_text(encoding='utf-8'))['status'], 'pass')

    async def test_t2_full_round_exception_safety_coupled_artifacts_and_no_byte_evidence(self):
        contract = extract_minimal_contract('How many items?', task_id='t_t2')
        valid_bad = b'id\n1\n2\n'
        valid_bad_sha = hashlib.sha256(valid_bad).hexdigest()
        orig_sql = b'result = run_sql("SELECT 1")\n'

        # 1. Executor writes empty CSV cleanly, then stats_provider raises RuntimeError -> rollback CSV & solver.py + write history!
        w1 = self.root / 't2_stats_crash'
        w1.mkdir()
        p1 = w1 / 'prediction.csv'
        s1 = w1 / 'solver.py'
        l1 = self.root / 't2_stats_crash_log'
        p1.write_bytes(valid_bad)
        s1.write_bytes(orig_sql)
        cnt = 0

        def _stats_boom():
            nonlocal cnt
            cnt += 1
            if cnt >= 2:
                raise RuntimeError('stats_provider boom')
            return {'scope_proven': True, 'detail_row_count': 2}

        async def _empty_write(plan, ridx):
            p1.write_bytes(b'')
            s1.write_bytes(b'broken sql')
            return {'requests_used': 1}

        res1 = await run_bounded_repair_loop(
            task_id='t_t2', attempt=1, prediction_file=p1, log_dir=l1,
            contract=contract, budget=RepairBudget(max_repairs=2),
            repair_executor=_empty_write, stats_provider=_stats_boom,
            companion_paths=[s1],
        )
        self.assertEqual(res1['stop_reason'], 'evaluation_exception')
        self.assertTrue(res1['rollback_applied'])
        self.assertEqual(p1.read_bytes(), valid_bad)
        self.assertEqual(s1.read_bytes(), orig_sql)
        hist1 = [json.loads(ln) for ln in (l1 / 'repair_history.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(hist1[0]['outcome'], 'evaluation_exception')
        self.assertEqual(hist1[0]['failed_phase'], 'stats_provider')

        # 2. extra_checks_provider & validate_prediction crashes -> rollback CSV & solver.py!
        for exc_kind in ('extra', 'validate'):
            wd = self.root / f't2_{exc_kind}'
            wd.mkdir()
            px = wd / 'prediction.csv'
            sx = wd / 'solver.py'
            lx = self.root / f't2_{exc_kind}_log'
            px.write_bytes(valid_bad)
            sx.write_bytes(orig_sql)
            calls = {'n': 0}

            def _extra_fn():
                calls['n'] += 1
                if exc_kind == 'extra' and calls['n'] >= 2:
                    raise RuntimeError('extra crash')
                return []

            async def _exec_x(plan, ridx):
                px.write_text('cnt\n9\n', encoding='utf-8')
                sx.write_bytes(b'mutated sql')
                return {'requests_used': 1}

            if exc_kind == 'validate':
                from unittest.mock import patch
                orig_val = __import__('tools_v2.output_validate', fromlist=['validate_prediction']).validate_prediction
                vcalls = {'n': 0}

                def _val_crash(*a, **kw):
                    vcalls['n'] += 1
                    if vcalls['n'] >= 2:
                        raise RuntimeError('validate crash')
                    return orig_val(*a, **kw)

                with patch('tools_v2.repair_controller.validate_prediction', _val_crash):
                    rx = await run_bounded_repair_loop(
                        task_id='t_t2', attempt=1, prediction_file=px, log_dir=lx,
                        contract=contract, budget=RepairBudget(max_repairs=2),
                        repair_executor=_exec_x, companion_paths=[sx],
                    )
            else:
                rx = await run_bounded_repair_loop(
                    task_id='t_t2', attempt=1, prediction_file=px, log_dir=lx,
                    contract=contract, budget=RepairBudget(max_repairs=2),
                    repair_executor=_exec_x, extra_checks_provider=_extra_fn, companion_paths=[sx],
                )
            self.assertEqual(rx['stop_reason'], 'evaluation_exception')
            self.assertTrue(rx['rollback_applied'])
            self.assertEqual(px.read_bytes(), valid_bad)
            self.assertEqual(sx.read_bytes(), orig_sql)

        # 3. CancelledError during stats_provider -> rolls back CSV & solver.py, logs history, re-raises
        wc = self.root / 't2_cancel'
        wc.mkdir()
        pc = wc / 'prediction.csv'
        sc = wc / 'solver.py'
        lc = self.root / 't2_cancel_log'
        pc.write_bytes(valid_bad)
        sc.write_bytes(orig_sql)
        cc = 0

        def _stats_cancel():
            nonlocal cc
            cc += 1
            if cc >= 2:
                raise asyncio.CancelledError()
            return {'scope_proven': True, 'detail_row_count': 2}

        async def _exec_c(plan, ridx):
            pc.write_bytes(b'corrupted')
            sc.write_bytes(b'corrupted sql')
            return {'requests_used': 1}

        with self.assertRaises(asyncio.CancelledError):
            await run_bounded_repair_loop(
                task_id='t_t2', attempt=1, prediction_file=pc, log_dir=lc,
                contract=contract, budget=RepairBudget(max_repairs=2),
                repair_executor=_exec_c, stats_provider=_stats_cancel, companion_paths=[sc],
            )
        self.assertEqual(pc.read_bytes(), valid_bad)
        self.assertEqual(sc.read_bytes(), orig_sql)
        self.assertEqual(json.loads((lc / 'repair_history.jsonl').read_text(encoding='utf-8').splitlines()[0])['outcome'], 'cancelled')

        # 4. Worse candidate modifying solver.py rolls back BOTH CSV and solver.py
        ww = self.root / 't2_worse'
        ww.mkdir()
        pw = ww / 'prediction.csv'
        sw = ww / 'solver.py'
        lw = self.root / 't2_worse_log'
        c_proj = extract_minimal_contract('只列 store', task_id='t_w')
        init_csv = b'store,aux\nS1,1\n'
        pw.write_bytes(init_csv)
        sw.write_bytes(orig_sql)

        async def _worse_with_solver(plan, ridx):
            sw.write_bytes(b'worse_sql()')
            pw.write_bytes(b'store,aux\nBROKEN\n')
            return {'requests_used': 1, 'new_evidence': True}

        rw = await run_bounded_repair_loop(
            task_id='t_w', attempt=1, prediction_file=pw, log_dir=lw,
            contract=c_proj, budget=RepairBudget(max_repairs=2),
            repair_executor=_worse_with_solver, companion_paths=[sw],
        )
        self.assertTrue(rw['rollback_applied'])
        self.assertEqual(pw.read_bytes(), init_csv)
        self.assertEqual(sw.read_bytes(), orig_sql)

        # 5. Byte hash change ONLY (no stats/extra business evidence change) -> new_evidence MUST be False!
        wb = self.root / 't2_bytes_only'
        wb.mkdir()
        pb = wb / 'prediction.csv'
        lb = self.root / 't2_bytes_only_log'
        pb.write_text('cnt\n99\n', encoding='utf-8')
        c_cnt = extract_minimal_contract('How many items?', task_id='t_b')

        async def _only_bytes_changed(plan, ridx):
            pb.write_text('cnt\n98\n', encoding='utf-8')  # file hash changes, still 98 != 3, zero new evidence!
            return {'requests_used': 1}

        rb = await run_bounded_repair_loop(
            task_id='t_b', attempt=1, prediction_file=pb, log_dir=lb,
            contract=c_cnt, budget=RepairBudget(max_repairs=3),
            repair_executor=_only_bytes_changed,
            stats_provider=lambda: {'scope_proven': True, 'detail_row_count': 3},
        )
        self.assertEqual(rb['stop_reason'], 'no_new_evidence')
        self.assertEqual(rb['total_rounds_used'], 1)
        hb = json.loads((lb / 'repair_history.jsonl').read_text(encoding='utf-8').splitlines()[0])
        self.assertFalse(hb['new_evidence'])
        self.assertTrue(rb['rollback_applied'])
        self.assertEqual(pb.read_text(), 'cnt\n99\n')
        archive = lb / 'repair/attempt_1'
        self.assertEqual((archive / 'round_0/prediction.csv').read_bytes(), pb.read_bytes())
        rejected = (archive / 'round_1/prediction.csv').read_bytes()
        self.assertEqual(rejected, b'cnt\n98\n')
        self.assertEqual(hashlib.sha256(rejected).hexdigest(), hb['candidate_sha256'])

        # 6. Wall clock timeout aborts in-flight executor and rolls back cleanly
        wt = self.root / 't2_wall'
        wt.mkdir()
        pt = wt / 'prediction.csv'
        lw2 = self.root / 't2_wall_log'
        pt.write_bytes(valid_bad)

        async def _slow_exec(plan, ridx):
            await asyncio.sleep(0.5)
            pt.write_bytes(b'late')
            return {'requests_used': 1}

        rt = await run_bounded_repair_loop(
            task_id='t_w', attempt=1, prediction_file=pt, log_dir=lw2,
            contract=contract, budget=RepairBudget(max_repairs=2, max_wall_seconds=0.05),
            repair_executor=_slow_exec,
        )
        self.assertTrue(rt['rollback_applied'])
        self.assertEqual(rt['stop_reason'], 'wall_clock_exhausted')
        self.assertEqual(pt.read_bytes(), valid_bad)

    def test_t7_video_entities_time_agg_and_legit_multirow_boundaries(self):
        from agents_v2.video_result_agent import validate_video_scope_constraint

        b_partial = build_video_evidence_bundle(VideoResultResult(
            task_id='tv_p', has_video=True, has_displayed_answer=True,
            decision='ADOPT_AND_VERIFY', claimed_values=[['ALPH', '100'], ['BETA', '100']],
            source_frames=['s1'], reason='视频展示2024部分样本前两行',
        )).to_dict()

        # 1. Same row count (2==2) but disjoint entities -> video_entity_scope_conflict (hard fail)
        p_disj = self.root / 'v_disj.csv'
        p_disj.write_text('trading_abbr,amt\nGAMM,80\nDELT,50\n', encoding='utf-8')
        c_disj = validate_video_scope_constraint(b_partial, p_disj, source_kind='sql_solver', solver_code='result = run_sql("SELECT * FROM tx WHERE year = 2024")')
        self.assertEqual(c_disj[0]['rule_id'], 'video_entity_scope_conflict')
        self.assertEqual(c_disj[0]['status'], 'fail')

        # 2. Time window conflict (2024 vs 2022) -> video_time_window_conflict (hard fail)
        p_time = self.root / 'v_time.csv'
        p_time.write_text('trading_abbr,amt\nALPH,100\nBETA,100\n', encoding='utf-8')
        c_time = validate_video_scope_constraint(b_partial, p_time, source_kind='sql_solver', solver_code='result = run_sql("SELECT * FROM tx WHERE yr = 2022")')
        self.assertEqual(c_time[0]['rule_id'], 'video_time_window_conflict')
        self.assertEqual(c_time[0]['status'], 'fail')

        # 3. Full-DB scalar agg (n_pred=1 <= n_obs=2) -> MUST NOT blindly pass; conservative unknown
        p_agg = self.root / 'v_agg.csv'
        p_agg.write_text('cnt\n4\n', encoding='utf-8')
        c_agg = validate_video_scope_constraint(b_partial, p_agg, source_kind='sql_solver', solver_code='result = run_sql("SELECT COUNT(*) FROM metrics")', question='How many records exist?')
        self.assertEqual(c_agg[0]['status'], 'unknown')

        # 4. Legitimate multi-row detail query when video coverage_scope is unknown or question asks all records -> unknown (no false hard fail!)
        b_unk = build_video_evidence_bundle(VideoResultResult(
            task_id='tv_u', has_video=True, has_displayed_answer=True,
            decision='ADOPT_AND_VERIFY', claimed_values=[['ALPH', '100'], ['BETA', '100']],
            reason='示例面板',
        )).to_dict()
        p_multi = self.root / 'v_multi.csv'
        p_multi.write_text('trading_abbr,amt\nALPH,100\nBETA,100\nGAMM,80\nDELT,50\n', encoding='utf-8')
        c_legit = validate_video_scope_constraint(
            b_unk, p_multi, source_kind='sql_solver',
            solver_code='result = run_sql("SELECT trading_abbr, amt FROM metrics")',
            contract=extract_minimal_contract('List all the records with trading_abbr and amt'),
            question='List all the records with trading_abbr and amt',
        )
        self.assertEqual(c_legit[0]['status'], 'unknown')


if __name__ == '__main__':
    unittest.main()
