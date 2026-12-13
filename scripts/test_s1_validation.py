"""Offline tests for S1-01..04: output contract, projection/fidelity, independent validation, and unified exit."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import duckdb
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'champion/src/data_agent_baseline'))

from tools_v2.artifact_cache import file_digest
from tools_v2.explore_tool import build_explore_tool
from tools_v2.output_contract import extract_minimal_contract, parse_solver_contract_annotations, render_logic_guardrail_hint, render_projection_hint, save_requirements
from tools_v2.output_finalize import finalize_prediction, finalize_prediction_for_task
from tools_v2.output_validate import build_independent_stats_for_task, compute_independent_stats, validate_prediction
from tools_v2.run_solver_tool import _inspect_prediction
from tools_v2.run_state import write_completion
from tools_v2.scaffold_tool import generate_solver_scaffold
import zz_agent_v2


class S1ContractProjectionValidationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    @patch.dict(os.environ, KDD_QUALITY_FEATURES='projection')
    def test_solver_annotation_cannot_drop_requested_columns(self):
        work = self.root / 'workdir'
        work.mkdir()
        spec = {'target_columns': ['SecuAbbr'], 'auxiliary_allowed': False}
        (work / 'solver.py').write_text('# @contract ' + json.dumps(spec))
        for question, headers in [
            ('列出基金简称和基金中文简称', ['ChiNameAbbr', 'SecuAbbr']),
            ('Which funds performed best? Return fund names plus annual returns.', ['SecuAbbr', 'annual_return']),
        ]:
            with self.subTest(question=question):
                (self.root / 'task.json').write_text(json.dumps({'question': question}))
                frame = pd.DataFrame([['001', 'NA']], columns=headers)
                contract = extract_minimal_contract(question, explicit_spec=spec)
                _, report = finalize_prediction(frame, contract, enabled=True, question=question)
                self.assertEqual(report['status'], 'unknown')
                pd.testing.assert_frame_equal(finalize_prediction_for_task(frame, self.root), frame)
        (self.root / 'task.json').write_text(json.dumps({'question': '只列基金简称'}))
        frame = pd.DataFrame([['001', 'NA']], columns=['SecuAbbr', 'record_id'])
        self.assertEqual(list(finalize_prediction_for_task(frame, self.root)), ['SecuAbbr'])

    def test_s1_01_cn_en_contracts_and_unknown_preservation(self):
        c_rank = extract_minimal_contract('取销售额前三条交易，只列门店，允许重复', task_id='t_rank')
        self.assertEqual(c_rank.answer_type, 'ranked_list')
        self.assertEqual(c_rank.granularity, 'record')
        self.assertEqual(c_rank.top_n, 3)
        self.assertTrue(c_rank.allow_duplicates)
        self.assertFalse(c_rank.auxiliary_allowed)
        self.assertEqual([c.name for c in c_rank.target_columns], ['门店'])

        c_count = extract_minimal_contract('How many qualified funds are there?', task_id='t_cnt')
        self.assertEqual(c_count.answer_type, 'scalar_count')
        self.assertEqual(c_count.granularity, 'scalar')

        c_entity = extract_minimal_contract('哪些公司满足条件且非国有？', task_id='t_ent')
        self.assertEqual(c_entity.answer_type, 'entity_list')
        self.assertFalse(c_entity.allow_duplicates)
        self.assertTrue(len(c_entity.negation_filters) >= 1)

        c_group = extract_minimal_contract('按年份分组统计各年度交易总额', task_id='t_grp')
        self.assertEqual(c_group.answer_type, 'grouped_agg')
        self.assertEqual(c_group.granularity, 'group')

        c_unk = extract_minimal_contract('请给出分析结果。', task_id='t_unk')
        self.assertEqual(c_unk.answer_type, 'unknown')
        self.assertIn('answer_type', c_unk.unknown_items)

        spec = parse_solver_contract_annotations('# @contract {"target_columns": ["store"], "auxiliary_allowed": false}\n')
        self.assertEqual(spec['target_columns'], ['store'])

        req_path = save_requirements(self.root, c_rank, attempt=1, task_identity='id1')
        saved = json.loads(req_path.read_text(encoding='utf-8'))
        self.assertEqual(saved['answer_type'], 'ranked_list')

    def test_s1_02_projection_fidelity_idempotency_and_raw_inspect(self):
        # Leading zeros, literal 'NA', empty string, raw date, scientific notation, duplicate rows
        df = pd.DataFrame({
            'code': ['00123', '00123', '00456'],
            'tag': ['NA', '', 'OK'],
            'dt': ['2025-01-01', '2025-01-01 09:30:00', '2025-02-01'],
            'val': [1.23e-5, 2.5, 3.0],
            '_sort_key': [3, 1, 2],
        })
        contract = extract_minimal_contract('只列 code, tag, dt, val，允许重复', task_id='t_proj')
        # When disabled: untouched
        out_off, rep_off = finalize_prediction(df, contract, enabled=False)
        self.assertEqual(rep_off['status'], 'disabled')
        self.assertEqual(list(out_off.columns), ['code', 'tag', 'dt', 'val', '_sort_key'])

        # When enabled: drops confirmed aux _sort_key, keeps exact row order, duplicates, leading zeros, NA, dates
        out1, rep1 = finalize_prediction(df, contract, enabled=True)
        self.assertEqual(rep1['status'], 'pass')
        self.assertTrue(rep1['applied'])
        self.assertEqual(rep1['dropped_columns'], ['_sort_key'])
        self.assertEqual(list(out1.columns), ['code', 'tag', 'dt', 'val'])
        self.assertEqual(out1['code'].tolist(), ['00123', '00123', '00456'])
        self.assertEqual(out1['tag'].tolist(), ['NA', '', 'OK'])
        self.assertEqual(out1['dt'].tolist(), ['2025-01-01', '2025-01-01 09:30:00', '2025-02-01'])

        # Idempotent
        out2, rep2 = finalize_prediction(out1, contract, enabled=True)
        self.assertFalse(rep2['applied'])
        self.assertEqual(out1.to_csv(index=False), out2.to_csv(index=False))

        # Missing target column -> never blindly drops columns
        bad_contract = extract_minimal_contract('只列 nonexistent_col', task_id='t_bad')
        out_bad, rep_bad = finalize_prediction(df, bad_contract, enabled=True)
        self.assertEqual(rep_bad['status'], 'fail')
        self.assertFalse(rep_bad['applied'])
        self.assertEqual(list(out_bad.columns), list(df.columns))

        # _inspect_prediction keeps leading zeros & literal 'NA' without touching CSV bytes
        csv_path = self.root / 'prediction.csv'
        out1.to_csv(csv_path, index=False)
        before_sha = file_digest(csv_path)
        inspected = _inspect_prediction(csv_path, head=5)
        self.assertEqual(file_digest(csv_path), before_sha)
        self.assertIn('00123', inspected)
        self.assertIn("'NA'", inspected)
        self.assertIn('literal_NA=1', inspected)

    def test_s1_02_scaffold_byte_identical_when_projection_off(self):
        td = self.root / 'task_scaf'
        (td / 'context').mkdir(parents=True)
        (td / 'context/a.csv').write_text('id,val\n1,10\n', encoding='utf-8')
        (td / 'task.json').write_text(json.dumps({'task_id': 'task_scaf', 'question': 'show val'}), encoding='utf-8')

        with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': ''}):
            p_off = generate_solver_scaffold(td)
            code_off = p_off.read_text(encoding='utf-8')
        self.assertNotIn('finalize_prediction_for_task', code_off)

        with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': 'projection'}):
            p_on = generate_solver_scaffold(td)
            code_on = p_on.read_text(encoding='utf-8')
        self.assertIn('finalize_prediction_for_task', code_on)

    def test_s1_03_independent_duckdb_validation_and_counterexamples(self):
        conn = duckdb.connect(':memory:')
        conn.execute('CREATE TABLE tx (id INT, store VARCHAR, nationality VARCHAR, amt DOUBLE)')
        conn.execute("""
            INSERT INTO tx VALUES
            (1, 'S1', 'USA', 100.0),
            (2, 'S1', 'CHN', 90.0),
            (3, 'S2', NULL, 80.0),
            (4, 'S3', '', 80.0),
            (5, 'S4', 'JPN', 50.0)
        """)

        # 1. Missing aggregation on scalar_count -> fail
        c_cnt = extract_minimal_contract('How many non-Chinese transactions?', task_id='t1')
        bad_cnt = self.root / 'bad_cnt.csv'
        bad_cnt.write_text('id\n1\n5\n', encoding='utf-8')
        rep_bad_cnt = validate_prediction(bad_cnt, c_cnt, independent_stats={'scope_proven': True, 'detail_row_count': 2})
        self.assertEqual(rep_bad_cnt['status'], 'fail')
        self.assertTrue(any(c['rule_id'] == 'scalar_count_shape' and c['status'] == 'fail' for c in rep_bad_cnt['checks']))

        # 2. Empty set count = 0 -> pass
        zero_cnt = self.root / 'zero_cnt.csv'
        zero_cnt.write_text('cnt\n0\n', encoding='utf-8')
        stats_zero = compute_independent_stats(conn, table_or_sql='tx', where_clause='amt > 9999')
        rep_zero = validate_prediction(zero_cnt, extract_minimal_contract('How many records above 9999?'), independent_stats=stats_zero)
        self.assertEqual(rep_zero['status'], 'pass')

        # 3. Negation unknown leakage (NULL / empty string leaked) -> fail
        stats_neg = compute_independent_stats(conn, table_or_sql='tx', filter_col='nationality', excluded_values=['CHN'])
        self.assertEqual(stats_neg['negation_breakdown'], {'known_matching': 2, 'known_excluded': 1, 'unknown_count': 2})
        leak_csv = self.root / 'leak.csv'
        leak_csv.write_text('store\nS1\nS2\nS3\nS4\n', encoding='utf-8')
        rep_leak = validate_prediction(
            leak_csv,
            extract_minimal_contract('Which stores have non-Chinese nationality?'),
            independent_stats=dict(stats_neg, unknown_values_in_output=2),
        )
        self.assertEqual(rep_leak['status'], 'fail')
        self.assertTrue(any(c['rule_id'] == 'negation_unknown_leakage' and c['status'] == 'fail' for c in rep_leak['checks']))

        # 4. Record-level Top-N with ties & duplicate store allowed -> NOT falsely failed
        c_top = extract_minimal_contract('取销售额前两条交易，只列门店，允许重复')
        top_csv = self.root / 'top_dup.csv'
        top_csv.write_text('store\nS1\nS1\nS2\n', encoding='utf-8')
        rep_top = validate_prediction(top_csv, c_top, independent_stats={'scope_proven': True, 'boundary_tie': True})
        self.assertEqual(rep_top['status'], 'pass')

        # 5. Unproven scope -> unknown (never claims pass on unverified business logic)
        rep_unk = validate_prediction(zero_cnt, extract_minimal_contract('How many items?'), independent_stats=None)
        self.assertEqual(rep_unk['status'], 'unknown')

    def test_s1_04_unified_exit_paths_and_receipt_integrity(self):
        contract = extract_minimal_contract('How many records?', task_id='t_exit')

        # Path A: normal SQL solver
        w1 = self.root / 'w1'
        o1 = self.root / 'o1'
        w1.mkdir()
        solver1 = w1 / 'solver.py'
        solver1.write_text('# stub', encoding='utf-8')
        mtime_before = solver1.stat().st_mtime
        solver1.write_text('# edited', encoding='utf-8')
        os.utime(solver1, (mtime_before + 10, mtime_before + 10))
        (w1 / 'prediction.csv').write_text('cnt\n3\n', encoding='utf-8')
        res1 = zz_agent_v2.commit_task_prediction(
            task_id='t_exit', task_work_dir=w1, task_out_dir=o1,
            run_ok=True, fallback_ran=False, solver_path=solver1,
            solver_mtime_before=mtime_before, contract=contract,
            quality_features={'logic'}, independent_stats={'scope_proven': True, 'detail_row_count': 3},
        )
        self.assertTrue(res1['receipt_eligible'])
        self.assertEqual(res1['source_kind'], 'sql_solver')
        self.assertTrue(write_completion(o1, 'id_1', validation_summary=res1['validation_summary'], validation_sha256=res1['validation_sha256']))
        comp1 = json.loads((o1 / 'completion.json').read_text(encoding='utf-8'))
        self.assertEqual(comp1['validation_summary']['status'], 'pass')

        # Path B: video direct write (unmodified solver, run_ok=True)
        res_vid = zz_agent_v2.commit_task_prediction(
            task_id='t_exit', task_work_dir=w1, task_out_dir=self.root / 'o_vid',
            run_ok=True, fallback_ran=False, solver_path=solver1,
            solver_mtime_before=solver1.stat().st_mtime, contract=contract,
            quality_features={'logic'}, video_direct_write=True,
        )
        self.assertTrue(res_vid['receipt_eligible'])
        self.assertEqual(res_vid['source_kind'], 'video_direct_write')

        # Path C: exception residual (run_ok=False) -> no receipt
        res_err = zz_agent_v2.commit_task_prediction(
            task_id='t_exit', task_work_dir=w1, task_out_dir=self.root / 'o_err',
            run_ok=False, fallback_ran=False, contract=contract, quality_features={'logic'},
        )
        self.assertFalse(res_err['receipt_eligible'])
        self.assertEqual(res_err['source_kind'], 'exception_residual')

        # Path D: subprocess fallback -> no receipt
        res_fb = zz_agent_v2.commit_task_prediction(
            task_id='t_exit', task_work_dir=w1, task_out_dir=self.root / 'o_fb',
            run_ok=False, fallback_ran=True, contract=contract, quality_features={'logic'},
        )
        self.assertFalse(res_fb['receipt_eligible'])
        self.assertEqual(res_fb['source_kind'], 'subprocess_fallback')

        # Path E: invalid CSV -> never eligible for receipt
        w_bad = self.root / 'w_bad'
        w_bad.mkdir()
        (w_bad / 'prediction.csv').write_text('a,b\n1\n', encoding='utf-8')
        res_bad = zz_agent_v2.commit_task_prediction(
            task_id='t_exit', task_work_dir=w_bad, task_out_dir=self.root / 'o_bad',
            run_ok=True, fallback_ran=False, contract=contract, quality_features={'logic'},
        )
        self.assertFalse(res_bad['csv_valid'])
        self.assertFalse(res_bad['receipt_eligible'])
        self.assertFalse(write_completion(self.root / 'o_bad', 'id_1'))

    def test_iter2_fstring_sql_no_index_error_and_contract_count_precision(self):
        tdir = self.root / 'fstring_task'
        (tdir / 'context').mkdir(parents=True)
        (tdir / 'context/tbl.csv').write_text('id,val\n1,10\n2,20\n', encoding='utf-8')
        solver_code = 'ids = "1,2"\nresult = run_sql(f"SELECT COUNT(*) AS cnt FROM tbl WHERE id IN ({ids})")\n'
        contract = extract_minimal_contract('How many rows?', task_id='t_f')
        stats = build_independent_stats_for_task(tdir, solver_code, contract)
        self.assertFalse(stats['scope_proven'])
        self.assertEqual(stats['query_consistency'], 'unknown')
        self.assertEqual(stats['reason'], 'no_literal_run_sql_query')

        # Loose English 'number of' + 'to each' must NOT trigger scalar_count
        c_alloc = extract_minimal_contract(
            'What are the actual and expected number of shares allocated to each shareholder for 000423?',
            task_id='t_alloc',
        )
        self.assertNotEqual(c_alloc.answer_type, 'scalar_count')
        self.assertEqual(c_alloc.answer_type, 'grouped_agg')

        # Chinese '总共有几次' MUST classify as scalar_count
        c_cnt = extract_minimal_contract('请问发生过募集金额超过100亿的股票配售记录吗？总共有几次', task_id='t_cnt')
        self.assertEqual(c_cnt.answer_type, 'scalar_count')

    def test_iter3_projection_and_logic_guardrail_hints(self):
        c_rank = extract_minimal_contract('List top 5 records by amount.', task_id='t_r')
        p_rank = render_projection_hint(c_rank)
        self.assertIn('输出投影与格式检查', p_rank)
        self.assertIn("'Yes'", p_rank)
        self.assertNotIn('实体名单输出检查', p_rank)

        c_ent = extract_minimal_contract('Which funds qualify?', task_id='t_e')
        p_ent = render_projection_hint(c_ent)
        self.assertIn('输出投影与格式检查', p_ent)
        self.assertIn('实体名单输出检查', p_ent)

        lg = render_logic_guardrail_hint()
        self.assertIn('LEFT JOIN', lg)
        self.assertIn('COALESCE', lg)
        self.assertIn('TRY_CAST', lg)
        self.assertIn('GROUP BY', lg)

    def test_exploration_hint_is_local_and_preserves_results(self):
        with patch.dict(os.environ, KDD_QUALITY_FEATURES='logic'), patch(
            'tools_v2.explore_tool._run_explore', return_value='rows'
        ):
            explore = build_explore_tool(self.root)
            for index in range(3):
                self.assertEqual(explore(f"SELECT * FROM tx WHERE name='item{index}' LIMIT {index}"), 'rows')
            sql = "select * from tx where name='other' limit 4"
            result = explore(sql)
            self.assertIn('run_solver', result)
            self.assertTrue(result.endswith('rows'))
            self.assertEqual(build_explore_tool(self.root)(sql), 'rows')

    def test_iter4_duration_not_scalar_count_and_numeric_pollution(self):
        # 1. Duration / difference "how many calendar days" must NOT classify as scalar_count
        c_days = extract_minimal_contract(
            'How many distinct calendar days apart are the two dates?',
            task_id='t_days',
        )
        self.assertNotEqual(c_days.answer_type, 'scalar_count')
        for question in ('What is the total number of shares issued?', 'How many shares were sold?'):
            self.assertNotEqual(extract_minimal_contract(question).answer_type, 'scalar_count')
        self.assertFalse(extract_minimal_contract('不要千分位，不带单位').preserve_number_format)

        c_cn_days = extract_minimal_contract('两家公司成立时间相差多少天？', task_id='t_cn_days')
        self.assertNotEqual(c_cn_days.answer_type, 'scalar_count')

        c_comp = extract_minimal_contract('How many companies issued new shares?', task_id='t_comp')
        self.assertEqual(c_comp.answer_type, 'scalar_count')

        # 2. numeric_format_pollution detection (projection gated)
        p_bad = self.root / 'polluted.csv'
        p_bad.write_text('amount\n"2,365元"\n"4,321元"\n', encoding='utf-8')
        rep_on = validate_prediction(
            p_bad,
            extract_minimal_contract('List the reserve assets', task_id='t_pol'),
            enabled_features={'projection'},
        )
        self.assertEqual(rep_on['status'], 'fail')
        self.assertTrue(any(c['rule_id'] == 'numeric_format_pollution' and c['status'] == 'fail' for c in rep_on['checks']))

        # B0 (empty enabled_features) must NOT run numeric_format_pollution
        rep_b0 = validate_prediction(
            p_bad,
            extract_minimal_contract('List the reserve assets', task_id='t_pol'),
            enabled_features=set(),
        )
        self.assertFalse(any(c['rule_id'] == 'numeric_format_pollution' for c in rep_b0['checks']))

        # Clean numbers and free-text prose columns must pass cleanly
        p_clean = self.root / 'clean_and_prose.csv'
        p_clean.write_text('amount,note\n2365,"计划投入1,000元"\n4321,无\n', encoding='utf-8')
        rep_clean = validate_prediction(
            p_clean,
            extract_minimal_contract('List the reserve assets', task_id='t_cl'),
            enabled_features={'projection'},
        )
        self.assertEqual(rep_clean['hard_fail_count'], 0)

        # 3. Entity-level ranked_list renders 实体名单输出检查
        c_tie = extract_minimal_contract(
            'Among funds with a recorded initial subscription minimum, which funds have the lowest required amount? Return all ties.',
            task_id='t_tie',
        )
        self.assertEqual(c_tie.answer_type, 'ranked_list')
        self.assertEqual(c_tie.granularity, 'entity')
        p_tie = render_projection_hint(c_tie)
        self.assertIn('实体名单输出检查', p_tie)

    def test_p10_shared_contract_paired_extremes_and_column_protection(self):
        from tools_v2.output_contract import (
            protected_column_indices,
            question_requests_multiple_outputs,
        )
        c_en = extract_minimal_contract(
            'Show the data and find the maximum and minimum values of total assets and total liabilities.'
        )
        self.assertIsNone(c_en.top_n)
        self.assertNotEqual(c_en.answer_type, 'ranked_list')

        c_cn = extract_minimal_contract('展示数据并找出总资产的最大值和最小值')
        self.assertIsNone(c_cn.top_n)
        self.assertNotEqual(c_cn.answer_type, 'ranked_list')

        self.assertTrue(question_requests_multiple_outputs('列出基金简称和基金中文简称'))
        self.assertTrue(question_requests_multiple_outputs('Which funds performed best? Return fund names plus annual returns.'))
        self.assertFalse(question_requests_multiple_outputs('Among funds with a recorded minimum, which funds have the lowest required amount? Return all ties.'))

        prot_cn = protected_column_indices('列出基金简称和基金中文简称', ['SecuAbbr', 'ChiNameAbbr'])
        self.assertEqual(prot_cn, {0, 1})
        prot_en = protected_column_indices(
            'Which funds performed best? Return fund names plus annual returns.',
            ['SecuAbbr', 'annual_return'],
        )
        self.assertEqual(prot_en, {0, 1})

        # Online finalize_prediction protects record_id when explicitly asked in question
        df = pd.DataFrame({'record_id': ['1', '2'], 'name': ['A', 'B']})
        out_df, rep = finalize_prediction(
            df, extract_minimal_contract('列出记录号和名称'), enabled=True, question='列出记录号和名称',
        )
        self.assertEqual(list(out_df.columns), ['record_id', 'name'])
        self.assertFalse(rep['applied'])


if __name__ == '__main__':
    unittest.main()
