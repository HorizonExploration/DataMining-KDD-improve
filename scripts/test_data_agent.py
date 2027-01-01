"""Check only Alpha orchestration, no API calls or benchmark answers."""
import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import data_agent as agent


class AlphaEntry(unittest.TestCase):
    def invoke(self, *args):
        with patch.object(agent.sys, "argv", ["data_agent", *args]), contextlib.redirect_stderr(io.StringIO()):
            agent.main()

    def test_release_version(self):
        with contextlib.redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit) as e:
            self.invoke("--version")
        self.assertEqual(e.exception.code, 0)
        self.assertEqual(out.getvalue().strip(), "DataAgent alpha")

    def test_default_is_alpha_pilot_preview(self):
        with patch.object(agent.os, "execv") as call:
            self.invoke()
            cmd = call.call_args.args[1]
            self.assertEqual(Path(cmd[2]), agent.ENGINE / "online.py")
            self.assertEqual(cmd[3:], ["pilot"])
            self.assertNotIn("--execute", cmd)

    def test_online_delegates_to_gated_engine_only(self):
        with patch.object(agent.os, "execv") as call:
            self.invoke("run", "--stage", "confirm", "--parent", "runs/alpha-pilot-test")
            cmd = call.call_args.args[1]
            self.assertEqual(cmd[3:], ["confirm", "--parent", str(agent.ROOT / "runs/alpha-pilot-test"), "--execute"])
            self.assertFalse(set(agent.ARCHIVES).intersection(cmd))

    def test_no_parent_no_full_or_mixed_sources(self):
        with patch.object(agent.os, "execv") as call, patch.object(agent, "replay") as demo:
            for args in [("run","--stage","confirm"), ("run","--stage","full"),
                         ("demo","--stage","pilot"), ("demo","--parent","any"),
                         ("run","--sources","x","y","z")]:
                with self.assertRaises(SystemExit) as err:
                    self.invoke(*args)
                self.assertEqual(err.exception.code, 2)
            call.assert_not_called()
            demo.assert_not_called()

    def test_offline_cannot_authorize_online(self):
        with patch.object(agent.os, "execv") as call, patch.object(agent, "replay") as demo:
            self.invoke("demo")
            out, runs = demo.call_args.args
            self.assertTrue(out.name.startswith("alpha-demo-"))
            self.assertEqual(len(set(runs)), 3)
            with self.assertRaises(ValueError):
                agent.pipeline.prior("confirm", out, {})
            call.assert_not_called()

    def test_duplicate_archive_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            p = Path(name)
            with self.assertRaisesRegex(ValueError, "distinct"):
                agent.replay(p / "new", [p,p,p])
            self.assertFalse((p / "new").exists())

    def test_candidate_identity_and_original_bytes(self):
        task = "task_1"
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            data, choices = {task: {}}, {}
            raw = b"\xef\xbb\xbfid\r\n001\r\n"
            agent.save(root / "first", task, raw)
            agent.save(root / "second", task, raw[3:])
            def add(src, digest):
                agent.pipeline.accept_candidate(root, task, src, root / src, {"sha256":digest}, data, choices)
            with self.assertRaisesRegex(ValueError, "changed"):
                add("first", "bad")
            self.assertEqual(data, {task: {}})
            self.assertEqual(agent.csv_table(raw), [["id"], ["001"]])
            add("first", agent.file_digest(agent.prediction(root / "first", task)))
            with self.assertRaisesRegex(ValueError, "duplicate"):
                add("first", "unused")
            add("second", agent.file_digest(agent.prediction(root / "second", task)))
            self.assertEqual(data, {})
            self.assertEqual(choices[task]["joint"], "first")
            self.assertEqual(agent.prediction(root / "joint", task).read_bytes(), raw)

    def test_whole_table_byte_preservation(self):
        value = "id,label\r\n0012,NA\r\n0012,NA\r\n".encode()
        with tempfile.TemporaryDirectory() as name:
            p = Path(name)
            agent.save(p, "task_1", value)
            self.assertEqual(agent.prediction(p,"task_1").read_bytes(), value)
            self.assertEqual(agent.csv_table(value)[1:], [["0012","NA"]]*2)
            with self.assertRaises(FileExistsError):
                agent.save(p, "task_1", value)


if __name__ == "__main__":
    unittest.main()
