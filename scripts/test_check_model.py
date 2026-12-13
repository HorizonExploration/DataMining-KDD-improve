"""Offline tests for scripts/check_model.py strict transport budget, step-by-step routing, multimodal diagnostics & D4.1 reports (R4, T6, A1, A2, D1, D2, D4.1)."""
from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests
from requests.adapters import BaseAdapter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

import check_model

ECNU_URL = 'https://chat.ecnu.edu.cn/open/api/v1'


class _FakeResp:
    def __init__(self, status_code: int, payload, *, raw_err: Exception | None = None):
        self.status_code = status_code
        self.ok = 200 <= status_code < 300
        self._payload = payload
        self._raw_err = raw_err

    def json(self):
        if self._raw_err is not None:
            raise self._raw_err
        return self._payload


class _CountingAdapter(BaseAdapter):
    """Transport-layer fake adapter counting exact physical Session.send() calls."""

    def __init__(self, handler):
        super().__init__()
        self.handler = handler
        self.send_count = 0
        self.seen_headers: list[dict] = []
        self.seen_urls: list[str] = []

    def send(self, request, stream=False, timeout=None, verify=True, cert=None, proxies=None):
        self.send_count += 1
        self.seen_urls.append(request.url)
        self.seen_headers.append(dict(request.headers))
        outcome = self.handler(self.send_count, request)
        if isinstance(outcome, Exception):
            raise outcome
        status_code, payload_or_bytes, extra_headers = outcome
        resp = requests.Response()
        resp.status_code = status_code
        resp.url = request.url
        resp.headers.update(extra_headers or {})
        if isinstance(payload_or_bytes, (bytes, bytearray)):
            resp._content = bytes(payload_or_bytes)
        else:
            resp._content = json.dumps(payload_or_bytes).encode('utf-8')
        return resp

    def close(self):
        pass


def _step1_ok(
    model: str | None,
    arg_text: str,
    *,
    call_id: str = 'call_1',
    tool_name: str = 'echo',
    finish_reason: str = 'tool_calls',
    role: str | None = 'assistant',
    raw_arguments: str | None = None,
    extra_calls: list[dict] | None = None,
):
    call_obj = {
        'id': call_id,
        'type': 'function',
        'function': {
            'name': tool_name,
            'arguments': json.dumps({'text': arg_text}) if raw_arguments is None else raw_arguments,
        },
    }
    calls = [call_obj] + list(extra_calls or [])
    msg: dict = {'tool_calls': calls}
    if role is not None:
        msg['role'] = role
    choice: dict = {'message': msg}
    if finish_reason is not None:
        choice['finish_reason'] = finish_reason
    payload: dict = {'choices': [choice]}
    if model is not None:
        payload['model'] = model
    return _FakeResp(200, payload)


def _step2_ok(
    model: str | None,
    content: str,
    *,
    finish_reason: str | None = 'stop',
    role: str | None = 'assistant',
):
    msg: dict = {'content': content}
    if role is not None:
        msg['role'] = role
    choice: dict = {'message': msg}
    if finish_reason is not None:
        choice['finish_reason'] = finish_reason
    payload: dict = {'choices': [choice]}
    if model is not None:
        payload['model'] = model
    return _FakeResp(200, payload)


def _make_transport_session(handler) -> tuple[requests.Session, _CountingAdapter]:
    sess = check_model._build_strict_session()
    adapter = _CountingAdapter(handler)
    sess.mount('https://', adapter)
    sess.mount('http://', adapter)
    return sess, adapter


def _ok_adapter_handler(
    count: int,
    request,
    *,
    image_color: str = 'GREEN',
    step1_model: str | None = None,
    step2_model: str | None = None,
    omit_step1_model: bool = False,
    omit_step2_model: bool = False,
):
    body = json.loads(request.body.decode('utf-8'))
    msgs = body['messages']
    if msgs[-1]['role'] == 'user':
        arg = image_color if isinstance(msgs[-1]['content'], list) else 'OK'
        payload: dict = {
            'choices': [{
                'finish_reason': 'tool_calls',
                'message': {
                    'role': 'assistant',
                    'tool_calls': [{'id': f'c_{count}', 'type': 'function', 'function': {'name': 'echo', 'arguments': json.dumps({'text': arg})}}],
                },
            }],
        }
        if not omit_step1_model:
            payload['model'] = step1_model if step1_model is not None else body['model']
        return 200, payload, {}

    payload2: dict = {
        'choices': [{'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': f'Confirmed {msgs[-1]["content"]}'}}],
    }
    if not omit_step2_model:
        payload2['model'] = step2_model if step2_model is not None else body['model']
    return 200, payload2, {}


