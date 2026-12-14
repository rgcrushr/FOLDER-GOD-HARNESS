"""Folder selection is task-driven; bookmarks remain available immediately."""
import json
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import gui
from multi_file_mode import ToolProgress, _compact_process_output, _execute_tool, with_tool_guidance
from bookmark_delta import known_sources, snapshot_project


class ProjectNavigationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        (self.root / 'README.md').write_text('Look in engine.py', encoding='utf-8')
        (self.root / 'engine.py').write_text('SECRET_SOURCE = 123', encoding='utf-8')
        self.app = gui.ChatApp.__new__(gui.ChatApp)
        a = self.app
        a.cfg = dict(gui.DEFAULTS, sim_enabled=False, continuous_loop_mode=False)
        a.project_session = None
        a._bookmark = None
        a._bookmark_reverting = a._bookmark_pending = False
        a.busy = a._worker_active = False
        a._sim_reviews = 0
        a._last_system_prompt = 'old system'
        a.pending_rating = ('old', 'answer')
        a.context_used = 1000
        a.stop_event = threading.Event()
        a.q = queue.Queue()
        for attr in ('chat', 'refresh_project_page', 'log', 'set_status', 'rating_bar',
                     'context_bar', 'context_label', 'bookmark_button', 'show_page', 'set_busy',
                     'bookmark_label', 'bookmark_release', '_achievement'):
            setattr(a, attr, Mock())
        a.chat.tag_names.return_value = []
        a.chat.get.return_value = 'project ready'
        self.session = {'root': self.root, 'history': []}

    def select(self):
        with patch.object(gui.filedialog, 'askdirectory', return_value=str(self.root)), \
             patch.object(gui, 'start_project_mode', return_value=self.session), \
             patch.object(gui, 'iter_ollama_lines') as inference, \
             patch.object(gui, 'snapshot_project') as scan:
            self.app.choose_project_folder()
            inference.assert_not_called()
            scan.assert_not_called()

    def test_selection_no_inference_no_scan_and_no_synthetic_history(self):
        self.select()
        a = self.app
        self.assertIs(a.project_session, self.session)
        self.assertEqual(a.project_session['history'], [])
        self.assertEqual(a.context_used, 0)
        self.assertIsNone(a.pending_rating)
        self.assertIsNone(a._last_system_prompt)
        self.assertFalse(a.bookmark_button.locked)
        a.set_busy.assert_called_once_with(False)
        a.show_page.assert_called_once_with('chat')

    def test_first_prompt_is_task_driven(self):
        self.select()
        messages = self.app._build_project_messages('Change the scheduler')
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[1], {'role': 'user', 'content': 'Change the scheduler'})
        self.assertIn('README', messages[0]['content'])
        self.assertIn('roadmap', messages[0]['content'])
        self.assertNotIn('SECRET_SOURCE', json.dumps(messages))
        self.assertNotIn('STANDBY', json.dumps(messages))

    def test_bookmark_immediately_after_selection(self):
        self.select()
        with patch.object(gui, 'iter_ollama_lines') as inference:
            self.app._bookmark_press()
            inference.assert_not_called()
        self.assertEqual(self.app._bookmark['history'], [])
        self.assertIn('engine.py', self.app._bookmark['files'])
        self.assertIn('README', self.app._bookmark['system'])

    def test_archives_previous_history_before_switch(self):
        self.app.project_session = {'root': self.root, 'history': [{'role': 'user', 'content': 'old'}]}
        self.app._archive_previous_transcript = Mock(return_value=True)
        self.select()
        self.app._archive_previous_transcript.assert_called_once()
        self.assertEqual(self.app.project_session['history'], [])

    def test_worker_delivers_advice_without_blocking_calls(self):
        self.select()
        a = self.app
        messages = a._build_project_messages('Test the project')
        call = {'function': {'name': 'run_python', 'arguments': {'code': 'print(1)'}}}
        streams = [Mock() for _ in range(5)]
        for stream in streams[:4]:
            stream.__iter__ = Mock(return_value=iter([json.dumps({'message': {'tool_calls': [call]}, 'done': True}).encode()]))
        streams[-1].__iter__ = Mock(return_value=iter([b'{"message":{"content":"done"},"done":true}']))
        with patch.object(gui, 'iter_ollama_lines', side_effect=streams) as inference, \
             patch.object(gui, '_execute_tool', return_value='EXIT CODE: 0\nSTDOUT:\n1') as execute, \
             patch.object(gui, '_persist_session', return_value=True), \
             patch.object(gui, 'gpu_cpu_split', return_value=None):
            a.worker('Test the project', messages)
        self.assertEqual(execute.call_count, 4)
        self.assertEqual(inference.call_count, 5)
        results = [m['content'] for m in self.session['history'] if m['role'] == 'tool']
        self.assertEqual(len(results), 4)
        self.assertIn('HARNESS GUIDANCE', results[2])
        self.assertNotIn('HARNESS GUIDANCE', results[3])
        self.assertEqual(self.session['history'][-1]['content'], 'done')
        self.assertFalse(any(kind == 'error' for kind, _ in list(a.q.queue)))


