"""No model calls. Test projection integrity, metadata and the real document cache paths."""
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'champion/src/data_agent_baseline'))
import test_data_quality as fixtures
from doc_tools import doc_prepare as prep
from data_quality.doc_profile import paired, profile, prioritized, ks_distance
from tools_v2.runtime_config import resolve_runtime_env
from tools_v2.run_state import run_identity


class Audit(unittest.TestCase):
    def test_distribution(self):
        self.assertEqual(ks_distance([0, 0, 1], [1, 1, 0]), 0.333333)
        self.assertEqual(ks_distance([1, 2], [2, 1]), 0)
        self.assertEqual(ks_distance([0, 0], [1, 1]), 1)
        self.assertIsNone(ks_distance([], [1]))

    def test_raw_groups_not_imputation(self):
        vals = ['1,5', '2,5', '3,5', '4,5', '', 'NULL', None]
        rows = [dict(a=v, b='revised' if i < 2 else '') for i,v in enumerate(vals)]
        r = paired(rows,'a','b')
        self.assertEqual((r['paired'],r['gaps'],r['ks'],r['direction']), (2,2,1,'higher'))
        self.assertIsNone(paired(rows,'a','b',True)['ks'])
        rows[0]['a'] = 'USD'
        self.assertIsNone(paired(rows,'a','b')['ks'])

    def test_compact_identifier_and_literal_null(self):
        from data_quality.doc_profile import key_like
        key = key_like({}, 'visitid_raw','visitid_final')
        self.assertTrue(key)
        self.assertTrue(key_like({'schema':{'n_raw':{'doc_meaning':'记录ID'}}},'n_raw','n_final'))
        self.assertFalse(key_like({},'measure_raw','measure_final'))
        rows = [{'n':'1','v':'NULL'}, {'n':'2','v':'2'}]
        self.assertEqual(paired(rows,'n','v',key)['literal_nulls'],1)
        self.assertIsNone(paired(rows,'n','v',key)['ks'])
        self.assertEqual(paired(rows,'n','v')['max_share_change'],0.5)

    def test_ambiguity(self):
        r = paired([{'a':'1,234','b':''},{'a':'2,456','b':'5'}],'a','b')
        self.assertEqual(r['status'], 'ambiguous')
        self.assertIsNone(r['ks'])

    def test_identity(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root/'data').mkdir()
            (root/'data/public_reference_tasks.json').write_text('{"task_ids":[]}')
            modes = set()
            for value in ('off','audit','apply'):
                env = resolve_runtime_env(root, {'KDD_DOC_PROFILE':value})
                self.assertEqual(env['KDD_DOC_PROFILE'],value)
                with patch.dict(os.environ, KDD_DOC_PROFILE=value, ASR_BACKEND='mock'):
                    identity = run_identity(ROOT)
                    self.assertEqual(identity['configuration']['KDD_DOC_PROFILE'], value)
                    modes.add(json.dumps(identity,sort_keys=True))
            self.assertEqual(len(modes),3)
            with self.assertRaises(ValueError):
                resolve_runtime_env(root, {'KDD_DOC_PROFILE':'true'})


class Integration(unittest.IsolatedAsyncioTestCase):
    setUp = fixtures.Evidence.setUp

    async def test_cache_and_solver(self):
        mock = AsyncMock(return_value=self.res)
        hints = []
        for i,(mode,source) in enumerate([('off','fresh'),('audit','shared'),('apply','local')]):
            log = self.base / ('one' if not i else 'two')
            with patch.object(prep,'structurize_doc',mock), patch.dict(os.environ,KDD_DOC_PROFILE=mode):
                out = await prep.prepare_doc_tables_async(task_dir=self.task,log_dir=log,model_nothink=object())
            self.assertEqual(out.tables[0].cache_source,source)
            hints.append(prep.render_solver_hint(out))
            f = log/'doc_extract/metrics.profile.json'
            self.assertEqual(f.exists(), mode!='off')
            if f.exists():
                p = json.loads(f.read_bytes())
                self.assertEqual(p['mode'],mode)
                self.assertTrue(p['projection']['ok'])
                self.assertNotIn('12.5',f.read_text())
            with sqlite3.connect(out.db_path/'metrics.db') as db:
                self.assertEqual(db.execute('select * from metrics order by record_id').fetchall(),
                                 [('14',''),('21','18.9')])
        self.assertEqual(hints[0], hints[1])
        self.assertNotIn('核查原文与统计分母',hints[0])
        self.assertIn('核查原文与统计分母',hints[-1])
        self.assertNotIn('12.5',hints[-1])
        mock.assert_awaited_once()

    async def test_profile_failure_leaves_table_usable(self):
        log = self.base/'unavailable'
        save = prep._save_json

        def partial_write(payload, path):
            if path.name.endswith('.profile.json'):
                raise OSError('profile sink unavailable')
            save(payload, path)

        with patch.object(prep, 'structurize_doc', AsyncMock(return_value=self.res)), \
             patch.object(prep, '_save_json', partial_write), patch.dict(os.environ, KDD_DOC_PROFILE='apply'):
            out = await prep.prepare_doc_tables_async(task_dir=self.task, log_dir=log, model_nothink=object())
        summary = json.loads((log/'doc_extract/summary.json').read_bytes())
        self.assertEqual(summary['tables'][0]['doc_profile'], 'unavailable')
        self.assertEqual(out.n_tables,1)
        self.assertNotIn('核查原文与统计分母',prep.render_solver_hint(out))
        with sqlite3.connect(out.db_path/'metrics.db') as db:
            self.assertEqual(db.execute('select count(*) from metrics').fetchone()[0],2)

    def test_projection_multiset_and_schema(self):
        db_path = self.base/'metrics.db'
        self.res.rows.append(dict(self.res.rows[0]))
        prep._write_struct_to_db(self.res, db_path)
        def audit():
            return profile(self.res,['power_raw'],db_path)
        first = audit()
        self.assertTrue(first['projection']['ok'])
        self.assertEqual(first['primary_key']['repeats'],1)
        self.assertEqual(len(prioritized([first]*4)),2)
        self.assertIn('声明键',prioritized([first])[0])
        with sqlite3.connect(db_path) as db:
            db.execute("update metrics set power_final='bad' where rowid=3")
        drift = audit()
        self.assertEqual((drift['projection']['extra'],drift['projection']['missing']),(1,1))
        self.assertIn('写入核对失败',prioritized([drift])[0])
        with sqlite3.connect(db_path) as db:
            db.execute('alter table metrics rename column power_final to other')
        self.assertFalse(audit()['projection']['schema_ok'])

    def test_existing_main_and_untrusted_names(self):
        path = self.base/'metrics.db'
        self.res.columns.append('power')
        prep._write_struct_to_db(self.res,path)
        p = profile(self.res,['power_raw'],path)
        self.assertTrue(p['pairs'][0]['has_main'])
        self.assertFalse(prioritized([p]))
        p['pairs'][0]['has_main'] = False
        p['table'] = 'bad\nname'
        self.assertFalse(prioritized([p]))


if __name__ == '__main__':
    unittest.main()
