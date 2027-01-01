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
    REFINEMENT_POLICY_VERSION,
    ROOT,
    classify_rule_category,
    dates,
    dates_with_audit,
    evidence,
    evidence_with_audit,
    finalize_with_audit,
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
from output_contract import extract_minimal_contract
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

    def test_finalize_is_opt_in_after_single(self):
        from benchmark_replay import build_cases
        for compact in (False, True):
            control = build_cases([self.base], compare_only=compact)
            variants = build_cases([self.base], compare_only=compact, with_finalize=True)
            self.assertEqual(variants[:-1], control)
            self.assertEqual(variants[-1], ('finalized', [self.base], control[-1][2] + ['finalize']))
            self.assertNotIn('finalize', control[-1][2])

    def test_finalize_count_uses_existing_total_and_preserves_input(self):
        q = '请统计所有门店的交易记录总数。'
        table = [['渠道', '交易记录数', '季度'], ['线上', '5', 'Q2'],
                 ['线上', '0', 'Q3'], ['线上', '7', '合计'], ['线上', '2', 'Q1']]
        for order in ((0, 1, 2), (2, 0, 1)):
            rows = [[row[i] for i in order] for row in table]
            original = [row[:] for row in rows]
            out, reasons, unknown = finalize_with_audit(q, rows)
            self.assertEqual(out, [['交易记录数'], ['7']])
            self.assertEqual((reasons, unknown), (['finalize:verified_count_total'], []))
            self.assertEqual(rows, original)
            self.assertEqual(finalize_with_audit(q, out), (out, [], []))
        rows = [['region', 'row_count'], ['West', '6'], ['East', '4'], ['Grand Total', '10']]
        self.assertEqual(finalize_with_audit('What is the total number of rows?', rows)[0],
                         [['row_count'], ['10']])

    def test_finalize_count_refuses_ambiguous_grain_or_evidence(self):
        t = [['地区', '记录数'], ['甲', '3'], ['乙', '5'], ['总计', '8']]
        for question in ('每个地区的记录总数', '逐年统计记录总数', '记录总数和平均金额',
                         '记录总数，另列明细', '统计不同客户的记录总数', '去重后的记录总数',
                         '各区域记录总数及总计', '原样返回记录总数', '列出前两条记录总数',
                         'Total number of records by store?', 'Total number of records and breakdown?',
                         'Total number of records broken down across departments?',
                         'Show the total number of records for two stores separately.',
                         'Total number of unique records?', '银行总数', 'How many years are covered?'):
            with self.subTest(question=question):
                self.assertEqual(finalize_with_audit(question, t)[0], t)
        for rows in (t[:-1], t + [t[-1]], t[:2] + t[-1:], t[:2] + [['甲', '5'], t[-1]],
                     t[:2] + [['乙小计', '5'], t[-1]], t[:2] + [['', '5'], t[-1]],
                     t[:-1] + [['总计', '9']], t[:-1] + [['总计']], t[0:1] + [['甲', '03']] + t[2:],
                     [['地区', '金额']] + t[1:], [['地区', 'discount']] + t[1:],
                     [['地区', '金额总数']] + t[1:], [['地区', 'count%']] + t[1:],
                     [r + [v] for r, v in zip(t, ['渠道', 'A', 'B', 'A'])],
                     [r + [v] for r, v in zip(t, ['次数', '1', '1', '1'])]):
            with self.subTest(rows=rows):
                self.assertEqual(finalize_with_audit('统计记录总数', rows)[0], rows)

    def test_finalize_amount_is_lossless_and_column_atomic(self):
        q = 'List the invoice amounts in source order.'
        t = [['invoice_amount'], ['-4,200.00 USD'], [''], ['9.80 USD'], ['-4,200.00 USD'],
             ['9,007,199,254,740,993.01 USD']]
        out, reasons, _ = finalize_with_audit(q, t)
        self.assertEqual(out, [['invoice_amount'], ['-4200.00'], [''], ['9.80'], ['-4200.00'],
                               ['9007199254740993.01']])
        self.assertEqual(reasons, ['finalize:currency_to_number'])
        self.assertEqual(t[1][0], '-4,200.00 USD')
        self.assertEqual(finalize_with_audit(q, out), (out, [], []))
        self.assertEqual(finalize_with_audit('列出缴费金额', [['缴费金额'], ['8,005元']])[0][1], ['8005'])
        for value in ('NA', '02元', '45元', '6.00 EUR', '0,009 USD', '1,2 USD', '1.000,00 USD',
                      '1,000万元', '12%', '7', 'USD 2', '0005 USD', '3e4 USD'):
            rows = t + [[value]]
            self.assertEqual(finalize_with_audit(q, rows)[0], rows, value)
        for header in ('record_id', 'amount_code', 'amount_pct', 'amount_text', 'rate', '金额（万元）'):
            rows = [[header]] + t[1:]
            self.assertEqual(finalize_with_audit(q, rows)[0], rows, header)
        for request in ('Keep commas.', 'Include currency symbols.', 'Use the original format.',
                        'In millions.', 'Exactly as displayed.', 'As they appear.', 'In text form.', '保留单位', '保留千分位', '单位为万元'):
            self.assertEqual(finalize_with_audit(q + ' ' + request, t)[0], t, request)
        for rows in ([['amount'], ['1,230万元']], [['amount'], ['1,230']], [['amount'], ['NA']],
                     [['amount', 'code'], ['1,230元', '001']], [['amount'], ['1,230元'], []]):
            self.assertEqual(finalize_with_audit(q, rows)[0], rows)

    def test_finalize_polar_only_no_boolean_inference(self):
        q = 'For this order, was the delivery late?'
        for value, expected in [('YES', 'Yes'), ('no', 'No'), ('yEs', 'Yes')]:
            t = [['was_late'], [value]]
            out, reasons, _ = finalize_with_audit(q, t)
            self.assertEqual(out, [['was_late'], [expected]])
            self.assertEqual(reasons, ['finalize:polar_case'])
            self.assertEqual(finalize_with_audit(q, out), (out, [], []))
        t = [['is_open'], ['yes']]
        for request in ('List these labels.', 'Is it open? Answer in lowercase.', 'Is it open (yes/no)?',
                        'Was the literal value "yes"?', 'Is it open? Return verbatim.', 'Is it open and why?',
                        'Is it open and what time?', 'Is it "Y" or "N"?'):
            self.assertEqual(finalize_with_audit(request, t)[0], t, request)
        for rows in (t + [['no']], [['code'], ['yes']], [['is_valid_id'], ['yes']],
                     [['was_late'], ['true']], [['was_late'], ['1']],
                     [['was_late'], ['NA']], [['was_late'], ['']], [['was_late', 'why'], ['yes', 'snow']]):
            self.assertEqual(finalize_with_audit(q, rows)[0], rows)
        self.assertEqual(classify_rule_category('finalize:polar_case'), 'generic')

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
        self.assertEqual(info_a['policy_version'], REFINEMENT_POLICY_VERSION)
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

    def test_iter1_security_map_code_collision_chinese_fund_and_mode_label(self):
        # 1. Swapped numeric-code table must not poison valid SecuAbbr mapping
        ctx = self.base / 'ctx_code_collision'
        (ctx / 'csv').mkdir(parents=True)
        (ctx / 'db').mkdir(parents=True)
        (ctx / 'csv/swapped.csv').write_text(
            '中文名称缩写,基金代码,基金简称\n混合A全简,测试A,160505\n混合B全简,测试B,160506\n',
            encoding='utf-8',
        )
        with sqlite3.connect(ctx / 'db/sub_db.sqlite') as con:
            con.execute('CREATE TABLE funds(基金中文简称 TEXT, 证券简称 TEXT)')
            con.executemany(
                'INSERT INTO funds VALUES (?, ?)',
                [('混合A全简', '测试A'), ('混合B全简', '测试B')],
            )
        t_abbr = [['基金中文简称'], ['混合A全简'], ['混合B全简']]
        res_abbr, reasons_abbr, _ = evidence_with_audit('Which funds qualify?', t_abbr, ctx)
        self.assertEqual(res_abbr, [['SecuAbbr'], ['测试A'], ['测试B']])
        self.assertTrue(any('unambiguous_secuabbr_map' in r for r in reasons_abbr))

        # 1b. Genuine text ambiguity must still stay unmapped + unknown
        ctx_amb = self.base / 'ctx_real_amb'
        (ctx_amb / 'csv').mkdir(parents=True)
        (ctx_amb / 'csv/dup.csv').write_text('ChiNameAbbr,SecuAbbr\nDupFund,AliasA\nDupFund,AliasB\n', encoding='utf-8')
        res_amb, reasons_amb, unk_amb = evidence_with_audit('Which funds qualify?', [['ChiNameAbbr'], ['DupFund']], ctx_amb)
        self.assertEqual(res_amb, [['ChiNameAbbr'], ['DupFund']])
        self.assertEqual(reasons_amb, [])
        self.assertTrue(any('ambiguous_or_incomplete' in u for u in unk_amb))

        # 2. Chinese fund query with ChiNameAbbr + SecuCode maps via evidence and drops helper SecuCode
        t_cn_fund = [['ChiNameAbbr', 'SecuCode', 'bench_ret'], ['混合A全简', '160505', '-1.0']]
        q_cn_fund = '看下混合基金本周以来基金基准增长率情况'
        res_cn_ev, _, _ = evidence_with_audit(q_cn_fund, t_cn_fund, ctx)
        self.assertEqual(res_cn_ev, [['SecuAbbr', 'SecuCode', 'bench_ret'], ['测试A', '160505', '-1.0']])
        self.assertEqual(projection(q_cn_fund, res_cn_ev), [['SecuAbbr', 'bench_ret'], ['测试A', '-1.0']])

        # Protection: explicitly requesting 中文简称 / 基金公司 / 代码 / 基金经理 / 全称 must keep ChiNameAbbr untouched
        for prot_q in (
            '看下混合基金的基金中文简称和基准增长率',
            '列出基金公司和基金中文简称',
            '列出基金经理和中文简称',
            '列出基金全称、中文简称和代码',
        ):
            res_prot, _, _ = evidence_with_audit(prot_q, t_cn_fund, ctx)
            self.assertEqual(res_prot, t_cn_fund, prot_q)

        # 3. English mode column alias under 哪种...均值最大
        t_mode1 = [['operation_mode', 'avg_daily_return'], ['ETF', '1.5653']]
        self.assertEqual(projection('嘿，计算出哪种基金运作方式对应的日回报率均值最大', t_mode1), [['operation_mode'], ['ETF']])
        t_mode2 = [['FundOperMode', 'WeightedAvgReturn'], ['ETF', '1.5653']]
        self.assertEqual(projection('哪种运作方式均值最大', t_mode2), [['FundOperMode'], ['ETF']])
        # Protection: requesting multiple outputs preserves both columns
        self.assertEqual(projection('哪种基金运作方式均值最大，并列出均值', t_mode1), t_mode1)

    def test_iter2_cn_numeral_dates_and_protections(self):
        rows = [
            ['reporting_date', '截止日期', 'note'],
            ['二零二一年九月三十日', '二〇二〇年十二月三十一日', '二零二一年九月三十日'],
            ['二零一九年一月十日', '二零二二年十月一日', '不变备注'],
            ['二零二三年二月二十日', '二零二一年二月三十日', '无效闰平日保护'],
        ]
        # Non-midnight English query converts valid CN numeral dates in date cols ONLY
        res_en = dates('List companies and their reporting dates.', rows)
        self.assertEqual(res_en[1], ['2021-09-30', '2020-12-31', '二零二一年九月三十日'])
        self.assertEqual(res_en[2], ['2019-01-10', '2022-10-01', '不变备注'])
        # Invalid calendar date Feb 30 stays unchanged; valid Feb 20 converts
        self.assertEqual(res_en[3], ['2023-02-20', '二零二一年二月三十日', '无效闰平日保护'])
        # Explicit YYYY-MM-DD keeps ISO date without adding midnight
        self.assertEqual(dates('列出报告期 YYYY-MM-DD', rows)[1], ['2021-09-30', '2020-12-31', '二零二一年九月三十日'])
        # Period-end query without explicit format applies CN->ISO then midnight normalization
        res_mid = dates('列出报告期', rows)
        self.assertEqual(res_mid[1], ['2021-09-30 00:00:00', '2020-12-31 00:00:00', '二零二一年九月三十日'])
        self.assertEqual(res_mid[3], ['2023-02-20 00:00:00', '二零二一年二月三十日', '无效闰平日保护'])
        # Idempotency
        self.assertEqual(dates('列出报告期', res_mid), res_mid)
        self.assertEqual(dates('List companies and their reporting dates.', res_en), res_en)

    def test_p12_l4_verbatim_dates_numeric_abbr_mode_col_and_multi_code_abbr(self):
        # 1. Counterexample: explicit verbatim/raw-format request MUST preserve Chinese numeral & ISO dates untouched
        rows_verbatim = [
            ['reporting_date', '截止日期'],
            ['二零二一年九月三十日', '2021-12-31'],
        ]
        for q_raw in (
            '列出基金报告期和截止日期，保留原文格式',
            'List reporting dates and cutoff dates verbatim as written',
            '按原样输出截止日期',
        ):
            res_v, reasons_v, unk_v = dates_with_audit(q_raw, rows_verbatim)
            self.assertEqual(res_v, rows_verbatim, q_raw)
            self.assertEqual(reasons_v, [], q_raw)
            self.assertIn('dates:verbatim_format_preserved', unk_v)

        # 2. Legitimate numeric SecuAbbr distinct from swapped code column should still map cleanly
        ctx_num = self.base / 'ctx_legit_num_abbr'
        (ctx_num / 'csv').mkdir(parents=True)
        (ctx_num / 'csv/funds.csv').write_text(
            'SecuCode,ChiNameAbbr,SecuAbbr\n00001.HK,长和混合,0001\n00002.HK,中电混合,0002\n',
            encoding='utf-8',
        )
        res_num, reasons_num, _ = evidence_with_audit('Which funds qualify?', [['ChiNameAbbr'], ['长和混合'], ['中电混合']], ctx_num)
        self.assertEqual(res_num, [['SecuAbbr'], ['0001'], ['0002']])
        self.assertTrue(any('unambiguous_secuabbr_map' in r for r in reasons_num))

        # 3. Statistical/generic 'mode' column must NOT be wrongly projected as business operation mode
        t_stat_mode = [['category', 'mode', 'avg_val'], ['A', '10', '9.5']]
        self.assertEqual(
            projection('哪种产品分类均值最大', t_stat_mode),
            t_stat_mode,
        )
        # While OperatingMode (business mode column) still matches cleanly
        t_op_mode = [['OperatingMode', 'avg_val'], ['ETF', '1.5']]
        self.assertEqual(
            projection('哪种运作方式均值最大', t_op_mode),
            [['OperatingMode'], ['ETF']],
        )

        # 4. Simultaneous request for multiple codes & abbreviations must preserve all requested columns
        t_multi = [['SecuCode', 'SecuAbbr', 'ChiNameAbbr'], ['160505', '测试A', '混合A全简']]
        for q_multi in (
            '列出基金代码、基金简称和基金中文简称',
            'List fund codes, short names, and Chinese abbreviations',
        ):
            res_m = projection(q_multi, t_multi)
            self.assertEqual(res_m, t_multi, q_multi)

        # 5. Generic vs finance-domain rule classification is explicit
        self.assertEqual(classify_rule_category('dates:cn_numeral_to_iso:enddate'), 'generic')
        self.assertEqual(classify_rule_category('projection:drop_unrequested_helpers:record_id'), 'generic')
        self.assertEqual(classify_rule_category('evidence:unambiguous_secuabbr_map:ChiNameAbbr'), 'finance_domain')
        self.assertEqual(classify_rule_category('source_check:registration_groups_cross_table'), 'finance_domain')

    def test_p13_02_positive_evidence_projection_collisions_and_fidelity(self):
        # 1. Explicit ID and ID-only requests MUST preserve ID columns
        t_pat_proc = [['patientunitstayid', 'treatmentname'], ['P1', 'ProcA'], ['P1', 'ProcB']]
        self.assertEqual(projection('Return patient ID and procedures.', t_pat_proc), t_pat_proc)
        t_id = [['patientunitstayid', 'treatmentid', 'treatmentname'], ['P1', '10', 'ProcA'], ['P1', '20', 'ProcB']]
        self.assertEqual(projection('Return only the treatment IDs.', t_id), [['treatmentid'], ['10'], ['20']])
        self.assertEqual(projection('只要治疗编号', t_id), [['treatmentid'], ['10'], ['20']])

        # 2. Explicit sort key + constant filter context -> keeps only business target column in exact order
        t_sort_ctx = [
            ['treatmentid', 'patientunitstayid', 'treatmentname', 'treatmenttime'],
            ['12133', '2602861', 'ProcB', '2105-12-30 15:00:00'],
            ['12137', '2602861', 'ProcA', '2105-12-30 15:00:00'],
            ['12139', '2602861', 'ProcA', '2105-12-30 15:00:00'],  # duplicate preserved!
        ]
        q_proc_en = (
            'What procedures did patient 025-44842 receive at the latest treatment timestamp in the record? '
            'Return all procedures at that timestamp in ascending treatment ID order.'
        )
        res_proc = projection(q_proc_en, t_sort_ctx)
        self.assertEqual(res_proc, [['treatmentname'], ['ProcB'], ['ProcA'], ['ProcA']])
        # Column reordering gives identical preserved values and idempotency
        t_sort_reord = [[r[2], r[3], r[0], r[1]] for r in t_sort_ctx]
        self.assertEqual(projection(q_proc_en, t_sort_reord), res_proc)
        self.assertEqual(projection(q_proc_en, res_proc), res_proc)

        # 3. 2-column technical record_id removed ONLY when question explicitly matches remaining column (leading zeros/NA/ties kept)
        t_rec2 = [['record_id', 'reserve_assets'], ['8', '00100'], ['12', 'NA'], ['15', '00100']]
        res_rec2 = projection('List the reserve assets amounts following the record order shown in the document.', t_rec2)
        self.assertEqual(res_rec2, [['reserve_assets'], ['00100'], ['NA'], ['00100']])
        # Ambiguous 2-col table without positive column match is preserved
        t_amb2 = [['record_id', 'mystery_col'], ['1', '00100']]
        self.assertEqual(projection('展示业务结果', t_amb2), t_amb2)

        # 4. Ranking/multi-attribute/short_title/entity-list projections
        t_most = [['icd9_code', 'short_title', 'procedure_count'], ['3893', 'venous cath nec', '5'], ['9604', 'insert tube', '5']]
        self.assertEqual(
            projection('What are the most frequently performed procedures for patients?', t_most),
            [['short_title'], ['venous cath nec'], ['insert tube']],
        )
        t_fullterm = [['ICD9_CODE', 'LONG_TITLE', 'SHORT_TITLE'], ['4019', 'Unspecified essential hypertension', 'Hypertension NOS']]
        self.assertEqual(
            projection('What is the full term for diagnosis 4019?', t_fullterm),
            [['LONG_TITLE'], ['Unspecified essential hypertension']],
        )
        t_mgr = [['InnerCode', 'SecuAbbr', 'SecuCode', 'bond_kind_cnt', 'manager_name'], ['10', '博时可转债', '000010', '5', '邓欣雨']]
        self.assertEqual(
            projection('持仓债券种类最多的基金和经理', t_mgr),
            [['SecuAbbr', 'manager_name'], ['博时可转债', '邓欣雨']],
        )
        t_pos = [['InnerCode', 'SecuCode', 'SecuAbbr', 'BenchGRFor3Year'], ['10', '160105', '汇添富A', '122.0']]
        self.assertEqual(
            projection('找下三年基金基准增长幅度为正的基金', t_pos),
            [['SecuAbbr'], ['汇添富A']],
        )
        t_wk = [['ChiName', 'ChiNameAbbr', 'SecuCode', 'SecuAbbr', 'BenchGRForThisWeek'], ['全称A', '中简A', '160105', '交银A', '-1.0']]
        self.assertEqual(
            projection('看下LOF基金本周以来基金基准增长率情况', t_wk),
            [['SecuAbbr', 'BenchGRForThisWeek'], ['交银A', '-1.0']],
        )

        # 5. Same-name distinct-entity collision MUST block dropping InnerCode / ChiName
        t_col = [['InnerCode', 'SecuAbbr', 'val'], ['101', '重名基金', '1.0'], ['102', '重名基金', '2.0']]
        self.assertEqual(projection('找出三年增长为正的基金', t_col), t_col)
        t_col_multi = [['ChiName', 'SecuAbbr', 'BenchGRForThisWeek'], ['甲公司A类', '重名基金', '1.0'], ['乙公司A类', '重名基金', '2.0']]
        res_col_m, _, unk_col_m = projection_with_audit('看下LOF基金本周以来基金基准增长率情况', t_col_multi)
        self.assertEqual(res_col_m, t_col_multi)
        self.assertTrue(any('collision' in u for u in unk_col_m))

        # 6. Composite key & empty header-only tables
        t_comp = [['store_id', 'sku_id', 'sales'], ['S1', 'K1', '100'], ['S1', 'K2', '200'], ['S2', 'K1', '150']]
        self.assertEqual(projection('Show sales amounts', t_comp), t_comp)
        self.assertEqual(projection('列出代码和简称', [['SecuCode', 'SecuAbbr']]), [['SecuCode', 'SecuAbbr']])


if __name__ == '__main__':
    unittest.main()