class CheckModelOfflineTests(unittest.TestCase):
    def test_rejected_endpoint_and_reflected_token_are_not_persisted(self):
        marker = 'SYNTHETIC_ONLY_CREDENTIAL'
        with tempfile.TemporaryDirectory() as folder, patch.object(check_model, 'ROOT', Path(folder)), \
                patch.dict(os.environ, {'MODEL_API_KEY': marker, 'MODEL_API_URL': ECNU_URL + '?key=' + marker,
                                        'KDD_ENV_FILE': '/dev/null'}), \
                patch('requests.Session.send') as send, contextlib.redirect_stdout(io.StringIO()) as logs:
            check_model.main(['--dry-run'])
            with self.assertRaises(SystemExit):
                check_model.main([])
            send.assert_not_called()
            self.assertNotIn(marker, logs.getvalue())
            files = list(Path(folder).rglob('*.json'))
            self.assertEqual(len(files), 2)
            for path in files:
                self.assertNotIn(marker, path.read_text())

        def reflect(count, request):
            last = json.loads(request.body)['messages'][-1]
            return _ok_adapter_handler(count, request, step2_model=last['content'] if count == 2 else None)

        session, adapter = _make_transport_session(reflect)
        report = check_model.run_preflight_checks(
            api_url=ECNU_URL, api_key=marker, text_model='ecnu-plus', video_model='ecnu-max',
            thinking='disabled', session=session, image_color='GREEN',
        )
        self.assertEqual(adapter.send_count, 4)
        self.assertEqual(report['admission_status'], 'BLOCKED')
        self.assertNotIn('ECHO_OK_', json.dumps(report))

    def test_dry_run_makes_no_http_calls(self):
        self.assertEqual(check_model.main(['--dry-run']), 0)

    def test_stop_diagnostics_preserve_failure_and_skip_video(self):
        for response, count, tool_error in [
            (_step2_ok('qwen4', 'private-response'), 0, 'missing_tool_calls'),
            (_step1_ok('qwen4', 'OK', finish_reason='stop'), 1, None),
            (_step1_ok('qwen4', 'private-response', finish_reason='stop'), 1, 'tool_argument_mismatch'),
        ]:
            with self.subTest(tool_error=tool_error):
                session, adapter = _make_transport_session(lambda *_: (200, response.json(), {}))
                with session:
                    report = check_model.run_preflight_checks(
                        api_url=ECNU_URL, api_key='offline', text_model='ecnu-plus',
                        video_model='ecnu-max', thinking='disabled', session=session,
                    )
                detail = report['capabilities']['text_tool_roundtrip']
                self.assertEqual(adapter.send_count, 1)
                self.assertEqual(report['admission_status'], 'FAIL')
                self.assertEqual(report['error_type'], 'invalid_finish_reason')
                self.assertEqual(report['capabilities']['multimodal_tool_roundtrip']['status'], 'skipped')
                self.assertEqual(detail['tool_call_count'], count)
                self.assertEqual(detail['step1_has_text'], count == 0)
                self.assertEqual(detail['step1_tool_error'], tool_error)
                self.assertEqual(detail['step1_tool_valid'], tool_error is None)
                self.assertNotIn('private-response', json.dumps(report))

    def test_text_and_multimodal_tool_roundtrip_pass(self):
        seen_models = []

        def fake_post(url, json=None, headers=None, timeout=None, allow_redirects=False):
            seen_models.append(json['model'])
            msgs = json['messages']
            self.assertEqual(json['tool_choice'], 'auto')
            self.assertFalse(json['stream'])
            self.assertEqual(json['thinking'], {'type': 'disabled'})
            self.assertEqual([msg['role'] for msg in msgs[:2]], ['system', 'user'])
            if msgs[-1]['role'] == 'user':
                arg = 'GREEN' if isinstance(msgs[-1]['content'], list) else 'OK'
                return _step1_ok(json['model'], arg)
            return _step2_ok(json['model'], f'Confirmed {msgs[-1]["content"]}')

        report = check_model.run_preflight_checks(
            api_url=ECNU_URL,
            api_key='test-key',
            text_model='ecnu-plus',
            video_model='ecnu-max',
            thinking='disabled',
            post_fn=fake_post,
            image_color='GREEN',
        )
        self.assertEqual(report['status'], 'PASS')
        self.assertEqual(report['capability_status'], 'PASS')
        self.assertEqual(report['route_status'], 'verified_exact')
        self.assertEqual(report['route_consistency'], 'consistent')
        self.assertEqual(report['admission_status'], 'PASS')
        self.assertEqual(report['total_requests_used'], 4)
        self.assertEqual(report['requests_used'], {'text': 2, 'video': 2})
        self.assertEqual(seen_models, ['ecnu-plus', 'ecnu-plus', 'ecnu-max', 'ecnu-max'])

    def test_step2_empty_choices_or_invalid_json_or_missing_token_fails(self):
        def post_empty_choices(url, json=None, headers=None, timeout=None, allow_redirects=False):
            if json['messages'][-1]['role'] == 'user':
                return _step1_ok(json['model'], 'BLUE' if isinstance(json['messages'][-1]['content'], list) else 'OK')
            return _FakeResp(200, {'choices': []})

        rep_empty = check_model.run_preflight_checks(
            api_url=ECNU_URL, api_key='k', text_model='m1', video_model='m2',
            thinking='disabled', post_fn=post_empty_choices, image_color='BLUE',
        )
        self.assertEqual(rep_empty['status'], 'FAIL')
        self.assertEqual(rep_empty['admission_status'], 'FAIL')
        self.assertEqual(rep_empty['capabilities']['text_tool_roundtrip']['capability_status'], 'FAIL')
        self.assertEqual(rep_empty['capabilities']['multimodal_tool_roundtrip']['capability_status'], 'skipped')

        def post_bad_json(url, json=None, headers=None, timeout=None, allow_redirects=False):
            return _FakeResp(200, None, raw_err=ValueError('bad json'))

        rep_json = check_model.run_preflight_checks(
            api_url=ECNU_URL, api_key='k', text_model='m1', video_model='m2',
            thinking='disabled', post_fn=post_bad_json,
        )
        self.assertEqual(rep_json['status'], 'FAIL')
        self.assertEqual(rep_json['error_type'], 'invalid_json')
        self.assertEqual(rep_json['capabilities']['multimodal_tool_roundtrip']['capability_status'], 'skipped')

        def post_ignore_tok(url, json=None, headers=None, timeout=None, allow_redirects=False):
            if json['messages'][-1]['role'] == 'user':
                return _step1_ok(json['model'], 'RED' if isinstance(json['messages'][-1]['content'], list) else 'OK')
            return _step2_ok(json['model'], 'generic answer without token')

        rep_tok = check_model.run_preflight_checks(
            api_url=ECNU_URL, api_key='k', text_model='m1', video_model='m2',
            thinking='disabled', post_fn=post_ignore_tok, image_color='RED',
        )
        self.assertEqual(rep_tok['status'], 'FAIL')
        self.assertEqual(rep_tok['error_type'], 'missing_tool_return_token')
        self.assertNotIn('ECHO_OK_', json.dumps(rep_tok))

        def post_tool_loop(url, json=None, headers=None, timeout=None, allow_redirects=False):
            return _step1_ok(json['model'], 'RED' if isinstance(json['messages'][-1]['content'], list) else 'OK')

        rep_loop = check_model.run_preflight_checks(
            api_url=ECNU_URL, api_key='k', text_model='m1', video_model='m2',
            thinking='disabled', post_fn=post_tool_loop, image_color='RED',
        )
        self.assertEqual(rep_loop['status'], 'FAIL')

        def post_step2_tool_calls(url, json=None, headers=None, timeout=None, allow_redirects=False):
            if json['messages'][-1]['role'] == 'user':
                return _step1_ok(json['model'], 'OK')
            return _FakeResp(200, {
                'model': json['model'],
                'choices': [{'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': 'x', 'tool_calls': [{'id': 'c2'}]}}],
            })

        rep_s2_tc = check_model.run_preflight_checks(
            api_url=ECNU_URL, api_key='k', text_model='m1', video_model='m2',
            thinking='disabled', post_fn=post_step2_tool_calls,
        )
        self.assertEqual(rep_s2_tc['error_type'], 'unexpected_second_tool_call')

        def post_empty_content(url, json=None, headers=None, timeout=None, allow_redirects=False):
            if json['messages'][-1]['role'] == 'user':
                return _step1_ok(json['model'], 'RED' if isinstance(json['messages'][-1]['content'], list) else 'OK')
            return _step2_ok(json['model'], '   ')

        rep_blank = check_model.run_preflight_checks(
            api_url=ECNU_URL, api_key='k', text_model='m1', video_model='m2',
            thinking='disabled', post_fn=post_empty_content, image_color='RED',
        )
        self.assertEqual(rep_blank['status'], 'FAIL')
        self.assertEqual(rep_blank['error_type'], 'empty_final_content')

    def test_d2_probe_128x128_and_non_leaking_prompts(self):
        # Verify 128x128 RGB PNG geometry & distinct payloads without leaking chosen color in text
        png_urls = {}
        for color in ('RED', 'GREEN', 'BLUE'):
            url = check_model.make_synthetic_png_data_url(color)
            self.assertTrue(url.startswith('data:image/png;base64,'))
            raw = base64.b64decode(url.split(',', 1)[1])
            self.assertEqual(raw[:8], b'\x89PNG\r\n\x1a\n')
            w, h, bit_depth, color_type = struct.unpack('>IIBB', raw[16:26])
            self.assertEqual((w, h, bit_depth, color_type), (128, 128, 8, 2))
            png_urls[color] = url
        self.assertEqual(len(set(png_urls.values())), 3)

        prompts_by_color: dict[str, str] = {}
        tokens_seen = []
        for col in ('RED', 'GREEN', 'BLUE'):
            def post_cap(url, json=None, headers=None, timeout=None, allow_redirects=False, c=col):
                msgs = json['messages']
                if msgs[-1]['role'] == 'user':
                    if isinstance(msgs[-1]['content'], list):
                        prompts_by_color[c] = msgs[-1]['content'][0]['text']
                        # Verify tool schema exposes all 3 candidates equally without leaking single answer
                        enum_vals = json['tools'][0]['function']['parameters']['properties']['text']['enum']
                        self.assertEqual(set(enum_vals), {'RED', 'GREEN', 'BLUE'})
                        return _step1_ok(json['model'], c)
                    return _step1_ok(json['model'], 'OK')
                tokens_seen.append(msgs[-1]['content'])
                return _step2_ok(json['model'], msgs[-1]['content'])

            check_model.run_preflight_checks(
                api_url=ECNU_URL, api_key='k', text_model='m1', video_model='m2',
                thinking='disabled', post_fn=post_cap, image_color=col,
            )
        # Prompts across RED/GREEN/BLUE must be byte-identical (zero leakage of target color)
        self.assertEqual(len(set(prompts_by_color.values())), 1)
        self.assertEqual(len(set(tokens_seen)), 6)

    def test_d2_granular_multimodal_diagnostics(self):
        def _mm_fail(step1_resp_fn):
            def _post(url, json=None, headers=None, timeout=None, allow_redirects=False):
                msgs = json['messages']
                if isinstance(msgs[-1]['content'], list):
                    return step1_resp_fn(json['model'])
                if msgs[-1]['role'] == 'user':
                    return _step1_ok(json['model'], 'OK')
                return _step2_ok(json['model'], msgs[-1]['content'])

            return check_model.run_preflight_checks(
                api_url=ECNU_URL, api_key='k', text_model='m1', video_model='m2',
                thinking='disabled', post_fn=_post, image_color='RED',
            )

        # 1. Wrong color inside vocabulary -> color_mismatch
        r_cm = _mm_fail(lambda m: _step1_ok(m, 'BLUE'))
        mm_cm = r_cm['capabilities']['multimodal_tool_roundtrip']
        self.assertEqual(mm_cm['error_type'], 'color_mismatch')
        self.assertEqual(mm_cm['expected_color'], 'RED')
        self.assertEqual(mm_cm['observed_color_category'], 'BLUE')
        self.assertFalse(mm_cm['color_matched'])
        self.assertTrue(mm_cm['tool_name_matched'])
        self.assertTrue(mm_cm['tool_id_present'])
        self.assertEqual(r_cm['total_requests_used'], 3)

        # 2. Out-of-vocabulary color -> invalid_color_vocabulary
        r_voc = _mm_fail(lambda m: _step1_ok(m, 'CYAN'))
        mm_voc = r_voc['capabilities']['multimodal_tool_roundtrip']
        self.assertEqual(mm_voc['error_type'], 'invalid_color_vocabulary')
        self.assertEqual(mm_voc['observed_color_category'], 'non_vocabulary:CYAN')
        self.assertFalse(mm_voc['color_matched'])

        # 3. Correct color but missing tool_call id -> missing_tool_call_id (still records color_matched=True!)
        r_id = _mm_fail(lambda m: _step1_ok(m, 'RED', call_id=''))
        mm_id = r_id['capabilities']['multimodal_tool_roundtrip']
        self.assertEqual(mm_id['error_type'], 'missing_tool_call_id')
        self.assertFalse(mm_id['tool_id_present'])
        self.assertTrue(mm_id['tool_name_matched'])
        self.assertTrue(mm_id['color_matched'])

        # 4. Correct color but wrong tool name -> wrong_tool_name
        r_tn = _mm_fail(lambda m: _step1_ok(m, 'RED', tool_name='other_tool'))
        mm_tn = r_tn['capabilities']['multimodal_tool_roundtrip']
        self.assertEqual(mm_tn['error_type'], 'wrong_tool_name')
        self.assertFalse(mm_tn['tool_name_matched'])
        self.assertTrue(mm_tn['tool_id_present'])

        # 5. Extra / multiple tool calls -> invalid_tool_call_count (never silently picks one!)
        r_cnt = _mm_fail(lambda m: _step1_ok(
            m, 'RED',
            extra_calls=[{'id': 'c2', 'type': 'function', 'function': {'name': 'other', 'arguments': '{}'}}],
        ))
        self.assertEqual(r_cnt['capabilities']['multimodal_tool_roundtrip']['error_type'], 'invalid_tool_call_count')
        self.assertEqual(r_cnt['capabilities']['multimodal_tool_roundtrip']['tool_call_count'], 2)

        # 6. missing_tool_calls & invalid_tool_calls_type
        r_mtc = _mm_fail(lambda m: _FakeResp(200, {'model': m, 'choices': [{'finish_reason': 'tool_calls', 'message': {'role': 'assistant'}}]}))
        self.assertEqual(r_mtc['error_type'], 'missing_tool_calls')
        r_itc = _mm_fail(lambda m: _FakeResp(200, {'model': m, 'choices': [{'finish_reason': 'tool_calls', 'message': {'role': 'assistant', 'tool_calls': {'bad': 1}}}]}))
        self.assertEqual(r_itc['error_type'], 'invalid_tool_calls_type')

        # 7. invalid_arguments_json & invalid_arguments_type & missing_text_argument & invalid_text_argument_type
        r_aj = _mm_fail(lambda m: _step1_ok(m, 'RED', raw_arguments='{bad_json'))
        self.assertEqual(r_aj['error_type'], 'invalid_arguments_json')
        r_at = _mm_fail(lambda m: _step1_ok(m, 'RED', raw_arguments='["RED"]'))
        self.assertEqual(r_at['error_type'], 'invalid_arguments_type')
        r_mt = _mm_fail(lambda m: _step1_ok(m, 'RED', raw_arguments='{}'))
        self.assertEqual(r_mt['error_type'], 'missing_text_argument')
        r_tt = _mm_fail(lambda m: _step1_ok(m, 'RED', raw_arguments='{"text": 123}'))
        self.assertEqual(r_tt['error_type'], 'invalid_text_argument_type')

        # 8. invalid_finish_reason & invalid_assistant_role & invalid_response_structure
        r_fin = _mm_fail(lambda m: _step1_ok(m, 'RED', finish_reason='stop'))
        self.assertEqual(r_fin['error_type'], 'invalid_finish_reason')
        r_role = _mm_fail(lambda m: _step1_ok(m, 'RED', role='tool'))
        self.assertEqual(r_role['error_type'], 'invalid_assistant_role')
        r_str = _mm_fail(lambda m: _FakeResp(200, {'model': m, 'choices': [{'finish_reason': 'tool_calls', 'message': {'role': 'assistant', 'tool_calls': ['not_dict']}}]}))
        self.assertEqual(r_str['error_type'], 'invalid_response_structure')

        # 9. Image HTTP 500
        def post_img_500(url, json=None, headers=None, timeout=None, allow_redirects=False):
            msgs = json['messages']
            if isinstance(msgs[-1]['content'], list):
                return _FakeResp(500, {'error': 'image 500'})
            if msgs[-1]['role'] == 'user':
                return _step1_ok(json['model'], 'OK')
            return _step2_ok(json['model'], msgs[-1]['content'])

        rep_500 = check_model.run_preflight_checks(
            api_url=ECNU_URL, api_key='k', text_model='m1', video_model='m2',
            thinking='disabled', post_fn=post_img_500,
        )
        self.assertEqual(rep_500['status'], 'FAIL')
        self.assertEqual(rep_500['capabilities']['multimodal_tool_roundtrip']['http_status'], 500)
        self.assertEqual(rep_500['total_requests_used'], 3)

    def test_d1_stepwise_routing_and_admission_matrix(self):
        # 1. Step1='unknown-other', Step2=exact -> inconsistent, admission=BLOCKED (Scenario A)
        sess_a, _ = _make_transport_session(
            lambda c, r: _ok_adapter_handler(c, r, image_color='RED', step1_model='unknown-other')
        )
        rep_a = check_model.run_preflight_checks(
            api_url=ECNU_URL, api_key='k', text_model='ecnu-plus', video_model='ecnu-max',
            thinking='disabled', session=sess_a, image_color='RED',
        )
        self.assertEqual(rep_a['capability_status'], 'PASS')
        self.assertEqual(rep_a['route_status'], 'inconsistent')
        self.assertEqual(rep_a['route_consistency'], 'inconsistent')
        self.assertEqual(rep_a['admission_status'], 'BLOCKED')
        self.assertEqual(rep_a['status'], 'BLOCKED')
        t_a = rep_a['capabilities']['text_tool_roundtrip']
        self.assertEqual(t_a['step1_response_model'], 'unknown-other')
        self.assertEqual(t_a['step2_response_model'], 'ecnu-plus')
        self.assertEqual(t_a['step1_route_status'], 'unverified')
        self.assertEqual(t_a['step2_route_status'], 'verified_exact')

        # 2. Step1 missing model, Step2=exact -> inconsistent, admission=BLOCKED (Scenario B)
        sess_b, _ = _make_transport_session(
            lambda c, r: _ok_adapter_handler(c, r, image_color='RED', omit_step1_model=True)
        )
        rep_b = check_model.run_preflight_checks(
            api_url=ECNU_URL, api_key='k', text_model='ecnu-plus', video_model='ecnu-max',
            thinking='disabled', session=sess_b, image_color='RED',
        )
        self.assertEqual(rep_b['capability_status'], 'PASS')
        self.assertEqual(rep_b['route_status'], 'inconsistent')
        self.assertEqual(rep_b['admission_status'], 'BLOCKED')
        self.assertEqual(rep_b['capabilities']['text_tool_roundtrip']['step1_route_status'], 'missing')
        self.assertEqual(rep_b['capabilities']['text_tool_roundtrip']['step2_route_status'], 'verified_exact')

        # 3. Step1 exact, Step2 wrong -> inconsistent, admission=BLOCKED
        sess_c, _ = _make_transport_session(
            lambda c, r: _ok_adapter_handler(c, r, image_color='RED', step2_model='other-model')
        )
        rep_c = check_model.run_preflight_checks(
            api_url=ECNU_URL, api_key='k', text_model='ecnu-plus', video_model='ecnu-max',
            thinking='disabled', session=sess_c, image_color='RED',
        )
        self.assertEqual(rep_c['route_status'], 'inconsistent')
        self.assertEqual(rep_c['admission_status'], 'BLOCKED')

        # 4. Both steps missing model -> missing, admission=BLOCKED
        sess_d, _ = _make_transport_session(
            lambda c, r: _ok_adapter_handler(c, r, image_color='RED', omit_step1_model=True, omit_step2_model=True)
        )
        rep_d = check_model.run_preflight_checks(
            api_url=ECNU_URL, api_key='k', text_model='ecnu-plus', video_model='ecnu-max',
            thinking='disabled', session=sess_d, image_color='RED',
        )
        self.assertEqual(rep_d['capability_status'], 'PASS')
        self.assertEqual(rep_d['route_status'], 'missing')
        self.assertEqual(rep_d['route_consistency'], 'missing')
        self.assertEqual(rep_d['admission_status'], 'BLOCKED')

        # 5. Consistent unconfirmed alias (ecnu-plus->qwen4, ecnu-max->deepseek-flash when confirmed_aliases={}) -> unverified + BLOCKED
        def alias_handler(c, r):
            body = json.loads(r.body.decode('utf-8'))
            m = 'qwen4' if body['model'] == 'ecnu-plus' else 'deepseek-flash'
            return _ok_adapter_handler(c, r, image_color='BLUE', step1_model=m, step2_model=m)

        sess_unconf, _ = _make_transport_session(alias_handler)
        rep_unconf = check_model.run_preflight_checks(
            api_url=ECNU_URL, api_key='k', text_model='ecnu-plus', video_model='ecnu-max',
            thinking='disabled', session=sess_unconf, image_color='BLUE', confirmed_aliases={},
        )
        self.assertEqual(rep_unconf['capability_status'], 'PASS')
        self.assertEqual(rep_unconf['route_status'], 'unverified')
        self.assertEqual(rep_unconf['route_consistency'], 'consistent')
        self.assertEqual(rep_unconf['admission_status'], 'BLOCKED')
        self.assertTrue(rep_unconf['capabilities']['text_tool_roundtrip']['candidate_alias_match'])

        # 6. Explicitly confirmed exact alias mapping -> verified_alias + admission PASS
        sess_conf, _ = _make_transport_session(alias_handler)
        rep_conf = check_model.run_preflight_checks(
            api_url=ECNU_URL, api_key='k', text_model='ecnu-plus', video_model='ecnu-max',
            thinking='disabled', session=sess_conf, image_color='BLUE',
            confirmed_aliases={'ecnu-plus': ('qwen4',), 'ecnu-max': ('deepseek-flash',)},
        )
        self.assertEqual(rep_conf['capability_status'], 'PASS')
        self.assertEqual(rep_conf['route_status'], 'verified_alias')
        self.assertEqual(rep_conf['admission_status'], 'PASS')
        self.assertEqual(rep_conf['status'], 'PASS')

        # Substring / prefix of confirmed alias MUST NOT pass
        sess_sub, _ = _make_transport_session(
            lambda c, r: _ok_adapter_handler(c, r, image_color='BLUE', step1_model='qwen4-turbo', step2_model='qwen4-turbo')
        )
        rep_sub = check_model.run_preflight_checks(
            api_url=ECNU_URL, api_key='k', text_model='ecnu-plus', video_model='ecnu-max',
            thinking='disabled', session=sess_sub, image_color='BLUE',
            confirmed_aliases={'ecnu-plus': ('qwen4',), 'ecnu-max': ('deepseek-flash',)},
        )
        self.assertEqual(rep_sub['route_status'], 'unverified')
        self.assertEqual(rep_sub['admission_status'], 'BLOCKED')

        # 7. Two steps inconsistent between two different aliases -> inconsistent + BLOCKED
        sess_inc2, _ = _make_transport_session(
            lambda c, r: _ok_adapter_handler(c, r, image_color='BLUE', step1_model='qwen4', step2_model='qwen4-other')
        )
        rep_inc2 = check_model.run_preflight_checks(
            api_url=ECNU_URL, api_key='k', text_model='ecnu-plus', video_model='ecnu-max',
            thinking='disabled', session=sess_inc2, image_color='BLUE',
            confirmed_aliases={'ecnu-plus': ('qwen4',)},
        )
        self.assertEqual(rep_inc2['route_status'], 'inconsistent')
        self.assertEqual(rep_inc2['admission_status'], 'BLOCKED')

        # 8. CLI main() returns non-zero when capability PASS but admission BLOCKED on unconfirmed alias
        def unconfirmed_alias_handler(c, r):
            body = json.loads(r.body.decode('utf-8'))
            m = 'qwen4-unconfirmed' if body['model'] == 'ecnu-plus' else 'deepseek-flash-unconfirmed'
            return _ok_adapter_handler(c, r, image_color='BLUE', step1_model=m, step2_model=m)

        with tempfile.TemporaryDirectory() as td:
            troot = Path(td)
            (troot / 'docs').mkdir()
            sess_blk, _ = _make_transport_session(unconfirmed_alias_handler)
            with (
                patch.object(check_model, 'ROOT', troot),
                patch.object(check_model, '_build_strict_session', return_value=sess_blk),
                patch.object(check_model.secrets, 'choice', return_value='BLUE'),
                patch.dict(os.environ, {
                    'MODEL_API_URL': ECNU_URL,
                    'MODEL_API_KEY': 'test-key-secret',
                    'MODEL_NAME': 'ecnu-plus',
                    'MODEL_VIDEO_NAME': 'ecnu-max',
                    'MODEL_SOLVER_THINKING': 'disabled',
                }),
            ):
                with self.assertRaises(SystemExit) as cm:
                    check_model.main([])
                self.assertNotEqual(cm.exception.code, 0)
            latest = json.loads((troot / 'docs/model-check.json').read_text(encoding='utf-8'))
            self.assertEqual(latest['capability_status'], 'PASS')
            self.assertEqual(latest['admission_status'], 'BLOCKED')

    def test_d1_4_authorized_endpoint_hardening(self):
        # Valid with or without trailing slash
        self.assertTrue(check_model._validate_authorized_endpoint('https://chat.ecnu.edu.cn/open/api/v1')[0])
        self.assertTrue(check_model._validate_authorized_endpoint('https://chat.ecnu.edu.cn/open/api/v1/')[0])

        bad_urls = [
            'http://chat.ecnu.edu.cn/open/api/v1',
            'https://evil.example/open/api/v1',
            'https://chat.ecnu.edu.cn/open/api/v1_evil',
            'https://chat.ecnu.edu.cn/open/api/v1/extra',
            'https://user:pass@chat.ecnu.edu.cn/open/api/v1',
            'https://user@chat.ecnu.edu.cn/open/api/v1',
            'https://chat.ecnu.edu.cn:8443/open/api/v1',
            'https://chat.ecnu.edu.cn/open/api/v1?proxy=evil',
            'https://chat.ecnu.edu.cn/open/api/v1#frag',
        ]
        for bad in bad_urls:
            sess_bad, ad_bad = _make_transport_session(lambda c, r: _ok_adapter_handler(c, r))
            rep_bad = check_model.run_preflight_checks(
                api_url=bad, api_key='k', text_model='ecnu-plus', video_model='ecnu-max',
                thinking='disabled', session=sess_bad,
            )
            self.assertEqual(ad_bad.send_count, 0, f'should send 0 requests for {bad}')
            self.assertEqual(rep_bad['error_type'], 'unauthorized_endpoint', f'expected unauthorized_endpoint for {bad}')
            self.assertEqual(rep_bad['admission_status'], 'FAIL')

    def test_a1_a2_d2_5_transport_layer_send_counts_redirects_auth_timeouts_and_reports(self):
        # 1. Normal dual-model roundtrip via Session+BaseAdapter -> physical send_count == 4
        sess_ok, ad_ok = _make_transport_session(lambda c, r: _ok_adapter_handler(c, r, image_color='GREEN'))
        rep_ok = check_model.run_preflight_checks(
            api_url=ECNU_URL, api_key='secret-token', text_model='ecnu-plus', video_model='ecnu-max',
            thinking='disabled', session=sess_ok, image_color='GREEN',
        )
        self.assertEqual(ad_ok.send_count, 4)
        self.assertEqual(rep_ok['status'], 'PASS')
        self.assertEqual(rep_ok['admission_status'], 'PASS')
        self.assertEqual(rep_ok['total_requests_used'], 4)
        self.assertEqual(rep_ok['total_requests_attempted'], 4)
        self.assertEqual(rep_ok['total_responses_received'], 4)
        self.assertEqual(rep_ok['route_status'], 'verified_exact')

        # 2. First-request HTTP 301/302/307/308 MUST stop immediately at send_count == 1 (no redirect follow!)
        for code in (301, 302, 307, 308):
            sess_r, ad_r = _make_transport_session(
                lambda c, r, sc=code: (sc, {'redirect': True}, {'Location': 'https://chat.ecnu.edu.cn/other'})
                if c == 1 else _ok_adapter_handler(c, r)
            )
            rep_r = check_model.run_preflight_checks(
                api_url=ECNU_URL, api_key='k', text_model='ecnu-plus', video_model='ecnu-max',
                thinking='disabled', session=sess_r,
            )
            self.assertEqual(ad_r.send_count, 1, f'redirect {code} must not follow or continue')
            self.assertEqual(rep_r['status'], 'FAIL')
            self.assertEqual(rep_r['error_type'], 'http_redirect')
            self.assertEqual(rep_r['stop_reason'], 'redirect_blocked')
            self.assertEqual(rep_r['capabilities']['multimodal_tool_roundtrip']['status'], 'skipped')

        # 3. Step 2 HTTP 307 redirect stops at send_count == 2
        sess_r2, ad_r2 = _make_transport_session(
            lambda c, r: _ok_adapter_handler(c, r) if c == 1 else (307, {'redirect': True}, {'Location': 'https://chat.ecnu.edu.cn/other'})
        )
        rep_r2 = check_model.run_preflight_checks(
            api_url=ECNU_URL, api_key='k', text_model='ecnu-plus', video_model='ecnu-max',
            thinking='disabled', session=sess_r2,
        )
        self.assertEqual(ad_r2.send_count, 2)
        self.assertEqual(rep_r2['failed_step'], 'text_tool_roundtrip:step2')
        self.assertEqual(rep_r2['error_type'], 'http_redirect')
        self.assertEqual(rep_r2['capabilities']['multimodal_tool_roundtrip']['status'], 'skipped')

        # 4. 401, 403, 429, 500 -> stop immediately on first failure (send_count == 1), multimodal skipped
        for code, err_t in ((401, 'auth_error'), (403, 'auth_error'), (429, 'rate_limited'), (500, 'server_error')):
            sess_e, ad_e = _make_transport_session(lambda c, r, sc=code: (sc, {'error': sc}, {}))
            rep_e = check_model.run_preflight_checks(
                api_url=ECNU_URL, api_key='k', text_model='ecnu-plus', video_model='ecnu-max',
                thinking='disabled', session=sess_e,
            )
            self.assertEqual(ad_e.send_count, 1)
            self.assertEqual(rep_e['status'], 'FAIL')
            self.assertEqual(rep_e['error_type'], err_t)
            self.assertEqual(rep_e['total_requests_attempted'], 1)
            self.assertEqual(rep_e['total_responses_received'], 1)
            self.assertEqual(rep_e['capabilities']['multimodal_tool_roundtrip']['status'], 'skipped')

        # 5. ConnectionError and Timeout -> send_count == 1, attempted=1, responded=0
        for exc_obj, err_t in (
            (requests.ConnectionError('conn down'), 'connection_error'),
            (requests.Timeout('timed out'), 'timeout'),
        ):
            sess_x, ad_x = _make_transport_session(lambda c, r, ex=exc_obj: ex)
            rep_x = check_model.run_preflight_checks(
                api_url=ECNU_URL, api_key='k', text_model='ecnu-plus', video_model='ecnu-max',
                thinking='disabled', session=sess_x,
            )
            self.assertEqual(ad_x.send_count, 1)
            self.assertEqual(rep_x['status'], 'FAIL')
            self.assertEqual(rep_x['error_type'], err_t)
            self.assertEqual(rep_x['total_requests_attempted'], 1)
            self.assertEqual(rep_x['total_responses_received'], 0)
            self.assertEqual(rep_x['capabilities']['multimodal_tool_roundtrip']['status'], 'skipped')

        # 6. Budget exhausted before second step -> send_count == 1
        sess_b, ad_b = _make_transport_session(lambda c, r: _ok_adapter_handler(c, r))
        rep_b = check_model.run_preflight_checks(
            api_url=ECNU_URL, api_key='k', text_model='ecnu-plus', video_model='ecnu-max',
            thinking='disabled', session=sess_b, budget=check_model._PreflightBudget(total_limit=1, per_capability_limit=2),
        )
        self.assertEqual(ad_b.send_count, 1)
        self.assertEqual(rep_b['error_type'], 'budget_exhausted')

        # 7. Unexpected exception mid-flight preserves consumed budget counts & redacts secrets
        with tempfile.TemporaryDirectory() as td:
            troot = Path(td)
            (troot / 'docs').mkdir()

            def _boom_after_one(c, r):
                if c == 1:
                    return _ok_adapter_handler(c, r)
                raise RuntimeError('unexpected crash Bearer super-secret-do-not-leak')

            sess_boom, ad_boom = _make_transport_session(_boom_after_one)
            with (
                patch.object(check_model, 'ROOT', troot),
                patch.object(check_model, '_build_strict_session', return_value=sess_boom),
                patch.dict(os.environ, {
                    'MODEL_API_URL': ECNU_URL,
                    'MODEL_API_KEY': 'super-secret-do-not-leak',
                    'MODEL_NAME': 'ecnu-plus',
                    'MODEL_VIDEO_NAME': 'ecnu-max',
                    'MODEL_SOLVER_THINKING': 'disabled',
                }),
            ):
                with self.assertRaises(SystemExit) as cm:
                    check_model.main([])
                self.assertNotEqual(cm.exception.code, 0)
            latest = json.loads((troot / 'docs/model-check.json').read_text(encoding='utf-8'))
            self.assertEqual(latest['status'], 'FAIL')
            self.assertEqual(latest['total_requests_attempted'], 2)
            self.assertEqual(latest['total_responses_received'], 1)
            self.assertEqual(latest['requests_used'], {'text': 2, 'video': 0})
            self.assertNotIn('super-secret-do-not-leak', (troot / 'docs/model-check.json').read_text(encoding='utf-8'))

    def test_d4_1_same_second_reports_do_not_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            troot = Path(td)
            p1 = check_model._save_preflight_reports({'status': 'FAIL', 'seq': 1}, root=troot)
            p2 = check_model._save_preflight_reports({'status': 'PASS', 'seq': 2}, root=troot)
            self.assertNotEqual(p1, p2)
            self.assertTrue(p1.is_file() and p2.is_file())
            reports = sorted((troot / 'docs/optimization/preflight_reports').glob('model-check-*.json'))
            self.assertEqual(len(reports), 2)
            latest = json.loads((troot / 'docs/model-check.json').read_text(encoding='utf-8'))
            self.assertEqual(latest['seq'], 2)


if __name__ == '__main__':
    unittest.main()
