"""Offline tests for S2-01..03: field disambiguation, document provenance, and metric verification."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from dataclasses import dataclass, field
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'champion/src/data_agent_baseline'))

from doc_tools import doc_prepare
from doc_tools.fanout_struct import StructResult
from tools_v2.artifact_cache import file_digest
from tools_v2.datasource_runtime import build_datasource_state
from tools_v2.doc_evidence import (
    load_provenance_sidecar,
    render_doc_evidence_hint,
    resolve_cell_provenance,
    verify_key_metrics_against_doc,
)
from tools_v2.field_disambiguation import (
    check_prediction_field_pairing,
    compute_join_coverage,
    disambiguate_entity_and_display_fields,
    render_field_disambiguation_hint,
    save_field_evidence,
)


@dataclass
class _Model:
    model_name: str = 'offline-model'
    base_url: str = 'https://offline.test/v1'
    system: str = 'openai'
    settings: dict = field(default_factory=lambda: {'temperature': 0})


class S2FieldAndDocEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_s2_01_column_permutation_homonyms_multiple_abbr_and_pairing(self):
        # Task A: original column order
        t1 = self.root / 't1'
        (t1 / 'context').mkdir(parents=True)
        (t1 / 'context/entities.csv').write_text(
            'entity_id,full_name,short_name,trading_abbr,secu_code\n'
            'E01,Alpha Capital Management,Alpha,ALPH,000001\n'
            'E02,Alpha Asset Partners,Alpha,ALPP,000002\n',
            encoding='utf-8',
        )
        (t1 / 'context/metrics.csv').write_text(
            'entity_id,return_rate\n'
            'E01,0.12\n'
            'E02,0.08\n',
            encoding='utf-8',
        )

        # Task B: permuted column order on entities.csv
        t2 = self.root / 't2'
        (t2 / 'context').mkdir(parents=True)
        (t2 / 'context/entities.csv').write_text(
            'trading_abbr,secu_code,short_name,entity_id,full_name\n'
            'ALPH,000001,Alpha,E01,Alpha Capital Management\n'
            'ALPP,000002,Alpha,E02,Alpha Asset Partners\n',
            encoding='utf-8',
        )
        (t2 / 'context/metrics.csv').write_text(
            'return_rate,entity_id\n'
            '0.12,E01\n'
            '0.08,E02\n',
            encoding='utf-8',
        )

        s1 = build_datasource_state(t1)
        s2 = build_datasource_state(t2)
        self.addCleanup(s1.conn.close)
        self.addCleanup(s2.conn.close)

        # Explicit trading_abbr request -> selects trading_abbr identically regardless of column order
        r1 = disambiguate_entity_and_display_fields(s1, question='列出各实体交易简称和收益率')
        r2 = disambiguate_entity_and_display_fields(s2, question='列出各实体交易简称和收益率')
        self.assertEqual(r1['status'], 'pass')
        self.assertEqual(r1['selected_display_field']['column'], 'trading_abbr')
        self.assertEqual(r1['selected_display_field']['column'], r2['selected_display_field']['column'])
        self.assertEqual(r1['selected_entity_key']['column'], r2['selected_entity_key']['column'])
        self.assertEqual(r1['pairing_check']['homonym_count'], 0)
        self.assertTrue(len(r1['rejected_candidates']) >= 2)

        # Ambiguous "简称" when both short_name and trading_abbr exist -> returns unknown (no global abbr preference)
        r_amb = disambiguate_entity_and_display_fields(s1, question='列出各公司简称')
        self.assertEqual(r_amb['status'], 'unknown')
        self.assertIsNone(r_amb['selected_display_field'])

        # Explicit full_name + homonym check (short_name has two distinct E01/E02 sharing 'Alpha')
        r_short = disambiguate_entity_and_display_fields(s1, question='列出 short_name')
        self.assertEqual(r_short['status'], 'pass')
        self.assertEqual(r_short['selected_display_field']['column'], 'short_name')
        self.assertEqual(r_short['pairing_check']['homonym_count'], 1)

        # Join coverage check
        jcov = compute_join_coverage(s1, 'entities', 'entity_id', 'metrics', 'entity_id')
        self.assertEqual(jcov['left_key_coverage'], 1.0)
        self.assertFalse(jcov['causes_row_expansion'])

        # Misaligned row-level name/value pairing: same entity_id mapped to two different trading_abbr
        t3 = self.root / 't3'
        (t3 / 'context').mkdir(parents=True)
        (t3 / 'context/entities.csv').write_text(
            'entity_id,trading_abbr\n'
            'E01,ALPH\n'
            'E01,WRONG_ABBR\n',
            encoding='utf-8',
        )
        s3 = build_datasource_state(t3)
        self.addCleanup(s3.conn.close)
        r_bad = disambiguate_entity_and_display_fields(s3, question='列出交易简称')
        self.assertEqual(r_bad['pairing_check']['status'], 'fail')
        self.assertEqual(r_bad['pairing_check']['one_key_multi_display'], 1)

        ev_path = save_field_evidence(self.root / 'logs', r1, task_identity='id1')
        self.assertTrue(ev_path.is_file())


class S2DocProvenanceAsyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    async def test_s2_02_cold_warm_provenance_parity_and_degradation(self):
        doc_text = (
            "1: Fund A: 近5年累计回报率 12.5% (核准值); 近10年累计回报率 缺失。\n"
            "2: Fund B: 近5年年化回报率 8.0% (初值); 规模 8.0 亿元; 违约次数为 0。\n"
        )
        for name in ('run_cold', 'run_warm'):
            p = self.root / name
            (p / 'context/doc').mkdir(parents=True)
            (p / 'context/doc/perf.md').write_text(doc_text, encoding='utf-8')
            (p / 'context/knowledge.md').write_text('record_id 是基金主键', encoding='utf-8')

        doc_path = self.root / 'run_cold/context/doc/perf.md'
        res = StructResult(
            table_name='perf',
            primary_key=['record_id'],
            columns=['record_id', 'ret_10y', 'ret_5y', 'scale'],
            rows=[
                {'record_id': 'Fund A', 'ret_10y': '0', 'ret_5y': '12.5%', 'scale': '10'},
                {'record_id': 'Fund B', 'ret_10y': '8.0%', 'ret_5y': '8.0%', 'scale': '8.0'},
            ],
            n_universe=2,
            n_sections=1,
            n_failed_sections=0,
            provenance={'Fund A': {'0': '1'}, 'Fund B': {'0': '2'}},
            col_to_section={'ret_10y': '0', 'ret_5y': '0', 'scale': '0'},
            doc_sha256=file_digest(doc_path),
            provenance_schema_version=1,
        )

        with patch.dict(os.environ, {
            'KDD_DOC_CACHE_DIR': str(self.root / 'cache'),
            'KDD_DOC_CACHE_MODE': 'readwrite',
            'MODEL_VERSION_LABEL': 's2-v1',
            'KDD_QUALITY_FEATURES': 'document',
        }):
            extractor = AsyncMock(return_value=res)
            with patch.object(doc_prepare, 'structurize_doc', extractor):
                cold_res = await doc_prepare.prepare_doc_tables_async(
                    task_dir=self.root / 'run_cold',
                    log_dir=self.root / 'logs_cold',
                    model_nothink=_Model(),
                    model_think=_Model(),
                )
                warm_res = await doc_prepare.prepare_doc_tables_async(
                    task_dir=self.root / 'run_warm',
                    log_dir=self.root / 'logs_warm',
                    model_nothink=_Model(),
                    model_think=_Model(),
                )
        extractor.assert_awaited_once()
        self.assertFalse(cold_res.tables[0].cache_hit)
        self.assertTrue(warm_res.tables[0].cache_hit)

        cold_prov = load_provenance_sidecar(self.root / 'logs_cold/doc_extract/perf.provenance.json')
        warm_prov = load_provenance_sidecar(self.root / 'logs_warm/doc_extract/perf.provenance.json')
        self.assertIsNotNone(cold_prov)
        self.assertIsNotNone(warm_prov)
        self.assertEqual(cold_prov['provenance'], warm_prov['provenance'])
        self.assertEqual(cold_prov['col_to_section'], warm_prov['col_to_section'])
        self.assertEqual(cold_prov['provenance_status'], 'available')

        # Missing provenance explicitly degrades to unknown
        degraded_prov = dict(cold_prov, provenance={}, provenance_status='degraded_missing')
        loc_deg = resolve_cell_provenance(doc_path, degraded_prov, 'Fund A', 'ret_5y', '12.5%')
        self.assertEqual(loc_deg['status'], 'unknown')
        self.assertTrue(loc_deg['degraded'])

    async def test_s2_03_metric_conflicts_and_clean_counterexample(self):
        doc_path = self.root / 'doc.md'
        doc_path.write_text(
            "Fund A: 近5年累计回报率 12.5% (核准值)。近10年回报率缺失。\n"
            "Fund B: 近5年年化回报率 8.0% (初值)。管理费率 8.0 万元。\n"
            "Fund C: 近10年累计回报率 22.0% (核准值)。\n",
            encoding='utf-8',
        )
        prov = {
            'provenance_status': 'available',
            'doc_sha256': file_digest(doc_path),
            'col_to_section': {'ret': '0', 'fee': '0'},
            'provenance': {'Fund A': {'0': '1'}, 'Fund B': {'0': '2'}, 'Fund C': {'0': '3'}},
        }

        # Conflict cases:
        # 1) Fund A ret_10y extracted as '0' where doc explicitly says 缺失 (and 5Y vs 10Y window!)
        # 2) Fund B expected cumulative + approved, doc has 年化 + 初值; fee unit expected 1e8_CNY, doc has 万元
        bad_records = [
            {'record_id': 'Fund A', 'ret': '0'},
            {'record_id': 'Fund B', 'ret': '8.0%', 'fee': '8.0'},
        ]
        rep = verify_key_metrics_against_doc(
            bad_records,
            doc_path=doc_path,
            provenance_payload=prov,
            key_columns=['ret', 'fee'],
            metric_spec={
                'ret': {'window': '10Y', 'period': 'cumulative', 'approval': 'approved'},
                'fee': {'unit': '1e8_CNY', 'metric_label': '规模', 'confusable_labels': ['管理费率']},
            },
        )
        self.assertEqual(rep['status'], 'fail')
        rule_ids = {c['rule_id'] for c in rep['conflicts']}
        self.assertIn('missing_coerced_to_zero', rule_ids)
        self.assertTrue({'metric_period_mismatch', 'metric_approval_mismatch', 'metric_unit_mismatch', 'metric_label_mismatch'} & rule_ids)
        # Ensure original doc & records were NOT mutated
        self.assertEqual(bad_records[0]['ret'], '0')

        # Clean normal counterexample -> zero false positives
        clean_records = [{'record_id': 'Fund C', 'ret': '22.0%'}]
        rep_clean = verify_key_metrics_against_doc(
            clean_records,
            doc_path=doc_path,
            provenance_payload=prov,
            key_columns=['ret'],
            metric_spec={'ret': {'window': '10Y', 'period': 'cumulative', 'approval': 'approved'}},
        )
        self.assertEqual(rep_clean['status'], 'pass')
        self.assertEqual(rep_clean['conflict_count'], 0)
        self.assertEqual(rep_clean['verified'][0]['line_no'], 3)

    def test_window_specific_value_binding(self):
        from tools_v2.doc_evidence import infer_metric_spec_from_text
        document = self.root / 'metrics.md'
        document.write_text(
            '五年回报率为18.0%。十年回报率为8.00%，十年期年化回报率为0.77%。\n'
            '五年回报率初报为-3%，核准后为-2.50%。十年回报率缺失。\n'
            '五年回报率为18.0%。十年回报率为-8.00%。\n', encoding='utf-8')
        columns = ['name', 'ret_5y', 'rettenyear_raw', 'rettenyear_final', 'rettenyear_ann']
        spec = infer_metric_spec_from_text('十年累计回报率（%）', '五年和十年均有披露', columns)
        self.assertEqual(list(spec), ['rettenyear_final'])
        provenance = {
            'doc_sha256': file_digest(document), 'col_to_section': {'rettenyear_final': 'a'},
            'provenance': {key: {'a': key} for key in ('1', '2', '3')},
        }
        report = verify_key_metrics_against_doc(
            [{'record_id': key, 'rettenyear_final': value}
             for key, value in [('1', '8'), ('2', '-2.5'), ('3', '8.0')]],
            doc_path=document, provenance_payload=provenance, key_columns=list(spec), metric_spec=spec)
        self.assertEqual([item['record_id'] for item in report['verified']], ['1'])
        self.assertEqual([(item['record_id'], item['rule_id']) for item in report['conflicts']],
                         [('2', 'metric_window_mismatch')])
        self.assertEqual(report['unknown_count'], 1)

    def test_doc_selection_preserves_missing_evidence_only_for_selected_docs(self):
        from tools_v2.doc_evidence import run_doc_evidence_checks_for_task

        directory = self.root / 'context/doc'
        directory.mkdir(parents=True)
        for stem in ('selected', 'skipped'):
            (directory / f'{stem}.md').write_text('row')
        for stems, missing in [(None, 2), (set(), 0), ({'selected'}, 1)]:
            result = run_doc_evidence_checks_for_task(self.root, self.root, relevant_stems=stems)
            self.assertEqual(result['status'], 'unknown')
            self.assertEqual(len(result['validation_checks']), missing)
            self.assertEqual(len(result['skipped_docs']), 2 - missing)
        self.assertEqual(result['unknowns'][0]['doc'], 'selected.md')

    async def test_t7_doc_unrelated_fund_isolation_projection_linkage_and_unknown_degradation(self):
        from tools_v2.doc_evidence import run_doc_evidence_checks_for_task
        from tools_v2.output_finalize import finalize_prediction_for_task
        import pandas as pd

        tdir = self.root / 't7_doc_task'
        ldir = self.root / 't7_doc_logs'
        (tdir / 'context/doc').mkdir(parents=True)
        (tdir / 'workdir').mkdir(parents=True)
        (ldir / 'doc_extract').mkdir(parents=True)

        doc_p = tdir / 'context/doc/perf.md'
        doc_p.write_text(
            'Fund A: 近10年累计回报率 22.0% (核准值)。\n'
            'Fund B: 近10年累计回报率 缺失。\n',
            encoding='utf-8',
        )
        (tdir / 'task.json').write_text(
            json.dumps({'task_id': 't7_doc', 'question': '只列 ret_10y'}, ensure_ascii=False),
            encoding='utf-8',
        )
        (ldir / 'doc_extract/perf.provenance.json').write_text(json.dumps({
            'provenance_status': 'available',
            'doc_sha256': file_digest(doc_p),
            'col_to_section': {'ret_10y': '0'},
            'provenance': {'Fund A': {'0': '1'}, 'Fund B': {'0': '2'}},
        }), encoding='utf-8')
        # Fund A is completely clean; ONLY unrelated Fund B has coerced '0' extraction error
        (ldir / 'doc_extract/perf.result.json').write_text(json.dumps({
            'columns': ['record_id', 'ret_10y'],
            'rows': [
                {'record_id': 'Fund A', 'ret_10y': '22.0%'},
                {'record_id': 'Fund B', 'ret_10y': '0'},
            ],
        }), encoding='utf-8')

        # 1. Target Fund A after projection drops auxiliary record_id -> .projection_provenance.json links Fund A cleanly, ignoring Fund B
        df_pre = pd.DataFrame([{'record_id': 'Fund A', 'ret_10y': '22.0%'}])
        with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': 'projection'}):
            df_post = finalize_prediction_for_task(df_pre, tdir)
        self.assertEqual(list(df_post.columns), ['ret_10y'])
        pred_proj = tdir / 'workdir/prediction.csv'
        df_post.to_csv(pred_proj, index=False)

        ev_clean = run_doc_evidence_checks_for_task(
            tdir, ldir, question='列出近10年累计回报率', pred_path=pred_proj,
        )
        self.assertEqual(ev_clean['status'], 'pass')
        self.assertEqual(ev_clean['conflict_count'], 0)

        # 2. Target Fund B itself is actually broken AND projected away -> catches Fund B even without record_id in CSV!
        df_bad_pre = pd.DataFrame([{'record_id': 'Fund B', 'ret_10y': '0'}])
        with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': 'projection'}):
            df_bad_post = finalize_prediction_for_task(df_bad_pre, tdir)
        df_bad_post.to_csv(pred_proj, index=False)
        ev_bad = run_doc_evidence_checks_for_task(
            tdir, ldir, question='列出近10年累计回报率', pred_path=pred_proj,
        )
        self.assertEqual(ev_bad['status'], 'fail')
        self.assertTrue(any(c['rule_id'] == 'missing_coerced_to_zero' and c['status'] == 'fail' for c in ev_bad['validation_checks']))

        # 3. Prediction lacks record_id AND has NO matching .projection_provenance.json -> conservatively unknown (no hard fail, no repair)
        (tdir / 'workdir/.projection_provenance.json').unlink()
        ev_unk = run_doc_evidence_checks_for_task(
            tdir, ldir, question='列出近10年累计回报率', pred_path=pred_proj,
        )
        self.assertEqual(ev_unk['status'], 'unknown')
        self.assertFalse(any(c.get('severity') == 'hard' and c.get('status') == 'fail' for c in ev_unk['validation_checks']))

    def test_iter2_field_scoping_generic_mentions_and_clean_hints(self):
        tdir = self.root / 'iter2_fields'
        (tdir / 'context').mkdir(parents=True)
        # Manager table has sparse Name vs dense ChineseName; irrelevant table has 基金简介 and id
        (tdir / 'context/perf.csv').write_text(
            'pid,Name,ChineseName,alpha\n'
            'P1,,Alpha,0.9\n'
            'P2,Beta,Beta,0.8\n',
            encoding='utf-8',
        )
        (tdir / 'context/other.csv').write_text(
            '基金简介,secu_abbr\n'
            '长文本介绍一,F1\n'
            '长文本介绍二,F2\n',
            encoding='utf-8',
        )
        state = build_datasource_state(tdir)
        # Generic English word 'name' must NOT falsely bind sparse column 'Name',
        # and relevant_tables scopes out other.csv so 基金简介 is NOT selected as entity_key.
        ev = disambiguate_entity_and_display_fields(
            state,
            question='List top records. Include manager name and alpha.',
            relevant_tables={'perf'},
        )
        self.assertIsNone(ev['selected_display_field'])
        self.assertEqual(ev['selected_entity_key']['table'], 'perf')
        self.assertEqual(ev['selected_entity_key']['column'], 'pid')
        self.assertEqual(render_field_disambiguation_hint(ev), '')
        other_cols = {
            c['column']: c['role']
            for tbl in ev['profiles']
            if tbl['table'] == 'other'
            for c in tbl['columns']
        }
        self.assertEqual(other_cols.get('基金简介'), 'text')

        # Even if a low-coverage column were selected, higher-coverage rejected column downgrades mismatch to soft unknown
        pred_p = tdir / 'pred.csv'
        pred_p.write_text('ChineseName,alpha\nAlpha,0.9\n', encoding='utf-8')
        fake_ev = {
            'status': 'pass',
            'selected_entity_key': {'table': 'perf', 'column': 'pid'},
            'selected_display_field': {'table': 'perf', 'column': 'Name', 'non_null_rate': 0.5},
            'rejected_candidates': [{'table': 'perf', 'column': 'ChineseName', 'role': 'full_name', 'reason': 'x'}],
            'pairing_check': {'status': 'unknown', 'homonym_count': 0, 'one_key_multi_display': 0},
            'profiles': ev['profiles'],
        }
        checks = check_prediction_field_pairing(fake_ev, pred_path=pred_p, solver_code='SELECT ChineseName FROM perf')
        self.assertTrue(any(c['rule_id'] == 'field_selection_mismatch' and c['severity'] == 'soft' and c['status'] == 'unknown' for c in checks))
        fake_ev['selected_display_field']['non_null_rate'] = 1.0
        for explicit, header, severity in [(False, 'ChineseName', 'soft'), (True, 'alias', 'soft'),
                                            (True, 'ChineseName', 'hard')]:
            fake_ev['explicit_display_request'] = explicit
            pred_p.write_text(f'{header}\nAlpha\n')
            checks = check_prediction_field_pairing(fake_ev, pred_p, 'SELECT ChineseName FROM perf')
            self.assertEqual(next(check['severity'] for check in checks
                                  if check['rule_id'] == 'field_selection_mismatch'), severity)

        # render_doc_evidence_hint stays silent when zero conflicts and surfaces diagnostic_conflicts
        silent = render_doc_evidence_hint({'status': 'unknown', 'verified_count': 0, 'conflict_count': 0, 'unknown_count': 3, 'tables': [{'doc': 'a.md'}], 'conflicts': [], 'unknowns': [{'doc': 'a.md', 'reason': 'target_doc_records_unconfirmed', 'diagnostic_conflicts': []}]})
        self.assertEqual(silent, '')
        surfaced = render_doc_evidence_hint({
            'status': 'unknown',
            'verified_count': 0,
            'conflict_count': 0,
            'unknown_count': 1,
            'tables': [{'doc': 'a.md'}],
            'conflicts': [],
            'unknowns': [{'doc': 'a.md', 'diagnostic_conflicts': [{'rule_id': 'metric_window_mismatch', 'record_id': '9066', 'column': 'rrintenyear_final', 'line_no': 591, 'message': '5Y vs 10Y', 'snippet': '5年 4.15%'}]}],
        })
        self.assertIn('metric_window_mismatch', surfaced)
        self.assertIn('9066', surfaced)
        self.assertIn('record_id', surfaced)

    def test_iter3_cross_table_same_role_and_fact_table_pairing(self):
        tdir = self.root / 'iter3_fields'
        (tdir / 'context').mkdir(parents=True)
        # Multi-row fact table where code key (mgr_code) maps to fewer distinct companies (CoA/CoB)
        (tdir / 'context/fact_mgr.csv').write_text(
            'mgr_code,mgr_short_name,alpha\n'
            'M1,CoA,0.1\n'
            'M1,CoB,0.2\n'
            'M2,CoA,0.3\n'
            'M3,CoA,0.4\n'
            'M4,CoA,0.5\n'
            'M5,CoA,0.6\n',
            encoding='utf-8',
        )
        # Second table with normalized matching trading_abbr column name
        (tdir / 'context/hist_ret.csv').write_text(
            'record_id,secu_abbr,ret_10y\n'
            '1,FundA,10.0\n'
            '2,FundB,20.0\n',
            encoding='utf-8',
        )
        (tdir / 'context/arch.csv').write_text(
            'InnerCode,secuabbr\n'
            '101,FundA\n'
            '102,FundB\n',
            encoding='utf-8',
        )
        state = build_datasource_state(tdir)
        self.addCleanup(state.conn.close)
        # Fact table where disp_distinct < key_distinct * 0.5 must NOT emit hard pairing fail
        ev_fact = disambiguate_entity_and_display_fields(
            state,
            question='列出 mgr_short_name',
            relevant_tables={'fact_mgr'},
        )
        self.assertEqual(ev_fact['pairing_check']['status'], 'unknown')

        # Cross-table same-role / normalized column name (secu_abbr vs secuabbr) must pass without mismatch
        ev_abbr = disambiguate_entity_and_display_fields(
            state,
            question='列出 secuabbr',
            relevant_tables={'hist_ret', 'arch'},
        )
        self.assertEqual(ev_abbr['selected_display_field']['column'], 'secuabbr')
        pred_p = tdir / 'pred_abbr.csv'
        pred_p.write_text('secu_abbr,ret_10y\nFundA,10.0\n', encoding='utf-8')
        checks = check_prediction_field_pairing(ev_abbr, pred_path=pred_p, solver_code='SELECT secu_abbr, ret_10y FROM hist_ret')
        self.assertFalse(any(c['rule_id'] == 'field_selection_mismatch' for c in checks))


if __name__ == '__main__':
    unittest.main()
