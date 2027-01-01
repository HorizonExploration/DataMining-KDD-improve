"""P20: production hooks against local fixtures. Never call a model."""
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'champion/src/data_agent_baseline'))
from doc_tools import doc_prepare as prep, fanout_struct as fs
from data_quality.evidence import project
from tools_v2.datasource_runtime import build_datasource_state, run_sql


def normalize(values, task='numeric', doc='', mode='apply', transform=None):
    plan = dict(schema={'v': dict(task_meaning=task, doc_meaning=doc)},
                column_normalize={'v': dict(target_format=task)} if transform else {})
    rows = [dict(v=x) for x in values]
    with patch.dict(os.environ, KDD_COLUMN_FIDELITY=mode):
        out, stats = fs.apply_column_normalize(plan, rows, ['v'], {'v': transform} if transform else {})
    assert [r['v'] for r in rows] == values
    return [r['v'] for r in out], stats.get('v', {}).get('fidelity', {})


class Format(unittest.TestCase):
    def test_modes(self):
        v = ['1,2', '3,4', '', 'NULL', '1,2']
        for mode in ('off', 'audit', 'apply'):
            values, log = normalize(v, mode=mode)
            self.assertEqual(values, ['1.2', '3.4', '', 'NULL', '1.2'] if mode == 'apply' else v)
            if mode != 'off':
                self.assertEqual(log['proposed'], 3)
                self.assertEqual(log['applied'], 3 if mode == 'apply' else 0)

    def test_explicit_grouping(self):
        v = ['1,234', '2,345']
        for mode in ('off', 'audit', 'apply'):
            self.assertEqual(normalize(v, '数值，去千分位', '整数，千分位逗号', mode)[0], ['1234','2345'])
        self.assertEqual(normalize(v)[0], v)

    def test_identifiers_percent_and_precision(self):
        for spec in ['identifier code', 'numeric 字符串', '金额单位亿元', 'numeric %', '比例', '按原文保留']:
            self.assertEqual(normalize(['0,5'], spec)[0], ['0,5'])
        for v in [['0001'], ['NA','1,2'], ['1,2','3.4']]:
            self.assertEqual(normalize(v)[0], v)
        self.assertEqual(normalize(['2024-03'], 'date')[0], ['2024-03'])
        self.assertEqual(normalize(['二〇二四年三月八日'], '原文日期')[0], ['二〇二四年三月八日'])

    def test_calendar_and_invalid(self):
        self.assertEqual(normalize(['12/04/2024', '28/04/2024'], 'date')[0], ['2024-04-12','2024-04-28'])
        self.assertEqual(normalize(['二〇二四年三月八日'], 'date')[0], ['2024-03-08'])
        self.assertEqual(normalize(['二〇二四年三月八日'], 'YYYY-MM-DD')[0], ['2024-03-08'])
        for v in [['12/04/2024'], ['29/02/2023'], ['01/31/2024','31/01/2024']]:
            self.assertEqual(normalize(v, 'date')[0], v)

    def test_inference_checks_existing_transform(self):
        code = "def transform(s):\n    return '2024-04-03' if s == '04/03/2024' else '2024-03-24'"
        v = ['04/03/2024','24/03/2024']
        self.assertEqual(normalize(v, 'date', transform=code)[0][0], '2024-03-04')
        self.assertEqual(normalize(v[:1], 'date', 'MM/DD/YYYY', transform=code)[0][0], '2024-04-03')


