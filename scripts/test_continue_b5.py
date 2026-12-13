import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import continue_b5 as runner
import check_model


class ContinuationTests(unittest.TestCase):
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

    def test_promotion(self):
        base = dict(course=45, passed=2, zeros=3, requests=250)
        for changes, expected in [
            ({'requests': 100}, False), ({'course': 46}, True),
            ({'passed': 3}, True), ({'zeros': 2}, True),
            ({'course': 49, 'passed': 1}, False),
            ({'course': 49, 'zeros': 4}, False),
            ({'course': 40, 'passed': 3}, False),
        ]:
            with self.subTest(changes=changes):
                self.assertEqual(runner.promote(base, base | changes), expected)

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

    def test_subprocess_and_repeat_guard(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory) / 'subset_fake'
            base.mkdir()
            (base / 'versions.txt').touch()
            command = ['bash', '-c', 'mkdir "$1"/subset_fake_$$', 'bash', directory]
            env = {'KDD_DOC_CACHE_DIR': str(base / 'cache')}
            with patch.dict(runner.os.environ, env), patch.object(runner.socket, 'getaddrinfo'), \
                    patch.object(runner, 'assess', return_value={'course': 30}):
                run, result = runner.launch(base, 'smoke', command, {}, [])
                self.assertEqual(result['course'], 30)
                self.assertEqual(run.parent, base.parent)
                with self.assertRaises((RuntimeError, FileExistsError)):
                    runner.launch(base, 'smoke', command, {}, [])


if __name__ == '__main__':
    unittest.main()
