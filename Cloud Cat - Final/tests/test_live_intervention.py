"""Interruption must preserve the transcript and never execute a partial call."""
import copy
import json
import queue
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
import tkinter as tk

import gui


def chunk(message, done=False):
    return json.dumps({'message': message, 'done': done}).encode()


class Stream:
    def __init__(self, events):
        self.events = events
        self.closed = False

    def __iter__(self):
        for event in self.events:
            if self.closed:
                return
            if callable(event):
                event()
            else:
                yield event

    def close(self):
        self.closed = True


class InterventionTests(unittest.TestCase):
    def setUp(self):
        self.app = a = gui.ChatApp.__new__(gui.ChatApp)
        a.cfg = dict(gui.DEFAULTS, sim_enabled=False, continuous_loop_mode=False)
        a.project_session = {'root': '.', 'history': []}
        a.stop_event = threading.Event()
        a.intervention = gui.LiveIntervention()
        a.intervention.start()
        a.q = queue.Queue()
        self.messages = [{'role': 'system', 'content': 'system'},
                         {'role': 'user', 'content': 'Make a program'}]
        self.call = {'function': {'name': 'write_file', 'arguments': {'path': 'x.py', 'content': 'pass'}}}

    def run_worker(self, streams, execute=None):
        payloads = []
        def request(payload, **kwargs):
            payloads.append(copy.deepcopy(payload))
            return streams[len(payloads) - 1]
        with patch.object(gui, 'iter_ollama_lines', side_effect=request), \
             patch.object(gui, '_execute_tool', side_effect=execute, return_value='Wrote x.py') as tool, \
             patch.object(gui, '_persist_session', return_value=True), \
             patch.object(gui, 'gpu_cpu_split', return_value=None):
            self.app.worker('Make a program', self.messages)
        events = list(self.app.q.queue)
        self.assertFalse(any(k == 'error' for k, _ in events), events)
        return payloads, tool, events

    def test_interrupt_partial_tool_call_then_continue(self):
        live = self.app.intervention
        streams = [Stream([chunk({'thinking': 'Use SQL.'}),
                           chunk({'tool_calls': [self.call]}),
                           lambda: self.assertTrue(live.offer('Use JSON instead')),
                           chunk({}, True)]),
                   Stream([chunk({'content': 'Using JSON.'}, True)])]
        payloads, tool, events = self.run_worker(streams)
        self.assertEqual(len(payloads), 2)
        tool.assert_not_called()
        self.assertTrue(streams[0].closed)
        self.assertEqual(payloads[1]['messages'][-1], {'role': 'user', 'content': 'Use JSON instead'})
        self.assertIn('Use SQL.', payloads[1]['messages'][-2]['content'])
        self.assertNotIn('tool_calls', payloads[1]['messages'][-2])
        self.assertIn(('intervention', 'Use JSON instead'), events)
        self.assertEqual(self.app.project_session['history'][-1]['content'], 'Using JSON.')
        self.assertFalse(live.offer('too late'))

    def test_interrupt_during_tool_keeps_complete_tool_round(self):
        def execute(*args, **kwargs):
            self.assertTrue(self.app.intervention.offer('Add a test'))
            self.assertFalse(kwargs['cancel_event'].is_set())
            return 'Wrote x.py'
        streams = [Stream([chunk({'tool_calls': [self.call]}, True)]),
                   Stream([chunk({'content': 'Finished'}, True)])]
        payloads, tool, events = self.run_worker(streams, execute)
        tool.assert_called_once()
        tail = payloads[1]['messages'][-3:]
        self.assertEqual([m['role'] for m in tail], ['assistant', 'tool', 'user'])
        self.assertEqual(tail[1]['content'], 'Wrote x.py')
        self.assertEqual(tail[2]['content'], 'Add a test')
        self.assertIn(('intervention', 'Add a test'), events)

    def test_two_interventions_same_turn(self):
        live = self.app.intervention
        streams = [Stream([chunk({'thinking': 'one'}), lambda: live.offer('Correction one')]),
                   Stream([chunk({'thinking': 'two'}), lambda: live.offer('Correction two')]),
                   Stream([chunk({'content': 'Done'}, True)])]
        payloads, tool, events = self.run_worker(streams)
        self.assertEqual([m['content'] for m in payloads[-1]['messages'] if m['role'] == 'user'],
                         ['Make a program', 'Correction one', 'Correction two'])
        self.assertEqual(len([k for k, _ in events if k == 'intervention']), 2)

    def test_stop_overrides_pending_intervention(self):
        live = self.app.intervention
        def stop():
            live.offer('Correction')
            self.app.stop_event.set()
            live.finish()
        payloads, tool, events = self.run_worker([Stream([chunk({'thinking': 'one'}), stop])])
        self.assertEqual(len(payloads), 1)
        tool.assert_not_called()
        self.assertFalse(any(k == 'intervention' for k, _ in events))
        self.assertTrue(any(k == 'stopped' for k, _ in events))


class LiveGUITests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest('Tk display unavailable')
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(self.root.destroy)
        self.addCleanup(self.cancel_timers)
        with patch.object(gui, 'BASE_DIR', tmp.name), \
             patch.object(gui, 'load_cfg', return_value=dict(gui.DEFAULTS)), \
             patch.object(gui, 'load_project_state', return_value={'root': tmp.name, 'history': [], 'state': {}}), \
             patch.object(gui.ChatApp, '_probe_server_on_start'):
            self.app = gui.ChatApp(self.root)
        self.root.geometry('1080x720')
        self.root.update()

    def cancel_timers(self):
        for timer in self.root.tk.splitlist(self.root.tk.call('after', 'info')):
            self.root.after_cancel(timer)

    def test_scroll_back_and_jump_live(self):
        a = self.app
        a.log('first line\n' * 300, 'ai')
        self.root.update()
        self.assertTrue(a._chat_at_bottom())
        a.chat.yview_moveto(.25)
        self.root.update()
        top = a.chat.index('@0,0')
        self.assertTrue(a.jump_live.winfo_ismapped())
        for _ in range(30):
            a.log('streaming line\n', 'thinking')
        self.root.update()
        self.assertEqual(a.chat.index('@0,0'), top)
        a.jump_live.invoke()
        self.root.update()
        self.assertTrue(a._chat_at_bottom())
        self.assertFalse(a.jump_live.winfo_ismapped())
        for _ in range(30):
            a.log('more streaming\n', 'ai')
        self.root.update()
        self.assertTrue(a._chat_at_bottom())

    def test_interrupt_box_visibility_and_submission(self):
        a = self.app
        self.assertFalse(a.interrupt_row.winfo_ismapped())
        a._worker_active = True
        a.intervention.start()
        a.set_busy(True)
        self.root.update()
        self.assertTrue(a.interrupt_row.winfo_ismapped())
        self.assertLess(a.interrupt_row.winfo_rooty(), a.message_hint.winfo_rooty())
        self.assertTrue(a.entry.winfo_ismapped())
        a.interrupt_entry.insert(0, 'Use JSON')
        a.interrupt_btn.invoke()
        self.assertEqual(a.intervention.take(), 'Use JSON')
        self.assertEqual(a.interrupt_entry.cget('state'), 'disabled')
        a.q.put(('intervention', 'Use JSON'))
        a.poll_queue()
        self.assertEqual(a.interrupt_entry.get(), '')
        self.assertEqual(a.interrupt_entry.cget('state'), 'normal')
        a.set_busy(False)
        self.root.update()
        self.assertFalse(a.interrupt_row.winfo_ismapped())