class Evidence(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.task = self.base/'input'
        self.doc = self.task/'context/doc/metrics.md'
        self.doc.parent.mkdir(parents=True)
        self.doc.write_text('记录 14，电量为 12.5 千瓦时。\n记录 21，电量为 18.6 千瓦时。\n')
        self.res = fs.StructResult(table_name='metrics', primary_key=['record_id'], columns=[
            'record_id','power_raw','power_final'], n_universe=2, n_sections=1,
            rows=[dict(record_id='14', power_raw='12.5', power_final=''),
                  dict(record_id='21', power_raw='18.6', power_final='18.9')],
            plan=dict(schema={'power_raw':dict(task_meaning='电量原始值，数值，单位千瓦时'),
                              'power_final':dict(task_meaning='电量最终值，数值，单位千瓦时；无修正时与原值一致')}),
            col_to_section={'power_raw':'1','power_final':'1'}, provenance={'14':{'1':'1'}, '21':{'1':'2'}},
            doc_sha256=hashlib.sha256(self.doc.read_bytes()).hexdigest())
        env = patch.dict(os.environ, KDD_COLUMN_FIDELITY='off', KDD_SOURCE_RECOVERY='off',
                         KDD_DOC_CACHE_MODE='readwrite', KDD_DOC_CACHE_DIR=str(self.base/'cache'))
        env.start()
        self.addCleanup(env.stop)

    def test_independent_copies(self):
        copy, report = project(self.res, self.doc, 'apply')
        self.assertEqual(report['applied'], 1)
        self.assertEqual([r['power_final'] for r in copy.rows], ['12.5','18.9'])
        self.assertEqual(self.res.rows[0]['power_final'], '')

    def test_reject_incomplete_or_mismatched(self):
        for change in (dict(n_failed_sections=1), dict(n_universe=3), dict(doc_sha256='x'),
                       dict(columns=self.res.columns+['power']), dict(col_to_section={}),
                       dict(provenance={'14':{'1':'2'}}), dict(provenance={}),
                       dict(provenance={'14':{'1':'1'}, '21':{'1':'1'}}), dict(plan={})):
            x = replace(self.res, **change)
            self.assertEqual(project(x,self.doc,'apply')[1]['applied'], 0)

    def test_wrong_field_status_or_unit(self):
        for line in ['记录 14，计划讨论电量为12.5千瓦时。','记录 14，热量为12.5千瓦时。',
                     '记录 14，电量为12.5兆瓦时。','记录 14，电量为12.5千瓦时，后撤回。',
                     '记录 14，电量为12.5千瓦时。该数值已更正。','记录 314，电量为12.5千瓦时。']:
            self.doc.write_text(line)
            x = replace(self.res, doc_sha256=hashlib.sha256(self.doc.read_bytes()).hexdigest())
            self.assertEqual(project(x,self.doc,'apply')[1]['applied'], 0, line)

    def test_partial_recovery_abstains(self):
        x = replace(self.res, rows=[self.res.rows[0], dict(self.res.rows[1], power_final='', power_raw='99.9')])
        data, audit = project(x, self.doc, 'apply')
        self.assertIs(data, x)
        self.assertEqual(audit['counts']['supported'], 1)
        self.assertEqual(audit['blocked_columns'], ['power_final'])
        self.assertEqual(audit['applied'], 0)

    def test_identity(self):
        def identity():
            return prep._cache_identity(self.doc, None, object(), None)
        a = identity()
        with patch.dict(os.environ, KDD_SOURCE_RECOVERY='apply'):
            self.assertEqual(a, identity())
        with patch.dict(os.environ, KDD_COLUMN_FIDELITY='apply'):
            self.assertNotEqual(a, identity())

    async def test_fresh_shared_local_and_database(self):
        mock = AsyncMock(return_value=self.res)
        for i, (mode, source) in enumerate([('apply','fresh'),('audit','shared'),('off','local')]):
            log = self.base/('first' if not i else 'second')
            with patch.object(prep, 'structurize_doc', mock), patch.dict(os.environ, KDD_SOURCE_RECOVERY=mode):
                result = await prep.prepare_doc_tables_async(task_dir=self.task, log_dir=log, model_nothink=object())
            self.assertEqual(result.tables[0].cache_source, source)
            saved = json.loads((log/'doc_extract/metrics.result.json').read_bytes())
            self.assertEqual(saved['rows'][0]['power_final'], '')
            self.assertEqual(result.tables[0].column_names, ['record_id', 'power_final'])
            state = build_datasource_state(self.task)
            try:
                for table in ('metrics','df_metrics'):
                    self.assertEqual(run_sql(state, 'select power_final from '+table+' order by record_id')
                                     .iloc[:,0].tolist(), ['12.5' if mode == 'apply' else '', '18.9'])
            finally:
                state.conn.close()
        mock.assert_awaited_once()


if __name__ == '__main__':
    unittest.main()
