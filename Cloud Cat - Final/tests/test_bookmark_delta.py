import copy
import queue
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import gui
from bookmark_delta import PREFIX, known_sources, snapshot_project, source_delta
from multi_file_mode import _execute_tool


class DeltaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, name, text):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def read(self, name, **args):
        return {"role": "tool", "tool_name": "read_file", "content":
                _execute_tool("read_file", {"path": name, **args}, self.root)}

    def test_known_full_and_partial_ranges(self):
        self.write("a.py", "one\ntwo\nthree\n")
        self.write("b.py", "a\nb\nc\n")
        before = snapshot_project(self.root)
        history = [self.read("a.py"), self.read("b.py", start_line=1, end_line=2)]
        self.assertEqual(known_sources(history, before), ({"a.py"}, set()))
        history.append(self.read("b.py", start_line=3))
        self.assertEqual(known_sources(history, before), ({"a.py", "b.py"}, set()))

    def test_two_part_read_recognized(self):
        self.write("large.py", "# line contents here\n" * 6000)
        before = snapshot_project(self.root)
        one = self.read("large.py", part=1)
        two = self.read("large.py", part=2)
        self.assertEqual(known_sources([one], before)[0], set())
        self.assertEqual(known_sources([one, two], before)[0], {"large.py"})

    def test_diff_only_changed_and_unknown_labeled(self):
        original = "\n".join(f"line_{i:03}" for i in range(50)) + "\n"
        self.write("known.py", original)
        self.write("unknown.py", "old\n")
        self.write("unchanged.py", "do not duplicate me\n")
        before = snapshot_project(self.root)
        history = [self.read("known.py"), self.read("unchanged.py")]
        self.write("known.py", original.replace("line_020", "replacement"))
        self.write("unknown.py", "new\n")
        delta, counts = source_delta(before, snapshot_project(self.root), history, 10000)
        self.assertIn("-line_020\n+replacement", delta)
        self.assertNotIn("line_000", delta)
        self.assertNotIn("unchanged.py", delta)
        self.assertIn("MODIFIED unknown.py (baseline not fully verified", delta)
        self.assertEqual(counts["modified"], 2)

    def test_new_deleted_renamed_binary_and_ignored(self):
        self.write("gone.py", "gone")
        old = self.write("old.py", "rename me")
        self.write("node_modules/ignored.py", "ignored")
        self.write("asset.bin", "\0old")
        before = snapshot_project(self.root)
        self.assertNotIn("node_modules/ignored.py", before)
        self.assertIsNone(before["asset.bin"][1])
        old.rename(self.root / "renamed.py")
        (self.root / "gone.py").unlink()
        self.write("new.py", "new source")
        self.write("asset.bin", "\0new")
        delta, counts = source_delta(before, snapshot_project(self.root), [], 10000)
        for value in ("RENAMED old.py -> renamed.py", "DELETED gone.py", "NEW FILE CONTENT new.py", "new source", "no text diff available"):
            self.assertIn(value, delta)
        self.assertEqual((counts["renamed"], counts["deleted"], counts["added"], counts["modified"]), (1, 1, 1, 1))

    def test_stale_read_detected_even_without_new_edit(self):
        self.write("stale.py", "older\n")
        history = [self.read("stale.py")]
        self.write("stale.py", "current\n")
        before = snapshot_project(self.root)
        delta, counts = source_delta(before, before, history, 10000)
        self.assertIn("VERIFY stale.py", delta)
        self.assertEqual(counts["verify"], 1)

    def test_large_delta_uses_manifest_without_partial_patch(self):
        self.write("new.py", "x" * 10000)
        delta, counts = source_delta({}, snapshot_project(self.root), [], 800)
        self.assertIn("ADDED new.py", delta)
        self.assertNotIn("NEW FILE CONTENT", delta)
        self.assertEqual(counts["omitted"], 1)
        self.assertLessEqual(len(delta), 800)
        delta, counts = source_delta({}, snapshot_project(self.root), [], 5)
        self.assertIn("inventory exceeds remaining context", delta)
        self.assertEqual(counts["omitted"], 1)

    def test_reverted_edits_cancel_out(self):
        self.write("a.py", "original")
        before = snapshot_project(self.root)
        self.write("a.py", "temporary")
        self.write("a.py", "original")
        self.assertEqual(source_delta(before, snapshot_project(self.root), [], 10000)[0], "")

    def test_repeated_reverts_restore_original_plus_one_cumulative_delta(self):
        self.write("a.py", "original\n")
        history = [self.read("a.py")]
        snap = {"history": history, "system": "system", "files": snapshot_project(self.root)}
        original = copy.deepcopy(snap)
        session = {"root": self.root, "history": [{"role": "user", "content": "discard me"}]}
        app = gui.ChatApp.__new__(gui.ChatApp)
        app.q = queue.Queue()
        cfg = {"model": "model", "num_ctx": 42000}
        with patch.object(gui, "unload_model", return_value=True) as unload, \
             patch.object(gui, "_persist_session", return_value=True), \
             patch.object(gui, "replay_context", return_value={"prompt_eval_count": 123, "eval_count": 1}) as replay:
            for current in ("first update", "second update"):
                self.write("a.py", current + "\n")
                app._bookmark_revert_worker(snap, session, cfg)
                self.assertEqual(app.q.get_nowait()[0], "bookmark_unloaded")
                self.assertEqual(app.q.get_nowait()[0], "bookmark_done")
                self.assertEqual(session["history"][:-1], history)
                delta = session["history"][-1]["content"]
                self.assertTrue(delta.startswith(PREFIX))
                self.assertIn("-original\n+" + current, delta)
                self.assertNotIn("discard me", str(session["history"]))
                self.assertEqual(replay.call_args.args[0][1:], session["history"])
                session["history"].append({"role": "user", "content": "discard me"})
            self.assertEqual(unload.call_count, 2)
        self.assertNotIn("first update", delta)
        self.assertEqual(snap, original)

    def test_finish_retains_bookmark_and_release_drops_it(self):
        app = gui.ChatApp.__new__(gui.ChatApp)
        snapshot = {"chat": "original", "tags": {}, "system": "system"}
        app._bookmark = snapshot
        app._bookmark_reverting = True
        app._bookmark_pending = app._worker_active = app.busy = False
        for attr in ("chat", "bookmark_button", "bookmark_label", "bookmark_release", "context_label", "log", "refresh_project_page", "set_busy", "set_status"):
            setattr(app, attr, Mock())
        app._finish_bookmark_revert(None, None, {"modified": 1})
        self.assertIs(app._bookmark, snapshot)
        app._release_bookmark()
        self.assertIsNone(app._bookmark)


if __name__ == "__main__":
    unittest.main()
