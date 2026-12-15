import json
import tempfile
import unittest
from pathlib import Path

import check_responses as runner
import check_model


class ResponseTests(unittest.TestCase):
    def test_preflight_and_monitor_share_exact_response_names(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            path = run / 'temp/logs/model_requests.jsonl'
            path.parent.mkdir(parents=True)
            for name, allowed in [('qwen4', True), ('qwen4-35b-a3b', True),
                                  ('qwen4-35b-a3b-test', False), ('deepseek-flash', False), (None, False)]:
                row = dict(host='chat.ecnu.edu.cn', requested_model='ecnu-plus', response_model=name, status=200)
                path.write_text(json.dumps(row) + '\n')
                if allowed:
                    self.assertEqual(runner.check_responses(run), 1)
                else:
                    with self.assertRaises(RuntimeError):
                        runner.check_responses(run)
                result = check_model._combine_capability_route(
                    requested_model='ecnu-plus', step1_data={'model': name}, step2_data={'model': name},
                    step2_attempted=True, confirmed_aliases=check_model.DEFAULT_CONFIRMED_MODEL_ALIASES)
                self.assertEqual(result['route_status'] == 'verified_alias', allowed)
            result = check_model._combine_capability_route(
                requested_model='ecnu-plus', step1_data={'model': 'qwen4'}, step2_data={'model': 'qwen4-35b-a3b'},
                step2_attempted=True, confirmed_aliases=check_model.DEFAULT_CONFIRMED_MODEL_ALIASES)
            self.assertEqual(result['route_status'], 'inconsistent')

    def test_routes_and_stops(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            path = run / 'temp/logs/model_requests.jsonl'
            path.parent.mkdir(parents=True)
            row = dict(host='chat.ecnu.edu.cn', requested_model='ecnu-max',
                       response_model='deepseek-flash', status=200)
            path.write_text(json.dumps(row) + '\n')
            self.assertEqual(runner.check_responses(run), 1)
            for change in [{'status': 400}, {'status': 401}, {'status': 403},
                           {'response_model': 'unknown'}, {'host': 'other'}]:
                path.write_text(json.dumps(row | change) + '\n')
                with self.assertRaises(RuntimeError):
                    runner.check_responses(run)
            path.write_text((json.dumps(row | {'status': 503}) + '\n') * 5)
            with self.assertRaises(RuntimeError):
                runner.check_responses(run)

    def test_partial_line_only_allowed_during_run(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory)
            path = run / 'temp/logs/model_requests.jsonl'
            path.parent.mkdir(parents=True)
            path.write_text('{"status":')
            self.assertEqual(runner.check_responses(run), 0)
            (run / 'exit-code.txt').write_text('0')
            with self.assertRaisesRegex(RuntimeError, '末行不完整'):
                runner.check_responses(run)


if __name__ == '__main__':
    unittest.main()
