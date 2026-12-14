"""Rollback regression tests; Ollama calls are mocked, no real model needed."""
import io
import json
import queue
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import gui
import ollama_client as client


class BookmarkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.counts = dict(modified=0, added=0, deleted=0, renamed=0, verify=0, omitted=0)
        self.app = gui.ChatApp.__new__(gui.ChatApp)
        self.app.q = queue.Queue()
        self.snapshot = {"files": {}, "system": "original system", "history": [
            {"role": "user", "content": "original question"},
            {"role": "assistant", "content": "original answer"}]}
        self.session = {"root": self.root, "history": [{"role": "user", "content": "[CONTEXT HANDOFF] branch"}]}
        self.cfg = {"model": "target", "num_ctx": 42000}

    def test_unload_persist_replay_in_order_and_exact_history(self):
        calls = []
        def unload(*args):
            calls.append("unload")
            self.assertFalse(args[1].is_set())
            return True
        def persist(session):
            calls.append("persist")
            self.assertEqual(session["history"], self.snapshot["history"])
            return True
        def replay(messages, cfg, tools):
            calls.append("replay")
            self.assertEqual(messages, [{"role": "system", "content": "original system"}, *self.snapshot["history"]])
            self.assertIn(gui.RESET_TOOL, tools)
            return {"prompt_eval_count": 123, "eval_count": 1}
        with patch.object(gui, "unload_model", side_effect=unload), \
             patch.object(gui, "_persist_session", side_effect=persist), \
             patch.object(gui, "replay_context", side_effect=replay):
            self.app._bookmark_revert_worker(self.snapshot, self.session, self.cfg)
        self.assertEqual(calls, ["unload", "persist", "replay"])
        self.assertEqual(self.app.q.get_nowait(), ("bookmark_unloaded", None))
        self.assertEqual(self.app.q.get_nowait(), ("bookmark_done", ({"prompt_eval_count": 123, "eval_count": 1}, None, self.counts)))
        self.session["history"][0]["content"] = "new branch"
        self.assertEqual(self.snapshot["history"][0]["content"], "original question")

    def test_unload_failure_keeps_branch_for_retry(self):
        previous = self.session["history"]
        with patch.object(gui, "unload_model", side_effect=RuntimeError("offline")), \
             patch.object(gui, "_persist_session") as persist, \
             patch.object(gui, "replay_context") as replay:
            self.app._bookmark_revert_worker(self.snapshot, self.session, self.cfg)
        self.assertIs(self.session["history"], previous)
        persist.assert_not_called()
        replay.assert_not_called()
        self.assertEqual(self.app.q.get_nowait(), ("bookmark_error", ("offline", False)))

    def test_persistence_failure_keeps_branch_for_retry(self):
        previous = self.session["history"]
        with patch.object(gui, "unload_model", return_value=True), \
             patch.object(gui, "_persist_session", return_value=False), \
             patch.object(gui, "replay_context") as replay:
            self.app._bookmark_revert_worker(self.snapshot, self.session, self.cfg)
        self.assertIs(self.session["history"], previous)
        replay.assert_not_called()
        self.assertEqual(self.app.q.get_nowait()[0], "bookmark_unloaded")
        self.assertEqual(self.app.q.get_nowait()[0], "bookmark_error")

    def test_empty_bookmark_leaves_runner_unloaded(self):
        self.snapshot["history"] = []
        with patch.object(gui, "unload_model", return_value=True), \
             patch.object(gui, "_persist_session", return_value=True), \
             patch.object(gui, "replay_context") as replay:
            self.app._bookmark_revert_worker(self.snapshot, self.session, self.cfg)
        self.assertEqual(self.session["history"], [])
        replay.assert_not_called()
        self.assertEqual(self.app.q.get_nowait()[0], "bookmark_unloaded")
        self.assertEqual(self.app.q.get_nowait(), ("bookmark_done", (None, None, self.counts)))

    def test_replay_failure_retains_restored_history(self):
        with patch.object(gui, "unload_model", return_value=True), \
             patch.object(gui, "_persist_session", return_value=True), \
             patch.object(gui, "replay_context", side_effect=RuntimeError("template")):
            self.app._bookmark_revert_worker(self.snapshot, self.session, self.cfg)
        self.assertEqual(self.session["history"], self.snapshot["history"])
        self.assertEqual(self.app.q.get_nowait()[0], "bookmark_unloaded")
        self.assertEqual(self.app.q.get_nowait(), ("bookmark_done", (None, "template", self.counts)))

    def test_replay_uses_one_token_and_discards_response(self):
        messages = self.snapshot["history"]
        result = {"done": True, "prompt_eval_count": 123, "eval_count": 1,
                  "message": {"content": "ignored", "tool_calls": ["ignored"]}}
        with patch.object(client, "_post", return_value=io.BytesIO(json.dumps(result).encode())) as post:
            self.assertEqual(client.replay_context(messages, self.cfg, []),
                             {"prompt_eval_count": 123, "eval_count": 1})
        payload = post.call_args.args[1]
        self.assertEqual(payload["messages"], messages)
        self.assertEqual(payload["options"]["num_predict"], 1)
        self.assertFalse(payload["stream"])


if __name__ == "__main__":
    unittest.main()
