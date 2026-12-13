"""Offline tests for the AGY handoff tool (including H1.4 structured failure diagnostics)."""
import contextlib
import fcntl
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import dispatch


class DispatchTest(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.addCleanup(os.umask, os.umask(0o077))
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.fake = self.root / "fake-agy"
        self.fake.write_text("""#!/usr/bin/python3
import json, os, pathlib, sys, time
assert '--sandbox' in sys.argv and '--disable-slash-commands' in sys.argv
assert not os.getenv('MODEL_API_KEY') and 'PRIVATE_TEST' not in os.environ
assert not pathlib.Path('.env').exists()
prompt = sys.argv[-1]
if prompt.endswith('timeout'):
    sys.stderr.write('timed out waiting for response\\n')
    sys.stderr.flush()
    time.sleep(30)
if prompt.endswith('stderr_plain'):
    sys.stderr.write('permission denied while checking workspace trust\\n')
    sys.exit(2)
if prompt.endswith('stderr_unknown'):
    sys.stderr.write('opaque internal diagnostic detail xyz_unclassified\\n')
    sys.exit(3)
if prompt.endswith('stderr_secret'):
    sys.stderr.write('fatal: Authorization: Bearer SECRET_BEARER_TOKEN_XYZ api_key=SECRET_API_KEY_123 ya29.SECRET_OAUTH_TOKEN\\n')
    sys.exit(4)
if prompt.endswith('error'):
    sys.exit(9)
if prompt.endswith('invalid'):
    print('invalid')
    sys.exit()
if prompt.endswith('fail_json'):
    print(json.dumps(dict(status='FAILED', response='')))
    sys.exit()
if prompt.endswith('empty_resp'):
    print(json.dumps(dict(status='SUCCESS', response='   ')))
    sys.exit()
if prompt.endswith('secret_resp'):
    pathlib.Path('scripts/example.py').write_text('result = 2\\n')
    print(json.dumps(dict(status='SUCCESS', conversation_id='fake',
                          response='ok Bearer SECRET_RESP_BEARER sk-SECRETKEY1234567890 api_key=SECRET_RESP_KEY',
                          usage={'total_tokens': 20})))
    sys.exit()
pathlib.Path('scripts/example.py').write_text('result = 2\\n')
print(json.dumps(dict(status='SUCCESS', conversation_id='fake', response='ok Bearer private',
                      usage={'total_tokens': 20, 'input_tokens': 'private', 'other': 123}, secret='private')))
""")
        self.fake.chmod(0o700)
        self.file = self.root / "scripts/example.py"
        self.file.parent.mkdir()
        self.file.write_text("result = 1\n")
        (self.root / ".env").write_text("PRIVATE_TEST=private")
        self.stack.enter_context(patch.multiple(dispatch, ROOT=self.root, STORE=self.root / "store", AGY=self.fake))
        self.stack.enter_context(patch.dict(os.environ, PRIVATE_TEST="private", MODEL_API_KEY="private"))
        self.stack.enter_context(patch.object(sys.stdin, "isatty", return_value=True))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))

    def command(self, *args, approval="example"):
        with patch.object(sys, "argv", ["dispatch", *args]), patch("builtins.input", return_value=approval):
            dispatch.main()

    def prepare(self, instruction="ok", mode="--edit"):
        self.command("prepare", "example", instruction, mode, "scripts/example.py")

    def _assert_no_secrets_persisted(self, *secrets_list: str):
        store = self.root / "store"
        for p in store.rglob("*"):
            if p.is_file():
                txt = p.read_text(encoding="utf-8", errors="replace")
                for sec in secrets_list:
                    self.assertNotIn(sec, txt, f"secret {sec!r} leaked in {p}")

    def test_handoff(self):
        self.prepare()
        self.command("run", "example")
        report = dispatch.record("reports", "example")
        self.assertNotIn("private", report.read_text())
        self.assertEqual(dispatch.load(report)["usage"], {"total_tokens": 20})
        self.assertEqual(self.file.read_text(), "result = 1\n")
        subprocess.run(["git", "apply", "--check", str(report.with_suffix(".patch"))], cwd=self.root, check=True)
        self.command("review", "example", "accepted", "verified patch")
        self.command("show", "example")
        with self.assertRaisesRegex(ValueError, "重复执行"):
            self.command("run", "example")

    def test_json_response_masking(self):
        text = json.dumps({"api_key": "synthetic key", "access_token": "quoted \"value\" secret"})
        cleaned = dispatch._sanitize_response_text(text)
        self.assertNotIn("synthetic", cleaned)
        self.assertNotIn("value", cleaned)

    def test_confirmation_and_drift(self):
        self.prepare()
        with self.assertRaisesRegex(ValueError, "取消"):
            self.command("run", "example", approval="no")
        self.file.write_text("changed")
        with self.assertRaisesRegex(ValueError, "源码已变化"):
            self.command("run", "example")
        self.assertFalse(dispatch.record("sessions", "example").exists())

    def test_confirmation_does_not_hold_lock(self):
        self.prepare()
        def approve(prompt):
            with (dispatch.STORE / "dispatch.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.file.write_text("changed during confirmation")
            return "example"
        with patch.object(sys, "argv", ["dispatch", "run", "example"]), patch("builtins.input", approve):
            with self.assertRaisesRegex(ValueError, "确认期间源码"):
                dispatch.main()
        self.assertFalse(dispatch.record("sessions", "example").exists())

    def test_busy_lock(self):
        self.prepare()
        with (dispatch.STORE / "dispatch.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            lock.write("PID 123 run other")
            lock.flush()
            with self.assertRaisesRegex(ValueError, "PID 123 run other"):
                self.command("run", "example")
        self.assertFalse(dispatch.record("sessions", "example").exists())
        self.command("run", "example")

    def test_invalid_paths(self):
        (self.file.parent / "link.py").symlink_to(self.file)
        for name in [".env", "../secret.py", "scripts/link.py", "/tmp/example.py"]:
            with self.assertRaises(ValueError):
                dispatch.inputs([name])

    def test_invalid_json(self):
        self.prepare("invalid")
        with self.assertRaisesRegex(ValueError, "JSON"):
            self.command("run", "example")
        sess = dispatch.load(dispatch.record("sessions", "example"))
        self.assertEqual(sess["status"], "failed")
        self.assertEqual(sess["failed_phase"], "stdout_parse")
        self.assertEqual(sess["error_type"], "stdout_invalid_json")
        self.assertFalse(sess["stdout_json_valid"])

    def test_nonzero(self):
        self.prepare("error")
        with self.assertRaisesRegex(ValueError, "退出码 9"):
            self.command("run", "example")
        sess = dispatch.load(dispatch.record("sessions", "example"))
        self.assertEqual(sess["status"], "failed")
        self.assertEqual(sess["error_type"], "cli_nonzero_exit")
        self.assertEqual(sess["exit_code"], 9)

    def test_read_only(self):
        self.prepare(mode="--read")
        with self.assertRaisesRegex(ValueError, "只读"):
            self.command("run", "example")
        sess = dispatch.load(dispatch.record("sessions", "example"))
        self.assertEqual(sess["failed_phase"], "workspace_diff")
        self.assertEqual(sess["error_type"], "readonly_file_modified")

    def test_timeout(self):
        self.prepare("timeout")
        original = subprocess.Popen.communicate
        def limited(child, timeout=None):
            return original(child, timeout=0.15 if timeout else None)
        with patch.object(subprocess.Popen, "communicate", limited), self.assertRaises(subprocess.TimeoutExpired):
            self.command("run", "example")
        sess = dispatch.load(dispatch.record("sessions", "example"))
        self.assertEqual(sess["status"], "timeout")
        self.assertEqual(sess["error_type"], "cli_timeout")
        self.assertTrue(sess["timeout"])
        fail_rep = dispatch.load(dispatch.record("reports", "example").with_suffix(".failure.json"))
        self.assertEqual(fail_rep["status"], "timeout")
        self.assertEqual(fail_rep["error_type"], "cli_timeout")

    def test_h1_stderr_sanitization_and_secret_redaction(self):
        # 1. Known safe category in stderr -> categorized summary without raw leakage
        self.prepare("stderr_plain")
        with self.assertRaises(ValueError):
            self.command("run", "example")
        fail1 = dispatch.load(dispatch.record("reports", "example").with_suffix(".failure.json"))
        self.assertEqual(fail1["failed_phase"], "cli_execution")
        self.assertEqual(fail1["error_type"], "cli_nonzero_exit")
        self.assertEqual(fail1["exit_code"], 2)
        self.assertIn("cli_permission_or_sandbox_error", fail1["stderr_summary"])

        # 2. Unknown unclassified stderr -> only category + byte/line count, NEVER raw unknown text
        self.command("prepare", "example2", "stderr_unknown", "--edit", "scripts/example.py")
        with self.assertRaises(ValueError):
            self.command("run", "example2", approval="example2")
        fail2 = dispatch.load(dispatch.record("reports", "example2").with_suffix(".failure.json"))
        self.assertIn("unclassified_stderr", fail2["stderr_summary"])
        self.assertNotIn("xyz_unclassified", json.dumps(fail2))

        # 3. Sensitive stderr & sensitive response -> completely redacted across all persisted files
        self.command("prepare", "example3", "stderr_secret", "--edit", "scripts/example.py")
        with self.assertRaises(ValueError):
            self.command("run", "example3", approval="example3")
        fail3 = dispatch.load(dispatch.record("reports", "example3").with_suffix(".failure.json"))
        self.assertIn("sensitive_output_detected", fail3["stderr_summary"])
        self._assert_no_secrets_persisted(
            "SECRET_BEARER_TOKEN_XYZ", "SECRET_API_KEY_123", "SECRET_OAUTH_TOKEN",
        )

        self.command("prepare", "example4", "secret_resp", "--edit", "scripts/example.py")
        self.command("run", "example4", approval="example4")
        self._assert_no_secrets_persisted(
            "SECRET_RESP_BEARER", "sk-SECRETKEY1234567890", "SECRET_RESP_KEY",
        )

    def test_h1_structured_failures_no_retry_and_report_write_error(self):
        # 1. CLI missing -> cli_not_found
        with patch.object(dispatch, "AGY", self.root / "missing-agy"):
            self.command("prepare", "miss1", "ok", "--edit", "scripts/example.py")
            with self.assertRaises(ValueError):
                self.command("run", "miss1", approval="miss1")
            s_miss = dispatch.load(dispatch.record("sessions", "miss1"))
            self.assertEqual(s_miss["failed_phase"], "cli_launch")
            self.assertEqual(s_miss["error_type"], "cli_not_found")
            # No auto-retry allowed
            with self.assertRaisesRegex(ValueError, "禁止重复执行"):
                self.command("run", "miss1", approval="miss1")

        # 2. Structured non-SUCCESS JSON & empty response
        self.command("prepare", "failj", "fail_json", "--edit", "scripts/example.py")
        with self.assertRaises(ValueError):
            self.command("run", "failj", approval="failj")
        s_fj = dispatch.load(dispatch.record("sessions", "failj"))
        self.assertEqual(s_fj["error_type"], "cli_non_success_status")
        self.assertTrue(s_fj["stdout_json_valid"])

        self.command("prepare", "emp", "empty_resp", "--edit", "scripts/example.py")
        with self.assertRaises(ValueError):
            self.command("run", "emp", approval="emp")
        s_emp = dispatch.load(dispatch.record("sessions", "emp"))
        self.assertEqual(s_emp["error_type"], "cli_empty_response")
        self.assertTrue(s_emp["stdout_json_valid"])

        # 3. User interrupt during CLI execution -> status=interrupted + complete failure fields
        self.command("prepare", "intr", "ok", "--edit", "scripts/example.py")
        with patch.object(dispatch, "invoke", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.command("run", "intr", approval="intr")
        s_intr = dispatch.load(dispatch.record("sessions", "intr"))
        self.assertEqual(s_intr["status"], "interrupted")
        self.assertEqual(s_intr["error_type"], "user_interrupted")
        self.assertEqual(s_intr["signal"], signal.SIGINT)
        for req_k in (
            "task_id", "started", "finished", "elapsed_seconds", "status",
            "failed_phase", "error_type", "exit_code", "timeout", "signal",
            "stdout_json_valid", "stderr_summary", "suggested_action",
        ):
            self.assertIn(req_k, s_intr)

        # 4. Report write failure -> failed_phase='report_write', error_type='report_write_failed'
        self.command("prepare", "rwf", "ok", "--edit", "scripts/example.py")
        orig_save = dispatch.save

        def _fail_report_save(path, data):
            if path.parent.name == "reports" and path.name == "rwf.json":
                raise OSError("simulated disk error")
            return orig_save(path, data)

        with patch.object(dispatch, "save", _fail_report_save):
            with self.assertRaisesRegex(ValueError, "写入报告文件失败"):
                self.command("run", "rwf", approval="rwf")
        s_rwf = dispatch.load(dispatch.record("sessions", "rwf"))
        self.assertEqual(s_rwf["status"], "failed")
        self.assertEqual(s_rwf["failed_phase"], "report_write")
        self.assertEqual(s_rwf["error_type"], "report_write_failed")
        # show still displays failure report safely
        self.command("show", "rwf")


if __name__ == "__main__":
    unittest.main()
