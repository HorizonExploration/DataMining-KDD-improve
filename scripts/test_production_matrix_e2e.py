"""Real production-chain offline integration matrix for B0..B5 (R1, R2, R3, R6)."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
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

import doc_tools.doc_prepare as doc_prepare
from doc_tools.fanout_struct import StructResult
from agents_v2.video_result_agent import VideoResultResult, build_video_evidence_bundle
from tools_v2 import output_validate
from tools_v2.artifact_cache import file_digest
from tools_v2.explore_tool import _state_cache
from tools_v2.run_state import write_completion
import zz_agent_v2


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


def _run_solver_subproc(task_dir: Path) -> None:
    env = dict(os.environ)
    env['PYTHONPATH'] = str(ROOT / 'champion/src/data_agent_baseline') + os.pathsep + env.get('PYTHONPATH', '')
    subprocess.run([sys.executable, str(task_dir / 'workdir/solver.py')], cwd=str(task_dir), env=env, check=True, capture_output=True)


def _write_solver_custom(task_dir: Path, custom_body: str) -> None:
    sp = task_dir / 'workdir/solver.py'
    txt = sp.read_text(encoding='utf-8')
    marker = 'result = None  # TODO: 替换为上面示例形式的真实查询'
    assert marker in txt, f'marker missing in {sp}'
    sp.write_text(txt.replace(marker, custom_body), encoding='utf-8')
    _run_solver_subproc(task_dir)


def _rewrite_solver_query(task_dir: Path, new_query_body: str) -> None:
    _write_solver_custom(task_dir, new_query_body)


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
        repair_limit: str = '0',
        handler_factory,
        with_doc: bool = False,
        with_video: bool = False,
        doc_result_override: StructResult | None = None,
        video_result_override: VideoResultResult | None = None,
        extra_env: dict[str, str] | None = None,
        with_tx: bool = False,
    ) -> dict:
        in_base = self.root / 'input'
        out_base = self.root / f'out_{tid}_{quality_features.replace(",", "_") or "B0"}'
        temp_base = self.root / f'temp_{tid}_{quality_features.replace(",", "_") or "B0"}'
        logs_base = temp_base / 'logs'
        out_base.mkdir(parents=True, exist_ok=True)
        temp_base.mkdir(parents=True, exist_ok=True)
        logs_base.mkdir(parents=True, exist_ok=True)

        if not (in_base / tid).exists():
            in_t = self._make_base_task(tid, question, with_doc=with_doc, with_video=with_video)
            if with_tx:
                (in_t / 'context/tx.csv').write_text(
                    'id,country,amt\n1,USA,50\n1,USA,120\n2,CHN,130\n',
                    encoding='utf-8',
                )

        captured_instructions: list[str] = []
        captured_limits: list[int | None] = []
        fake_agent = _FakeAgent(handler_factory(temp_base / tid, captured_instructions, captured_limits))

        async def _fake_doc_rel(**kwargs):
            stems = [p.stem for p in sorted((in_base / tid / 'context/doc').glob('*.md'))] if with_doc else []
            selected = [stem for stem in stems if stem != 'unrelated']
            return SimpleNamespace(all_doc_stems=stems, relevant_docs=selected, skipped_docs=sorted(set(stems) - set(selected)))

        async def _fake_struct(**kwargs):
            if doc_result_override is not None:
                return doc_result_override
            doc_p = kwargs['doc_path']
            return StructResult(
                table_name='perf',
                primary_key=['record_id'],
                columns=['record_id', 'ret_10y'],
                rows=[{'record_id': 'Fund A', 'ret_10y': '0'}],
                n_universe=1,
                n_sections=1,
                n_failed_sections=0,
                provenance={'Fund A': {'0': '1'}},
                col_to_section={'ret_10y': '0'},
                doc_sha256=file_digest(doc_p),
                provenance_schema_version=1,
            )

        def _fake_video_parts(task_dir, **kwargs):
            return ['frame_part_1'] if with_video else []

        async def _fake_video_voted(**kwargs):
            return video_result_override

        async def _fake_table_rel(**kwargs):
            return SimpleNamespace(all_tables=[], relevant_tables=[], skipped_tables=[], skipped_describe_keys=set())

        env_patch = {
            'KDD_QUALITY_FEATURES': quality_features,
            'KDD_REPAIR_LIMIT': repair_limit,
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
            patch.object(zz_agent_v2, 'run_doc_relevance_async', _fake_doc_rel),
            patch.object(zz_agent_v2, 'run_table_relevance_async', _fake_table_rel),
            patch.object(doc_prepare, 'structurize_doc', _fake_struct),
            patch.object(zz_agent_v2, 'video_parts_for_task', _fake_video_parts),
            patch.object(zz_agent_v2, 'run_video_result_voted', _fake_video_voted),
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
            for video in (False, True):
                tid = f'task_offline_{video}'
                directory = self._make_base_task(tid, 'List entities', with_video=video)
                (directory / 'workdir').mkdir()
                tools.set_log_task_id(tid)
                async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as client:
                    with patch.object(tools, '_build_http_client', return_value=client):
                        agent = zz_agent_v2.build_solver_agent(directory, model=tools.build_model())
                        deps = zz_agent_v2.create_default_deps(zz_agent_v2.build_workdir_local_backend(directory))
                        await agent.run('offline', deps=deps)
        self.assertEqual([body['model'] for body in requests], ['ecnu-plus', 'ecnu-max'])
        for body in requests:
            functions = {item['function']['name']: item['function'] for item in body['tools']}
            self.assertTrue({'search_conversation_history', 'run_solver', 'explore_data',
                             'read_solver', 'edit_solver', 'compact_conversation'} <= functions.keys())
            self.assertEqual([name for name, spec in functions.items() if spec.get('strict')], [])
            self.assertEqual(body['tool_choice'], 'auto')

    async def test_entity_projection_guidance_is_gated(self):
        def factory(directory, instructions, limits):
            async def solve(**kwargs):
                instructions.append(kwargs['instructions'])
                _rewrite_solver_query(directory, 'result = run_sql("SELECT entity_id, amt FROM metrics")')
                return 'done'
            return solve

        for index, features in enumerate(('', 'projection')):
            result = await self._run_prod_task(
                tid=f'entity_{index}', question='Find all active regional managers. Include entity_id and amt.',
                quality_features=features, handler_factory=factory)
            self.assertEqual('输出投影与格式检查' in result['instructions'][0], bool(features))
            self.assertEqual('实体名单输出检查' in result['instructions'][0], bool(features))
            self.assertNotIn('逻辑与连接保真检查', result['instructions'][0])
            self.assertEqual((result['out_dir'] / 'prediction.csv').read_text().splitlines()[0], 'entity_id,amt')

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

    async def test_r1_b0_b1_b2_behavior_differences_and_logic_boundaries(self):
        question = 'How many entities have amt >= 80?'

        # Wrong count SQL: writes 99 while real DuckDB count for amt >= 80 is 3 (E01=100, E02=100, E03=80)
        def make_wrong_count_handler(task_dir, instr_log, lim_log):
            async def _h(**kwargs):
                instr_log.append(kwargs['instructions'])
                lim_log.append(getattr(kwargs.get('usage_limits'), 'request_limit', None))
                _rewrite_solver_query(
                    task_dir,
                    'result = run_sql("SELECT COUNT(*) + 96 AS cnt FROM metrics WHERE amt >= 80")',
                )
                return 'done'
            return _h

        # B0: no validation.json, no requirements.json, 0 compute_independent_stats calls
        with patch.object(output_validate, 'compute_independent_stats', wraps=output_validate.compute_independent_stats) as spy_b0:
            r_b0 = await self._run_prod_task(tid='t_r1', question=question, quality_features='', handler_factory=make_wrong_count_handler)
        self.assertEqual(spy_b0.call_count, 0)
        self.assertFalse((r_b0['out_dir'] / 'validation.json').exists())
        self.assertFalse((r_b0['log_dir'] / 'requirements.json').exists())
        self.assertTrue((r_b0['out_dir'] / 'completion.json').is_file())

        # B1: projection only -> validation.json exists, but NO compute_independent_stats call and does NOT fail scalar count
        with patch.object(output_validate, 'compute_independent_stats', wraps=output_validate.compute_independent_stats) as spy_b1:
            r_b1 = await self._run_prod_task(tid='t_r1', question=question, quality_features='projection', handler_factory=make_wrong_count_handler)
        self.assertEqual(spy_b1.call_count, 0)
        v_b1 = json.loads((r_b1['out_dir'] / 'validation.json').read_text(encoding='utf-8'))
        self.assertEqual(v_b1['enabled_features'], ['projection'])
        self.assertNotEqual(v_b1['status'], 'fail')
        self.assertIn('finalize_prediction_for_task', (r_b1['temp_dir'] / 'workdir/solver.py').read_text(encoding='utf-8'))

        # B2: projection,logic -> calls compute_independent_stats and catches 99 != 3
        with patch.object(output_validate, 'compute_independent_stats', wraps=output_validate.compute_independent_stats) as spy_b2:
            r_b2 = await self._run_prod_task(tid='t_r1', question=question, quality_features='projection,logic', handler_factory=make_wrong_count_handler)
        self.assertGreaterEqual(spy_b2.call_count, 1)
        v_b2 = json.loads((r_b2['out_dir'] / 'validation.json').read_text(encoding='utf-8'))
        self.assertEqual(v_b2['status'], 'fail')
        self.assertTrue(any(c['rule_id'] == 'scalar_count_recompute' and c['status'] == 'fail' for c in v_b2['checks']))

        # B2 boundary: correct zero count (amt > 9999 -> 0) passes
        def make_zero_handler(task_dir, instr_log, lim_log):
            async def _h(**kwargs):
                _rewrite_solver_query(task_dir, 'result = run_sql("SELECT COUNT(*) AS cnt FROM metrics WHERE amt > 9999")')
                return 'done'
            return _h

        r_zero = await self._run_prod_task(tid='t_r1_z', question='How many entities have amt > 9999?', quality_features='projection,logic', handler_factory=make_zero_handler)
        v_zero = json.loads((r_zero['out_dir'] / 'validation.json').read_text(encoding='utf-8'))
        self.assertEqual(v_zero['status'], 'pass')

        # B2 boundary: unknown scope (SELECT 99 without FROM) -> unknown, not false pass/fail
        def make_unproven_handler(task_dir, instr_log, lim_log):
            async def _h(**kwargs):
                _rewrite_solver_query(task_dir, 'result = run_sql("SELECT 99 AS cnt")')
                return 'done'
            return _h

        r_unk = await self._run_prod_task(tid='t_r1_u', question=question, quality_features='projection,logic', handler_factory=make_unproven_handler)
        v_unk = json.loads((r_unk['out_dir'] / 'validation.json').read_text(encoding='utf-8'))
        self.assertEqual(v_unk['status'], 'unknown')

        # B2 boundary: negation filter leaking NULL/empty nationality (E03 has '') -> fail
        def make_neg_leak_handler(task_dir, instr_log, lim_log):
            async def _h(**kwargs):
                _rewrite_solver_query(task_dir, "result = run_sql(\"SELECT entity_id FROM entities WHERE COALESCE(nationality, '') != 'CHN'\")")
                return 'done'
            return _h

        r_neg = await self._run_prod_task(tid='t_r1_n', question='Which companies have non-Chinese nationality?', quality_features='projection,logic', handler_factory=make_neg_leak_handler)
        v_neg = json.loads((r_neg['out_dir'] / 'validation.json').read_text(encoding='utf-8'))
        self.assertEqual(v_neg['status'], 'fail')
        self.assertTrue(any(c['rule_id'] == 'negation_unknown_leakage' and c['status'] == 'fail' for c in v_neg['checks']))

    async def test_r2_r6_b3_b4_b5a_b5_full_production_matrix(self):
        # B3 (fields): Solver receives field_disambiguation hint & wrong column short_name triggers hard fail
        def make_b3_wrong_field_handler(task_dir, instr_log, lim_log):
            async def _h(**kwargs):
                instr_log.append(kwargs['instructions'])
                _rewrite_solver_query(task_dir, 'result = run_sql("SELECT short_name FROM entities")')
                return 'done'
            return _h

        r_b3 = await self._run_prod_task(
            tid='t_b3',
            question='只列各公司交易简称',
            quality_features='projection,logic,fields',
            handler_factory=make_b3_wrong_field_handler,
        )
        self.assertIn('字段消歧与实体绑定提示', r_b3['instructions'][0])
        self.assertIn('trading_abbr', r_b3['instructions'][0])
        v_b3 = json.loads((r_b3['out_dir'] / 'validation.json').read_text(encoding='utf-8'))
        self.assertEqual(v_b3['status'], 'fail')
        self.assertTrue(any(c['rule_id'] == 'field_selection_mismatch' and c['status'] == 'fail' for c in v_b3['checks']))

        # B4 (document): verify_key_metrics_against_doc runs in production on target perf.db rows, injects conflict into Solver & validation.json
        def make_b4_handler(task_dir, instr_log, lim_log):
            async def _h(**kwargs):
                instr_log.append(kwargs['instructions'])
                _write_solver_custom(
                    task_dir,
                    "import sqlite3\n"
                    "with sqlite3.connect('context/db/perf.db') as _c:\n"
                    "    result = pd.read_sql_query('SELECT record_id, ret_10y FROM perf', _c)",
                )
                return 'done'
            return _h

        r_b4 = await self._run_prod_task(
            tid='t_b4',
            question='列出近10年累计回报率',
            quality_features='projection,logic,fields,document',
            handler_factory=make_b4_handler,
            with_doc=True,
        )
        self.assertIn('文档来源与指标核验提示', r_b4['instructions'][0])
        self.assertIn('missing_coerced_to_zero', r_b4['instructions'][0])
        v_b4 = json.loads((r_b4['out_dir'] / 'validation.json').read_text(encoding='utf-8'))
        self.assertEqual(v_b4['status'], 'fail')
        self.assertNotIn('doc_provenance_available', [check['rule_id'] for check in v_b4['checks']])
        self.assertTrue(any(c['rule_id'] == 'missing_coerced_to_zero' and c['status'] == 'fail' for c in v_b4['checks']))

        # B5a (video): VideoEvidenceBundle constraint injected into Solver and blocks expanding 2-row sample -> 4-row DB
        v_raw = VideoResultResult(
            task_id='t_b5a', has_video=True, has_displayed_answer=True,
            decision='ADOPT_AND_VERIFY', confidence=0.8,
            claimed_values=[['ALPH', '100'], ['BETA', '100']],
            target_columns=['trading_abbr', 'amt'],
            source_frames=['slide #4'],
            reason='视频展示部分样本前两行',
        )
        v_raw.evidence_bundle = build_video_evidence_bundle(v_raw, [v_raw]).to_dict()

        def make_b5a_expand_handler(task_dir, instr_log, lim_log):
            async def _h(**kwargs):
                instr_log.append(kwargs['instructions'])
                _rewrite_solver_query(
                    task_dir,
                    'result = run_sql("SELECT e.trading_abbr, m.amt FROM entities e JOIN metrics m ON e.entity_id = m.entity_id")',
                )
                return 'done'
            return _h

        r_b5a = await self._run_prod_task(
            tid='t_b5a',
            question='列出视频中的公司交易简称和金额',
            quality_features='projection,logic,fields,document,video',
            handler_factory=make_b5a_expand_handler,
            with_video=True,
            video_result_override=v_raw,
        )
        self.assertIn('视频证据角色与样本范围约束', r_b5a['instructions'][0])
        self.assertIn('allow_full_db_replacement=False', r_b5a['instructions'][0])
        v_b5a = json.loads((r_b5a['out_dir'] / 'validation.json').read_text(encoding='utf-8'))
        self.assertEqual(v_b5a['status'], 'fail')
        self.assertTrue(any(c['rule_id'] == 'video_scope_conflict' and c['status'] == 'fail' for c in v_b5a['checks']))

        # B5 (all + repair): initial wrong count -> bounded repair fixes it -> remaining request budget decremented -> passes!
        def make_b5_repair_handler(task_dir, instr_log, lim_log):
            round_no = 0
            async def _h(**kwargs):
                nonlocal round_no
                round_no += 1
                instr_log.append(kwargs['instructions'])
                lim_log.append(getattr(kwargs.get('usage_limits'), 'request_limit', None))
                if round_no == 1:
                    _rewrite_solver_query(task_dir, 'result = run_sql("SELECT COUNT(*) + 96 AS cnt FROM metrics WHERE amt >= 80")')
                else:
                    # Repair round receives prior message_history and fixes SQL to real count
                    self.assertGreaterEqual(len(kwargs['message_history']), 1)
                    sp = task_dir / 'workdir/solver.py'
                    sp.write_text(sp.read_text(encoding='utf-8').replace('COUNT(*) + 96', 'COUNT(*)'), encoding='utf-8')
                    _run_solver_subproc(task_dir)
                return f'round_{round_no}_done'
            return _h

        r_b5 = await self._run_prod_task(
            tid='t_b5',
            question='How many entities have amt >= 80?',
            quality_features='projection,logic,fields,document,video,repair',
            repair_limit='2',
            handler_factory=make_b5_repair_handler,
        )
        # Initial run limit=80, repair round remaining limit=79 (80 - 1)
        self.assertEqual(r_b5['limits'], [80, 79])
        # Cumulative requests recorded in task_stats (1 initial + 1 repair = 2)
        self.assertEqual(r_b5['stats']['requests'], 2)
        v_b5 = json.loads((r_b5['out_dir'] / 'validation.json').read_text(encoding='utf-8'))
        self.assertEqual(v_b5['status'], 'pass')
        self.assertEqual((r_b5['out_dir'] / 'prediction.csv').read_text(encoding='utf-8').strip().splitlines()[-1], '3')
        hist_b5 = [json.loads(ln) for ln in (r_b5['log_dir'] / 'repair_history.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(len(hist_b5), 1)
        self.assertEqual(hist_b5[0]['outcome'], 'resolved')
        self.assertEqual(hist_b5[0]['requests_used'], 1)
        comp_b5 = json.loads((r_b5['out_dir'] / 'completion.json').read_text(encoding='utf-8'))
        self.assertEqual(comp_b5['validation_summary']['status'], 'pass')
        self.assertEqual(comp_b5['validation_sha256'], file_digest(r_b5['out_dir'] / 'validation.json'))

    async def test_t1_independent_stats_counterexamples_and_scope_boundaries(self):
        # T1-A: COUNT(DISTINCT id) on tx -> 2 (must pass, NOT falsely compared against 3 raw rows)
        def h_t1a(task_dir, ilog, llog):
            async def _h(**kw):
                _rewrite_solver_query(task_dir, 'result = run_sql("SELECT COUNT(DISTINCT id) FROM tx")')
                return 'done'
            return _h

        r_a = await self._run_prod_task(
            tid='t_t1a', question='How many distinct customers are there?',
            quality_features='projection,logic', handler_factory=h_t1a, with_tx=True,
        )
        v_a = json.loads((r_a['out_dir'] / 'validation.json').read_text(encoding='utf-8'))
        self.assertEqual(v_a['status'], 'pass')
        self.assertTrue(any(c['rule_id'] == 'scalar_count_recompute' and c['status'] == 'pass' and c['expected'] == 2 for c in v_a['checks']))

        # T1-B: country <> 'CHN' AND amt > 100 on tx -> 1 (must preserve amt > 100 and pass, NOT 3!)
        def h_t1b(task_dir, ilog, llog):
            async def _h(**kw):
                _rewrite_solver_query(task_dir, 'result = run_sql("SELECT COUNT(*) FROM tx WHERE country <> \'CHN\' AND amt > 100")')
                return 'done'
            return _h

        r_b = await self._run_prod_task(
            tid='t_t1b', question='How many non-Chinese transactions exceed 100?',
            quality_features='projection,logic', handler_factory=h_t1b, with_tx=True,
        )
        v_b = json.loads((r_b['out_dir'] / 'validation.json').read_text(encoding='utf-8'))
        self.assertEqual(v_b['status'], 'pass')
        self.assertTrue(any(c['rule_id'] == 'scalar_count_recompute' and c['status'] == 'pass' and c['expected'] == 1 for c in v_b['checks']))

        # T1-C: wrong SQL WHERE amt > 500 for "amt >= 80?" -> query_output_consistency=pass, scalar_count_recompute=unknown,
        # overall status=unknown (NEVER pass!), and repair=ON triggers ZERO ungrounded repairs
        def h_t1c(task_dir, ilog, llog):
            async def _h(**kw):
                _rewrite_solver_query(task_dir, 'result = run_sql("SELECT COUNT(*) AS cnt FROM metrics WHERE amt > 500")')
                return 'done'
            return _h

        r_c = await self._run_prod_task(
            tid='t_t1c', question='How many entities have amt >= 80?',
            quality_features='projection,logic,repair', repair_limit='2', handler_factory=h_t1c,
        )
        v_c = json.loads((r_c['out_dir'] / 'validation.json').read_text(encoding='utf-8'))
        self.assertEqual(v_c['status'], 'unknown')
        self.assertTrue(any(c['rule_id'] == 'query_output_consistency' and c['status'] == 'pass' for c in v_c['checks']))
        self.assertTrue(any(c['rule_id'] == 'scalar_count_recompute' and c['status'] == 'unknown' for c in v_c['checks']))
        self.assertFalse((r_c['log_dir'] / 'repair_history.jsonl').exists())

        # Multiple run_sql / JOIN / GROUP BY -> unknown (conservative degradation)
        def h_multi(task_dir, ilog, llog):
            async def _h(**kw):
                _write_solver_custom(
                    task_dir,
                    'tmp_r = run_sql("SELECT COUNT(*) FROM tx")\nresult = run_sql("SELECT COUNT(*) FROM tx")',
                )
                return 'done'
            return _h

        r_m = await self._run_prod_task(
            tid='t_t1m', question='How many distinct customers are there?',
            quality_features='projection,logic', handler_factory=h_multi, with_tx=True,
        )
        self.assertEqual(json.loads((r_m['out_dir'] / 'validation.json').read_text(encoding='utf-8'))['status'], 'unknown')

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
            quality_features='projection,logic', handler_factory=h_miss_then_ok,
        )
        self.assertEqual(r_t3['limits'], [80, 79])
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

    async def test_t7_doc_linkage_after_projection_in_production_chain(self):
        # Unrelated Fund B doc extract is broken ('0' vs 缺失), target Fund A is clean ('22.0%'),
        # AND projection drops auxiliary record_id -> CSV stays 1-col & Fund B must NOT trigger false hard fail!
        tid = 't_t7_prod'
        in_t = self._make_base_task(tid, '只列 ret_10y', with_doc=True)
        doc_p = in_t / 'context/doc/perf.md'
        doc_p.write_text(
            'Fund A: 近10年累计回报率 22.0% (核准值)。\n'
            'Fund B: 近10年累计回报率 缺失。\n',
            encoding='utf-8',
        )
        override = StructResult(
            table_name='perf',
            primary_key=['record_id'],
            columns=['record_id', 'ret_10y'],
            rows=[
                {'record_id': 'Fund A', 'ret_10y': '22.0%'},
                {'record_id': 'Fund B', 'ret_10y': '0'},
            ],
            n_universe=2,
            n_sections=1,
            n_failed_sections=0,
            provenance={'Fund A': {'0': '1'}, 'Fund B': {'0': '2'}},
            col_to_section={'ret_10y': '0'},
            doc_sha256=file_digest(doc_p),
            provenance_schema_version=1,
        )

        def h_proj_fund_a(task_dir, ilog, llog):
            async def _h(**kw):
                _write_solver_custom(
                    task_dir,
                    "import sqlite3\n"
                    "with sqlite3.connect('context/db/perf.db') as _c:\n"
                    "    result = pd.read_sql_query(\"SELECT record_id, ret_10y FROM perf WHERE record_id = 'Fund A'\", _c)",
                )
                return 'done'
            return _h

        r_doc_ok = await self._run_prod_task(
            tid=tid, question='只列 ret_10y',
            quality_features='projection,logic,fields,document,repair', repair_limit='2',
            handler_factory=h_proj_fund_a, with_doc=True, doc_result_override=override,
        )
        pred_lines = (r_doc_ok['out_dir'] / 'prediction.csv').read_text(encoding='utf-8').splitlines()
        self.assertEqual(pred_lines[0], 'ret_10y')
        self.assertEqual(pred_lines[1], '22.0%')
        val_rep = json.loads((r_doc_ok['out_dir'] / 'validation.json').read_text(encoding='utf-8'))
        self.assertNotEqual(val_rep['status'], 'fail')
        self.assertFalse((r_doc_ok['log_dir'] / 'repair_history.jsonl').exists())

    async def test_c1_column_binding_and_omitted_filter_counterexamples(self):
        tx_fee_csv = 'id,country,amt,fee\n1,USA,50,500\n1,USA,120,5\n2,CHN,130,1\n'

        def h_fee(task_dir, ilog, llog):
            async def _h(**kw):
                _rewrite_solver_query(task_dir, 'result = run_sql("SELECT COUNT(*) FROM tx WHERE fee >= 80")')
                return 'done'
            return _h

        def h_omit_country(task_dir, ilog, llog):
            async def _h(**kw):
                _rewrite_solver_query(task_dir, 'result = run_sql("SELECT COUNT(*) FROM tx WHERE amt >= 80")')
                return 'done'
            return _h

        for tid_c, q_c, hf_c in (
            ('t_c1_1', 'How many transactions have amt >= 80?', h_fee),
            ('t_c1_2', 'How many transactions have amt >= 80 and country = USA?', h_omit_country),
        ):
            in_t = self._make_base_task(tid_c, q_c)
            (in_t / 'context/tx.csv').write_text(tx_fee_csv, encoding='utf-8')
            res = await self._run_prod_task(
                tid=tid_c, question=q_c, quality_features='projection,logic,repair',
                repair_limit='2', handler_factory=hf_c,
            )
            val = json.loads((res['out_dir'] / 'validation.json').read_text(encoding='utf-8'))
            self.assertEqual(val['status'], 'unknown')
            by_id = {c['rule_id']: c for c in val['checks']}
            self.assertEqual(by_id['scalar_count_recompute']['status'], 'unknown')
            self.assertFalse((res['log_dir'] / 'repair_history.jsonl').exists())

    async def test_d3_semantic_validation_regression_matrix(self):
        tx_csv = 'id,country,amt,fee\n1,USA,50,500\n1,USA,120,5\n2,CHN,130,1\n'
        tx_null_csv = tx_csv + '3,,140,1\n'

        async def _run_sql_case(
            tid: str,
            question: str,
            sql: str,
            *,
            csv_text: str = tx_csv,
            knowledge: str = '',
            features: str = 'projection,logic,repair',
            repair_limit: str = '2',
        ) -> tuple[dict, bool, str]:
            in_t = self._make_base_task(tid, question)
            (in_t / 'context/tx.csv').write_text(csv_text, encoding='utf-8')
            if knowledge:
                (in_t / 'context/knowledge.md').write_text(knowledge, encoding='utf-8')

            def _hf(task_dir, ilog, llog):
                async def _h(**kw):
                    _rewrite_solver_query(task_dir, f'result = run_sql({sql!r})')
                    return 'done'
                return _h

            res = await self._run_prod_task(
                tid=tid, question=question, quality_features=features,
                repair_limit=repair_limit, handler_factory=_hf,
            )
            val = json.loads((res['out_dir'] / 'validation.json').read_text(encoding='utf-8'))
            rep_exists = (res['log_dir'] / 'repair_history.jsonl').exists()
            pred_txt = (res['out_dir'] / 'prediction.csv').read_text(encoding='utf-8').strip()
            return val, rep_exists, pred_txt

        # 1. Correct single numeric filter -> pass
        v1, r1, p1 = await _run_sql_case('d3_01', 'How many transactions have amt >= 80?', 'SELECT COUNT(*) FROM tx WHERE amt >= 80')
        self.assertEqual(v1['status'], 'pass')
        self.assertEqual(p1.splitlines()[-1], '2')
        self.assertFalse(r1)

        # 2. Wrong field, same threshold -> unknown (no repair)
        v2, r2, _ = await _run_sql_case('d3_02', 'How many transactions have amt >= 80?', 'SELECT COUNT(*) FROM tx WHERE fee >= 80')
        self.assertEqual(v2['status'], 'unknown')
        self.assertFalse(r2)

        # 3. Correct AND combination -> pass
        v3, r3, p3 = await _run_sql_case('d3_03', 'How many transactions have amt >= 80 and country = USA?', "SELECT COUNT(*) FROM tx WHERE amt >= 80 AND country = 'USA'")
        self.assertEqual(v3['status'], 'pass')
        self.assertEqual(p3.splitlines()[-1], '1')
        self.assertFalse(r3)

        # 4. Omitted string condition in AND -> unknown (no repair)
        v4, r4, _ = await _run_sql_case('d3_04', 'How many transactions have amt >= 80 and country = USA?', 'SELECT COUNT(*) FROM tx WHERE amt >= 80')
        self.assertEqual(v4['status'], 'unknown')
        self.assertFalse(r4)

        # 5. Omitted negation condition (D3.1 Counterexample 2) -> unknown (no repair)
        v5, r5, _ = await _run_sql_case('d3_05', 'How many transactions have amt >= 80 and country != CHN?', 'SELECT COUNT(*) FROM tx WHERE amt >= 80')
        self.assertEqual(v5['status'], 'unknown')
        self.assertFalse(r5)

        # 6. OR replaced with AND (D3.1 Counterexample 1) -> unknown (no repair)
        v6, r6, _ = await _run_sql_case('d3_06', 'How many transactions have amt >= 80 or country = USA?', "SELECT COUNT(*) FROM tx WHERE amt >= 80 AND country = 'USA'")
        self.assertEqual(v6['status'], 'unknown')
        self.assertFalse(r6)

        # 7. AND replaced with OR -> unknown (no repair)
        v7, r7, pred7 = await _run_sql_case('d3_07', 'How many transactions have amt >= 80 and country = USA?', "SELECT COUNT(*) FROM tx WHERE amt >= 80 OR country = 'USA'")
        self.assertEqual(pred7.splitlines()[-1], '3')
        self.assertEqual(v7['status'], 'unknown')
        self.assertFalse(r7)

        # 8. String column right, value wrong (even when wrong value appears in knowledge!) -> unknown
        v8, r8, _ = await _run_sql_case(
            'd3_08', 'How many transactions have country = USA?', "SELECT COUNT(*) FROM tx WHERE country = 'CHN'",
            knowledge='country codes include USA and CHN.',
        )
        self.assertEqual(v8['status'], 'unknown')
        self.assertFalse(r8)

        # 9. '=' replaced with '!=' -> unknown
        v9a, r9a, _ = await _run_sql_case('d3_09a', 'How many transactions have country = USA?', "SELECT COUNT(*) FROM tx WHERE country != 'USA'")
        v9b, r9b, _ = await _run_sql_case('d3_09b', 'How many transactions have amt = 120?', 'SELECT COUNT(*) FROM tx WHERE amt != 120')
        self.assertEqual(v9a['status'], 'unknown')
        self.assertEqual(v9b['status'], 'unknown')
        self.assertFalse(r9a or r9b)

        # 10. Same-column multi-threshold omitted -> unknown
        v10, r10, _ = await _run_sql_case('d3_10', 'How many transactions have amt >= 50 and amt <= 120?', 'SELECT COUNT(*) FROM tx WHERE amt >= 50')
        self.assertEqual(v10['status'], 'unknown')
        self.assertFalse(r10)

        # 11. Multi-condition threshold & column swapped -> unknown
        v11, r11, _ = await _run_sql_case('d3_11', 'How many transactions have amt >= 80 and fee <= 10?', 'SELECT COUNT(*) FROM tx WHERE fee >= 80 AND amt <= 10')
        self.assertEqual(v11['status'], 'unknown')
        self.assertFalse(r11)

        # 12. Negation involving NULL: COALESCE leaks NULL -> fail; unconfirmed NULL exclusion -> unknown; no-NULL clean negation -> pass
        v12_leak, _, _ = await _run_sql_case(
            'd3_12a', 'How many transactions have amt >= 80 and country != CHN?',
            "SELECT COUNT(*) FROM tx WHERE amt >= 80 AND COALESCE(country, '') != 'CHN'",
            csv_text=tx_null_csv, features='projection,logic', repair_limit='0',
        )
        self.assertEqual(v12_leak['status'], 'fail')
        self.assertTrue(any(c['rule_id'] == 'negation_unknown_leakage' and c['status'] == 'fail' for c in v12_leak['checks']))

        v12_unk, r12_unk, _ = await _run_sql_case(
            'd3_12b', 'How many transactions have amt >= 80 and country != CHN?',
            "SELECT COUNT(*) FROM tx WHERE amt >= 80 AND country != 'CHN'",
            csv_text=tx_null_csv,
        )
        self.assertEqual(v12_unk['status'], 'unknown')
        self.assertFalse(r12_unk)

        v12_ok, r12_ok, p12_ok = await _run_sql_case(
            'd3_12c', 'How many transactions have amt >= 80 and country != CHN?',
            "SELECT COUNT(*) FROM tx WHERE amt >= 80 AND country != 'CHN'",
            csv_text=tx_csv,
        )
        self.assertEqual(v12_ok['status'], 'pass')
        self.assertEqual(p12_ok.splitlines()[-1], '1')
        self.assertFalse(r12_ok)

        # 14. COUNT(*) vs entity distinct granularity conflict -> unknown
        v14, r14, _ = await _run_sql_case('d3_14', 'How many distinct customers have amt >= 80?', 'SELECT COUNT(*) FROM tx WHERE amt >= 80')
        self.assertEqual(v14['status'], 'unknown')
        self.assertFalse(r14)

        # 15. Complex OR / mixed parens reliably degraded -> unknown (including OR inside parens!)
        v15a, r15a, _ = await _run_sql_case(
            'd3_15a', 'How many transactions have (amt >= 80 and country = USA) or fee > 100?',
            "SELECT COUNT(*) FROM tx WHERE (amt >= 80 AND country = 'USA') OR fee > 100",
        )
        v15b, r15b, _ = await _run_sql_case(
            'd3_15b', 'How many transactions have amt >= 80 and (country = USA or fee > 100)?',
            "SELECT COUNT(*) FROM tx WHERE amt >= 80 AND (country = 'USA' OR fee > 100)",
        )
        self.assertEqual(v15a['status'], 'unknown')
        self.assertEqual(v15b['status'], 'unknown')
        self.assertFalse(r15a or r15b)

        # 16. Query consistency passes while semantics unproven -> unknown
        v16, r16, _ = await _run_sql_case('d3_16', 'How many transactions have amt >= 80?', 'SELECT COUNT(*) FROM tx WHERE amt > 500')
        self.assertEqual(v16['status'], 'unknown')
        c16 = {c['rule_id']: c['status'] for c in v16['checks']}
        self.assertEqual(c16['query_output_consistency'], 'pass')
        self.assertEqual(c16['scalar_count_recompute'], 'unknown')
        self.assertFalse(r16)

        # 17. Legitimate detail duplicates preserved -> pass (AND wrong-scope detail query -> unknown!)
        v17_ok, r17_ok, p17_ok = await _run_sql_case(
            'd3_17a', 'List all transactions with amt >= 50, allow duplicates',
            'SELECT country FROM tx WHERE amt >= 50',
        )
        self.assertEqual(v17_ok['status'], 'pass')
        self.assertEqual(p17_ok.splitlines(), ['country', 'USA', 'USA', 'CHN'])
        self.assertFalse(r17_ok)

        v17_or, r17_or, _ = await _run_sql_case(
            'd3_17b', 'List all transactions with amt >= 80 or country = USA, allow duplicates',
            "SELECT country FROM tx WHERE amt >= 80 AND country = 'USA'",
        )
        self.assertEqual(v17_or['status'], 'unknown')
        self.assertFalse(r17_or)

        for name, intent, suffix, count, expected in (
            ('case', 'have country = USA', " WHERE country = 'usa'", '0', 'unknown'),
            ('exact', 'have country = USA', " WHERE country = 'USA'", '2', 'pass'),
            ('from', 'are from USA', '', '3', 'unknown'),
            ('all', 'are there', '', '3', 'pass'),
            ('cn_or', 'have amt >= 80 或 country = USA', " WHERE amt >= 80 AND country = 'USA'", '1', 'unknown'),
        ):
            with self.subTest(scope=name):
                report, repaired, prediction = await _run_sql_case(
                    f'scope_{name}', f'How many transactions {intent}?', 'SELECT COUNT(*) FROM tx' + suffix,
                )
                self.assertEqual(prediction.splitlines()[-1], count)
                self.assertEqual(report['status'], expected)
                self.assertFalse(repaired)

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
        ident = {'schema': 1, 'inputs': {tid: fp}, 'configuration': {'KDD_QUALITY_FEATURES': 'projection,logic'}}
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
                'KDD_QUALITY_FEATURES': 'projection,logic',
                'KDD_REPAIR_LIMIT': '0',
                'KDD_RUN_IDENTITY': ident_sha,
            }),
            patch.object(zz_agent_v2.general_tools, 'build_model', return_value=TestModel()),
            patch.object(zz_agent_v2.general_tools, 'build_model_nothink', return_value=TestModel()),
            patch.object(zz_agent_v2, 'build_solver_agent', return_value=_FakeAgent()),
            patch.object(zz_agent_v2, 'run_table_relevance_async', _fake_trel),
        ):
            stats = await zz_agent_v2.process_one_task(
                Path(tid),
                semaphore=asyncio.Semaphore(1),
                input_base_dir=in_dir,
                output_base_dir=out_base,
                temp_dir=temp_base,
                logs_base_dir=logs_base,
            )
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


if __name__ == '__main__':
    unittest.main()
