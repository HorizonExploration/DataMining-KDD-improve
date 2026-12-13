"""Synthetic checks for prediction refinement. No data or credentials required."""
import hashlib
import json
import sqlite3
import tempfile
import subprocess
import sys
import unittest
from pathlib import Path

from refine_predictions import (
    ROOT,
    dates,
    evidence,
    evidence_with_audit,
    generate,
    input_fingerprint,
    projection,
    projection_with_audit,
    read_prediction,
    refinement_identity,
    video_choice,
    vote,
)
sys.path.insert(0, str(ROOT / 'champion/src/data_agent_baseline'))
from tools_v2.artifact_cache import digest_json
from tools_v2.output_contract import extract_minimal_contract
from source_checks import registration_groups_with_audit


class RefinementTests(unittest.TestCase):
    def test_partial_registration_requires_explicit_scope(self):
        (self.base / 'doc').mkdir()
        (self.base / 'db').mkdir()
        (self.base / 'doc/lc_stockarchives.md').write_text('档案**1**公司编码**11**。注册地**安徽省**')
        with sqlite3.connect(self.base / 'db/sub_db.sqlite') as db:
            db.execute('CREATE TABLE lc_sharestru(CompanyCode INTEGER, NonListedShares INTEGER)')
            db.executemany('INSERT INTO lc_sharestru VALUES(?,?)', [(11, 200), (22, 300)])
        table = [['province', 'record_count'], ['安徽省', '1'], ['未知', '1']]
        question = '按注册省份分组统计未流通A股超过100的记录数'
        for prefix in ('', '统计所有公司，', '包含注册地未知的公司，'):
            result, reason, unknown = registration_groups_with_audit(prefix + question, table, self.base)
            self.assertEqual(result, table)
            self.assertIsNone(reason)
            self.assertTrue(unknown)
        result, _, unknown = registration_groups_with_audit('仅统计注册地已知的公司，' + question, table, self.base)
        self.assertIsNone(unknown)
        self.assertEqual(result, table[:2])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def test_compare_only_rejects_multiple_sources(self):
        command = [sys.executable, str(Path(__file__).with_name('benchmark_replay.py')),
                   '--compare-only', str(self.base/'out'), 'one', 'two']
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('exactly one source', result.stderr)
        self.assertFalse((self.base/'out').exists())

    def test_refine_rejects_a_subset_before_loading_credentials(self):
        script = Path(__file__).with_name('run_tasks.sh')
        result = subprocess.run(['bash', str(script), '--dry-run', '--refine', 'task_1'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('--all', result.stderr)

    def test_date_scope(self):
        rows = [['end_date', 'label'], ['2024-02-29', '2024-02-29'], ['2024-02-31', ''],
                ['2024-01-01 08:00:00', '']]
        self.assertEqual(dates('列出报告期 YYYY-MM-DD', rows), rows)
        self.assertEqual(dates('列出报告期', rows)[1:], [
            ['2024-02-29 00:00:00', '2024-02-29'], *rows[2:]])
        self.assertEqual(rows[1][0], '2024-02-29')

    def test_count_requires_distinct_record_ids(self):
        rows = [['record_id', 'amount'], ['a', '9'], ['b', '9']]
        self.assertEqual(projection('总共有几次？', rows), [['record_count'], ['2']])
        self.assertEqual(projection('按人分组分别总共有几次？', rows), rows)
        repeated = rows + [rows[1]]
        self.assertEqual(projection('总共有几次？', repeated), repeated)

    def test_ambiguous_abbreviation_requires_row_alignment(self):
        (self.base/'csv').mkdir()
        src = self.base/'csv/returns.csv'
        src.write_text('ChiNameAbbr,SecuAbbr,rate\nx,A,1\nx,B,3\n')
        rows = [['ChiNameAbbr','rate'], ['x','1'], ['x','3']]
        self.assertEqual(evidence('基金简称', rows, self.base)[1:], [['A','1'], ['B','3']])
        rows.reverse()
        bad = [rows[-1], *rows[:-1]]
        self.assertEqual(evidence('基金简称', bad, self.base), bad)

    def test_negative_filter_requires_known_nationality(self):
        (self.base/'db').mkdir()
        con = sqlite3.connect(self.base/'db/sub_db.sqlite')
        con.executescript("CREATE TABLE mf_personalinfo(ChineseName, Nationality);"
                          "INSERT INTO mf_personalinfo VALUES ('A', NULL), ('B', 'X'), ('C', '中国');")
        con.close()
        rows = [['Name'], ['A'], ['B'], ['C']]
        self.assertEqual(evidence('List non-Chinese fund managers', rows, self.base), [['Name'], ['B']])

    def test_vote_keeps_columns_and_relationships(self):
        a = [['x','y'], ['1','2'], ['3','4']]
        b = [['x','y'], ['1','4'], ['3','2']]
        other = [['x'], ['1'], ['3']]
        def choose(tables):
            return vote([(str(i), t, []) for i,t in enumerate(tables)], 3)
        self.assertEqual(choose([a,b,b]), 0)
        self.assertEqual(choose([a,b,b,a]), 0)
        self.assertEqual(choose([a,other,other,other]), 0)
        self.assertEqual(choose([a,b,b,[b[0],b[2],b[1]]]), 1)

    def test_variance_audit_excludes_missing_and_counts_majority_regression(self):
        from audit_solver_variance import diagnose

        first = {'shared': [['value'], ['A']], 'missing': [['value'], ['B']]}
        other = {'shared': [['value'], ['B']]}
        correct = ({'shared': 1, 'missing': 0}, {'shared': 1, 'missing': 0})
        wrong = ({'shared': 0}, {'shared': 0})
        result = diagnose([first, other, other], [correct, wrong, wrong])
        self.assertEqual(result['common_count'], 1)
        self.assertEqual(result['zero_to_full'], ['shared'])
        self.assertEqual(result['votes'][0]['changes'], {})
        self.assertEqual(result['votes'][1]['course_delta'], -100)
        self.assertEqual(result['votes'][1]['official_delta'], -1)

    def test_video_needs_corroboration(self):
        runs = [self.base/'a', self.base/'b']
        candidates = [('a', [['label'],['alpha']], []), ('b', [['label'],['beta']], [])]
        for i, run in enumerate(runs):
            path = run/'temp/logs/test/timeline_hiccup.txt'
            path.parent.mkdir(parents=True)
            path.write_text('beta')
            self.assertEqual(video_choice('shown in the video', candidates, runs, 'test', 0), i)

    def test_receipt_must_match_content_and_run(self):
        path = self.base/'predictions/example/prediction.csv'
        path.parent.mkdir(parents=True)
        path.write_text('a\n1\n')
        self.assertIsNone(read_prediction(self.base, 'example', 'id'))
        (path.parent/'completion.json').write_text(json.dumps(dict(
            success=True, run_identity='id', prediction_sha256=hashlib.sha256(path.read_bytes()).hexdigest())))
        self.assertEqual(read_prediction(self.base, 'example', 'id'), [['a'], ['1']])
        with self.assertRaises(ValueError):
            read_prediction(self.base, 'example', 'other')
        path.write_text('a\n2\n')
        with self.assertRaises(ValueError):
            read_prediction(self.base, 'example', 'id')

    def test_p10_counterexamples_paraphrases_reordering_and_idempotency(self):
        # Counterexample 1: explicit Chinese short name + trading abbr must BOTH survive
        t1 = [['SecuAbbr', 'ChiNameAbbr'], ['A', 'B']]
        self.assertEqual(projection('列出基金简称和基金中文简称', t1), t1)
        self.assertEqual(projection('返回证券简称、中文简称', t1), t1)
        # Reordered columns
        t1_rev = [['ChiNameAbbr', 'SecuAbbr'], ['B', 'A']]
        self.assertEqual(projection('列出基金简称和基金中文简称', t1_rev), t1_rev)

        # Counterexample 2: English additive "plus" / paraphrases must keep annual_return
        t2 = [['SecuAbbr', 'annual_return'], ['A', '0.12']]
        self.assertEqual(
            projection('Which funds performed best? Return fund names plus annual returns.', t2),
            t2,
        )
        self.assertEqual(
            projection('Which funds performed best? List fund names and their annual returns.', t2),
            t2,
        )
        # Reordered columns
        t2_rev = [['annual_return', 'SecuAbbr'], ['0.12', 'A']]
        self.assertEqual(
            projection('Which funds performed best? Return fund names plus annual returns.', t2_rev),
            t2_rev,
        )

        # Positive single-column cases still cleanly remove unrequested helpers
        t_pos = [['SecuAbbr', 'SecuCode', 'min_amt'], ['A', '000001', '1.0']]
        self.assertEqual(
            projection('Among funds with a recorded minimum, which funds have the lowest amount? Return all ties.', t_pos),
            [['SecuAbbr'], ['A']],
        )
        t_rank = [['SecuAbbr', 'bond_variety_count', 'fund_manager'], ['A', '12', '张三']]
        self.assertEqual(
            projection('持仓债券种类最多的基金和经理', t_rank),
            [['SecuAbbr', 'fund_manager'], ['A', '张三']],
        )

        # Unknown multi-column request preserved untouched
        t_unk = [['col_a', 'col_b'], ['000001', 'NA'], ['', 'x']]
        self.assertEqual(projection('展示业务结果', t_unk), t_unk)

        # Idempotency & fidelity (leading zeros, literal NA, empty string, existing timestamp precision)
        t_fid = [['end_date', 'code', 'note'], ['2024-06-30', '000001', 'NA'], ['2024-07-01 09:15:30', '000002', '']]
        d1 = dates('列出报告期记录', t_fid)
        d2 = dates('列出报告期记录', d1)
        self.assertEqual(d1, d2)
        self.assertEqual(d1[1], ['2024-06-30 00:00:00', '000001', 'NA'])
        self.assertEqual(d1[2], ['2024-07-01 09:15:30', '000002', ''])
        self.assertEqual(projection('列出基金简称和基金中文简称', projection('列出基金简称和基金中文简称', t1)), t1)

    def test_p10_persistent_zero_archetypes_and_duration_non_count(self):
        # 1. Fund top-N with boundary ties + archive investment objective + entity name
        q_tie_obj = (
            'For the funds that have archive notes, which ones are in the top 10 positions '
            'by monthly benchmark growth rate? Include every fund tied at the tenth-position cutoff, '
            'and give the investment objective stated in the archive notes.'
        )
        t_tie_obj = [['SecuAbbr', 'investment_objective'], ['FundA', 'Track index'], ['FundB', 'Track gold']]
        self.assertEqual(projection(q_tie_obj, t_tie_obj), t_tie_obj)

        # 2. Multi-name company disambiguation: ambiguous or missing source -> preserved + unknown
        ctx_ambig = self.base / 'ctx_ambig'
        (ctx_ambig / 'csv').mkdir(parents=True)
        (ctx_ambig / 'csv/funds.csv').write_text('ChiName,SecuAbbr\nDupFund,A\nDupFund,B\n', encoding='utf-8')
        t_amb = [['ChiName'], ['DupFund']]
        res_amb, reasons_amb, unknowns_amb = evidence_with_audit('Which funds qualify?', t_amb, ctx_ambig)
        self.assertEqual(res_amb, t_amb)
        self.assertEqual(reasons_amb, [])
        self.assertTrue(any('ambiguous_or_incomplete' in u for u in unknowns_amb))

        # Unambiguous full-name -> SecuAbbr when not explicitly requesting full name
        ctx_ok = self.base / 'ctx_ok'
        (ctx_ok / 'csv').mkdir(parents=True)
        (ctx_ok / 'csv/funds.csv').write_text('基金中文名称,证券简称\n全称甲,简称甲\n', encoding='utf-8')
        t_full = [['基金中文名称'], ['全称甲']]
        res_ok, reasons_ok, _ = evidence_with_audit('Which funds qualify?', t_full, ctx_ok)
        self.assertEqual(res_ok, [['SecuAbbr'], ['简称甲']])
        self.assertTrue(any('unambiguous_secuabbr_map' in r for r in reasons_ok))
        # Explicitly asking for full name blocks overwrite
        res_keep, _, _ = evidence_with_audit('Which funds qualify? Return full name.', t_full, ctx_ok)
        self.assertEqual(res_keep, t_full)

        # 3. Balance sheet detail + maximum and minimum -> NOT ranked_list top_n=1
        c_mm = extract_minimal_contract(
            'Show the data and find the maximum and minimum values of total assets and total liabilities.'
        )
        self.assertIsNone(c_mm.top_n)
        self.assertNotEqual(c_mm.answer_type, 'ranked_list')

        # 4. Duration / shares must NOT collapse detail table via record_id count
        t_dur = [['record_id', 'days'], ['1', '3'], ['2', '5']]
        self.assertEqual(projection('How many calendar days apart are admission and discharge?', t_dur), t_dur)
        t_sh = [['record_id', 'shares'], ['1', '100'], ['2', '200']]
        self.assertEqual(
            projection('What are the actual and expected number of shares allocated to each shareholder?', t_sh),
            t_sh,
        )

    def test_p10_source_checks_missing_or_corrupt_preserve_original_and_record_unknown(self):
        # Missing DB for nationality check
        empty_ctx = self.base / 'empty_ctx'
        empty_ctx.mkdir()
        t_nat = [['Name'], ['Alice'], ['Bob']]
        res_nat, reasons_nat, unk_nat = evidence_with_audit('List non-Chinese fund managers', t_nat, empty_ctx)
        self.assertEqual(res_nat, t_nat)
        self.assertEqual(reasons_nat, [])
        self.assertIn('nationality:source_missing', unk_nat)

        # Missing archive / duplicate company code for registration_groups
        bad_ctx = self.base / 'bad_reg_ctx'
        (bad_ctx / 'doc').mkdir(parents=True)
        (bad_ctx / 'doc/lc_stockarchives.md').write_text(
            '档案索引 **1** 公司编码 **100** 注册地 **江苏省**\n'
            '档案索引 **2** 公司编码 **100** 注册地 **广东省**\n',
            encoding='utf-8',
        )
        t_reg = [['province', 'record_count'], ['江苏省', '3']]
        res_reg, reasons_reg, unk_reg = evidence_with_audit(
            '统计未流通A股股数超过2亿的股本结构变动记录数，并按注册省份分组', t_reg, bad_ctx,
        )
        self.assertEqual(res_reg, t_reg)
        self.assertEqual(reasons_reg, [])
        self.assertTrue(any('registration_groups:' in u for u in unk_reg))

        # Already-clean B5 output suffers zero information loss on re-refinement
        clean_b5 = [['SecuAbbr', 'ten_year_rr'], ['华夏成长', '123.45']]
        res_b5 = projection('列出有十年累计回报率记录的基金简称及十年累计回报率', clean_b5)
        self.assertEqual(res_b5, clean_b5)

    def test_p10_derived_identity_provenance_and_tamper_rejection(self):
        in_root = self.base / 'inputs'
        tdir = in_root / 'task_syn1'
        (tdir / 'context').mkdir(parents=True)
        (tdir / 'task.json').write_text(json.dumps({'task_id': 'task_syn1', 'question': '列出报告期'}), encoding='utf-8')
        fp = input_fingerprint(tdir)

        run_dir = self.base / 'run_src'
        pred_dir = run_dir / 'predictions/task_syn1'
        pred_dir.mkdir(parents=True)
        pred_path = pred_dir / 'prediction.csv'
        pred_path.write_text('end_date,val\n2024-12-31,10\n', encoding='utf-8')
        pred_sha = hashlib.sha256(pred_path.read_bytes()).hexdigest()

        ident = {'schema': 1, 'inputs': {'task_syn1': fp}, 'configuration': {'KDD_QUALITY_FEATURES': ''}}
        ident_sha = digest_json(ident)
        (run_dir / 'run_manifest.json').write_text(
            json.dumps({'identity': ident, 'identity_sha256': ident_sha, 'tasks': ['task_syn1']}),
            encoding='utf-8',
        )
        (run_dir / 'exit-code.txt').write_text('0\n', encoding='utf-8')
        (pred_dir / 'completion.json').write_text(
            json.dumps({'success': True, 'run_identity': ident_sha, 'prediction_sha256': pred_sha}),
            encoding='utf-8',
        )

        out_a = self.base / 'derived_a'
        info_a = generate(
            [run_dir], out_a, ['dates', 'evidence', 'projection'], 3,
            root=ROOT, tasks_override=['task_syn1'], input_root=in_root,
        )
        self.assertEqual(info_a['policy_version'], 'p10.1')
        self.assertIn('derived_identity_sha256', info_a)
        self.assertTrue(info_a['derived_identity']['refinement_source_hashes'])
        self.assertTrue(info_a['derived_identity']['shared_dependency_hashes'])
        t_audit = info_a['tasks']['task_syn1']
        self.assertEqual(t_audit['input_prediction_sha256'], pred_sha)
        self.assertTrue(t_audit['changed'])
        self.assertEqual(t_audit['changes'], ['dates'])
        self.assertTrue(any(r.startswith('dates:midnight_normalized') for r in t_audit['change_reasons']))

        # Changing stage order MUST change derived_identity_sha256 without invalidating source run
        out_b = self.base / 'derived_b'
        info_b = generate(
            [run_dir], out_b, ['dates', 'projection', 'evidence'], 3,
            root=ROOT, tasks_override=['task_syn1'], input_root=in_root,
        )
        self.assertNotEqual(info_a['derived_identity_sha256'], info_b['derived_identity_sha256'])

        # Source prediction untouched
        self.assertEqual(hashlib.sha256(pred_path.read_bytes()).hexdigest(), pred_sha)

        receipt = pred_dir / 'completion.json'
        record = json.loads(receipt.read_text())
        pred_path.write_text('end_date,val\n2024-12-31,11\n')
        record['prediction_sha256'] = hashlib.sha256(pred_path.read_bytes()).hexdigest()
        receipt.write_text(json.dumps(record))

        def replay(label):
            return generate([run_dir], self.base / label, info_a['stages'], 3,
                            tasks_override=['task_syn1'], input_root=in_root)

        updated = replay('updated')
        self.assertNotEqual(info_a['derived_identity_sha256'], updated['derived_identity_sha256'])
        ident['configuration']['KDD_QUALITY_FEATURES'] = 'projection,logic,fields,document,video,repair'
        record['run_identity'] = digest_json(ident)
        (run_dir / 'run_manifest.json').write_text(json.dumps({'identity': ident, 'identity_sha256': digest_json(ident)}))
        receipt.write_text(json.dumps(record))
        with self.assertRaises(ValueError):
            replay('missing_binding')
        validation = pred_dir / 'validation.json'
        record['validation_sha256'] = '0' * 64
        receipt.write_text(json.dumps(record))
        with self.assertRaises(ValueError):
            replay('missing_file')
        validation.write_text(json.dumps({'prediction_sha256': pred_sha}))
        with self.assertRaises(ValueError):
            replay('invalid_digest')
        record['validation_sha256'] = hashlib.sha256(validation.read_bytes()).hexdigest()
        receipt.write_text(json.dumps(record))
        with self.assertRaises(ValueError):
            replay('stale_validation')
        validation.write_text(json.dumps({'prediction_sha256': record['prediction_sha256']}))
        record['validation_sha256'] = hashlib.sha256(validation.read_bytes()).hexdigest()
        receipt.write_text(json.dumps(record))
        self.assertEqual(replay('valid')['derived_identity_sha256'], replay('repeat')['derived_identity_sha256'])

        # Tampered manifest identity_sha256 rejected
        bad_run = self.base / 'run_bad'
        bad_run.mkdir()
        (bad_run / 'exit-code.txt').write_text('0\n', encoding='utf-8')
        (bad_run / 'run_manifest.json').write_text(
            json.dumps({'identity': ident, 'identity_sha256': '0' * 64}),
            encoding='utf-8',
        )
        with self.assertRaises(ValueError):
            generate(
                [bad_run], self.base / 'derived_bad', ['dates'], 3,
                root=ROOT, tasks_override=['task_syn1'], input_root=in_root,
            )


if __name__ == '__main__':
    unittest.main()
