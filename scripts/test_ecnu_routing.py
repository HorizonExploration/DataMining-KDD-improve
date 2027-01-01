"""Offline checks for role routing, task overrides and worker context."""
import asyncio
import json

import httpx
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'champion/src/data_agent_baseline'))
from tools_v2 import general_tools
from tools_v2.runtime_config import build_config_preview, model_routing_config, resolve_runtime_env
from video import frame_html_tool


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        (root / 'task_video/context/video').mkdir(parents=True)
        (root / 'task_video/context/video/briefing.mp4').touch()
        env = patch.dict(os.environ, MODEL_NAME='ecnu-plus', MODEL_VIDEO_NAME='ecnu-max',
                         KDD_MODEL_ROUTING='roles', MODEL_API_PROFILE='openai',
                         MODEL_EXECUTION_NAME='ecnu-plus', MODEL_REASONING_NAME='ecnu-max',
                         MODEL_API_URL='https://offline.test/v1', MODEL_API_KEY='offline',
                         MODEL_API_URLS='', INPUT_DIR=str(root), MODEL_THINKING_FORMAT='ecnu')
        env.start()
        self.addCleanup(env.stop)
        prices = patch.object(general_tools, '_register_self_hosted_model_price')
        prices.start()
        self.addCleanup(prices.stop)

    async def test_default_role_requests_and_explicit_task_override(self):
        from pydantic_ai import Agent
        sent = []

        async def handle(request):
            body = json.loads(request.content)
            sent.append((body['messages'][-1]['content'], body['model'], body.get('thinking')))
            return httpx.Response(200, json={
                'id': 'offline', 'object': 'chat.completion', 'created': 0, 'model': body['model'],
                'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': 'ok'},
                             'finish_reason': 'stop'}]})

        async def call_pair(task):
            general_tools.set_log_task_id(task)
            main = general_tools.build_model()
            worker = general_tools.build_model_nothink()
            await asyncio.gather(Agent(main).run(task + '/solve'), Agent(worker).run(task + '/extract'))

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            with (patch.object(general_tools, '_build_http_client', return_value=client),
                  patch.dict(os.environ, MODEL_SOLVER_THINKING='disabled')):
                for mode in (None, 'auto', 'roles', 'task'):
                    sent.clear()
                    if mode is None:
                        os.environ.pop('KDD_MODEL_ROUTING', None)
                    else:
                        os.environ['KDD_MODEL_ROUTING'] = mode
                    await asyncio.gather(call_pair('task_video'), call_pair('task_text'))
                    self.assertCountEqual(sent, [
                        (task + suffix, task_model if mode == 'task' else role_model, {'type': 'disabled'})
                        for task, task_model in [('task_text', 'ecnu-plus'), ('task_video', 'ecnu-max')]
                        for suffix, role_model in [('/solve', 'ecnu-max'), ('/extract', 'ecnu-plus')]
                    ])

    async def test_document_column_transform_uses_execution_model(self):
        from doc_tools import fanout_struct as fanout
        worker, main = object(), object()
        fanout.set_models(model_nothink=worker, model_think=main)
        with patch.object(fanout, 'Agent') as agent:
            agent.return_value.run = AsyncMock(return_value=SimpleNamespace(output='', all_messages=list))
            await fanout._gen_transform_for_col('amount', 'decimal', '', ['1.0'], max_rounds=1)
            self.assertIs(agent.call_args.kwargs['model'], worker)
            agent.return_value.run.assert_awaited_once()

    async def test_task_policy_and_threaded_role_overrides(self):
        for task, expected in [('task_text', 'ecnu-plus'), ('task_video', 'ecnu-max')]:
            general_tools.set_log_task_id(task)
            with patch.dict(os.environ, KDD_MODEL_ROUTING='task'):
                for role in ('reasoning', 'execution', 'vision'):
                    self.assertEqual(general_tools.get_model_config(role=role)['model_name'], expected)
        with patch.dict(os.environ, MODEL_REASONING_NAME='custom-main', MODEL_EXECUTION_NAME='custom-worker'):
            for role, model in [('reasoning', 'custom-main'), ('vision', 'custom-main'), ('execution', 'custom-worker')]:
                cfg = await asyncio.to_thread(general_tools.get_model_config, role=role)
                self.assertEqual(cfg['model_name'], model)
        with self.assertRaises(ValueError):
            general_tools.get_model_config(role='typo')

    def test_existing_configs_and_preview(self):
        f = Path(self.temp.name) / 'routing.conf'
        f.write_text('MODEL_NAME=ecnu-plus\nMODEL_VIDEO_NAME=ecnu-max\n', encoding='utf-8')
        legacy = resolve_runtime_env(ROOT, {}, env_file=f)
        preview = build_config_preview(legacy, root=ROOT)
        self.assertEqual((preview['model_routing'], preview['model'], preview['video_model']),
                         ('roles', 'ecnu-plus', 'ecnu-max'))
        self.assertEqual((preview['solver_prompt'], preview['quality_mode']), ('p14', 'lite'))
        self.assertEqual(model_routing_config({}), {'KDD_MODEL_ROUTING': 'task'})
        for opt_in in ('auto', 'roles'):
            cfg = resolve_runtime_env(ROOT, {'KDD_MODEL_ROUTING': opt_in}, env_file=f)
            preview = build_config_preview(cfg, root=ROOT)
            self.assertEqual((preview['model_routing'], preview['reasoning_model'], preview['execution_model']),
                             ('roles', 'ecnu-max', 'ecnu-plus'))
        for override in ({'KDD_MODEL_ROUTING': 'task'}, {'MODEL_NAME': 'offline'},
                         {'MODEL_NAME': 'deepseek-flash', 'MODEL_API_PROFILE': 'deepseek'}):
            cfg = resolve_runtime_env(ROOT, override, env_file=f)
            self.assertEqual(model_routing_config(cfg), {'KDD_MODEL_ROUTING': 'task'})
        for override in ({'KDD_MODEL_ROUTING': 'typo'}, {'MODEL_REASONING_NAME': '  '},
                         {'MODEL_EXECUTION_NAME': ''}):
            with self.assertRaises(ValueError):
                resolve_runtime_env(ROOT, {'KDD_MODEL_ROUTING': 'roles', **override}, env_file=f)

    def test_missing_config_and_disabled_options(self):
        f = Path(self.temp.name) / 'optional.env'
        cfg = resolve_runtime_env(ROOT, {}, env_file=f)
        self.assertEqual((cfg['KDD_MODEL_ROUTING'], cfg['MODEL_VIDEO_NAME'], cfg['KDD_SOLVER_PROMPT'],
                          cfg['KDD_MAX_STAGE_REQUESTS']), ('roles', 'ecnu-max', 'p14', '5000'))
        self.assertEqual((cfg['MAX_PARALLEL'], cfg['MODEL_MAX_CONCURRENCY'], cfg['KDD_DOC_CACHE_MODE'],
                          cfg['MODEL_THINKING_FORMAT'], cfg['MODEL_SOLVER_THINKING']),
                         ('4', '2', 'readwrite', 'ecnu', 'disabled'))
        custom = resolve_runtime_env(ROOT, {'MODEL_NAME': 'offline'}, env_file=f)
        self.assertEqual((custom['MODEL_VIDEO_NAME'], custom['KDD_QUALITY_FEATURES']), ('', ''))
        f.write_text('MODEL_VIDEO_NAME=\nKDD_QUALITY_FEATURES=\n', encoding='utf-8')
        cfg = resolve_runtime_env(ROOT, {}, env_file=f)
        self.assertEqual((cfg['MODEL_VIDEO_NAME'], cfg['KDD_QUALITY_FEATURES'],
                          cfg['KDD_MAX_STAGE_REQUESTS']), ('', '', '0'))

    async def test_concurrent_tasks_and_background_threads_keep_their_model(self):
        async def route(task):
            general_tools.set_log_task_id(task)
            await asyncio.sleep(0.01)
            return (general_tools.get_model_config()['model_name'],
                    await asyncio.to_thread(lambda: general_tools.get_model_config()['model_name']))
        self.assertEqual(await asyncio.gather(route('task_video'), route('task_text')),
                         [('ecnu-max', 'ecnu-max'), ('ecnu-plus', 'ecnu-plus')])

    async def test_video_layout_threads_use_max_and_ecnu_thinking_parameter(self):
        requests = []
        def create(**kwargs):
            requests.append(kwargs)
            return SimpleNamespace(choices=[SimpleNamespace(finish_reason='stop',
                                                            message=SimpleNamespace(content='[:page]'))])
        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        general_tools.set_log_task_id('task_video')
        with patch.object(frame_html_tool, 'encode_image', return_value='data:image/png;base64,fixture'):
            result = frame_html_tool.frames_to_hiccup(['one.png', 'two.png'], client=client, workers=2)
        self.assertTrue(all(value == '[:page]' for value in result.values()))
        self.assertEqual([x['model'] for x in requests], ['ecnu-max', 'ecnu-max'])
        self.assertTrue(all(x['extra_body'] == {'thinking': {'type': 'disabled'}} for x in requests))

    async def test_ecnu_serializes_mixed_tools_without_strict_flags(self):
        from pydantic_ai.tools import ToolDefinition
        with patch.dict(os.environ, MODEL_API_PROFILE='openai'):
            self.assertIsNone(general_tools._model_profile('gpt-4o'))
            for task in ('task_video', 'task_text'):
                general_tools.set_log_task_id(task)
                model = general_tools.build_model()
                try:
                    tools = [model._map_tool_definition(
                        ToolDefinition(name=f'tool_{i}', strict=flag), {})
                        for i, flag in enumerate((True, False))]
                    self.assertEqual([t['function']['name'] for t in tools], ['tool_0', 'tool_1'])
                    self.assertFalse(any('strict' in t['function'] for t in tools))
                finally:
                    await model.client.close()

    async def test_unset_video_model_preserves_legacy_single_model_mode(self):
        general_tools.set_log_task_id('task_video')
        with patch.dict(os.environ, MODEL_VIDEO_NAME=''):
            self.assertEqual(general_tools.get_model_config()['model_name'], 'ecnu-plus')


if __name__ == '__main__':
    unittest.main()
