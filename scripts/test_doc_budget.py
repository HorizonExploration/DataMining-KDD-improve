"""No remote calls. Exercise the actual fan-out, SQL loader, budget and transport."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, AsyncMock

import httpx
from test_speed_features import Model, result
from doc_tools import doc_prepare as prep, fanout_struct as fan
from tools_v2 import model_http as http, general_tools, datasource_runtime
from tools_v2.quality_config import doc_budget_mode
from tools_v2.artifact_cache import complete_document


class BudgetTests(unittest.TestCase):
    def test_mode_and_no_budget(self):
        self.assertEqual(doc_budget_mode({}), 'solver')
        with self.assertRaises(ValueError):
            doc_budget_mode({'KDD_DOC_BUDGET': 'yes'})
        b = http.StageRequestBudget()
        b.protect_solvers(['x'], 80)
        self.assertIsNone(b.document_remaining('x'))
        b = http.StageRequestBudget(1)
        b.consume_or_raise()
        with self.assertRaises(http.BudgetExhaustedError):
            b.consume_or_raise()

    def test_concurrent_queued_solver_floors_and_strict_limit(self):
        ids = list('abcd')
        b = http.StageRequestBudget(99)
        b.protect_solvers(ids, 80)
        def charge(_):
            try:
                b.consume_or_raise(task_id='a', stage='doc_prepare', is_retry=True)
                return 1
            except http.ReserveReached:
                return 0
        with ThreadPoolExecutor(12) as pool:
            self.assertEqual(sum(pool.map(charge, range(115))), 66)
        self.assertEqual(b.http_retries, 66)
        for task in ids:
            for _ in range(8):
                b.consume_or_raise(stage='solver', task_id=task)
            with self.assertRaises(http.ReserveReached):
                b.consume_or_raise(stage='solver', task_id=task)
        self.assertEqual(b.total_http_attempts, 98)
        self.assertFalse(b.exhausted)

    def test_release_and_scopes(self):
        b = http.StageRequestBudget(99)
        b.protect_solvers(list('abcd'), 80)
        for _ in range(8):
            b.consume_or_raise(stage='doc_prepare', task_id='a')
        with http.optional_document():
            with http.optional_document(False):
                self.assertEqual(b.document_remaining('a'), 0)
            self.assertEqual(b.document_remaining('b'), 8)
        self.assertEqual(b.document_remaining('a'), 58)
        b.consume_or_raise(stage='solver', task_id='b')
        b.finish_task('b')
        self.assertEqual(b.document_remaining('a'), 65)
        b = http.StageRequestBudget(4000)
        b.protect_solvers(range(60), 80)
        self.assertEqual((b.solver_floor, b.optional_doc_limit), (14, None))

    def test_nonempty_missing_conversion_is_incomplete(self):
        payload = result().to_jsonable()
        payload['plan'] = {'column_normalize': {'value': {'target_format': 'n'}}}
        self.assertFalse(complete_document(payload))
        payload['rows'][0]['value'] = 'NULL'
        self.assertTrue(complete_document(payload))


class DocumentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.task = self.root / 'task_x'
        self.docs = self.task / 'context/doc'
        self.docs.mkdir(parents=True)
        (self.docs / 'records.md').write_text('Amount\n\n00023\n', encoding='utf8')
        self.log = self.root / 'log'
        self.kw = dict(task_dir=self.task, log_dir=self.log, model_nothink=Model())
        env = patch.dict(os.environ, KDD_DOC_CACHE_DIR=str(self.root / 'shared'),
                         KDD_DOC_CACHE_MODE='readwrite', MODEL_VERSION_LABEL='offline',
                         KDD_DOC_BUDGET='solver')
        env.start()
        self.addCleanup(env.stop)
        general_tools.set_log_task_id(self.task.name)
        self.b = http.configure_stage_budget(99)
        self.b.protect_solvers([self.task.name, 'b', 'c', 'd'], 80)
        self.addCleanup(http.reset_stage_budget)

    async def asyncSetUp(self):
        general_tools.set_log_task_id(self.task.name)
        self.assertEqual(http._current_task_id(), self.task.name)
        fan.set_models(model_nothink=Model())

    def charge(self, n):
        for _ in range(n):
            self.b.consume_or_raise(task_id=self.task.name, stage='doc_prepare')

    def other_source(self):
        (self.docs.parent / 'other.csv').write_text('k\n42\n')

    def check_lines(self, outcome):
        self.assertTrue(outcome.source_lines)
        hint = prep.render_solver_hint(outcome)
        self.assertIn(outcome.source_lines, hint)
        self.assertNotIn('read_file', hint)
        state = datasource_runtime.build_datasource_state(self.task)
        try:
            rows = state.conn.execute(f'SELECT document, line_no, source_text FROM {outcome.source_lines} '
                                      'WHERE line_no=3').fetchall()
            self.assertEqual(rows, [('records.md', 3, '00023')])
        finally:
            state.conn.close()

    async def test_unreadable_sibling_does_not_remove_source_evidence(self):
        invalid = self.docs / 'invalid.md'
        invalid.write_bytes(bytes([255]))
        name = prep._publish_lines(self.docs.parent, [invalid, self.docs / 'records.md'])
        self.check_lines(prep.DocPrepareResult(task_id=self.task.name, source_lines=name))

    async def test_unaffordable_plan_no_partial_workers(self):
        self.other_source()
        self.charge(57)
        async def plan(*a, **kw):
            self.charge(1)
            return {'record_universe':['r'], 'sections':[{}] * 10}
        with patch.object(fan, 'run_planner', side_effect=plan), patch.object(fan, 'run_section_worker') as work:
            outcome = await prep.prepare_doc_tables_async(**self.kw)
        work.assert_not_called()
        self.assertEqual(self.b.total_http_attempts, 58)
        self.assertEqual(outcome.tables[0].error, 'budget_deferred')
        self.assertFalse((self.docs.parent / 'db/records.db').exists())
        self.check_lines(outcome)

    async def test_doc_only_and_cache_before_limit(self):
        self.charge(8)
        with patch.object(prep, 'structurize_doc', return_value=result()) as structure:
            first = await prep.prepare_doc_tables_async(**self.kw)
            self.other_source()
            second = await prep.prepare_doc_tables_async(**self.kw)
        self.assertEqual(first.n_tables, 1)
        self.assertTrue(second.tables[0].cache_hit)
        structure.assert_awaited_once()
        folder = self.log / 'doc_extract'
        key = (folder / 'records.cache_key').read_text()
        self.assertIsNotNone(prep._load_cached(folder,'records',key))
        payload = result().to_jsonable()
        payload['rows'][0]['value'] = 'tampered'
        (folder / 'records.result.json').write_text(json.dumps(payload))
        self.assertIsNone(prep._load_cached(folder,'records',key))

    async def test_solver_mode_keeps_marginal_document_and_order(self):
        self.other_source()
        (self.docs / 'z.md').write_text('x')
        self.charge(8)
        seen = []
        async def extract(**kw):
            seen.append(kw['table_name'])
            self.assertEqual(self.b.document_remaining(self.task.name), 58)
            item = result()
            item.table_name = kw['table_name']
            return item
        with patch.dict(os.environ, KDD_DOC_BUDGET='solver'), \
             patch.object(prep, 'structurize_doc', side_effect=extract):
            out = await prep.prepare_doc_tables_async(**self.kw)
        self.assertEqual(seen, ['records', 'z'])
        self.assertEqual(out.n_tables, 2)
        self.assertFalse(out.source_lines)

    async def test_order_and_wrapped_exception(self):
        self.other_source()
        (self.docs / 'z.md').write_text('x')
        async def blocked(**kw):
            try:
                raise http.ReserveReached()
            except http.ReserveReached as exc:
                raise RuntimeError("sdk error") from exc
        with patch.object(prep,'structurize_doc',side_effect=blocked):
            out = await prep.prepare_doc_tables_async(**self.kw)
        self.assertEqual([t.doc_name for t in out.tables], ['records.md','z.md'])
        self.assertTrue(all(t.error == 'budget_deferred' for t in out.tables))
        self.check_lines(out)

    async def test_core_preserved_optional_skipped_and_not_cached(self):
        self.other_source()
        self.charge(7)
        plan = {'record_universe':['r'], 'sections':[{}],
                'column_normalize':{'value':{'target_format':'n'}, 'other':{'target_format':'n'}}}
        wide = (['record_id','value','other'], [{'record_id':'r','value':'00023','other':'1%'}], {})
        with patch.object(fan, 'run_planner', return_value=plan), \
             patch.object(fan, 'run_section_worker', return_value=([], [])), \
             patch.object(fan, 'assemble_wide', return_value=wide), \
             patch.object(fan, 'generate_transforms') as transform:
            out = await prep.prepare_doc_tables_async(**self.kw)
        transform.assert_not_called()
        self.assertTrue(out.tables[0].normalization_deferred)
        self.assertIn('核对原值格式与单位', prep.render_solver_hint(out))
        self.check_lines(out)
        with sqlite3.connect(self.docs.parent / 'db/records.db') as db:
            self.assertEqual(db.execute('SELECT value, other FROM records').fetchone(), ('00023','1%'))
        folder = self.log / 'doc_extract'
        self.assertFalse((folder / 'records.cache_key').exists())
        self.assertFalse(complete_document(json.loads((folder / 'records.result.json').read_text())))
        (folder / 'records.cache_key').write_text('stale')
        self.assertIsNone(prep._load_cached(folder, 'records', 'stale'))

    async def test_refusal_after_worker_started_cancels_siblings(self):
        running = asyncio.Event()
        stopped = asyncio.Event()
        async def worker(text, plan, section, universe, trace):
            if section['id'] == 1:
                await running.wait()
                raise http.ReserveReached()
            running.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()
        plan = {'record_universe':['r'], 'sections':[{'id':1},{'id':2}]}
        with patch.object(fan, 'run_planner', return_value=plan), \
             patch.object(fan, 'run_section_worker', side_effect=worker):
            out = await asyncio.wait_for(prep.prepare_doc_tables_async(**self.kw), timeout=2)
        self.assertTrue(stopped.is_set())
        self.assertFalse(out.db_path)
        self.check_lines(out)

    async def test_first_optimum_and_retry(self):
        async def run(mode, probes):
            agent = SimpleNamespace(run=AsyncMock(return_value=SimpleNamespace(
                output='def transform(s):\n    return s', all_messages=lambda: [])))
            with patch.dict(os.environ, KDD_DOC_BUDGET=mode), patch.object(fan, 'Agent', return_value=agent), \
                 patch.object(fan, '_probe_transform', side_effect=probes):
                code = await fan._gen_transform_for_col('x','text','',['01'], max_rounds=len(probes))
            return code, agent.run.await_count
        optimal = ([], ['01'], 0, [])
        error = ([('01','error')], [], 0, [])
        timeout = ([], [], 0, ['01'])
        before, old = await run('off', [optimal]*3)
        after, new = await run('solver', [optimal]*3)
        self.assertTrue(before)
        self.assertEqual(before, after)
        self.assertGreater(old, new)
        self.assertEqual(new, 1)
        self.assertEqual((await run('solver',[timeout,error,optimal,optimal]))[1], 3)

    async def test_429_cannot_spend_reserved_slot(self):
        self.charge(7)
        sent = []
        def handler(request):
            sent.append(request)
            return httpx.Response(429)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            client = http.limit_http_client(client)
            with patch.object(http, '_retry_delay',return_value=0), patch.object(http,'_record_request'), \
                 http.optional_document(), http.model_stage('doc_prepare'):
                with self.assertRaises(http.ReserveReached):
                    await client.get('https://offline.invalid/')
        self.assertEqual((len(sent), self.b.total_http_attempts, self.b.http_retries), (1,8,0))


if __name__ == '__main__':
    unittest.main()
