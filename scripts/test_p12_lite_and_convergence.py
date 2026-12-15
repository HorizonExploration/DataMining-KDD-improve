"""Offline verification suite for P12 L1 (lite isolation), L2 (static-tools convergence), and L3 (prompt/lossless commit)."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / 'champion/src/data_agent_baseline'
sys.path.insert(0, str(SRC_DIR))

from agents_v2.agent_util import build_workdir_local_backend
from agents_v2.solver_agent import build_solver_agent, build_solver_system_instruction
from pydantic_deep import create_default_deps
from tools_v2.artifact_cache import atomic_json, digest_json
from tools_v2.explore_tool import _state_cache
from output_contract import extract_minimal_contract
from tools_v2.quality_config import parse_quality_features, resolve_quality_settings
from tools_v2.run_solver_tool import _inspect_prediction, build_run_solver_tool
from tools_v2.run_state import reuse_predictions, run_identity, write_completion
from tools_v2.scaffold_tool import generate_solver_scaffold
from tools_v2.solver_progress import SolverConvergenceStop, SolverProgressController
import zz_agent_v2


def _make_task_tree(base: Path, tid: str, question: str) -> tuple[Path, Path]:
    in_root = base / 'input'
    in_dir = in_root / tid
    (in_dir / 'context').mkdir(parents=True, exist_ok=True)
    (in_dir / 'context/items.csv').write_text(
        'entity_id,secu_name,amt,flag\n'
        '00123,Alpha,100,OK\n'
        '00123,Alpha,100,NA\n'
        '00456,Beta,80,\n',
        encoding='utf-8',
    )
    (in_dir / 'context/knowledge.md').write_text('entity_id 为实体编码，保留前导零与字面 NA。', encoding='utf-8')
    (in_dir / 'task.json').write_text(json.dumps({'task_id': tid, 'question': question}, ensure_ascii=False), encoding='utf-8')
    return in_root, in_dir


@dataclass
class _DummyModel:
    model_name: str = 'offline-lite-sim'
    base_url: str = 'https://offline.sim/v1'
    system: str = 'openai'
    settings: dict = field(default_factory=lambda: {'temperature': 0})


class _FakeAgent:
    def __init__(self, handler):
        self._handler = handler
        self._root_capability = SimpleNamespace(capabilities=[])

    async def run(self, user_input, *, instructions='', deps=None, message_history=None, usage_limits=None):
        from pydantic_ai.messages import ModelResponse, TextPart
        from pydantic_ai.usage import RequestUsage

        history = list(message_history or [])
        out_text = await self._handler(
            user_input=user_input,
            instructions=instructions,
            message_history=history,
            usage_limits=usage_limits,
        )
        msg = ModelResponse(
            parts=[TextPart(content=str(out_text))],
            usage=RequestUsage(input_tokens=12, output_tokens=4),
            model_name='offline-lite-sim',
        )
        all_msgs = history + [msg]
        return SimpleNamespace(output=out_text, all_messages=lambda: all_msgs)


class P12LiteArchitectureTests(unittest.TestCase):
    def test_p14_progress_does_not_choose_prompt_or_join_diagnostics(self):
        with tempfile.TemporaryDirectory() as tmp, patch('agents_v2.solver_agent.create_deep_agent') as create:
            task = Path(tmp)
            (task / 'workdir').mkdir()
            schemas = []
            for progress in (None, SolverProgressController(task_id='offline', request_cap=80)):
                for prompt in ('champion', 'p13', 'p14'):
                    for enabled in (False, True):
                        build_solver_agent(task, model=None, progress=progress,
                                           solver_prompt=prompt, join_diagnostics=enabled)
                        args = create.call_args.kwargs
                        self.assertEqual(args['instructions'], build_solver_system_instruction(task, solver_prompt=prompt))
                        tools = args['tools']
                        schemas.append([(tool.name, tool.function_schema.json_schema) for tool in tools])
                        with patch('tools_v2.explore_tool._run_explore', return_value='ok') as execute:
                            tools[0].function(sql='SELECT 1')
                            self.assertIs(execute.call_args.kwargs['join_diagnostics'], enabled)
            self.assertTrue(all(schema == schemas[0] for schema in schemas))

    def test_l1_quality_config_mutual_exclusion_and_resume_rejection(self):
        self.assertEqual(parse_quality_features('lite'), ('lite',))
        lite_cfg = resolve_quality_settings({'KDD_QUALITY_FEATURES': 'lite', 'KDD_REPAIR_LIMIT': '0'})
        self.assertEqual(lite_cfg['mode'], 'lite')
        self.assertEqual(lite_cfg['repair_limit'], 0)

        for bad_env in (
            {'KDD_QUALITY_FEATURES': 'lite,logic'},
            {'KDD_QUALITY_FEATURES': 'lite,projection'},
            {'KDD_QUALITY_FEATURES': 'lite,repair', 'KDD_REPAIR_LIMIT': '2'},
            {'KDD_QUALITY_FEATURES': 'lite', 'KDD_REPAIR_LIMIT': '1'},
        ):
            with self.subTest(env=bad_env), self.assertRaises(ValueError):
                resolve_quality_settings(bad_env)

        with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': '', 'KDD_REPAIR_LIMIT': '0', 'ASR_BACKEND': 'mock'}):
            id_b0 = run_identity(ROOT)
        with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': 'lite', 'KDD_REPAIR_LIMIT': '0', 'ASR_BACKEND': 'mock'}):
            id_lite = run_identity(ROOT)

        self.assertNotEqual(digest_json(id_b0), digest_json(id_lite))

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            src = tmp / 'src_lite'
            pred = src / 'predictions/task_10/prediction.csv'
            pred.parent.mkdir(parents=True)
            pred.write_text('val\n0\n', encoding='utf-8')
            val = pred.parent / 'validation.json'
            val.write_text(json.dumps({'prediction_sha256': hashlib.sha256(pred.read_bytes()).hexdigest()}), encoding='utf-8')
            write_completion(
                pred.parent,
                digest_json(id_lite),
                validation_summary={'status': 'structural_pass'},
                validation_sha256=hashlib.sha256(val.read_bytes()).hexdigest(),
            )
            atomic_json(src / 'run_manifest.json', {'identity': id_lite, 'identity_sha256': digest_json(id_lite), 'tasks': ['task_10']})
            self.assertEqual(reuse_predictions(tmp / 'dst_same', src, id_lite, ['task_10']), ['task_10'])
            with self.assertRaises(ValueError):
                reuse_predictions(tmp / 'dst_b0', src, id_b0, ['task_10'])

    def test_l1_fresh_interpreter_lite_never_loads_heavy_modules_and_allows_empty_or_zero(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            in_root, _ = _make_task_tree(tmp, 'task_lite_sub', 'How many rows qualify?')
            out_dir = tmp / 'out'
            temp_dir = tmp / 'temp'
            logs_dir = temp_dir / 'logs'
            logs_dir.mkdir(parents=True)

            solver_code = "open('workdir/prediction.csv','w').write('cnt\\n0\\n')"
            script = (
                'import asyncio, json, os, sys\n'
                'from pathlib import Path\n'
                'from types import SimpleNamespace\n'
                'from unittest.mock import patch\n'
                f'sys.path.insert(0, {str(SRC_DIR)!r})\n'
                'import zz_agent_v2\n'
                'from pydantic_ai.messages import ModelResponse, TextPart\n'
                'from pydantic_ai.usage import RequestUsage\n'
                'class AgentStub:\n'
                '    def __init__(self, temp_root):\n'
                '        self.temp_root = temp_root\n'
                '        self._root_capability = SimpleNamespace(capabilities=[])\n'
                '    async def run(self, user_input, *, instructions="", deps=None, message_history=None, usage_limits=None):\n'
                '        task = self.temp_root / "task_lite_sub"\n'
                '        from tools_v2.run_solver_tool import build_run_solver_tool\n'
                f'        (task / "workdir/solver.py").write_text({solver_code!r})\n'
                '        build_run_solver_tool(task, progress=zz_agent_v2.build_solver_agent.call_args.kwargs["progress"])()\n'
                '        m = ModelResponse(parts=[TextPart(content="done")], usage=RequestUsage(input_tokens=5, output_tokens=2), model_name="m")\n'
                '        return SimpleNamespace(output="done", all_messages=lambda: [m])\n'
                'async def _go():\n'
                '    sem = asyncio.Semaphore(1)\n'
                f'    troot = Path({str(temp_dir)!r})\n'
                '    async def _no_doc(*a, **k): return SimpleNamespace(all_doc_stems=[], relevant_docs=[], skipped_docs=[])\n'
                '    async def _no_trel(*a, **k): return SimpleNamespace(all_tables=[], relevant_tables=[], skipped_tables=[], skipped_describe_keys=[])\n'
                '    with patch.object(zz_agent_v2.general_tools, "build_model", return_value="m"), \\\n'
                '         patch.object(zz_agent_v2.general_tools, "build_model_nothink", return_value="m"), \\\n'
                '         patch.object(zz_agent_v2, "run_doc_relevance_async", _no_doc), \\\n'
                '         patch.object(zz_agent_v2, "run_table_relevance_async", _no_trel), \\\n'
                '         patch.object(zz_agent_v2, "build_solver_agent", return_value=AgentStub(troot)):\n'
                '        st = await zz_agent_v2.process_one_task(\n'
                '            Path("task_lite_sub"), semaphore=sem,\n'
                f'            input_base_dir=Path({str(in_root)!r}),\n'
                f'            output_base_dir=Path({str(out_dir)!r}),\n'
                f'            temp_dir=troot, logs_base_dir=Path({str(logs_dir)!r}),\n'
                '        )\n'
                '    heavy = [m for m in ("refine_predictions", "output_contract", "source_checks") if m in sys.modules]\n'
                '    print(json.dumps({"heavy_loaded": heavy, "commit": st["commit_result"], "convergence": st.get("convergence")}))\n'
                'asyncio.run(_go())\n'
            )
            env = dict(os.environ, KDD_QUALITY_FEATURES='lite', KDD_REPAIR_LIMIT='0')
            proc = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, env=env, check=True)
            info = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(info['heavy_loaded'], [])
            self.assertTrue(info['commit']['receipt_eligible'])
            self.assertEqual(info['commit']['validation_summary']['status'], 'structural_pass')

            # Empty business rows (header-only) also structural_pass under lite
            empty_work = tmp / 'workdir'
            empty_out = tmp / 'empty_out'
            empty_work.mkdir()
            solver = empty_work / 'solver.py'
            solver.write_text("open('workdir/prediction.csv','w').write('entity_id\\n')")
            progress = SolverProgressController(task_id='empty', request_cap=10)
            build_run_solver_tool(tmp, progress=progress)()
            c_res = zz_agent_v2.commit_task_prediction(
                task_id='task_empty',
                solver_path=solver,
                execution_hashes=progress.execution_hashes,
                task_work_dir=empty_work,
                task_out_dir=empty_out,
                run_ok=True,
                fallback_ran=False,
                quality_features={'lite'},
            )
            self.assertTrue(c_res['receipt_eligible'])
            self.assertEqual(c_res['validation_summary']['status'], 'structural_pass')


class P12LiteProcessMatrixTests(unittest.IsolatedAsyncioTestCase):
    async def test_l1_b0_lite_paths_fallback_residual_cancel_and_concurrency(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            in_root, _ = _make_task_tree(root, 'task_m', 'How many rows qualify?')
            _make_task_tree(root, 'task_m2', 'List entity ids.')

            async def _no_doc(*a, **k):
                return SimpleNamespace(all_doc_stems=[], relevant_docs=[], skipped_docs=[])

            async def _no_trel(*a, **k):
                return SimpleNamespace(all_tables=[], relevant_tables=[], skipped_tables=[], skipped_describe_keys=[])

            async def _fake_vid(*a, **k):
                return SimpleNamespace(has_video=True, error='', decision='ADOPT', has_displayed_answer=True, confidence='high', evidence_bundle=None, claimed_values=[['00123']], normalized_values=[['00123']], target_columns=['entity_id'], source_frames=[1], distractor_notes='')

            # 1. Compare B0 vs Lite on SQL + exception_residual + subprocess_fallback + video_direct_write
            for mode_name, env_map in (
                ('b0', {'KDD_QUALITY_FEATURES': '', 'KDD_REPAIR_LIMIT': '0'}),
                ('lite', {'KDD_QUALITY_FEATURES': 'lite', 'KDD_REPAIR_LIMIT': '0'}),
            ):
                t_dir = root / f'temp_{mode_name}'
                o_dir = root / f'out_{mode_name}'
                l_dir = t_dir / 'logs'
                l_dir.mkdir(parents=True)

                async def _sql_handler(**kwargs):
                    (t_dir / 'task_m/workdir/solver.py').write_text("open('workdir/prediction.csv','w').write('cnt\\n3\\n')")
                    progress = zz_agent_v2.build_solver_agent.call_args.kwargs.get('progress')
                    build_run_solver_tool(t_dir / 'task_m', progress=progress)()
                    return 'done'

                with patch.dict(os.environ, env_map), \
                     patch.object(zz_agent_v2.general_tools, 'build_model', return_value=_DummyModel()), \
                     patch.object(zz_agent_v2.general_tools, 'build_model_nothink', return_value=_DummyModel()), \
                     patch.object(zz_agent_v2, 'run_doc_relevance_async', _no_doc), \
                     patch.object(zz_agent_v2, 'run_table_relevance_async', _no_trel), \
                     patch.object(zz_agent_v2, 'build_solver_agent', return_value=_FakeAgent(_sql_handler)):
                    st = await zz_agent_v2.process_one_task(
                        Path('task_m'), semaphore=asyncio.Semaphore(1),
                        input_base_dir=in_root, output_base_dir=o_dir, temp_dir=t_dir, logs_base_dir=l_dir,
                    )
                val_path = o_dir / 'task_m/validation.json'
                if mode_name == 'b0':
                    self.assertFalse(val_path.exists())
                else:
                    self.assertTrue(val_path.is_file())
                    self.assertEqual(json.loads(val_path.read_text())['status'], 'structural_pass')
                    self.assertIn('convergence', st)
                self.assertEqual(st['commit_result']['source_kind'], 'sql_solver')
                self.assertTrue(st['commit_result']['receipt_eligible'])

            # 2. Subprocess fallback & exception residual & video_direct_write under lite
            t_fb = root / 'temp_fb'
            o_fb = root / 'out_fb'
            (t_fb / 'logs').mkdir(parents=True)

            async def _fail_no_csv(**kwargs):
                sp = t_fb / 'task_m/workdir/solver.py'
                sp.write_text('from pathlib import Path\nPath("workdir/prediction.csv").write_text("cnt\\n2\\n")\n', encoding='utf-8')
                raise RuntimeError('model_failed')

            with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': 'lite', 'KDD_REPAIR_LIMIT': '0'}), \
                 patch.object(zz_agent_v2, 'MAX_ATTEMPTS', 1), \
                 patch.object(zz_agent_v2.general_tools, 'build_model', return_value=_DummyModel()), \
                 patch.object(zz_agent_v2.general_tools, 'build_model_nothink', return_value=_DummyModel()), \
                 patch.object(zz_agent_v2, 'run_doc_relevance_async', _no_doc), \
                 patch.object(zz_agent_v2, 'run_table_relevance_async', _no_trel), \
                 patch.object(zz_agent_v2, 'build_solver_agent', return_value=_FakeAgent(_fail_no_csv)):
                st_fb = await zz_agent_v2.process_one_task(
                    Path('task_m'), semaphore=asyncio.Semaphore(1),
                    input_base_dir=in_root, output_base_dir=o_fb, temp_dir=t_fb, logs_base_dir=t_fb / 'logs',
                )
            self.assertEqual(st_fb['commit_result']['source_kind'], 'subprocess_fallback')
            self.assertFalse(st_fb['commit_result']['receipt_eligible'])

            t_err = root / 'temp_err'
            o_err = root / 'out_err'
            (t_err / 'logs').mkdir(parents=True)

            async def _fail_with_residual(**kwargs):
                (t_err / 'task_m/workdir/prediction.csv').write_text('cnt\n99\n', encoding='utf-8')
                raise RuntimeError('late_crash')

            with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': 'lite', 'KDD_REPAIR_LIMIT': '0'}), \
                 patch.object(zz_agent_v2, 'MAX_ATTEMPTS', 1), \
                 patch.object(zz_agent_v2.general_tools, 'build_model', return_value=_DummyModel()), \
                 patch.object(zz_agent_v2.general_tools, 'build_model_nothink', return_value=_DummyModel()), \
                 patch.object(zz_agent_v2, 'run_doc_relevance_async', _no_doc), \
                 patch.object(zz_agent_v2, 'run_table_relevance_async', _no_trel), \
                 patch.object(zz_agent_v2, 'build_solver_agent', return_value=_FakeAgent(_fail_with_residual)):
                st_err = await zz_agent_v2.process_one_task(
                    Path('task_m'), semaphore=asyncio.Semaphore(1),
                    input_base_dir=in_root, output_base_dir=o_err, temp_dir=t_err, logs_base_dir=t_err / 'logs',
                )
            self.assertEqual(st_err['commit_result']['source_kind'], 'exception_residual')
            self.assertFalse(st_err['commit_result']['receipt_eligible'])

            # CancelledError propagation in lite mode
            t_can = root / 'temp_can'
            o_can = root / 'out_can'
            (t_can / 'logs').mkdir(parents=True)

            async def _cancel_handler(**kwargs):
                raise asyncio.CancelledError()

            with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': 'lite', 'KDD_REPAIR_LIMIT': '0'}), \
                 patch.object(zz_agent_v2.general_tools, 'build_model', return_value=_DummyModel()), \
                 patch.object(zz_agent_v2.general_tools, 'build_model_nothink', return_value=_DummyModel()), \
                 patch.object(zz_agent_v2, 'run_doc_relevance_async', _no_doc), \
                 patch.object(zz_agent_v2, 'run_table_relevance_async', _no_trel), \
                 patch.object(zz_agent_v2, 'build_solver_agent', return_value=_FakeAgent(_cancel_handler)):
                with self.assertRaises(asyncio.CancelledError):
                    await zz_agent_v2.process_one_task(
                        Path('task_m'), semaphore=asyncio.Semaphore(1),
                        input_base_dir=in_root, output_base_dir=o_can, temp_dir=t_can, logs_base_dir=t_can / 'logs',
                    )

            # Video direct write + concurrent two-task isolation
            t_cc = root / 'temp_cc'
            o_cc = root / 'out_cc'
            (t_cc / 'logs').mkdir(parents=True)

            async def _vid_handler(**kwargs):
                if 'List entity ids.' in str(kwargs.get('user_input', '')):
                    (t_cc / 'task_m2/workdir/prediction.csv').write_text('entity_id\n00123\n', encoding='utf-8')
                else:
                    (t_cc / 'task_m/workdir/prediction.csv').write_text('entity_id\n00456\n', encoding='utf-8')
                return 'done'

            def _fake_parts(tdir, **k):
                return ['frame0'] if Path(tdir).name == 'task_m' else []

            with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': 'lite', 'KDD_REPAIR_LIMIT': '0'}), \
                 patch.object(zz_agent_v2.general_tools, 'build_model', return_value=_DummyModel()), \
                 patch.object(zz_agent_v2.general_tools, 'build_model_nothink', return_value=_DummyModel()), \
                 patch.object(zz_agent_v2, 'video_parts_for_task', _fake_parts), \
                 patch.object(zz_agent_v2, 'run_video_result_voted', _fake_vid), \
                 patch.object(zz_agent_v2, 'run_doc_relevance_async', _no_doc), \
                 patch.object(zz_agent_v2, 'run_table_relevance_async', _no_trel), \
                 patch.object(zz_agent_v2, 'build_solver_agent', return_value=_FakeAgent(_vid_handler)):
                res1, res2 = await asyncio.gather(
                    zz_agent_v2.process_one_task(Path('task_m'), semaphore=asyncio.Semaphore(2), input_base_dir=in_root, output_base_dir=o_cc, temp_dir=t_cc, logs_base_dir=t_cc / 'logs'),
                    zz_agent_v2.process_one_task(Path('task_m2'), semaphore=asyncio.Semaphore(2), input_base_dir=in_root, output_base_dir=o_cc, temp_dir=t_cc, logs_base_dir=t_cc / 'logs'),
                )
            self.assertEqual(res1['commit_result']['source_kind'], 'video_direct_write')
            self.assertTrue(res1['commit_result']['receipt_eligible'])
            self.assertFalse(res2['commit_result']['receipt_eligible'])
            self.assertEqual(res2['task_id'], 'task_m2')

    async def test_p13_05_video_scope_unit_mismatch_and_direct_write_guards(self):
        from agents_v2 import video_result_agent as vra

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            in_root, task_dir = _make_task_tree(root, 'task_vid5', 'How many companies qualify?')
            (task_dir / 'context/video').mkdir(parents=True)
            (task_dir / 'context/video/briefing.mp4').write_bytes(b'fake-mp4')

            # 1. Unit / window inconsistency MUST force RECOMPUTE even if Step 3 suggests ADOPT
            fake_parts = ['frame0']
            steps = [
                vra.VideoClaim(
                    has_displayed_answer=True,
                    claimed_values=[['36']],
                    source_frames=['frame0'],
                    distractor_notes='',
                ),
                vra.AnswerShape(
                    target_columns=['company_count'],
                    unit_consistent=False,
                    normalized_values=[['36']],
                    note='video shows sample / different unit without conversion',
                ),
                vra.Decision(
                    decision='ADOPT',
                    confidence=0.9,
                    reason='hallucinated adopt despite unit mismatch',
                ),
            ]
            step_iter = iter(steps)

            class _FakeAgentRun:
                def __init__(self, *a, **kw):
                    pass

                async def run(self, *a, **kw):
                    val = next(step_iter)
                    if isinstance(val, Exception):
                        raise val
                    return SimpleNamespace(output=val, all_messages=lambda: [])

            with patch.object(vra, 'Agent', _FakeAgentRun):
                res_unit = await vra.run_video_result_async(
                    task_dir=task_dir,
                    model=_DummyModel(),
                    video_parts=fake_parts,
                    knowledge_md='单位：亿元',
                    schema_preview='items(entity_id, amt)',
                )
            self.assertTrue(res_unit.has_video)
            self.assertEqual(res_unit.error, '')
            self.assertEqual(res_unit.decision, 'RECOMPUTE')
            self.assertFalse(res_unit.has_displayed_answer)

            # 1b. Same-count different entities / partial sample & step2 failure must NOT adopt
            steps_s2fail = iter([
                vra.VideoClaim(
                    has_displayed_answer=True,
                    claimed_values=[['EntityA'], ['EntityB'], ['EntityC']],
                    source_frames=['frame0'],
                    distractor_notes='sample preview rows only',
                ),
                RuntimeError('step2 timeout'),
                vra.Decision(decision='ADOPT', confidence=0.8, reason='unverified step3 adopt'),
            ])
            step_iter = steps_s2fail
            with patch.object(vra, 'Agent', _FakeAgentRun):
                res_s2fail = await vra.run_video_result_async(
                    task_dir=task_dir,
                    model=_DummyModel(),
                    video_parts=fake_parts,
                    knowledge_md='全库包含1000条',
                    schema_preview='items(entity_id, amt)',
                )
            self.assertTrue(res_s2fail.has_video)
            self.assertEqual(res_s2fail.decision, 'RECOMPUTE')
            self.assertFalse(res_s2fail.has_displayed_answer)

            # 2. Verify STEP1/STEP3 prompts preserve concise Champion self-check without prompt bloat
            self.assertIn('完整性自检', vra.STEP1_INSTRUCTION)
            self.assertIn('不完整', vra.STEP1_INSTRUCTION)
            self.assertIn('RECOMPUTE', vra.STEP3_INSTRUCTION)

            # 3. Real process_one_task: RECOMPUTE cannot obtain video_direct_write receipt,
            #    and ADOPT cannot overwrite an executed SQL candidate
            async def _no_doc(*a, **k):
                return SimpleNamespace(all_doc_stems=[], relevant_docs=[], skipped_docs=[])

            async def _no_trel(*a, **k):
                return SimpleNamespace(all_tables=[], relevant_tables=[], skipped_tables=[], skipped_describe_keys=[])

            async def _vid_recompute(*a, **k):
                return SimpleNamespace(
                    has_video=True, error='', decision='RECOMPUTE', has_displayed_answer=False,
                    confidence=1.0, claimed_values=[], normalized_values=[], target_columns=[],
                    source_frames=[], distractor_notes='',
                )

            async def _vid_adopt(*a, **k):
                return SimpleNamespace(
                    has_video=True, error='', decision='ADOPT', has_displayed_answer=True,
                    confidence=0.95, claimed_values=[['36']], normalized_values=[['36']],
                    target_columns=['company_count'], source_frames=['frame0'], distractor_notes='',
                )

            captured_vid_instr: list[str] = []

            async def _recompute_direct_attempt(**kwargs):
                captured_vid_instr.append(str(kwargs.get('instructions', '')))
                (root / 't_rec/task_vid5/workdir/prediction.csv').write_text('cnt\n36\n', encoding='utf-8')
                return 'done'

            with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': 'lite', 'KDD_REPAIR_LIMIT': '0'}), \
                 patch.object(zz_agent_v2.general_tools, 'build_model', return_value=_DummyModel()), \
                 patch.object(zz_agent_v2.general_tools, 'build_model_nothink', return_value=_DummyModel()), \
                 patch.object(zz_agent_v2, 'video_parts_for_task', return_value=['frame0']), \
                 patch.object(zz_agent_v2, 'run_video_result_voted', _vid_recompute), \
                 patch.object(zz_agent_v2, 'run_doc_relevance_async', _no_doc), \
                 patch.object(zz_agent_v2, 'run_table_relevance_async', _no_trel), \
                 patch.object(zz_agent_v2, 'build_solver_agent', return_value=_FakeAgent(_recompute_direct_attempt)):
                st_rec = await zz_agent_v2.process_one_task(
                    Path('task_vid5'), semaphore=asyncio.Semaphore(1),
                    input_base_dir=in_root, output_base_dir=root / 'out_rec',
                    temp_dir=root / 't_rec', logs_base_dir=root / 't_rec/logs',
                )
            self.assertEqual(st_rec['commit_result']['source_kind'], 'direct_or_unmodified_solver')
            self.assertFalse(st_rec['commit_result']['receipt_eligible'])
            self.assertTrue(captured_vid_instr and '视频题规则' in captured_vid_instr[0])
            self.assertNotIn('5. **区分视频角色与输出粒度**', captured_vid_instr[0])

            # Executed SQL candidate takes priority over ADOPT hint (not mislabeled video_direct_write)
            async def _sql_overrides_adopt(**kwargs):
                tpath = root / 't_sql/task_vid5'
                (tpath / 'workdir/solver.py').write_text("open('workdir/prediction.csv','w').write('cnt\\n42\\n')", encoding='utf-8')
                progress = zz_agent_v2.build_solver_agent.call_args.kwargs.get('progress')
                build_run_solver_tool(tpath, progress=progress)()
                return 'done'

            with patch.dict(os.environ, {'KDD_QUALITY_FEATURES': 'lite', 'KDD_REPAIR_LIMIT': '0'}), \
                 patch.object(zz_agent_v2.general_tools, 'build_model', return_value=_DummyModel()), \
                 patch.object(zz_agent_v2.general_tools, 'build_model_nothink', return_value=_DummyModel()), \
                 patch.object(zz_agent_v2, 'video_parts_for_task', return_value=['frame0']), \
                 patch.object(zz_agent_v2, 'run_video_result_voted', _vid_adopt), \
                 patch.object(zz_agent_v2, 'run_doc_relevance_async', _no_doc), \
                 patch.object(zz_agent_v2, 'run_table_relevance_async', _no_trel), \
                 patch.object(zz_agent_v2, 'build_solver_agent', return_value=_FakeAgent(_sql_overrides_adopt)):
                st_sql = await zz_agent_v2.process_one_task(
                    Path('task_vid5'), semaphore=asyncio.Semaphore(1),
                    input_base_dir=in_root, output_base_dir=root / 'out_sql',
                    temp_dir=root / 't_sql', logs_base_dir=root / 't_sql/logs',
                )
            self.assertEqual(st_sql['commit_result']['source_kind'], 'sql_solver')
            self.assertTrue(st_sql['commit_result']['receipt_eligible'])
            self.assertEqual((root / 'out_sql/task_vid5/prediction.csv').read_text(encoding='utf-8'), 'cnt\n42\n')


class P12ConvergenceStaticToolsTests(unittest.IsolatedAsyncioTestCase):
    async def test_l2_mock_transport_static_tools_and_recovery_and_prompt_parity(self):
        _state_cache.clear()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _, task_dir = _make_task_tree(root, 'task_conv', 'List distinct entity_id ordered by amt DESC.')
            generate_solver_scaffold(task_dir)
            local_backend = build_workdir_local_backend(task_dir)
            deps = create_default_deps(local_backend)

            # cap=12, reserve=7 -> turns 1..4 (rem 11..8) normal; turn 5 (rem=7 <= 7) narrowed, with budget left for recovery!
            progress = SolverProgressController(task_id='task_conv', request_cap=12, reserve_requests=7)
            captured_payloads: list[dict] = []
            explore_sql_execs = {'count': 0}

            import tools_v2.explore_tool as et
            orig_run_explore = et._run_explore

            def _counting_run_explore(*args, **kwargs):
                explore_sql_execs['count'] += 1
                return orig_run_explore(*args, **kwargs)

            call_idx = {'n': 0}

            async def _transport_handler(request: httpx.Request) -> httpx.Response:
                body = json.loads(request.content.decode('utf-8'))
                captured_payloads.append(body)
                idx = call_idx['n']
                call_idx['n'] += 1

                def _tool_resp(calls):
                    return httpx.Response(200, json={
                        'id': f'r_{idx}',
                        'object': 'chat.completion',
                        'created': 1700000000,
                        'model': 'ecnu-plus',
                        'choices': [{
                            'index': 0,
                            'finish_reason': 'tool_calls',
                            'message': {
                                'role': 'assistant',
                                'content': None,
                                'tool_calls': [
                                    {
                                        'id': f'call_{idx}_{j}',
                                        'type': 'function',
                                        'function': {'name': name, 'arguments': json.dumps(args)},
                                    }
                                    for j, (name, args) in enumerate(calls)
                                ],
                            },
                        }],
                        'usage': {'prompt_tokens': 100, 'completion_tokens': 20, 'total_tokens': 120},
                    })

                if idx < 4:
                    # Normal explore stage (4 distinct unique queries -> reaches rem=4 -> narrowed)
                    return _tool_resp([('explore_data', {'sql': f'SELECT entity_id, amt FROM df_items LIMIT {idx + 1}'})])
                if idx == 4:
                    # Narrowed stage: explore_data attempted -> must be rejected BEFORE executing SQL!
                    return _tool_resp([('explore_data', {'sql': 'SELECT COUNT(*) FROM df_items'})])
                if idx == 5:
                    # Read solver to inspect exact lines
                    return _tool_resp([('read_solver', {'offset': 0, 'limit': 200})])
                if idx == 6:
                    # Edit solver with intentional missing column 'wrong_col'
                    solver_lines = (task_dir / 'workdir/solver.py').read_text(encoding='utf-8')
                    from pydantic_ai_backends import hashline
                    target_line_no = None
                    target_hash = None
                    for ln, line in enumerate(solver_lines.splitlines(), 1):
                        if 'result = None' in line:
                            target_line_no = ln
                            target_hash = hashline.line_hash(line)
                            break
                    assert target_line_no is not None
                    return _tool_resp([(
                        'edit_solver',
                        {
                            'start_line': target_line_no,
                            'start_hash': target_hash,
                            'new_content': 'result = run_sql("""SELECT wrong_col FROM df_items""")',
                        },
                    )])
                if idx == 7:
                    # run_solver fails with Binder Error -> grants 1 recovery slot!
                    return _tool_resp([('run_solver', {})])
                if idx == 8:
                    # Recovery stage: 1 allowed explore_data executes SQL cleanly!
                    return _tool_resp([('explore_data', {'sql': 'SELECT DISTINCT entity_id, amt FROM df_items'})])
                if idx == 9:
                    # Edit with valid SQL & run_solver in batch!
                    solver_lines = (task_dir / 'workdir/solver.py').read_text(encoding='utf-8')
                    from pydantic_ai_backends import hashline
                    target_line_no = None
                    target_hash = None
                    for ln, line in enumerate(solver_lines.splitlines(), 1):
                        if 'wrong_col' in line:
                            target_line_no = ln
                            target_hash = hashline.line_hash(line)
                            break
                    assert target_line_no is not None
                    return _tool_resp([(
                        'edit_solver',
                        {
                            'start_line': target_line_no,
                            'start_hash': target_hash,
                            'new_content': 'result = run_sql("""SELECT DISTINCT entity_id FROM df_items ORDER BY amt DESC NULLS LAST""")',
                        },
                    )])
                if idx == 10:
                    return _tool_resp([('run_solver', {})])
                return httpx.Response(200, json={
                    'id': f'r_{idx}',
                    'object': 'chat.completion',
                    'created': 1700000000,
                    'model': 'ecnu-plus',
                    'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': 'done'}}],
                    'usage': {'prompt_tokens': 100, 'completion_tokens': 10, 'total_tokens': 110},
                })

            client = httpx.AsyncClient(transport=httpx.MockTransport(_transport_handler))
            provider = OpenAIProvider(base_url='https://offline.mock/v1', api_key='offline', http_client=client)
            model = OpenAIChatModel('ecnu-plus', provider=provider)
            with patch.object(et, '_run_explore', side_effect=_counting_run_explore):
                agent = build_solver_agent(task_dir, model=model, progress=progress, solver_prompt='p13')
                agent._root_capability.capabilities.append(zz_agent_v2._make_round_hooks('task_conv', progress=progress))
                res = await agent.run('Run solver', deps=deps)
            await client.aclose()

            self.assertEqual(res.output, 'done')
            self.assertTrue((task_dir / 'workdir/prediction.csv').is_file())
            # Normal (4) + rejected (0 SQL exec!) + recovery (1) = 5 SQL executions (NOT 6!)
            self.assertEqual(explore_sql_execs['count'], 5)
            self.assertEqual(progress.rejected_explore_calls, 1)
            self.assertEqual(progress.recovery_grants, 1)

            # Assert 100% static serialized tools list, order, and schema across ALL turns (normal, narrow, recovery)!
            tool_fingerprints = [
                hashlib.sha256(json.dumps(p.get('tools'), sort_keys=True).encode('utf-8')).hexdigest()
                for p in captured_payloads
            ]
            tool_names_per_req = [[t['function']['name'] for t in p.get('tools', [])] for p in captured_payloads]
            self.assertTrue(len(captured_payloads) >= 10)
            self.assertEqual(len(set(tool_fingerprints)), 1)
            self.assertEqual(tool_names_per_req[0][:4], ['explore_data', 'run_solver', 'read_solver', 'edit_solver'])
            self.assertEqual(len(set(tuple(x) for x in tool_names_per_req)), 1)

            # L3 check: verify final serialized system instruction sent in HTTP payload has NO conflicts
            sys_msgs = [m['content'] for m in captured_payloads[0]['messages'] if m.get('role') == 'system']
            full_sys = '\n'.join(str(x) for x in sys_msgs)
            b0_full = build_solver_system_instruction(task_dir)
            self.assertLess(len(full_sys), len(b0_full))
            for conflict_phrase in (
                '最终评分忽略列名和行顺序',
                '对某列进行排序时, 务必要排除掉null值',
                '保存前自检:',
                '连续多次编辑文件时,下一次编辑前必须要先 read_solver',
            ):
                self.assertNotIn(conflict_phrase, full_sys)
                self.assertIn(conflict_phrase, b0_full)

    async def test_l2_long_explore_vs_no_progress_concurrent_recovery_and_batch_turns(self):
        # 1. Legitimate >20 unique explores under cap=80 must NOT trigger cutoff
        prog_long = SolverProgressController(task_id='t_long', request_cap=80)
        for i in range(26):
            allowed, _ = prog_long.acquire_explore_slot()
            self.assertTrue(allowed)
            prog_long.note_explore_call(f'SELECT col_{i} FROM t_{i}', 'ok')
            prog_long.after_model_request(['explore_data'])
        self.assertFalse(prog_long.narrowed)
        prog_long.before_model_request()

        # 2. Parameter-varying repeated explore loop without edits triggers narrowing + bounded stop
        prog_loop = SolverProgressController(task_id='t_loop', request_cap=80)
        with self.assertRaises(SolverConvergenceStop):
            for i in range(25):
                prog_loop.before_model_request()
                prog_loop.after_model_request(['explore_data'])
                ok, _ = prog_loop.acquire_explore_slot()
                if ok:
                    prog_loop.note_explore_call(f'SELECT * FROM tx WHERE id = {i}', 'ok')
        self.assertTrue(prog_loop.narrowed)
        self.assertTrue(prog_loop.stop_reason)

        # 3. Multi-tool single response counts 1 model request and N tool calls
        prog_batch = SolverProgressController(task_id='t_batch', request_cap=10)
        prog_batch.after_model_request(['explore_data', 'explore_data', 'read_solver'])
        self.assertEqual(prog_batch.model_requests, 1)
        self.assertEqual(prog_batch.tool_calls, 3)

        # 4. Concurrent recovery budget atomicity (budget=1 shared by 2 parallel calls)
        prog_conc = SolverProgressController(task_id='t_conc', request_cap=10)
        prog_conc.narrowed = True
        prog_conc.note_run_result(status='FAILED', output_text='Binder Error: column missing')
        self.assertEqual(prog_conc.recovery_explore_budget, 1)
        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(prog_conc.acquire_explore_slot)
            f2 = pool.submit(prog_conc.acquire_explore_slot)
            outcomes = sorted([f1.result()[0], f2.result()[0]])
        self.assertEqual(outcomes, [False, True])
        self.assertEqual(prog_conc.recovery_explore_budget, 0)

        # 5. Syntax error / no-op edit does NOT reset consecutive stall
        prog_noop = SolverProgressController(task_id='t_noop', request_cap=20)
        prog_noop.before_model_request()
        prog_noop.after_model_request(['edit_solver'])
        prog_noop.note_edit_result(success=True, new_text='x = 1')
        prog_noop.before_model_request()
        self.assertEqual(prog_noop.consecutive_no_progress_turns, 0)
        prog_noop.after_model_request(['edit_solver'])
        prog_noop.note_edit_result(success=True, new_text='x = 1')  # no-op same hash
        prog_noop.before_model_request()
        self.assertEqual(prog_noop.consecutive_no_progress_turns, 1)
        prog_noop.after_model_request(['edit_solver'])
        prog_noop.note_edit_result(success=False)  # syntax error
        prog_noop.before_model_request()
        self.assertEqual(prog_noop.consecutive_no_progress_turns, 2)


class P12OutputFidelityTests(unittest.TestCase):
    def test_failed_stale_and_changed_solver_cannot_get_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            task = Path(tmp)
            work = task / 'workdir'
            work.mkdir()
            solver = work / 'solver.py'
            prediction = work / 'prediction.csv'
            progress = SolverProgressController(task_id='fresh', request_cap=10)
            run = build_run_solver_tool(task, progress=progress)
            script = "open('workdir/prediction.csv','w').write('cnt\\n3\\n')"
            solver.write_text(script)
            self.assertIn('[run_solver] OK', run())
            solver.write_text('pass')
            receipt = zz_agent_v2.commit_task_prediction(
                task_id='fresh', task_work_dir=work, task_out_dir=task / 'out',
                solver_path=solver, execution_hashes=progress.execution_hashes,
                quality_features={'lite'}, run_ok=True, fallback_ran=False)
            self.assertFalse(receipt['receipt_eligible'])
            self.assertIn('NO OUTPUT', run(inspect=False))
            self.assertFalse(prediction.exists())
            solver.write_text(script + '\nraise SystemExit(1)')
            self.assertIn('FAILED', run())
            self.assertFalse(prediction.exists())
            self.assertIsNone(progress.execution_hashes)

    def test_batch_rejections_allow_feedback_before_early_stop(self):
        progress = SolverProgressController(task_id='batch', request_cap=10, reserve_requests=2)
        for turn in range(7):
            progress.before_model_request()
            progress.after_model_request(['explore_data'])
            self.assertTrue(progress.acquire_explore_slot()[0])
            progress.note_explore_call(f'SELECT field_{turn}', 'ok')
        progress.before_model_request()
        progress.after_model_request(['explore_data'] * 3)
        for attempt in range(3):
            self.assertFalse(progress.acquire_explore_slot()[0])
        progress.before_model_request()
        self.assertEqual(progress.stalled_turns_after_narrow, 1)

    def test_lite_scaffold_explicit_business_columns(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, KDD_QUALITY_FEATURES='lite'):
            task = Path(tmp)
            (task / 'context').mkdir()
            solver = generate_solver_scaffold(task)
            query = "SELECT * FROM (VALUES (1,'00123','NA','二零二一年九月三十日'), (1,'00123','NA','二零二一年九月三十日'), (2,'00456',NULL,'2021-10-01')) AS records(record_id,code,tag,dt) ORDER BY record_id"
            code = solver.read_text().replace('result = None  # TODO', f'result = run_sql({query!r})  # TODO')
            solver.write_text(code.replace('pred_df = result  # TODO', 'pred_df = result[["record_id", "code", "tag", "dt"]]  # TODO'))
            result = build_run_solver_tool(task)()
            self.assertIn('[run_solver] OK', result)
            self.assertEqual((task / 'workdir/prediction.csv').read_text().splitlines(), [
                'record_id,code,tag,dt', '1,00123,NA,二零二一年九月三十日',
                '1,00123,NA,二零二一年九月三十日', '2,00456,,2021-10-01',
            ])

    def test_l3_record_id_notice_nonblocking_and_lossless_projection_cn_en(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Only record_id returned when business fields wanted -> advisory notice, NOT rejected
            t1 = root / 't1'
            (t1 / 'workdir').mkdir(parents=True)
            (t1 / 'task.json').write_text(json.dumps({'question': '列出满足条件的基金简称'}), encoding='utf-8')
            p1 = t1 / 'workdir/prediction.csv'
            p1.write_text('record_id\n10\n20\n', encoding='utf-8')
            msg1 = _inspect_prediction(p1, 5, task_dir=t1)
            self.assertIn('[run_solver] OK', msg1)
            self.assertIn("仅输出内部列 'record_id'", msg1)

            # Explicit record_id requested -> NO spurious warning and contract protects ID
            t2 = root / 't2'
            (t2 / 'workdir').mkdir(parents=True)
            (t2 / 'task.json').write_text(json.dumps({'question': 'Return the record id and code verbatim.'}), encoding='utf-8')
            p2 = t2 / 'workdir/prediction.csv'
            p2.write_text('record_id\n00123\n', encoding='utf-8')
            msg2 = _inspect_prediction(p2, 5, task_dir=t2)
            self.assertNotIn("仅输出内部列 'record_id'", msg2)


            # Ambiguous same-name entities & unmapped cols kept lossless without silent dedup
            contract = extract_minimal_contract('列出公司简称和数值，允许重复')
            self.assertTrue(contract.allow_duplicates)

    def test_p13_01_prompt_scaffold_fidelity_and_submission_guards(self):
        from agents_v2.solver_agent import _SYSTEM_INSTRUCTION_STATIC
        import tools_v2.describe_tool as dt

        with tempfile.TemporaryDirectory() as tmp:
            task = Path(tmp)
            (task / 'context').mkdir()
            (task / 'task.json').write_text(json.dumps({'question': '列出满足条件的名称'}), encoding='utf-8')
            b0_instr = build_solver_system_instruction(task)
            self.assertEqual(b0_instr, _SYSTEM_INSTRUCTION_STATIC.format(dir_tree=dt.generate_dir_tree(task)))
            lite_instr = build_solver_system_instruction(task, solver_prompt='p13')
            self.assertIn('默认只输出该目标指标列', lite_instr)
            self.assertIn('先判断题型, 分三类:', lite_instr)
            self.assertIn('仅当题目要求定位实体', lite_instr)
            self.assertNotIn('最终评分忽略列名和行顺序', lite_instr)
            self.assertNotIn('对某列进行排序时, 务必要排除掉null值', lite_instr)
            self.assertLess(len(lite_instr), len(b0_instr))

            p14_instr = build_solver_system_instruction(task, solver_prompt='p14')
            self.assertIn('默认只输出该目标指标列', p14_instr)
            self.assertIn('先判断题型, 分三类:', p14_instr)
            self.assertIn('目标总体与关联顺序', p14_instr)
            self.assertIn('前 N 个位置与前 N 个不同值', p14_instr)
            self.assertIn('数实体按非空稳定键去重', p14_instr)
            self.assertIn('多指标最大最小值时每组一行', p14_instr)
            self.assertNotIn('数实体按非空稳定键去重', lite_instr)
            self.assertLess(len(p14_instr) - len(lite_instr), 220)

            solver = generate_solver_scaffold(task)
            scaffold_text = solver.read_text(encoding='utf-8')
            self.assertIn('TODO: 根据 question 和 knowledge.md 理解任务', scaffold_text)
            self.assertNotIn('要求ID则保留', scaffold_text)

            # Real DuckDB run where result keeps helper sort_key/record_id and pred_df projects final columns
            query = (
                "SELECT * FROM (VALUES "
                "(1, 20, '00123', 'Alpha', 'NA'), "
                "(2, 10, '00456', 'Alpha', ''), "
                "(3, 30, '00789', 'Beta', NULL)"
                ") AS records(record_id, sort_order, code, name, tag) ORDER BY sort_order ASC"
            )
            code = scaffold_text.replace('result = None  # TODO', f'result = run_sql({query!r})  # TODO')
            code = code.replace('pred_df = result  # TODO', 'pred_df = result[["code", "name", "tag"]]  # TODO')
            solver.write_text(code, encoding='utf-8')

            progress = SolverProgressController(task_id='p13_01', request_cap=10)
            run = build_run_solver_tool(task, progress=progress)
            self.assertIn('[run_solver] OK', run())
            pred_file = task / 'workdir/prediction.csv'
            self.assertEqual(
                pred_file.read_text(encoding='utf-8').splitlines(),
                ['code,name,tag', '00456,Alpha,', '00123,Alpha,NA', '00789,Beta,'],
            )
            c_ok = zz_agent_v2.commit_task_prediction(
                task_id='p13_01', task_work_dir=task / 'workdir', task_out_dir=task / 'out_ok',
                solver_path=solver, execution_hashes=progress.execution_hashes,
                quality_features={'lite'}, run_ok=True, fallback_ran=False,
            )
            self.assertTrue(c_ok['receipt_eligible'])

            # Stale CSV written manually without run_solver cannot obtain receipt under lite
            pred_file.write_text('code\n00999\n', encoding='utf-8')
            c_stale = zz_agent_v2.commit_task_prediction(
                task_id='p13_01', task_work_dir=task / 'workdir', task_out_dir=task / 'out_stale',
                solver_path=solver, execution_hashes=progress.execution_hashes,
                quality_features={'lite'}, run_ok=True, fallback_ran=False,
            )
            self.assertFalse(c_stale['receipt_eligible'])

            # Non-ADOPT video_direct_write flag (e.g. RECOMPUTE path cannot mark video_direct_write=True)
            c_no_vid = zz_agent_v2.commit_task_prediction(
                task_id='p13_01', task_work_dir=task / 'workdir', task_out_dir=task / 'out_novid',
                solver_path=solver, execution_hashes=None,
                quality_features={'lite'}, run_ok=True, fallback_ran=False, video_direct_write=False,
            )
            self.assertFalse(c_no_vid['receipt_eligible'])

    def test_p13_03_duckdb_join_coverage_diagnosis_and_static_tool_parity(self):
        from tools_v2.explore_tool import _get_state, _run_explore, diagnose_join_coverage
        _state_cache.clear()
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp) / 'task_join'
            ctx = tdir / 'context'
            ctx.mkdir(parents=True)
            # 1. Partial coverage doc/supp vs main DB table + NULL keys + 1:N + composite keys + ambiguous primary
            (ctx / 'main_funds.csv').write_text(
                'InnerCode,SecuAbbr\n' + '\n'.join(f'{i},Fund{i}' for i in range(1, 21)) + '\n,NoCode\n',
                encoding='utf-8',
            )
            (ctx / 'supp_sample.csv').write_text(
                'InnerCode,Note\n1,A\n2,B\n3,C\n',
                encoding='utf-8',
            )
            (ctx / 'one_to_many.csv').write_text(
                'InnerCode,Hold\n1,H1\n1,H2\n2,H3\n',
                encoding='utf-8',
            )
            (ctx / 'sym_left.csv').write_text(
                'k1,k2,v\n1,a,10\n2,b,20\n3,c,30\n4,d,40\n',
                encoding='utf-8',
            )
            (ctx / 'sym_right.csv').write_text(
                'k1,k2,w\n3,c,300\n4,d,400\n5,e,500\n6,f,600\n',
                encoding='utf-8',
            )
            st = _get_state(tdir)

            # Case A: supplementary table partial coverage + NULL keys (15 unmatched on left? 17 unmatched + 1 null)
            sql_partial = 'SELECT m.InnerCode, s.Note FROM main_funds m JOIN supp_sample s ON m.InnerCode = s.InnerCode'
            d_part = diagnose_join_coverage(st, sql_partial, joined_total=3)
            self.assertIsNotNone(d_part)
            self.assertIn('partial_coverage_drop', d_part['flags'])
            self.assertIn('null_keys_present', d_part['flags'])
            self.assertEqual(d_part['left']['null_key_rows'], 1)
            self.assertEqual(d_part['left']['unmatched_keys'], 17)
            with patch('tools_v2.explore_tool._diagnose_join_coverage_unlocked') as diagnostic:
                plain = _run_explore(tdir, sql_partial)
                diagnostic.assert_not_called()
            self.assertNotIn('[join_check]', plain)
            out_part = _run_explore(tdir, sql_partial, join_diagnostics=True)
            self.assertIn('rows_returned=3/3', out_part)  # Never rewrites INNER JOIN to LEFT JOIN!
            self.assertIn('[join_check]', out_part)

            # Case B: legitimate 1:N expansion (does not block or force DISTINCT)
            sql_1n = 'SELECT s.InnerCode, o.Hold FROM supp_sample s JOIN one_to_many o ON s.InnerCode = o.InnerCode'
            d_1n = diagnose_join_coverage(st, sql_1n, joined_total=3)
            self.assertIsNotNone(d_1n)
            self.assertIn('one_to_many_expansion', d_1n['flags'])
            out_1n = _run_explore(tdir, sql_1n, join_diagnostics=True)
            self.assertIn('rows_returned=3/3', out_1n)

            # Case C: composite key + symmetric partial overlap -> neutral primary_table='unspecified'
            sql_comp = 'SELECT l.k1, l.k2, l.v, r.w FROM sym_left l JOIN sym_right r ON l.k1 = r.k1 AND l.k2 = r.k2'
            d_comp = diagnose_join_coverage(st, sql_comp, joined_total=2)
            self.assertIsNotNone(d_comp)
            self.assertEqual(d_comp['primary_table'], 'unspecified')
            self.assertEqual(d_comp['key_containment'], 'partial_overlap')
            self.assertEqual(d_comp['cardinality'], '1:1')
            self.assertEqual(d_comp['matched_keys'], 2)
            self.assertGreaterEqual(d_comp['diag_elapsed_ms'], 0)
            self.assertGreater(d_comp['note_len'], 20)
            out_comp = _run_explore(tdir, sql_comp, join_diagnostics=True)
            self.assertIn('rows_returned=2/2', out_comp)

            # Case D: clean LEFT JOIN suppresses drop warning while preserving exact rows
            sql_left = 'SELECT m.InnerCode, s.Note FROM main_funds m LEFT JOIN supp_sample s ON m.InnerCode = s.InnerCode'
            d_left = diagnose_join_coverage(st, sql_left, joined_total=21)
            self.assertIsNotNone(d_left)
            self.assertNotIn('partial_coverage_drop', d_left['flags'])

            # Case E: filtered WHERE intersection labels scope='base_tables_unfiltered' without joined_rows
            sql_where = 'SELECT m.InnerCode, s.Note FROM main_funds m JOIN supp_sample s ON m.InnerCode = s.InnerCode WHERE s.Note = \'A\''
            d_where = diagnose_join_coverage(st, sql_where, joined_total=1)
            self.assertIsNotNone(d_where)
            self.assertEqual(d_where['scope'], 'base_tables_unfiltered')
            self.assertIsNone(d_where['joined_rows'])
            self.assertIn('scope=base_tables_unfiltered', d_where['note'])
            self.assertNotIn('joined_rows=', d_where['note'])

            # Case F: M:N expansion & zero_match disjoint & CTE skip
            (ctx / 'mn_left.csv').write_text('k,a\n1,x\n1,y\n2,z\n', encoding='utf-8')
            (ctx / 'mn_right.csv').write_text('k,b\n1,u\n1,v\n9,w\n', encoding='utf-8')
            (ctx / 'disj_right.csv').write_text('k,b\n99,u\n100,v\n', encoding='utf-8')
            _state_cache.clear()
            st2 = _get_state(tdir)
            d_mn = diagnose_join_coverage(st2, 'SELECT l.k, r.b FROM mn_left l JOIN mn_right r ON l.k = r.k', joined_total=4)
            self.assertEqual(d_mn['cardinality'], 'M:N')
            self.assertIn('many_to_many_expansion', d_mn['flags'])
            d_zero = diagnose_join_coverage(st2, 'SELECT l.k, r.b FROM mn_left l JOIN disj_right r ON l.k = r.k', joined_total=0)
            self.assertEqual(d_zero['key_containment'], 'disjoint')
            self.assertIn('zero_match', d_zero['flags'])
            self.assertIsNone(diagnose_join_coverage(st2, 'WITH c AS (SELECT * FROM mn_left) SELECT c.k FROM c JOIN mn_right r ON c.k = r.k'))

            # Case G: join_diagnostics=False causes ZERO extra DuckDB queries
            st2.all_columns()  # warm lazy column cache once
            orig_conn = st2.conn
            exec_counter = {'n': 0}

            class _CountingConn:
                def execute(self, *a, **kw):
                    exec_counter['n'] += 1
                    return orig_conn.execute(*a, **kw)

            st2.conn = _CountingConn()
            try:
                exec_counter['n'] = 0
                _run_explore(tdir, 'SELECT m.InnerCode, s.Note FROM main_funds m JOIN supp_sample s ON m.InnerCode = s.InnerCode')
                off_calls = exec_counter['n']
                exec_counter['n'] = 0
                _run_explore(tdir, 'SELECT m.InnerCode, s.Note FROM main_funds m JOIN supp_sample s ON m.InnerCode = s.InnerCode', join_diagnostics=True)
                on_calls = exec_counter['n']
            finally:
                st2.conn = orig_conn
            self.assertEqual(off_calls, 2)
            self.assertGreater(on_calls, off_calls)

    def test_join_frequency_uses_only_matching_keys(self):
        from tools_v2.explore_tool import _get_state, _run_explore, diagnose_join_coverage
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / 'context'
            folder.mkdir()
            for table, keys in [('aa', '1\n2\n2'), ('bb', '1\n3\n3'), ('cc', '1\n1\n1')]:
                (folder / f'{table}.csv').write_text(f'k\n{keys}\n')
            state = _get_state(root)
            stats = diagnose_join_coverage(state, 'SELECT * FROM aa a JOIN bb b ON a.k=b.k')
            self.assertEqual((stats['cardinality'], stats['joined_rows']), ('1:1', 1))
            self.assertNotIn('many_to_many_expansion', stats['flags'])
            query = 'FROM aa a JOIN cc c ON a.k=c.k'
            for sql in [f'SELECT count(*) {query}', f'SELECT * {query} LIMIT 1']:
                note = _run_explore(root, sql, join_diagnostics=True)
                self.assertIn('scope=base_tables_unfiltered', note)
                self.assertIn('cardinality=1:N', note)
                self.assertNotIn('joined_rows=', note)
            outer = diagnose_join_coverage(state, 'SELECT * FROM aa a LEFT JOIN cc c ON a.k=c.k')
            self.assertEqual(outer['joined_rows'], 5)

    def test_p14_02_06_outbound_payload_parity_and_paired_query_order_counterfactuals(self):
        # 1. Verify MockTransport outbound payloads across prompt/lite/diag matrix
        import tools_v2.datasource_runtime as dr
        _state_cache.clear()
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp) / 'task_p14'
            ctx = tdir / 'context'
            ctx.mkdir(parents=True)
            # Paired test data: archive facts (small set) vs market perf (full set) with ties & NULLs
            (ctx / 'market_perf.csv').write_text(
                'entity_id,secu_abbr,metric\n'
                'E1,FundA,100\n'
                'E2,FundB,90\n'
                'E3,FundC,90\n'
                'E4,FundD,80\n'
                'E5,FundE,\n',
                encoding='utf-8',
            )
            (ctx / 'archive_subset.csv').write_text(
                'entity_id,note\n'
                'E2,eligible\n'
                'E3,eligible\n'
                'E4,eligible\n',
                encoding='utf-8',
            )
            (ctx / 'events.csv').write_text(
                'company_id,filing_no\n'
                'C1,F1\n'
                'C1,F2\n'
                'C1,F3\n'
                'C2,\n',
                encoding='utf-8',
            )
            (tdir / 'task.json').write_text(json.dumps({'task_id': 'task_p14', 'question': 'Test'}), encoding='utf-8')
            generate_solver_scaffold(tdir)
            st = dr.build_datasource_state(tdir)

            # A. Rank-before-join vs join-before-rank yield different sets
            q_rank_first = dr.run_sql(st, """
                WITH ranked AS (
                    SELECT entity_id, metric, DENSE_RANK() OVER (ORDER BY metric DESC NULLS LAST) AS rk
                    FROM market_perf
                )
                SELECT r.entity_id FROM ranked r JOIN archive_subset a ON r.entity_id = a.entity_id WHERE r.rk <= 2 ORDER BY r.entity_id
            """)
            q_join_first = dr.run_sql(st, """
                WITH joined AS (
                    SELECT m.entity_id, m.metric, DENSE_RANK() OVER (ORDER BY m.metric DESC NULLS LAST) AS rk
                    FROM market_perf m JOIN archive_subset a ON m.entity_id = a.entity_id
                )
                SELECT entity_id FROM joined WHERE rk <= 2 ORDER BY entity_id
            """)
            self.assertEqual(list(q_rank_first['entity_id']), ['E2', 'E3'])
            self.assertEqual(list(q_join_first['entity_id']), ['E2', 'E3', 'E4'])

            # B. Row count vs non-null distinct entity count + detail duplicates preserved
            c_rows = int(dr.run_sql(st, 'SELECT COUNT(*) AS n FROM events')['n'][0])
            c_ent = int(dr.run_sql(st, 'SELECT COUNT(DISTINCT company_id) AS n FROM events WHERE filing_no IS NOT NULL')['n'][0])
            self.assertEqual(c_rows, 4)
            self.assertEqual(c_ent, 1)
            dup_rows = dr.run_sql(st, 'SELECT filing_no FROM events WHERE filing_no IS NOT NULL ORDER BY filing_no')
            self.assertEqual(list(dup_rows['filing_no']), ['F1', 'F2', 'F3'])

            # C. Top-N positions vs Top-N distinct values with ties
            top2_limit = dr.run_sql(st, 'SELECT entity_id FROM market_perf WHERE metric IS NOT NULL ORDER BY metric DESC, entity_id LIMIT 2')
            top2_dense = dr.run_sql(st, 'SELECT entity_id FROM (SELECT entity_id, DENSE_RANK() OVER (ORDER BY metric DESC) AS r FROM market_perf WHERE metric IS NOT NULL) WHERE r <= 2 ORDER BY entity_id')
            self.assertEqual(list(top2_limit['entity_id']), ['E1', 'E2'])
            self.assertEqual(list(top2_dense['entity_id']), ['E1', 'E2', 'E3'])

            # D. Outbound HTTP tool & prompt delta check across champion/p13/p14
            async def _capture_req(prompt_name: str, prog):
                payloads = []
                async def _h(req: httpx.Request) -> httpx.Response:
                    payloads.append(json.loads(req.content.decode('utf-8')))
                    return httpx.Response(200, json={
                        'id': 'p14', 'object': 'chat.completion', 'created': 1700000000, 'model': 'ecnu-plus',
                        'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': 'done'}}],
                        'usage': {'prompt_tokens': 10, 'completion_tokens': 2, 'total_tokens': 12},
                    })
                client = httpx.AsyncClient(transport=httpx.MockTransport(_h))
                model = OpenAIChatModel('ecnu-plus', provider=OpenAIProvider(base_url='https://offline.mock/v1', api_key='k', http_client=client))
                deps = create_default_deps(build_workdir_local_backend(tdir))
                agent = build_solver_agent(tdir, model=model, progress=prog, solver_prompt=prompt_name)
                await agent.run('Test', deps=deps)
                await client.aclose()
                return payloads[0]

            async def _run_all():
                p_ch_off = await _capture_req('champion', None)
                p_ch_on = await _capture_req('champion', SolverProgressController(task_id='x', request_cap=80))
                p_p14 = await _capture_req('p14', SolverProgressController(task_id='x', request_cap=80))
                sys_ch_off = '\n'.join(m['content'] for m in p_ch_off['messages'] if m.get('role') == 'system')
                sys_ch_on = '\n'.join(m['content'] for m in p_ch_on['messages'] if m.get('role') == 'system')
                self.assertEqual(sys_ch_off, sys_ch_on)
                self.assertEqual(p_ch_off['tools'], p_ch_on['tools'])
                self.assertEqual(p_ch_on['tools'], p_p14['tools'])

            asyncio.run(_run_all())


if __name__ == '__main__':
    unittest.main()
