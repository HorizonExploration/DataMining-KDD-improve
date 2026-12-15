"""Offline synthetic tests for read-only L5 document extraction diagnostics."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

from diagnose_doc_extraction import diagnose_task_doc_extraction

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'champion/src/data_agent_baseline'))


def _write_sqlite_table(db_path: Path, table_name: str, rows: list[tuple[str, str]]) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as con:
        con.execute(f'CREATE TABLE "{table_name}" (record_id TEXT, val TEXT)')
        con.executemany(f'INSERT INTO "{table_name}" VALUES (?, ?)', rows)


class DocExtractionDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _task_dirs(self, name: str):
        tin = self.root / 'input' / name
        tlog = self.root / 'logs' / name
        tdb = self.root / 'temp' / name / 'context/db'
        (tin / 'context/doc').mkdir(parents=True)
        tlog.mkdir(parents=True)
        tdb.mkdir(parents=True)
        return tin, tlog, tdb

    def test_empty_heading_and_mismatched_id_are_not_proof(self):
        source, logs, database = self._task_dirs('uncertain')
        (logs / 'doc_extract').mkdir()
        (source / 'context/doc/guide.md').write_text('## 字段说明\n下文说明各字段的含义')
        _write_sqlite_table(database / 'guide.db', 'guide', [])
        for name, record in [('matched', '123'), ('ambiguous', '2123')]:
            (source / f'context/doc/{name}.md').write_text('档案 123 原文')
            _write_sqlite_table(database / f'{name}.db', name, [(record, 'value')])
            (logs / f'doc_extract/{name}.result.json').write_text(json.dumps({
                'provenance': {record: {'1': '1'}},
            }))
        result = diagnose_task_doc_extraction(source, logs, database)
        states = {doc['doc_stem']: doc['status'] for doc in result['documents']}
        self.assertEqual(states, {'matched': 'verified_complete', 'ambiguous': 'unknown',
                                  'guide': 'insufficient_provenance'})

    def test_no_docs_and_all_diagnostic_categories(self):
        # 1. no_docs
        bare = self.root / 'input/task_nodoc'
        bare.mkdir(parents=True)
        res_nd = diagnose_task_doc_extraction(bare, self.root / 'logs/task_nodoc', self.root / 'temp/task_nodoc/context/db')
        self.assertEqual(res_nd['status'], 'no_docs')

        tin, tlog, tdb = self._task_dirs('task_mix')
        # Relevance log marks doc_skip irrelevant and others relevant
        (tlog / 'doc_relevance_allmsg.json').write_text(json.dumps([
            {
                'kind': 'response',
                'parts': [{
                    'tool_name': 'final_result',
                    'args': json.dumps({
                        'verdicts': [
                            {'doc_name': 'doc_skip', 'relevant': False, 'reason': 'not needed'},
                            {'doc_name': 'doc_sparse', 'relevant': True, 'reason': 'needed'},
                            {'doc_name': 'doc_fail', 'relevant': True, 'reason': 'needed'},
                            {'doc_name': 'doc_noprov', 'relevant': True, 'reason': 'needed'},
                            {'doc_name': 'doc_missed', 'relevant': True, 'reason': 'needed'},
                            {'doc_name': 'doc_ok', 'relevant': True, 'reason': 'needed'},
                        ],
                    }),
                }],
            }
        ]), encoding='utf-8')

        # 2. skipped_by_relevance
        (tin / 'context/doc/doc_skip.md').write_text('档案 1 某记录', encoding='utf-8')

        # 3. naturally_empty_or_sparse
        (tin / 'context/doc/doc_sparse.md').write_text('', encoding='utf-8')

        # 4. parse_or_extract_failed
        (tin / 'context/doc/doc_fail.md').write_text('### 第一章\n档案 10 内容', encoding='utf-8')
        # 4b. doc_relevant_no_extract_log -> must stay insufficient_provenance when voting tally missing
        (tin / 'context/doc/doc_no_extract_log.md').write_text('档案 20 内容', encoding='utf-8')

        # 5. insufficient_provenance (NO provenance file, yet DB table exists -> MUST NOT judge as missed!)
        (tin / 'context/doc/doc_noprov.md').write_text('### 章节\n档案 101 内容\n档案 102 内容', encoding='utf-8')
        _write_sqlite_table(tdb / 'doc_noprov.db', 'doc_noprov', [('101', 'a'), ('102', 'b')])

        # 6. proven_missed_section_or_records (available provenance + explicit source ID 202 absent!)
        (tin / 'context/doc/doc_missed.md').write_text('### 章节\n档案 201 内容\n档案 202 内容', encoding='utf-8')
        _write_sqlite_table(tdb / 'doc_missed.db', 'doc_missed', [('201', 'a')])
        (tlog / 'doc_extract').mkdir(parents=True)
        (tlog / 'doc_extract/doc_missed.provenance.json').write_text(json.dumps({
            'provenance_status': 'available',
            'provenance': {'201': {'1': '2'}},
        }), encoding='utf-8')

        # 7. verified_complete
        (tin / 'context/doc/doc_ok.md').write_text('### 章节\n档案 301 内容', encoding='utf-8')
        _write_sqlite_table(tdb / 'doc_ok.db', 'doc_ok', [('301', 'a')])
        (tlog / 'doc_extract/doc_ok.provenance.json').write_text(json.dumps({
            'provenance_status': 'available',
            'provenance': {'301': {'1': '2'}},
        }), encoding='utf-8')

        (tlog / 'doc_extract/summary.json').write_text(json.dumps({
            'tables': [
                {'doc_name': 'doc_sparse.md', 'table_name': 'doc_sparse', 'n_total': 0, 'n_failed': 0, 'error': ''},
                {'doc_name': 'doc_fail.md', 'table_name': 'doc_fail', 'n_total': 1, 'n_failed': 1, 'error': 'extract_timeout'},
                {'doc_name': 'doc_noprov.md', 'table_name': 'doc_noprov', 'n_total': 2, 'n_failed': 0, 'error': ''},
                {'doc_name': 'doc_missed.md', 'table_name': 'doc_missed', 'n_total': 1, 'n_failed': 0, 'error': ''},
                {'doc_name': 'doc_ok.md', 'table_name': 'doc_ok', 'n_total': 1, 'n_failed': 0, 'error': ''},
            ]
        }), encoding='utf-8')

        out = diagnose_task_doc_extraction(tin, tlog, tdb)
        by_stem = {d['doc_stem']: d for d in out['documents']}
        self.assertEqual(by_stem['doc_skip']['status'], 'skipped_by_relevance')
        self.assertEqual(by_stem['doc_sparse']['status'], 'naturally_empty_or_sparse')
        self.assertEqual(by_stem['doc_fail']['status'], 'parse_or_extract_failed')
        self.assertEqual(by_stem['doc_noprov']['status'], 'insufficient_provenance')
        self.assertNotEqual(by_stem['doc_noprov']['status'], 'proven_missed_section_or_records')
        self.assertEqual(by_stem['doc_missed']['status'], 'proven_missed_section_or_records')
        self.assertEqual(by_stem['doc_ok']['status'], 'verified_complete')

    def test_p13_04_id_variant_anchor_units_and_cold_hot_cache_source(self):
        tin, tlog, tdb = self._task_dirs('task_idvar')
        (tlog / 'doc_extract').mkdir(parents=True)

        # 1. Counterexample: duplicate leading digit typo in source text (22957 vs 2957) MUST NOT trigger proven_missed
        (tin / 'context/doc/awards.md').write_text(
            '奖项记录 2957 基金A。\n奖项记录 22957 管理人信息。\n',
            encoding='utf-8',
        )
        _write_sqlite_table(tdb / 'awards.db', 'awards', [('2957', 'ok')])
        (tlog / 'doc_extract/awards.result.json').write_text(
            json.dumps({'provenance': {'2957': {'1': '2'}}, 'stats': {'n_sections': 1, 'n_failed_sections': 0}}),
            encoding='utf-8',
        )
        (tlog / 'doc_extract/awards.cache_source.json').write_text(
            json.dumps({'key': 'k1', 'source': 'fresh'}),
            encoding='utf-8',
        )

        # 2. Expanded record anchors ("记录单元", "档案条目", "战略单元") + hot cache source
        (tin / 'context/doc/units.md').write_text(
            '关于记录单元 8 的内容。\n档案条目 11 的内容。\n战略单元 **15** 的内容。\n',
            encoding='utf-8',
        )
        _write_sqlite_table(tdb / 'units.db', 'units', [('8', 'a'), ('11', 'b'), ('15', 'c')])
        (tlog / 'doc_extract/units.result.json').write_text(
            json.dumps({
                'provenance': {'8': {'1': '1'}, '11': {'1': '2'}, '15': {'1': '3'}},
                'stats': {'n_sections': 1, 'n_failed_sections': 0},
            }),
            encoding='utf-8',
        )
        (tlog / 'doc_extract/units.cache_source.json').write_text(
            json.dumps({'key': 'k2', 'source': 'shared'}),
            encoding='utf-8',
        )

        # 3. Heading/description-only zero-row doc -> explicit heading_or_description reason
        (tin / 'context/doc/desc.md').write_text('## 字段说明\n本表仅包含说明，无档案编号。', encoding='utf-8')
        _write_sqlite_table(tdb / 'desc.db', 'desc', [])

        out = diagnose_task_doc_extraction(tin, tlog, tdb)
        by_stem = {d['doc_stem']: d for d in out['documents']}

        self.assertEqual(by_stem['awards']['status'], 'unknown')
        self.assertEqual(by_stem['awards']['reason'], 'id_numbering_mismatch_or_variant')
        self.assertEqual(by_stem['awards']['evidence'].get('cache_source'), 'fresh')
        self.assertEqual(by_stem['awards']['evidence'].get('sub_category'), 'id_mismatch')

        self.assertEqual(by_stem['units']['status'], 'verified_complete')
        self.assertEqual(by_stem['units']['evidence'].get('cache_source'), 'shared')

        self.assertEqual(by_stem['desc']['status'], 'insufficient_provenance')
        self.assertEqual(by_stem['desc']['reason'], 'heading_or_description_without_records')

    def test_p14_03_date_comma_drift_and_cache_boundary(self):
        import os
        import sys
        from unittest.mock import patch
        src_dir = Path(__file__).resolve().parents[1] / 'champion/src/data_agent_baseline'
        if str(src_dir) not in sys.path:
            sys.path.insert(0, str(src_dir))
        from doc_tools.fanout_struct import (
            _probe_transform,
            _validate_normalized_value,
            apply_column_normalize,
        )
        from tools_v2.artifact_cache import DocumentCache, complete_document, document_identity

        # 1. Repro date month drift ('the end of May in the year 2006' -> '2006-12-31') caught!
        self.assertIsNotNone(_validate_normalized_value('the end of May in the year 2006', '2006-12-31'))
        self.assertIsNotNone(_validate_normalized_value('the final day of May in the year 2018', '2018-12-31'))
        self.assertIsNotNone(_validate_normalized_value('2021年2月30日', '2021-02-30'))
        self.assertIsNotNone(_validate_normalized_value('May 31, 2006', '2007-05-31'))
        # Protect real year-end, month-end, year-month, multi-month span, and separate business columns
        self.assertIsNone(_validate_normalized_value('the final day of the calendar year 2013', '2013-12-31'))
        self.assertIsNone(_validate_normalized_value('the end of May in the year 2006', '2006-05-31'))
        self.assertIsNone(_validate_normalized_value('May 2006', '2006-05'))
        self.assertIsNone(_validate_normalized_value('May to December 2006', '2006-12-31'))
        self.assertIsNone(_validate_normalized_value('start of second quarter 2018', '2018-04-01'))
        self.assertIsNone(_validate_normalized_value('end of February 2020', '2020-02-29'))
        self.assertIsNone(_validate_normalized_value('2018Q2', '2018-05-20'))
        drift_cases = {
            '2018Q2': '2018-12-31', '00123': '123', '2006-05-31': '2006-05-01',
            'the end of May in the year 2006': '2006-05-01', 'May 2006': '2006-12',
            'start of second quarter 2018': '2018-06-30', 'May': '2006-05-31',
        }
        transform = f'def transform(s):\n    return {drift_cases!r}[s]'
        errors, _, _, _ = _probe_transform(transform, list(drift_cases))
        self.assertEqual({value for value, reason in errors}, set(drift_cases))
        source_rows = [{'value': value} for value in drift_cases]
        converted, stats = apply_column_normalize(
            {'column_normalize': {'value': {'target_format': 'YYYY-MM-DD', 'doc_format': 'text'}}},
            source_rows, ['value'], {'value': transform},
        )
        self.assertEqual(converted, source_rows)
        self.assertEqual(stats['value']['failed'], len(drift_cases))
        codes, code_stats = apply_column_normalize(
            {'schema': {'key': {'task_meaning': '文本编号'}},
             'column_normalize': {'key': {'target_format': 'text', 'doc_format': 'text'}}},
            [{'key': 'A0123'}], ['key'], {'key': 'def transform(s):\n    return s[1:]'},
        )
        self.assertEqual(codes, [{'key': 'A0123'}])
        self.assertEqual(code_stats['key']['failed'], 1)

        # 2. _probe_transform catches buggy year-first transform and reports errored
        buggy_code = (
            "def transform(s):\n"
            "    import re\n"
            "    m = re.search(r'(?:year\\s+)?(\\d{4})', s)\n"
            "    if 'year' in s and m:\n"
            "        return m.group(1) + '-12-31'\n"
            "    return s\n"
        )
        errored, _, _, _ = _probe_transform(buggy_code, ['the end of May in the year 2006'])
        self.assertEqual(len(errored), 1)
        self.assertIn('date_month_mismatch', errored[0][1])

        # 3. apply_column_normalize keeps raw value when date drifts & strips schema-declared thousands commas only
        plan = {
            'schema': {
                'enddate_final': {'doc_meaning': '日期', 'task_meaning': 'YYYY-MM-DD'},
                'claims_gov': {'doc_meaning': '金额，带千分位逗号', 'task_meaning': '纯数值，不带千分位逗号'},
                'code_str': {'doc_meaning': '文本编号，保留前导零', 'task_meaning': '文本编号，保留前导零'},
                'pub_date': {'doc_meaning': '披露日期', 'task_meaning': 'YYYY-MM-DD'},
            },
            'column_normalize': {'enddate_final': {'doc_format': 'text', 'target_format': 'YYYY-MM-DD'}},
        }
        rows = [
            {'record_id': '30', 'enddate_final': 'the end of May in the year 2006', 'claims_gov': '2,113,958', 'code_str': '001,234', 'pub_date': '2006-06-15'},
            {'record_id': '31', 'enddate_final': 'the final day of July, 2007', 'claims_gov': '', 'code_str': '005,678', 'pub_date': '2007-08-10'},
        ]
        good_and_bad_code = (
            "def transform(s):\n"
            "    if 'May' in s: return '2006-12-31'\n"
            "    return '2007-07-31'\n"
        )
        out_rows, norm_stats = apply_column_normalize(
            plan, rows, ['record_id', 'enddate_final', 'claims_gov', 'code_str', 'pub_date'],
            {'enddate_final': good_and_bad_code},
        )
        # Buggy May->Dec31 rejected & raw preserved; failed=1 blocks DocumentCache.store!
        self.assertEqual(out_rows[0]['enddate_final'], 'the end of May in the year 2006')
        self.assertEqual(out_rows[1]['enddate_final'], '2007-07-31')
        self.assertEqual(norm_stats['enddate_final']['failed'], 1)
        # Strictly strips thousands commas on declared numeric column; empty & leading-zero ID & pub_date untouched
        self.assertEqual(out_rows[0]['claims_gov'], '2113958')
        self.assertEqual(out_rows[1]['claims_gov'], '')
        self.assertEqual(out_rows[0]['code_str'], '001,234')
        self.assertEqual(out_rows[0]['pub_date'], '2006-06-15')

        # Failed normalize_stats must NEVER be stored in DocumentCache; cold/warm identity invalidated on version change
        doc_p = self.root / 'd.md'
        doc_p.write_text('x', encoding='utf-8')
        dummy_m = type('M', (), {'model_name': 'm', 'system': 'openai', 'base_url': 'https://x', 'settings': {}})()
        with patch.dict(os.environ, {'KDD_DOC_CACHE_MODE': 'readwrite', 'KDD_DOC_CACHE_DIR': str(self.root / 'cache'), 'MODEL_VERSION_LABEL': 'v1'}):
            cache = DocumentCache()
            ident1 = document_identity(doc_p, None, dummy_m, dummy_m, 'fanout_v2')
            ident2 = document_identity(doc_p, None, dummy_m, dummy_m, 'fanout_v3')
            self.assertNotEqual(ident1, ident2)
            bad_payload = {
                'table_name': 't', 'columns': ['record_id', 'enddate_final'],
                'rows': out_rows, 'stats': {'n_sections': 1, 'n_failed_sections': 0, 'n_universe': 2},
                'normalize_stats': norm_stats,
            }
            self.assertFalse(complete_document(bad_payload))
            self.assertFalse(cache.store(ident1, bad_payload))

    def test_p14_04_optional_empty_sections_multi_row_truncation_and_misaligned_key(self):
        # 1. Optional empty section (like task_300 record 267 absent from section 2 in source md) -> naturally_empty_or_sparse!
        tin, tlog, tdb = self._task_dirs('task_opt')
        (tlog / 'doc_extract').mkdir(parents=True)
        (tin / 'context/doc/opt.md').write_text(
            '### Sec 1\n记录 1 名称A\n记录 2 名称B\n### Sec 2\n记录 1 数值10\n',
            encoding='utf-8',
        )
        _write_sqlite_table(tdb / 'opt.db', 'opt', [('1', '10'), ('2', '')])
        (tlog / 'doc_extract/opt.result.json').write_text(json.dumps({
            'stats': {'n_sections': 2, 'n_failed_sections': 1},
            'plan': {'sections': [
                {'id': 1, 'start_line': 1, 'end_line': 3, 'columns': ['record_id', 'name']},
                {'id': 2, 'start_line': 4, 'end_line': 5, 'columns': ['record_id', 'val']},
            ]},
            'provenance': {'1': {'1': '2', '2': '5'}, '2': {'1': '3', '2': '0'}},
        }), encoding='utf-8')
        (tlog / 'doc_extract/summary.json').write_text(json.dumps({
            'tables': [{'doc_name': 'opt.md', 'table_name': 'opt', 'n_total': 2, 'n_failed': 1, 'error': ''}],
        }), encoding='utf-8')

        # 2. Record 2 IS present in section 2 source lines yet omitted ('0') -> proven_missed_section_or_records
        (tin / 'context/doc/missed_sec.md').write_text(
            '### Sec 1\n记录 1 名称A\n记录 2 名称B\n### Sec 2\n记录 1 数值10\n记录 2 数值20\n',
            encoding='utf-8',
        )
        _write_sqlite_table(tdb / 'missed_sec.db', 'missed_sec', [('1', '10'), ('2', '')])
        (tlog / 'doc_extract/missed_sec.result.json').write_text(json.dumps({
            'stats': {'n_sections': 2, 'n_failed_sections': 1},
            'plan': {'sections': [
                {'id': 1, 'start_line': 1, 'end_line': 3, 'columns': ['record_id', 'name']},
                {'id': 2, 'start_line': 4, 'end_line': 6, 'columns': ['record_id', 'val']},
            ]},
            'provenance': {'1': {'1': '2', '2': '5'}, '2': {'1': '3', '2': '0'}},
        }), encoding='utf-8')

        # 3. Misaligned provenance line (points record 10 to record 20's line) -> unknown / misaligned_key
        (tin / 'context/doc/misalign.md').write_text('记录 10 甲\n记录 20 乙\n', encoding='utf-8')
        _write_sqlite_table(tdb / 'misalign.db', 'misalign', [('10', 'a'), ('20', 'b')])
        (tlog / 'doc_extract/misalign.result.json').write_text(json.dumps({
            'provenance': {'10': {'1': '2'}, '20': {'1': '2'}},
            'stats': {'n_sections': 1, 'n_failed_sections': 0},
        }), encoding='utf-8')

        # 4. Legal multi-row + 5. Tail truncation
        (tin / 'context/doc/multi.md').write_text('记录 5 一行\n记录 6 另一行\n', encoding='utf-8')
        _write_sqlite_table(tdb / 'multi.db', 'multi', [('5', 'a'), ('5', 'b'), ('6', 'c')])
        (tlog / 'doc_extract/multi.result.json').write_text(json.dumps({
            'provenance': {'5': {'1': '1'}, '6': {'1': '2'}},
            'stats': {'n_sections': 1, 'n_failed_sections': 0},
        }), encoding='utf-8')

        (tin / 'context/doc/trunc.md').write_text('记录 1 头\n记录 2 中\n记录 3 尾\n', encoding='utf-8')
        _write_sqlite_table(tdb / 'trunc.db', 'trunc', [('1', 'a'), ('2', 'b')])
        (tlog / 'doc_extract/trunc.result.json').write_text(json.dumps({
            'provenance': {'1': {'1': '1'}, '2': {'1': '2'}},
            'stats': {'n_sections': 1, 'n_failed_sections': 0},
        }), encoding='utf-8')

        out = diagnose_task_doc_extraction(tin, tlog, tdb)
        by_stem = {d['doc_stem']: d for d in out['documents']}
        self.assertEqual(by_stem['opt']['status'], 'naturally_empty_or_sparse')
        self.assertEqual(by_stem['missed_sec']['status'], 'proven_missed_section_or_records')
        self.assertEqual(by_stem['misalign']['status'], 'unknown')
        self.assertEqual(by_stem['misalign']['evidence'].get('sub_category'), 'misaligned_key')
        self.assertEqual(by_stem['multi']['status'], 'verified_complete')
        self.assertTrue(by_stem['multi']['evidence'].get('legal_multi_row'))
        self.assertEqual(by_stem['trunc']['status'], 'proven_missed_section_or_records')
        self.assertEqual(by_stem['trunc']['evidence'].get('sub_category'), 'truncated_tail')

    def test_p14_08r_chinese_dates_and_duckdb_queryability(self):
        import os
        import sys
        from unittest.mock import patch
        src_dir = Path(__file__).resolve().parents[1] / 'champion/src/data_agent_baseline'
        if str(src_dir) not in sys.path:
            sys.path.insert(0, str(src_dir))
        from doc_tools.fanout_struct import _probe_transform, _validate_normalized_value, apply_column_normalize
        from tools_v2.artifact_cache import DocumentCache, complete_document, document_identity
        from tools_v2.datasource_runtime import build_datasource_state, run_sql

        # 1. Valid Chinese dates (including leap day & variant zero characters) pass
        valid_pairs = [
            ('二〇二四年二月二十九日', '2024-02-29'),
            ('一九九七年七月十六日', '1997-07-16'),
            ('二零零四年二月三日', '2004-02-03'),
            ('二○二一年十月十日', '2021-10-10'),
            ('二O二零年十二月三十一日', '2020-12-31'),
            ('二０一九年一月十五日', '2019-01-15'),
            ('二零一五年上半年末', '2015-06-30'),
            ('二零一六年年底', '2016-12-31'),
        ]
        for orig, norm in valid_pairs:
            self.assertIsNone(_validate_normalized_value(orig, norm), (orig, norm))

        # 2. Invalid Chinese dates / precision invention / ranges / wrong year or month or day rejected
        bad_pairs = [
            ('二〇二三年二月二十九日', '2023-02-29'),
            ('二零二一年六月十八日', '0001-06-18'),
            ('一九七零年一月一日', '0000-01-01'),
            ('二零二四年三月十五日', '2024-04-15'),
            ('二零二四年三月十五日', '2024-03-16'),
            ('二零二四年五月', '2024-05-01'),
            ('2024年5月', '2024-05-01'),
            ('二零二四年一月至三月', '2024-03-31'),
            ('二零二四年一月一日至二零二四年三月三十一日', '2024-03-31'),
            ('00123', '123'),
        ]
        for orig, norm in bad_pairs:
            self.assertIsNotNone(_validate_normalized_value(orig, norm), (orig, norm))

        # 3. End-to-end probe -> apply -> SQLite -> DuckDB TRY_CAST / WHERE / ORDER BY + cold/warm cache
        cn_map = {
            '二〇二四年二月二十九日': '2024-02-29',
            '二零二一年六月十八日': '2021-06-18',
            '一九九七年七月十六日': '1997-07-16',
        }
        tf = f'def transform(s):\n    return {cn_map!r}.get(s, s)\n'
        errored, _, n_changed, timed_out = _probe_transform(tf, list(cn_map))
        self.assertEqual(errored, [])
        self.assertEqual(timed_out, [])
        self.assertEqual(n_changed, 3)

        plan = {
            'schema': {'d': {'doc_meaning': '日期', 'task_meaning': 'YYYY-MM-DD'}},
            'column_normalize': {'d': {'doc_format': '中文日期', 'target_format': 'YYYY-MM-DD'}},
        }
        in_rows = [{'record_id': str(i + 1), 'd': k} for i, k in enumerate(cn_map)]
        out_rows, stats = apply_column_normalize(plan, in_rows, ['record_id', 'd'], {'d': tf})
        self.assertEqual(stats['d']['failed'], 0)
        self.assertEqual([r['d'] for r in out_rows], ['2024-02-29', '2021-06-18', '1997-07-16'])

        import duckdb
        import pandas as pd

        task_dir = self.root / 'p14_08r_duck'
        db_p = task_dir / 'context/db/dates.db'
        db_p.parent.mkdir(parents=True)
        with sqlite3.connect(db_p) as con:
            con.execute('CREATE TABLE dates (record_id TEXT, d TEXT)')
            con.executemany('INSERT INTO dates VALUES (?, ?)', [(r['record_id'], r['d']) for r in out_rows])
            df_sqlite = pd.read_sql_query('SELECT * FROM dates', con)

        conn = duckdb.connect()
        conn.register('dates', df_sqlite)
        res = conn.execute("SELECT record_id, TRY_CAST(d AS DATE) AS dt FROM dates WHERE TRY_CAST(d AS DATE) >= DATE '2021-01-01' ORDER BY dt DESC").df()
        self.assertEqual([(r['record_id'], str(r['dt'])[:10]) for r in res.to_dict('records')], [('1', '2024-02-29'), ('2', '2021-06-18')])

        doc_p = self.root / 'cn_doc.md'
        doc_p.write_text('x', encoding='utf-8')
        dummy_m = type('M', (), {'model_name': 'm', 'system': 'openai', 'base_url': 'https://x', 'settings': {}})()
        with patch.dict(os.environ, {'KDD_DOC_CACHE_MODE': 'readwrite', 'KDD_DOC_CACHE_DIR': str(self.root / 'cache_08r'), 'MODEL_VERSION_LABEL': 'v1'}):
            cache = DocumentCache()
            ident = document_identity(doc_p, None, dummy_m, dummy_m, 'fanout_v2')
            payload = {
                'table_name': 'dates', 'columns': ['record_id', 'd'], 'rows': out_rows,
                'stats': {'n_sections': 1, 'n_failed_sections': 0, 'n_universe': 3},
                'normalize_stats': stats,
            }
            self.assertTrue(complete_document(payload))
            self.assertTrue(cache.store(ident, payload))
            self.assertEqual(cache.load(ident)['rows'], out_rows)

    def test_p15_01_relevance_conflict_not_skipped_and_solver_usage(self):
        tin, tlog, tdb = self._task_dirs('task_rel_conflict')
        (tlog / 'doc_extract').mkdir(parents=True)
        (tin / 'context/doc/keep_tbl.md').write_text('记录 1 数值100\n', encoding='utf-8')
        (tin / 'context/doc/true_skip.md').write_text('记录 2 数值200\n', encoding='utf-8')
        _write_sqlite_table(tdb / 'keep_tbl.db', 'keep_tbl', [('1', '100')])

        # Round-1 log vetoed BOTH docs, yet majority vote later kept keep_tbl & extracted it!
        (tlog / 'doc_relevance_allmsg.json').write_text(json.dumps([{
            'kind': 'response',
            'parts': [{'tool_name': 'final_result', 'args': json.dumps({'verdicts': [
                {'doc_name': 'keep_tbl', 'relevant': False, 'reason': 'round1 veto'},
                {'doc_name': 'true_skip', 'relevant': False, 'reason': 'round1 veto'},
            ]})}],
        }]), encoding='utf-8')
        (tlog / 'doc_extract/keep_tbl.provenance.json').write_text(json.dumps({
            'provenance_status': 'available',
            'provenance': {'1': {'1': '1'}},
        }), encoding='utf-8')
        (tlog / 'doc_extract/summary.json').write_text(json.dumps({
            'tables': [{'doc_name': 'keep_tbl.md', 'table_name': 'keep_tbl', 'n_total': 1, 'n_failed': 0, 'error': ''}],
        }), encoding='utf-8')

        pred_dir = self.root / 'preds/task_rel_conflict'
        pred_dir.mkdir(parents=True)
        (pred_dir / 'solver.py').write_text('res = run_sql("SELECT * FROM keep_tbl")\n', encoding='utf-8')

        out = diagnose_task_doc_extraction(
            tin, tlog, tdb,
            skipped_stems_override={'true_skip'},
            relevant_stems_override={'keep_tbl'},
            task_pred_dir=pred_dir,
        )
        by_stem = {d['doc_stem']: d for d in out['documents']}
        self.assertEqual(by_stem['keep_tbl']['status'], 'verified_complete')
        self.assertTrue(by_stem['keep_tbl']['evidence']['relevance_conflict'])
        self.assertEqual(by_stem['keep_tbl']['evidence']['final_vote'], 'relevant')
        self.assertTrue(by_stem['keep_tbl']['evidence']['used_in_solver_sql'])
        self.assertEqual(by_stem['true_skip']['status'], 'skipped_by_relevance')
        self.assertFalse(by_stem['true_skip']['evidence']['relevance_conflict'])

    def test_normalize_amounts_with_placeholders_and_units(self):
        import asyncio
        from unittest.mock import patch
        from doc_tools.fanout_struct import apply_column_normalize, generate_transforms, _validate_normalized_value

        spec = {'doc_meaning': '金额，单位百万元', 'task_meaning': '数值，单位百万元'}
        raw = ['1,200.50 百万元', '33百万元', 'NaN', '不适用', 'NA', 'NULL', '', '未明确']
        rows = [{'amount': value} for value in raw]
        plan = {'schema': {'amount': spec}, 'column_normalize': {'amount': {'target_format': '纯数值'}}}
        with patch('doc_tools.fanout_struct._gen_transform_for_col') as generate:
            self.assertEqual(asyncio.run(generate_transforms(plan, rows, ['amount'])), {})
            generate.assert_not_awaited()
        plan['column_normalize']['amount']['target_format'] = '换算为纯数值，单位元'
        self.assertEqual(apply_column_normalize(plan, rows, ['amount'], {})[0], rows)
        plan['column_normalize']['amount']['target_format'] = '纯数值'
        for transforms in ({}, {'amount': 'def transform(s): return s.replace(",", "")'}):
            result, stats = apply_column_normalize(plan, rows, ['amount'], transforms)
            self.assertEqual([row['amount'] for row in result], ['1200.50', '33', *raw[2:]])
            self.assertEqual(stats['amount']['skipped_null'], 6)
            self.assertEqual(stats['amount']['failed'], 0)
        self.assertEqual([row['amount'] for row in rows], raw)
        for target in ('数值，单位元', '数值，单位百万元，保留单位', '编号，单位百万元', '金额，单位百万元/人'):
            spec['task_meaning'] = target
            self.assertEqual(apply_column_normalize(plan, rows, ['amount'], {})[0], rows)
        self.assertEqual(_validate_normalized_value('approximately 1.5 million', '1500000'), 'numeric_qualifier_lost')
        self.assertEqual(_validate_normalized_value('超过500万元', '500'), 'numeric_qualifier_lost')
        self.assertEqual(_validate_normalized_value('12', ''), 'value_erased')
        mixed = [{'amount': value} for value in ('NaN', '1,000', '5,200')]
        spec['task_meaning'] = '金额，单位百万元'
        for transforms in ({}, {'amount': 'def transform(s): return str(int(s.replace(",", "")))'}):
            result, stats = apply_column_normalize(plan, mixed, ['amount'], transforms)
            self.assertEqual([row['amount'] for row in result], ['NaN', '1000', '5200'])
            self.assertEqual(stats['amount']['failed'], 0)

    def test_p15_02_and_p15_04_numeric_commas_and_datasource_runtime(self):
        import sys
        src_dir = Path(__file__).resolve().parents[1] / 'champion/src/data_agent_baseline'
        if str(src_dir) not in sys.path:
            sys.path.insert(0, str(src_dir))
        from doc_tools.fanout_struct import apply_column_normalize
        from tools_v2.datasource_runtime import build_datasource_state, run_sql

        plan = {
            'schema': {
                'shares': {'doc_meaning': '配售股数', 'task_meaning': '实际配售股份(股)'},
                'm2': {'doc_meaning': 'M2', 'task_meaning': '广义货币 M2, 数值, 单位 亿元 (100M CNY), 不带单位字符串'},
                'mixed_unit': {'doc_meaning': '数值', 'task_meaning': '数值, 单位 亿元'},
                'code_str': {'doc_meaning': '编号', 'task_meaning': '文本编号，保留前导零'},
                'keep_fmt': {'doc_meaning': '带千分位', 'task_meaning': '保留千分位格式'},
            },
        }
        rows = [
            {'record_id': '1', 'shares': '14,658,057', 'm2': '1,234,567.89', 'mixed_unit': '1.41 million', 'code_str': '001,234', 'keep_fmt': '9,999'},
            {'record_id': '2', 'shares': '2,000,000', 'm2': '-500,000', 'mixed_unit': '2,000', 'code_str': '005,678', 'keep_fmt': '1,000'},
        ]
        out_rows, stats = apply_column_normalize(
            plan, rows, ['record_id', 'shares', 'm2', 'mixed_unit', 'code_str', 'keep_fmt'], {},
        )
        self.assertIn('shares', stats)
        self.assertIn('m2', stats)
        self.assertNotIn('mixed_unit', stats)
        self.assertNotIn('code_str', stats)
        self.assertNotIn('keep_fmt', stats)
        self.assertEqual([r['shares'] for r in out_rows], ['14658057', '2000000'])
        self.assertEqual([r['m2'] for r in out_rows], ['1234567.89', '-500000'])
        self.assertEqual(out_rows[0]['mixed_unit'], '1.41 million')
        self.assertEqual(out_rows[0]['code_str'], '001,234')
        self.assertEqual(out_rows[0]['keep_fmt'], '9,999')

        import pandas as pd

        # Shared CSV/JSON/SQLite DuckDB consistency check (P15-04)
        tdir = self.root / 'p15_04_sources'
        sqlite_dir = self.root / 'p15_04_sqlite'
        (tdir / 'context').mkdir(parents=True)
        sqlite_dir.mkdir(parents=True)
        (tdir / 'context/items.csv').write_text('code,amt\n0012,10\n0034,25\n', encoding='utf-8')
        (tdir / 'context/extra.json').write_text(json.dumps({
            'table': 'extra',
            'records': [{'code': '0012', 'flag': ''}, {'code': '0034', 'flag': 'ok'}],
        }), encoding='utf-8')
        with sqlite3.connect(sqlite_dir / 'cleaned.db') as con:
            con.execute('CREATE TABLE cleaned (record_id TEXT, shares TEXT)')
            con.executemany('INSERT INTO cleaned VALUES (?, ?)', [(r['record_id'], r['shares']) for r in out_rows])
            cleaned_df = pd.read_sql_query('SELECT * FROM cleaned', con)

        state = build_datasource_state(tdir)
        state.conn.register('cleaned', cleaned_df)
        q1 = run_sql(state, 'SELECT code, amt FROM items ORDER BY amt DESC')
        q2 = run_sql(state, 'SELECT CAST(shares AS BIGINT) AS sh FROM cleaned ORDER BY sh DESC')
        q3 = run_sql(state, "SELECT COUNT(*) AS n_empty FROM extra WHERE flag = ''")
        self.assertEqual([(r['code'], int(r['amt'])) for r in q1.to_dict('records')], [('0034', 25), ('0012', 10)])
        self.assertEqual([int(r['sh']) for r in q2.to_dict('records')], [14658057, 2000000])
        self.assertEqual(int(q3.iloc[0]['n_empty']), 1)


if __name__ == '__main__':
    unittest.main()
