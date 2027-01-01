"""Offline production path, transport, budget and scoring integration tests."""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
import httpx
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RequestUsage

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'champion/src/data_agent_baseline'))

from tools_v2.explore_tool import _state_cache
from tools_v2.run_state import write_completion
import zz_agent_v2
from tools_v2.run_solver_tool import build_run_solver_tool


@dataclass
class _DummyModel:
    model_name: str = 'offline-sim-model'
    base_url: str = 'https://offline.sim/v1'
    system: str = 'openai'
    settings: dict = field(default_factory=lambda: {'temperature': 0})


class _FakeAgent:
    def __init__(self, handler):
        self._handler = handler
        self._root_capability = SimpleNamespace(capabilities=[])

    async def run(self, user_input, *, instructions='', deps=None, message_history=None, usage_limits=None):
        history = list(message_history or [])
        out_text = await self._handler(
            user_input=user_input,
            instructions=instructions,
            message_history=history,
            usage_limits=usage_limits,
        )
        new_msg = ModelResponse(
            parts=[TextPart(content=str(out_text))],
            usage=RequestUsage(input_tokens=10, output_tokens=5),
            model_name='offline-sim-model',
        )
        all_msgs = history + [new_msg]
        return SimpleNamespace(output=out_text, all_messages=lambda: all_msgs)


def _rewrite_solver_query(task_dir: Path, custom_body: str) -> None:
    sp = task_dir / 'workdir/solver.py'
    txt = sp.read_text(encoding='utf-8')
    marker = 'result = None  # TODO: 替换为上面示例形式的真实查询'
    assert marker in txt, f'marker missing in {sp}'
    sp.write_text(txt.replace(marker, custom_body), encoding='utf-8')
    progress = zz_agent_v2.build_solver_agent.call_args.kwargs['progress']
    result = build_run_solver_tool(task_dir, progress=progress)()
    assert '[run_solver] OK' in result, result