class ToolGuidanceTests(unittest.TestCase):
    def test_repeat_after_three_identical_results_and_reset_after_edit(self):
        tracker = ToolProgress()
        args = {'code': 'print(1)'}
        result = 'EXIT CODE: 0\nSTDOUT:\n1'
        self.assertFalse(tracker.observe('run_python', args, result))
        self.assertFalse(tracker.observe('run_python', args, result))
        self.assertIn('3 times', tracker.observe('run_python', args, result))
        tracker.observe('replace_in_file', {}, 'Updated x.py (1 replacement(s)).')
        self.assertFalse(tracker.observe('run_python', args, result))
        self.assertFalse(tracker.observe('run_python', args, result))
        self.assertFalse(tracker.observe('run_python', args, 'changed result'))

    def test_batch_partial_commit_resets_repeat_history(self):
        tracker = ToolProgress()
        for _ in range(2): tracker.observe('read_file', {'path': 'a'}, 'source')
        tracker.observe('batch_edit_files', {}, 'BATCH EDIT\nCOMMITTED [a]: 1 edit(s)\nFAILED edit 1')
        self.assertFalse(tracker.observe('read_file', {'path': 'a'}, 'source'))

    def test_timeout_guidance_across_different_tests(self):
        tracker = ToolProgress()
        self.assertFalse(tracker.observe('run_python', {'code': 'one'}, 'TIMEOUT after 3s'))
        self.assertIn('automatically terminating', tracker.observe('run_python', {'code': 'two'}, 'TIMEOUT after 3s'))
        tracker.observe('run_python', {}, 'EXIT CODE: 0')
        self.assertFalse(tracker.observe('run_python', {}, 'TIMEOUT after 3s'))

    def test_fingerprint_history_bounded(self):
        tracker = ToolProgress()
        for i in range(200): tracker.observe('read_file', {'path': str(i)}, 'result')
        self.assertEqual(len(tracker.recent), 128)

    def test_output_preserves_distinct_errors_and_collapses_exact_duplicates(self):
        block = 'Traceback (most recent call last):\n  File "x.py", line 1\nValueError: broken'
        output = _compact_process_output(block + '\n' + block + '\n' + block.replace('broken', 'different'), 10000)
        self.assertEqual(output.count('ValueError: broken'), 1)
        self.assertIn('Identical traceback omitted', output)
        self.assertIn('ValueError: different', output)
        self.assertEqual(_compact_process_output(block, 10000), block)
        self.assertIn('repeated 4 more times', _compact_process_output('same\n'*5, 10000))

    def test_large_output_retains_final_summary(self):
        text = 'START\n' + 'x'*30000 + '\nFAILED (errors=1)'
        result = _compact_process_output(text, 10000)
        self.assertEqual(len(result), 10000)
        self.assertTrue(result.startswith('START'))
        self.assertTrue(result.endswith('FAILED (errors=1)'))
        self.assertIn('truncated in middle', result)

    def test_source_reads_are_not_compacted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = 'same\n' * 20
            (root / 'a.txt').write_text(source, encoding='utf-8')
            result = _execute_tool('read_file', {'path':'a.txt'}, root)
            self.assertTrue(result.endswith(source))
            guided = with_tool_guidance('read_file', result, 'Review prior reads.')
            self.assertTrue(guided.endswith(source))
            self.assertIn('HARNESS GUIDANCE', guided)
            history = [{'role':'tool', 'tool_name':'read_file', 'content':guided}]
            self.assertEqual(known_sources(history, snapshot_project(root)), ({'a.txt'}, set()))


if __name__ == '__main__':
    unittest.main()
