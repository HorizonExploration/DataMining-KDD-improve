"""Offline tests for local conversion, optional windows and verified CSV coverage."""
import os
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from test_speed_features import Model
from agents_v2 import doc_relevance_agent as relevance
from doc_tools import doc_prepare as prep, fanout_struct as fan
from tools_v2 import model_http, general_tools, datasource_runtime
from tools_v2.artifact_cache import document_identity
from tools_v2.quality_config import DOC_DEFAULTS, document_settings


def rules(target='去掉百分号，保留数值，缺失为空'):
    return {'schema': {'rate': {'task_meaning': '百分比数值'}}, 'column_normalize': {
        'rate': {'doc_format': '带百分号，缺失时标记为 NaN', 'target_format': target}}}


class Adaptive(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.task = Path(tmp.name) / 'task_x'
        self.doc = self.task / 'context/doc/records.md'
        self.doc.parent.mkdir(parents=True)
        self.doc.write_text('records\n00019\n')
        env = patch.dict(os.environ, **DOC_DEFAULTS, KDD_DOC_CACHE_MODE='off',
                         KDD_COLUMN_FIDELITY='off', KDD_SOURCE_RECOVERY='off')
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(model_http.reset_stage_budget)

    async def asyncSetUp(self):
        fan.set_models(model_nothink=Model())
        general_tools.set_log_task_id(self.task.name)
        self.budget = model_http.configure_stage_budget(99)
        self.budget.protect_solvers([self.task.name, 'b', 'c', 'd'], 80)

    def test_modes_and_cache_identity(self):
        def key():
            return document_identity(self.doc, None, Model(), None, 'test')
        before = key()
        for name, default in DOC_DEFAULTS.items():
            with self.assertRaises(ValueError):
                document_settings({name:'invalid'})
            with patch.dict(os.environ, {name:'off' if default != 'off' else 'apply'}):
                self.assertNotEqual(key(), before)

    async def test_percent_no_request(self):
        values = ['+5.010%', 'NaN', '-0.00%', 'NULL', '', '0%']
        rows = [dict(rate=v) for v in values]
        with patch.object(fan, 'generate_transforms') as remote:
            out, stats, deferred = await fan.normalize_document(rules(), rows, ['rate'], [])
        remote.assert_not_called()
        self.assertFalse(deferred)
        self.assertEqual([r['rate'] for r in out], ['+5.010','NaN','-0.00','NULL','','0'])
        self.assertEqual([r['rate'] for r in rows], values)
        self.assertEqual(stats['rate']['preserved_nan'], 1)
        self.assertEqual(stats['rate']['failed'], 0)
        self.assertEqual(self.budget.total_http_attempts, 0)

    def test_ambiguous_columns_use_original_path(self):
        clean = [dict(rate='1%')]
        for target in ('除以100', '不要去掉百分号', '去掉百分号后换算成小数', '去掉百分号，四舍五入',
                       '去掉百分号 50% -> 0.5','去除百分号后保留两位小数','保留百分号','数值','去除百分号后转为小数','去掉百分号后截断至2位','去掉百分号，缺失填0','去掉百分号后缩小100倍','do not strip percent sign'):
            self.assertFalse(fan.local_percent_columns(rules(target), clean, ['rate']), target)
        for bad in ['1.2', 'NA', '1,2%', '--', '1%/2%', '3‰', '1e2%']:
            rows = [dict(rate=f'{i}%') for i in range(330)] + [dict(rate=bad)]
            self.assertFalse(fan.local_percent_columns(rules(), rows, ['rate']), bad)
        plan = rules()
        plan['schema']['rate']['task_meaning'] = 'identifier'
        self.assertFalse(fan.local_percent_columns(plan, clean, ['rate']))
        with patch.dict(os.environ, KDD_LOCAL_PERCENT='off'):
            self.assertFalse(fan.local_percent_columns(rules(), clean, ['rate']))

    async def test_no_budget_still_runs_local_only(self):
        for i in range(8):
            self.budget.consume_or_raise(stage='doc_prepare', task_id=self.task.name)
        plan = rules()
        plan['column_normalize']['unit'] = {'target_format':'number'}
        rows = [dict(rate='9%', unit='10 kg')]
        with patch.object(fan,'generate_transforms') as remote:
            out, stats, deferred = await fan.normalize_document(plan, rows, ['rate','unit'], [])
        remote.assert_not_called()
        self.assertTrue(deferred)
        self.assertEqual(out, [dict(rate='9', unit='10 kg')])
        self.assertEqual(set(stats), {'rate'})

    async def test_explicit_marker_never_retried_as_error(self):
        plan = rules('换算为比例，缺失为空')
        rows = [dict(rate='NaN'),dict(rate='20%')]
        fn = "def transform(s):\n    return '' if s=='NaN' else '0.2'"
        with patch.object(fan,'_gen_transform_for_col',return_value=fn) as gen:
            out, stats, _ = await fan.normalize_document(plan, rows, ['rate'], [])
        self.assertEqual(gen.await_args.args[3], ['20%'])
        self.assertEqual([r['rate'] for r in out], ['NaN','0.2'])
        self.assertEqual(stats['rate']['failed'], 0)
        self.assertEqual(fan._validate_normalized_value('NA',''), 'value_erased')
        self.assertEqual(fan._validate_normalized_value('001','1'), 'identifier_changed')
        with patch.object(fan,'_gen_transform_for_col') as gen:
            out, stats, _ = await fan.normalize_document(plan, rows[:1], ['rate'], [])
            gen.assert_not_called()
            self.assertEqual(stats['rate']['method'], 'missing_only')

    async def test_missing_marker_does_not_override_identifier(self):
        plan = rules()
        plan['schema']['rate']['task_meaning'] = '唯一标识符'
        with patch.object(fan,'_gen_transform_for_col', return_value=None) as gen:
            out, stats, _ = await fan.normalize_document(plan,[dict(rate='NaN')],['rate'],[])
        self.assertEqual(gen.await_args.args[3], ['NaN'])
        self.assertFalse(stats)
        self.assertEqual(out,[dict(rate='NaN')])

    async def test_sql_missing_preserves_source_and_cache(self):
        raw = [dict(record_id='01',rate='NaN'),dict(record_id='02',rate='-5.0%')]
        plan = rules()
        rows, stats, _ = await fan.normalize_document(plan,raw,['record_id','rate'],[])
        extracted = fan.StructResult(table_name='records', primary_key=['record_id'],
            columns=['record_id','rate'],rows=rows,n_universe=2,n_sections=1,n_failed_sections=0,
            plan=plan,normalize_stats=stats)
        log = self.task/'log'
        with patch.object(prep,'structurize_doc',return_value=extracted) as remote:
            for n in range(2):
                out = await prep.prepare_doc_tables_async(task_dir=self.task, log_dir=log, model_nothink=Model())
                self.assertEqual(out.tables[0].projected_missing, {'rate':1})
                self.assertEqual(out.tables[0].cache_hit, bool(n))
            remote.assert_awaited_once()
        self.assertEqual(rows[0]['rate'],'NaN')
        saved = json.loads((log/'doc_extract/records.result.json').read_bytes())
        self.assertEqual(saved['rows'][0]['rate'],'NaN')
        report = json.loads((log/'doc_extract/records.profile.json').read_bytes())
        self.assertTrue(report['projection']['ok'])
        self.assertEqual(report['fields']['rate']['nulls'],1)
        with sqlite3.connect(self.task/'context/db/records.db') as db:
            self.assertEqual(db.execute('SELECT COUNT(*),COUNT(rate),AVG(rate) FROM records').fetchone(),(2,1,-5.0))
        unchanged, hits = fan.percent.sql_projection(rules('去掉百分号，保留NaN'),rows,stats)
        self.assertFalse(hits)
        self.assertEqual(unchanged,rows)

    def test_explicit_and_ambiguous_null_contracts(self):
        source = '带百分号，部分为 NaN'
        self.assertTrue(fan.percent.preserve_nan(dict(doc_format=source, target_format='NaN 转为空值')))
        for target in ('保留 NaN','NaN 保持为 NaN','NaN 不转 NULL','不为空','缺失填0'):
            self.assertFalse(fan.percent.preserve_nan(dict(doc_format=source,target_format=target)))

    async def test_remaining_nan_gets_bounded_solver_hint(self):
        raw = [dict(record_id='01',rate='NaN'),dict(record_id='02',rate='-5.0%')]
        plan = rules('去掉百分号，保留 NaN')
        rows, stats, _ = await fan.normalize_document(plan,raw,['record_id','rate'],[])
        extracted = fan.StructResult(table_name='records', primary_key=['record_id'],
            columns=['record_id','rate'],rows=rows,n_universe=2,n_sections=1,n_failed_sections=0,
            plan=plan,normalize_stats=stats)
        with patch.object(prep,'structurize_doc',return_value=extracted):
            out = await prep.prepare_doc_tables_async(task_dir=self.task, log_dir=self.task/'log', model_nothink=Model())
        self.assertFalse(out.tables[0].projected_missing)
        self.assertIn('DECIMAL', prep.render_solver_hint(out))
        self.assertEqual(rows[0]['rate'],'NaN')

    async def test_window_preserves_lines_and_retries_full_once(self):
        doc = fan.number_doc_lines('\n'.join(f'Original line {i:02d} with text' for i in range(1,31)))
        section = dict(id=1, start_line=9, end_line=11, start_marker='Original line 09',
                       end_marker='Original line 11', columns=['record_id','rate'])
        plan = dict(rules(), record_universe=['r'])
        self.assertIsNone(fan.section_window(doc, dict(section, end_marker='not found')))
        self.assertIsNone(fan.section_window(doc, dict(section, start_marker='Original line')))
        text = '| __src_line | record_id | rate |\n|---|---|---|\n| {} | r | 20% |'
        trace = []
        with patch.dict(os.environ, KDD_DOC_WINDOW='apply'), patch.object(
                fan, '_chat', side_effect=[(text.format(24),'stop'),(text.format(10),'stop')]) as chat:
            _, _, rows, fails = await fan.run_section_worker(doc,plan,section,{'r'},trace)
        self.assertFalse(fails)
        self.assertEqual(rows[0][0],'10')
        self.assertEqual([v['windowed'] for v in trace], [True, False])
        self.assertNotIn('Original line 30',chat.await_args_list[0].args[2])
        self.assertIn('Original line 30',chat.await_args_list[1].args[2])

    async def test_coverage_requires_consensus_and_queryable_source(self):
        folder = self.task/'context/csv'
        folder.mkdir()
        (folder/'actual.csv').write_text('name,rate\nx,0.5\n')
        vote = relevance.CoverageOut(complete_csv='actual.csv', required_columns=['rate','name'],
            verdicts=[dict(doc_name='records',reason='same measure',relevant=True)])
        catalog = relevance.csv_catalog(self.task/'context')
        self.assertIsNone(relevance.confirmed_coverage(catalog,[vote]*4,5))
        self.assertIsNone(relevance.confirmed_coverage(catalog,[vote]*4+[relevance.CoverageOut()],5))
        self.assertIsNone(relevance.confirmed_coverage({'actual.csv':['rate']},[vote]*5,5))
        mock = SimpleNamespace(run=AsyncMock(return_value=SimpleNamespace(output=vote)))
        with patch.dict(os.environ, KDD_DOC_DEMAND='apply'), patch.object(
                relevance,'build_doc_relevance_agent',return_value=mock), patch.object(prep,'structurize_doc') as remote:
            rel = await relevance.run_doc_relevance_async(task_dir=self.task, model=Model(), question='list rates')
            self.assertTrue(rel.coverage)
            self.assertEqual(mock.run.await_count, 5)
            out = await prep.prepare_doc_tables_async(task_dir=self.task, log_dir=self.task/'log',
                model_nothink=Model(), relevant_stems=set(rel.relevant_docs), csv_coverage=rel.coverage)
        remote.assert_not_called()
        self.assertTrue(out.source_lines)
        self.assertIn('actual.csv',prep.render_solver_hint(out))
        state = datasource_runtime.build_datasource_state(self.task)
        try:
            self.assertEqual(state.conn.execute(
                f'SELECT source_text FROM {out.source_lines} WHERE line_no=2').fetchall(), [('00019',)])
        finally:
            state.conn.close()


if __name__ == '__main__':
    unittest.main()