class ProductionMatrixE2ETests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        _state_cache.clear()

    def _make_base_task(self, tid: str, question: str, *, with_doc: bool = False, with_video: bool = False) -> Path:
        in_dir = self.root / 'input' / tid
        (in_dir / 'context').mkdir(parents=True)
        (in_dir / 'context/entities.csv').write_text(
            'entity_id,full_name,short_name,trading_abbr,nationality\n'
            'E01,Alpha Capital,Alpha,ALPH,USA\n'
            'E02,Beta Holdings,Beta,BETA,CHN\n'
            'E03,Gamma Partners,Gamma,GAMM,\n'
            'E04,Delta Group,Delta,DELT,JPN\n',
            encoding='utf-8',
        )
        (in_dir / 'context/metrics.csv').write_text(
            'entity_id,amt\n'
            'E01,100\n'
            'E02,100\n'
            'E03,80\n'
            'E04,50\n',
            encoding='utf-8',
        )
        (in_dir / 'context/knowledge.md').write_text('entity_id 为实体主键。', encoding='utf-8')
        if with_doc:
            (in_dir / 'context/doc').mkdir()
            (in_dir / 'context/doc/unrelated.md').write_text('Unrelated text')
            (in_dir / 'context/doc/perf.md').write_text(
                'Fund A: 近10年累计回报率 缺失。\n'
                'Fund B: 近5年累计回报率 15.0% (核准值)。\n',
                encoding='utf-8',
            )
        if with_video:
            (in_dir / 'context/video').mkdir()
            (in_dir / 'context/video/briefing.mp4').write_bytes(b'fake-mp4')
        (in_dir / 'task.json').write_text(json.dumps({'task_id': tid, 'question': question}, ensure_ascii=False), encoding='utf-8')
        return in_dir

    async def _run_prod_task(
        self,
        *,
        tid: str,
        question: str,
        quality_features: str,
        handler_factory,
        extra_env: dict[str, str] | None = None,
    ) -> dict:
        in_base = self.root / 'input'
        out_base = self.root / f'out_{tid}_{quality_features.replace(",", "_") or "B0"}'
        temp_base = self.root / f'temp_{tid}_{quality_features.replace(",", "_") or "B0"}'
        logs_base = temp_base / 'logs'
        out_base.mkdir(parents=True, exist_ok=True)
        temp_base.mkdir(parents=True, exist_ok=True)
        logs_base.mkdir(parents=True, exist_ok=True)

        if not (in_base / tid).exists():
            self._make_base_task(tid, question)
        captured_instructions: list[str] = []
        captured_limits: list[int | None] = []
        fake_agent = _FakeAgent(handler_factory(temp_base / tid, captured_instructions, captured_limits))

        async def _fake_table_rel(**kwargs):
            return SimpleNamespace(all_tables=[], relevant_tables=[], skipped_tables=[], skipped_describe_keys=set())

        env_patch = {
            'KDD_QUALITY_FEATURES': quality_features,
            'KDD_DOC_CACHE_MODE': 'off',
            'KDD_RUN_IDENTITY': 'prod_e2e_id',
        }
        if extra_env:
            env_patch.update(extra_env)
        with (
            patch.dict(os.environ, env_patch),
            patch.object(zz_agent_v2.general_tools, 'build_model', return_value=TestModel()),
            patch.object(zz_agent_v2.general_tools, 'build_model_nothink', return_value=TestModel()),
            patch.object(zz_agent_v2, 'build_solver_agent', return_value=fake_agent),
            patch.object(zz_agent_v2, 'run_table_relevance_async', _fake_table_rel),
        ):
            stats = await zz_agent_v2.process_one_task(
                Path(tid),
                semaphore=asyncio.Semaphore(1),
                input_base_dir=in_base,
                output_base_dir=out_base,
                temp_dir=temp_base,
                logs_base_dir=logs_base,
            )
            if stats and stats.get('success'):
                commit_info = stats.get('commit_result') or {}
                write_completion(
                    out_base / tid,
                    'prod_e2e_id',
                    validation_summary=commit_info.get('validation_summary'),
                    validation_sha256=commit_info.get('validation_sha256'),
                )

        return {
            'stats': stats,
            'out_dir': out_base / tid,
            'temp_dir': temp_base / tid,
            'log_dir': logs_base / tid,
            'instructions': captured_instructions,
            'limits': captured_limits,
        }

    async def test_low_budget_still_reaches_solver_with_raw_evidence(self):
        from doc_tools import doc_prepare as prep
        from tools_v2 import model_http
        from unittest.mock import AsyncMock
        tid, question = 't_budget', '列出实体代号'
        folder = self._make_base_task(tid,question)/'context/doc'
        folder.mkdir()
        (folder/'readings.md').write_text('Additional reference\n00017\n')
        budget = model_http.configure_stage_budget(99)
        self.addCleanup(model_http.reset_stage_budget)
        budget.protect_solvers([tid,'queued_a','queued_b','queued_c'],80)
        for _ in range(65):
            budget.consume_or_raise(stage='doc_prepare', task_id=tid)
        def handler(directory, instructions, limits):
            async def run(**kw):
                instructions.append(kw['user_input'])
                for _ in range(8):
                    budget.consume_or_raise(stage='solver',task_id=tid)
                _rewrite_solver_query(directory, 'result = run_sql("SELECT entity_id FROM entities")')
                return 'done'
            return run
        relevance = SimpleNamespace(all_doc_stems=['readings'],relevant_docs=['readings'],skipped_docs=[])
        with patch.object(prep,'structurize_doc') as expensive, patch.object(
                zz_agent_v2,'run_doc_relevance_async',AsyncMock(return_value=relevance)):
            result = await self._run_prod_task(tid=tid, question=question, quality_features='lite',
                                               handler_factory=handler)
        expensive.assert_not_called()
        self.assertTrue(result['stats']['success'])
        self.assertIn('doc_lines_',result['instructions'][0])
        self.assertEqual(budget.total_http_attempts,73)
        self.assertEqual(budget.document_remaining(tid),1)
        self.assertFalse(budget.exhausted)

    async def test_doc_profile_reaches_solver_without_rewriting_data(self):
        from doc_tools import doc_prepare as prep
        from unittest.mock import AsyncMock
        extracted = prep.StructResult(
            table_name='readings', primary_key=['record_id'],
            columns=['record_id','load_raw','load_final'], n_sections=1, n_universe=2,
            rows=[dict(record_id='01',load_raw='987.654321',load_final=''),
                  dict(record_id='02',load_raw='2',load_final='3')])

        def handler(directory, instructions, limits):
            async def run(**kw):
                instructions.append(kw['user_input'])
                _rewrite_solver_query(directory, 'result = run_sql("SELECT record_id, load_final FROM readings ORDER BY record_id")')
                return 'done'
            return run

        for mode in (None, 'audit', 'off'):
            tid, question = f't_profile_{mode}', '列出修正列及记录号'
            folder = self._make_base_task(tid, question)/'context/doc'
            folder.mkdir()
            (folder/'readings.md').write_text('Readings by record.')
            relevance = SimpleNamespace(all_doc_stems=['readings'], relevant_docs=['readings'], skipped_docs=[])
            with patch.dict(os.environ), patch.object(prep, 'structurize_doc', AsyncMock(return_value=extracted)), \
                 patch.object(zz_agent_v2, 'run_doc_relevance_async', AsyncMock(return_value=relevance)):
                os.environ.pop('KDD_DOC_PROFILE', None)
                result = await self._run_prod_task(tid=tid, question=question, quality_features='lite',
                    handler_factory=handler, extra_env={'KDD_DOC_PROFILE':mode} if mode else {})
            self.assertTrue(result['stats']['success'])
            self.assertEqual(len(result['instructions']), 1)
            prompt = result['instructions'][0]
            self.assertEqual('核查原文与统计分母' in prompt, mode is None)
            self.assertNotIn('987.654321', prompt)
            report = result['log_dir']/'doc_extract/readings.profile.json'
            self.assertEqual(report.exists(), mode != 'off')
            if mode != 'off':
                self.assertEqual(json.loads(report.read_bytes())['mode'], mode or 'apply')
            with (result['out_dir']/'prediction.csv').open(encoding='utf-8-sig') as fh:
                import csv
                self.assertEqual(list(csv.reader(fh))[1:], [['01',''],['02','3']])

    async def test_p17_evidence_gate(self):
        def handler(directory, instructions, limits):
            async def solve(**kw):
                instructions.append(kw['user_input'])
                _rewrite_solver_query(directory, 'result = run_sql("SELECT entity_id FROM entities")')
                return 'done'
            return solve

        from tools_v2.query_evidence import mine_evidence
        for mode, declared, expected in [(None, True, 'p14'), ('p17', True, 'p17'),
                                         ('p17', False, 'p14'), ('p14', True, 'p14')]:
            tid = f't_scope_{mode}_{declared}'
            question = '请统计状态包含检验完成的工单'
            context = self._make_base_task(tid, question) / 'context'
            (context / 'tickets.csv').write_text('status\n检验完成\n检验完成待复审\n')
            (context / 'knowledge.md').write_text(
                '| tickets | status | 状态（' + ('' if declared else '不要求') + '精确匹配） |')
            with patch.dict(os.environ), patch('tools_v2.query_evidence.mine_evidence', wraps=mine_evidence) as mine:
                os.environ.pop('KDD_SOLVER_PROMPT', None)
                result = await self._run_prod_task(
                    tid=tid, question=question, quality_features='lite', handler_factory=handler,
                    extra_env={'KDD_SOLVER_PROMPT': mode} if mode else None)
                self.assertEqual(mine.call_count, int(mode == 'p17'))
            stats = result['stats']
            self.assertTrue(stats['success'])
            self.assertEqual(stats['effective_solver_prompt'], expected)
            self.assertEqual(stats['query_evidence_kinds'], ['label_prefix'] if expected == 'p17' else [])
            self.assertEqual(len(result['instructions']), 1)
            self.assertEqual('只读数据核查' in result['instructions'][0], expected == 'p17')

    async def test_solver_serialized_ecnu_tools(self):
        requests = []

        async def capture(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, json={
                'id': 'offline', 'object': 'chat.completion', 'created': 1,
                'model': requests[-1]['model'],
                'choices': [{'index': 0, 'finish_reason': 'stop',
                             'message': {'role': 'assistant', 'content': 'done'}}],
            })

        tools = zz_agent_v2.general_tools
        with patch.dict(os.environ, MODEL_API_PROFILE='openai'):
            self.assertIsNone(tools._model_profile('offline', 'https://other.example/v1'))
        with (
            patch.dict(os.environ, MODEL_API_URL='https://chat.ecnu.edu.cn/open/api/v1',
                       MODEL_API_URLS='', MODEL_API_PROFILE='openai', MODEL_API_KEY='offline',
                       MODEL_NAME='ecnu-plus', MODEL_VIDEO_NAME='ecnu-max',
                       INPUT_DIR=str(self.root / 'input'), MODEL_SOLVER_THINKING='disabled'),
            patch.object(tools, '_register_self_hosted_model_price'),
        ):
            self.addCleanup(tools.set_log_task_id, tools._current_task_id.get())
            for mode, video in [('task', False), ('task', True), ('roles', False), ('roles', True)]:
                os.environ['KDD_MODEL_ROUTING'] = mode
                tid = f'task_offline_{mode}_{video}'
                directory = self._make_base_task(tid, 'List entities', with_video=video)
                (directory / 'workdir').mkdir()
                tools.set_log_task_id(tid)
                async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
                    with patch.object(tools, '_build_http_client', return_value=client):
                        agent = zz_agent_v2.build_solver_agent(directory, model=tools.build_model())
                        deps = zz_agent_v2.create_default_deps(zz_agent_v2.build_workdir_local_backend(directory))
                        await agent.run('offline', deps=deps)
        self.assertEqual([body['model'] for body in requests],
                         ['ecnu-plus', 'ecnu-max', 'ecnu-max', 'ecnu-max'])
        for body in requests:
            functions = {item['function']['name']: item['function'] for item in body['tools']}
            self.assertTrue({'search_conversation_history', 'run_solver', 'explore_data',
                             'read_solver', 'edit_solver', 'compact_conversation'} <= functions.keys())
            self.assertEqual([name for name, spec in functions.items() if spec.get('strict')], [])
            self.assertEqual(body['tool_choice'], 'auto')

    async def test_strict_schema_rejection_stops_attempts(self):
        def factory(directory, instructions, limits):
            async def reject(**kwargs):
                limits.append(kwargs['usage_limits'].request_limit)
                raise ModelHTTPError(400, 'offline', {
                    'message': 'Cannot use strict tool with non-strict tool in the same request',
                })
            return reject

        result = await self._run_prod_task(tid='schema_error', question='List entities',
                                           quality_features='', handler_factory=factory)
        self.assertEqual(len(result['limits']), 1)
        self.assertFalse(result['stats']['success'])
        self.assertEqual(result['stats']['stop_reason'], 'incompatible_tool_schema')
        self.assertFalse((result['out_dir'] / 'prediction.csv').exists())
        self.assertFalse((result['out_dir'] / 'completion.json').exists())

    async def test_t3_multi_attempt_cumulative_budget_and_cost_accounting(self):
        # Attempt 1 exits normally WITHOUT prediction.csv (1 req), Attempt 2 writes prediction.csv (1 req) -> [80, 79], requests=2
        def h_miss_then_ok(task_dir, ilog, llog):
            call_n = 0

            async def _h(**kw):
                nonlocal call_n
                call_n += 1
                llog.append(getattr(kw.get('usage_limits'), 'request_limit', None))
                if call_n == 1:
                    return 'no_pred_attempt1'
                _rewrite_solver_query(task_dir, 'result = run_sql("SELECT COUNT(*) AS cnt FROM metrics WHERE amt >= 80")')
                return 'done_attempt2'
            return _h

        r_t3 = await self._run_prod_task(
            tid='t_t3a', question='How many entities have amt >= 80?',
            quality_features='lite', handler_factory=h_miss_then_ok,
        )
        self.assertEqual(r_t3['limits'], [80, 79])
        self.assertTrue(r_t3['stats']['success'])
        self.assertEqual(r_t3['stats']['requests'], 2)
        self.assertEqual(r_t3['stats']['solver_requests'], 2)

        # Budget exhaustion stops Attempt 2 when KDD_SOLVER_REQUEST_LIMIT=1
        def h_always_miss(task_dir, ilog, llog):
            async def _h(**kw):
                llog.append(getattr(kw.get('usage_limits'), 'request_limit', None))
                return 'missed'
            return _h

        r_t3_cap = await self._run_prod_task(
            tid='t_t3b', question='How many entities have amt >= 80?',
            quality_features='', handler_factory=h_always_miss,
            extra_env={'KDD_SOLVER_REQUEST_LIMIT': '1'},
        )
        self.assertEqual(r_t3_cap['limits'], [1])
        self.assertEqual(r_t3_cap['stats']['requests'], 1)
        self.assertEqual(r_t3_cap['stats']['budget_stop_reason'], 'task_request_budget_exhausted')

    async def test_c3_wall_clock_covers_preprocessing_and_stops_solver(self):
        tid = 't_c3_wall'
        in_t = self._make_base_task(tid, 'How many entities exist?', with_doc=True)
        out_base = self.root / 'out_c3'
        temp_base = self.root / 'temp_c3'
        logs_base = temp_base / 'logs'
        out_base.mkdir(); temp_base.mkdir(); logs_base.mkdir()

        solver_calls = []

        class _NeverRunAgent:
            def __init__(self):
                self._root_capability = SimpleNamespace(capabilities=[])

            async def run(self, *args, **kwargs):
                solver_calls.append(args)
                return SimpleNamespace(output='unexpected', all_messages=lambda: [])

        async def _slow_doc_rel(**kwargs):
            await asyncio.sleep(0.25)
            return SimpleNamespace(all_doc_stems=[], relevant_docs=[], skipped_docs=[])

        with (
            patch.dict(os.environ, {'KDD_QUALITY_FEATURES': '', 'KDD_TASK_WALL_SECONDS': '0.05'}),
            patch.object(zz_agent_v2.general_tools, 'build_model', return_value=TestModel()),
            patch.object(zz_agent_v2.general_tools, 'build_model_nothink', return_value=TestModel()),
            patch.object(zz_agent_v2, 'build_solver_agent', return_value=_NeverRunAgent()),
            patch.object(zz_agent_v2, 'run_doc_relevance_async', _slow_doc_rel),
        ):
            stats = await zz_agent_v2.process_one_task(
                Path(tid),
                semaphore=asyncio.Semaphore(1),
                input_base_dir=self.root / 'input',
                output_base_dir=out_base,
                temp_dir=temp_base,
                logs_base_dir=logs_base,
            )
        self.assertIsNotNone(stats)
        self.assertEqual(stats['budget_stop_reason'], 'wall_clock_exhausted')
        self.assertEqual(solver_calls, [])
        self.assertFalse((out_base / tid / 'prediction.csv').exists())

    async def test_p10_end_to_end_solve_validate_commit_derive_and_dual_eval(self):
        """Full mocked offline pipeline: process_one_task -> receipt -> refine derivation -> dual evaluate_run_dir."""
        sys.path.insert(0, str(ROOT / 'scripts'))
        import evaluate_run
        import refine_predictions
        from tools_v2.artifact_cache import digest_json

        tid = 'task_10'  # real public60 id so evaluate_run_dir accepts it against synthetic gold bench
        in_dir = self.root / 'p10_input'
        t_in = in_dir / tid
        (t_in / 'context/csv').mkdir(parents=True)
        (t_in / 'context/csv/bs.csv').write_text('end_date,total_assets\n2024-12-31,100.0\n', encoding='utf-8')
        q = '请列出报告期和总资产'
        (t_in / 'task.json').write_text(json.dumps({'task_id': tid, 'question': q}), encoding='utf-8')

        run_dir = self.root / 'p10_run'
        out_base = run_dir / 'predictions'
        temp_base = run_dir / 'temp'
        logs_base = temp_base / 'logs'
        out_base.mkdir(parents=True)
        logs_base.mkdir(parents=True)

        fp = refine_predictions.input_fingerprint(t_in)
        ident = {'schema': 1, 'inputs': {tid: fp}, 'configuration': {'KDD_QUALITY_FEATURES': 'lite'}}
        ident_sha = digest_json(ident)
        (run_dir / 'run_manifest.json').write_text(
            json.dumps({'identity': ident, 'identity_sha256': ident_sha, 'tasks': [tid]}),
            encoding='utf-8',
        )

        agent_calls = []

        class _FakeAgent:
            def __init__(self):
                self._root_capability = SimpleNamespace(capabilities=[])

            async def run(self, user_input, *, instructions='', deps=None, usage_limits=None, message_history=None):
                agent_calls.append(1)
                _rewrite_solver_query(temp_base / tid, 'result = run_sql("SELECT end_date, total_assets FROM bs")')
                return SimpleNamespace(output='done', all_messages=lambda: [])

        async def _fake_trel(**kwargs):
            return SimpleNamespace(
                all_tables=['bs'], relevant_tables=['bs'], skipped_tables=[],
                skipped_describe_keys=[], votes={},
            )

        with (
            patch.dict(os.environ, {
                'KDD_QUALITY_FEATURES': 'lite',
                'KDD_REPAIR_LIMIT': '0',
                'KDD_RUN_IDENTITY': ident_sha,
            }),
            patch.object(zz_agent_v2.general_tools, 'build_model', return_value=TestModel()) as reasoning,
            patch.object(zz_agent_v2.general_tools, 'build_model_nothink', return_value=TestModel()) as execution,
            patch.object(zz_agent_v2, 'build_solver_agent', return_value=_FakeAgent()) as solver,
            patch.object(zz_agent_v2, 'run_doc_relevance_async', wraps=zz_agent_v2.run_doc_relevance_async) as docs,
            patch.object(zz_agent_v2, 'prepare_doc_tables_async', wraps=zz_agent_v2.prepare_doc_tables_async) as prep,
            patch.object(zz_agent_v2, 'run_table_relevance_async', side_effect=_fake_trel) as tables,
        ):
            stats = await zz_agent_v2.process_one_task(
                Path(tid),
                semaphore=asyncio.Semaphore(1),
                input_base_dir=in_dir,
                output_base_dir=out_base,
                temp_dir=temp_base,
                logs_base_dir=logs_base,
            )
        # Check the model objects handed to each stage by process_one_task.
        self.assertIs(solver.call_args.kwargs['model'], reasoning.return_value)
        self.assertIs(docs.await_args.kwargs['model'], execution.return_value)
        self.assertIs(tables.await_args.kwargs['model'], execution.return_value)
        self.assertIs(prep.await_args.kwargs['model_nothink'], execution.return_value)
        self.assertIs(prep.await_args.kwargs['model_think'], reasoning.return_value)
        self.assertIsNotNone(stats)
        commit_res = stats.get('commit_result') or {}
        self.assertTrue(stats.get('success'))
        self.assertTrue(commit_res.get('receipt_eligible'))
        from tools_v2.run_state import write_completion
        self.assertTrue(write_completion(
            out_base / tid,
            ident_sha,
            validation_summary=commit_res.get('validation_summary'),
            validation_sha256=commit_res.get('validation_sha256'),
        ))
        (run_dir / 'exit-code.txt').write_text('0\n', encoding='utf-8')
        raw_pred = out_base / tid / 'prediction.csv'
        self.assertTrue(raw_pred.is_file())
        self.assertTrue((out_base / tid / 'completion.json').is_file())
        raw_bytes_before = raw_pred.read_bytes()
        self.assertEqual(len(agent_calls), 1)

        # Derive offline without triggering any new model requests
        derived_dir = self.root / 'p10_derived'
        replay_info = refine_predictions.generate(
            [run_dir], derived_dir, ['dates', 'evidence', 'projection'], 3,
            root=ROOT, tasks_override=[tid], input_root=in_dir,
        )
        self.assertEqual(len(agent_calls), 1)  # strictly 0 extra model requests
        self.assertEqual(raw_pred.read_bytes(), raw_bytes_before)  # raw untouched
        self.assertTrue(replay_info['tasks'][tid]['changed'])
        self.assertEqual(replay_info['tasks'][tid]['changes'], ['dates'])
        derived_csv = (derived_dir / 'predictions' / tid / 'prediction.csv').read_text(encoding='utf-8')
        self.assertIn('2024-12-31 00:00:00', derived_csv)

        # Dual evaluation against synthetic gold benchmark directory
        bench = self.root / 'p10_bench'
        (bench / 'output' / tid).mkdir(parents=True)
        (bench / 'output' / tid / 'gold.csv').write_text('end_date,total_assets\n2024-12-31 00:00:00,100.0\n', encoding='utf-8')
        (bench / 'evaluation/configs').mkdir(parents=True)
        (bench / 'evaluation/configs' / f'{tid}.json').write_text(
            json.dumps({
                'schema_version': '1.0',
                'task_id': tid,
                'order_sensitive': False,
                'columns': [
                    {'gold_index': 0, 'gold_name': 'end_date', 'type': 'datetime'},
                    {'gold_index': 1, 'gold_name': 'total_assets', 'type': 'number', 'comparison': {'mode': 'decimal_places', 'digits': 2}},
                ],
            }),
            encoding='utf-8',
        )
        raw_eval = evaluate_run.evaluate_run_dir(run_dir, tasks=[tid], root=ROOT, bench_dir=bench)
        der_eval = evaluate_run.evaluate_run_dir(derived_dir, tasks=[tid], root=ROOT, bench_dir=bench)
        self.assertTrue(raw_eval['snapshot_verified'])
        self.assertTrue(der_eval['snapshot_verified'])
        self.assertGreater(der_eval['course_score_100'], raw_eval['course_score_100'])
        self.assertAlmostEqual(der_eval['course_score_100'], 100.0, places=4)
        self.assertEqual(der_eval['official_task_accuracy'], 1.0)

    async def test_p14_07_output_boundary_sql_and_video_direct_exits(self):
        from tools_v2.run_solver_tool import _inspect_prediction
        tid = 'task_boundary'
        in_dir = self.root / 'b_in'
        t_in = in_dir / tid
        (t_in / 'context').mkdir(parents=True)
        (t_in / 'context/records.csv').write_text(
            'seq_id,ts,entity_id,secu_abbr,chi_name,val,tag\n'
            '1,2021-12-01,00123,Alpha,AlphaCo,100,NA\n'
            '2,2021-01-05,00123,Alpha,AlphaCo,100,\n'
            '3,2021-06-09,00456,Beta,BetaCo,250,OK\n'
            '4,2021-08-12,00789,Gamma,GammaCo,250,OK\n',
            encoding='utf-8',
        )
        (t_in / 'context/knowledge.md').write_text('entity_id retains leading zeros; tag can be literal NA.', encoding='utf-8')
        (t_in / 'task.json').write_text(json.dumps({
            'task_id': tid,
            'question': 'Return code and name ordered by archive seq_id, keeping leading zeros and literal NA.',
        }), encoding='utf-8')

        # A. SQL exit preserves hidden-key sort (seq_id != ts order), code+name side-by-side, duplicates, leading zeros, literal NA, single-row multi-extremum, empty set
        temp_base = self.root / 'b_temp'
        out_base = self.root / 'b_out'
        logs_base = self.root / 'b_logs'
        logs_base.mkdir(parents=True)

        async def _sql_boundary_handler(**kwargs):
            work = temp_base / tid
            sp = work / 'workdir/solver.py'
            txt = sp.read_text(encoding='utf-8')
            txt = txt.replace(
                'result = None  # TODO: 替换为上面示例形式的真实查询',
                'result = run_sql("""SELECT seq_id, ts, entity_id, secu_abbr, val, tag FROM df_records ORDER BY seq_id ASC""")',
            )
            txt = txt.replace(
                'pred_df = result  # TODO: 替换为最终结果 DataFrame',
                "pred_df = result[['entity_id', 'secu_abbr', 'tag']]",
            )
            sp.write_text(txt, encoding='utf-8')
            progress = zz_agent_v2.build_solver_agent.call_args.kwargs['progress']
            self.assertIn('[run_solver] OK', build_run_solver_tool(work, progress=progress)())
            # Also verify tied extrema, single-row multi-extremum, and empty-set SQL shapes directly on DuckDB
            from tools_v2.datasource_runtime import build_datasource_state, run_sql
            st = build_datasource_state(work)
            ext = run_sql(st, 'SELECT MAX(val) AS mx, MIN(val) AS mn FROM df_records')
            self.assertEqual((len(ext), len(ext.columns)), (1, 2))
            self.assertEqual((int(ext['mx'][0]), int(ext['mn'][0])), (250, 100))
            ties = run_sql(st, 'SELECT entity_id FROM df_records WHERE val = (SELECT MAX(val) FROM df_records) ORDER BY seq_id')
            self.assertEqual(list(ties['entity_id']), ['00456', '00789'])
            empty = run_sql(st, 'SELECT entity_id FROM df_records WHERE val > 999')
            self.assertEqual((len(empty), len(empty.columns)), (0, 1))
            return 'ok'

        async def _no_doc(*a, **k):
            return SimpleNamespace(all_doc_stems=[], relevant_docs=[], skipped_docs=[])

        async def _no_trel(*a, **k):
            return SimpleNamespace(all_tables=[], relevant_tables=[], skipped_tables=[], skipped_describe_keys=[])

        class _BndAgent:
            def __init__(self, fn):
                self._fn = fn
                self._root_capability = SimpleNamespace(capabilities=[])
            async def run(self, user_input, *, instructions='', deps=None, message_history=None, usage_limits=None):
                out = await self._fn(instructions=instructions)
                m = ModelResponse(parts=[TextPart(content=out)], usage=RequestUsage(input_tokens=1, output_tokens=1), model_name='m')
                return SimpleNamespace(output=out, all_messages=lambda: [m])

        with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': 'lite', 'KDD_REPAIR_LIMIT': '0', 'KDD_SOLVER_PROMPT': 'p14', 'KDD_JOIN_DIAGNOSTICS': '1'}), \
             patch.object(zz_agent_v2.general_tools, 'build_model', return_value=_DummyModel()), \
             patch.object(zz_agent_v2.general_tools, 'build_model_nothink', return_value=_DummyModel()), \
             patch.object(zz_agent_v2, 'build_solver_agent', return_value=_BndAgent(_sql_boundary_handler)), \
             patch.object(zz_agent_v2, 'run_doc_relevance_async', _no_doc), \
             patch.object(zz_agent_v2, 'run_table_relevance_async', _no_trel):
            st_sql = await zz_agent_v2.process_one_task(
                Path(tid), semaphore=asyncio.Semaphore(1),
                input_base_dir=in_dir, output_base_dir=out_base, temp_dir=temp_base, logs_base_dir=logs_base,
            )
        self.assertTrue(st_sql['commit_result']['receipt_eligible'])
        self.assertEqual(st_sql['commit_result']['source_kind'], 'sql_solver')
        self.assertEqual(set(st_sql['solver_evidence']), {'selection', 'context', 'data', 'video'})
        self.assertTrue(all(len(value) == 64 for value in st_sql['solver_evidence'].values()))
        pred_lines = (out_base / tid / 'prediction.csv').read_text(encoding='utf-8').splitlines()
        self.assertEqual(pred_lines, [
            'entity_id,secu_abbr,tag',
            '00123,Alpha,NA',
            '00123,Alpha,',
            '00456,Beta,OK',
            '00789,Gamma,OK',
        ])
        insp = _inspect_prediction(out_base / tid / 'prediction.csv', 5, task_dir=temp_base / tid)
        self.assertIn('literal_NA=1', insp)

        # B. Video direct-write exit (ADOPT) preserves leading zeros & explicit columns cleanly
        vid_tid = 'task_vid_direct'
        (in_dir / vid_tid / 'context/video').mkdir(parents=True)
        (in_dir / vid_tid / 'context/video/briefing.mp4').write_bytes(b'fake')
        (in_dir / vid_tid / 'task.json').write_text(json.dumps({'task_id': vid_tid, 'question': 'Return entity_id and name.'}), encoding='utf-8')
        v_temp, v_out, v_logs = self.root / 'bv_temp', self.root / 'bv_out', self.root / 'bv_logs'
        v_logs.mkdir(parents=True)

        async def _vid_adopt(*a, **k):
            return SimpleNamespace(
                has_video=True, error='', decision='ADOPT', has_displayed_answer=True,
                confidence=0.98, claimed_values=[['00123', 'Alpha']], normalized_values=[['00123', 'Alpha']],
                target_columns=['entity_id', 'secu_abbr'], source_frames=['slide1'], distractor_notes='',
            )

        async def _vid_direct_handler(**kwargs):
            (v_temp / vid_tid / 'workdir/prediction.csv').write_text('entity_id,secu_abbr\n00123,Alpha\n', encoding='utf-8')
            return 'done'

        with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': 'lite', 'KDD_REPAIR_LIMIT': '0', 'KDD_SOLVER_PROMPT': 'p14', 'KDD_JOIN_DIAGNOSTICS': '0'}), \
             patch.object(zz_agent_v2.general_tools, 'build_model', return_value=_DummyModel()), \
             patch.object(zz_agent_v2.general_tools, 'build_model_nothink', return_value=_DummyModel()), \
             patch.object(zz_agent_v2, 'video_parts_for_task', return_value=['frame0']), \
             patch.object(zz_agent_v2, 'run_video_result_voted', _vid_adopt), \
             patch.object(zz_agent_v2, 'build_solver_agent', return_value=_BndAgent(_vid_direct_handler)), \
             patch.object(zz_agent_v2, 'run_doc_relevance_async', _no_doc), \
             patch.object(zz_agent_v2, 'run_table_relevance_async', _no_trel):
            st_vid = await zz_agent_v2.process_one_task(
                Path(vid_tid), semaphore=asyncio.Semaphore(1),
                input_base_dir=in_dir, output_base_dir=v_out, temp_dir=v_temp, logs_base_dir=v_logs,
            )
        self.assertTrue(st_vid['commit_result']['receipt_eligible'])
        self.assertEqual(st_vid['commit_result']['source_kind'], 'video_direct_write')
        self.assertEqual((v_out / vid_tid / 'prediction.csv').read_text(encoding='utf-8'), 'entity_id,secu_abbr\n00123,Alpha\n')


if __name__ == '__main__':
    unittest.main()
