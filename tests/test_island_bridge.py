# SPDX-License-Identifier: GPL-3.0-or-later
import json
import unittest
from unittest.mock import Mock, patch

from gi.repository import Gio, GLib

from betternotes.island_bridge import (
    COLOR_ACCENT_HEX, ISLAND_BUS_NAME, ISLAND_INTERFACE, ISLAND_OBJECT_PATH,
    IslandBridge, build_island_payload, island_app_id, note_id_from_app_id,
)
from betternotes.note import Note
from betternotes.plan import (
    append_quick_item, complete_next_item, new_item, plan_stats, serialize_items,
)
from betternotes.rich_text_serializer import append_plain_line_to_serialized


def make_note(content='', kind='note', color='blue', note_id='abc'):
    return Note(note_id, '', content, color, '', '', kind=kind)


class IslandPayloadTests(unittest.TestCase):
    def test_activity_id(self):
        self.assertEqual(island_app_id('abc'), 'pinplan:note:abc')
        self.assertEqual(note_id_from_app_id(island_app_id('abc')), 'abc')
        for app_id in ('pinplan:note:', 'other:abc', '', None, 42):
            with self.subTest(app_id=app_id):
                self.assertIsNone(note_id_from_app_id(app_id))

    def test_note_payload(self):
        note = make_note('  \n  First line\n \nSecond\nThird\nFourth')
        with patch('betternotes.island_bridge.time.time', return_value=42.125):
            payload = build_island_payload(note, translate=lambda message: message)
        self.assertEqual(payload, {
            'desktopEntry': 'com.github.paperhead.BetterNotes',
            'directActivation': True,
            'title': 'Untitled Note', 'accentHex': '#63B3FF', 'priority': 78,
            'updatedAtMs': 42125, 'kind': 'status', 'subtitle': 'First line',
            'body': 'First line\nSecond\nThird',
            'actions': [{'id': 'expand', 'label': 'Expand'},
                        {'id': 'home', 'label': 'Dashboard'}],
            'replyPlaceholder': 'Quick append line…',
            'iconName': 'document-edit-symbolic', 'sourceLabel': 'PinPlan · Note',
        })

    def test_note_truncation_and_fallback(self):
        payload = build_island_payload(make_note('字' * 190, color='unknown'),
                                       translate=str)
        self.assertEqual(payload['subtitle'], '字' * 59 + '…')
        self.assertEqual(payload['body'], '字' * 159 + '…')
        self.assertEqual(payload['accentHex'], COLOR_ACCENT_HEX['yellow'])
        self.assertEqual(build_island_payload(make_note(), translate=str)['subtitle'],
                         'Sticky note')
        self.assertEqual(set(COLOR_ACCENT_HEX),
                         {'yellow', 'blue', 'green', 'pink', 'orange', 'purple', 'red', 'teal'})
        for accent in COLOR_ACCENT_HEX.values():
            self.assertRegex(accent, r'^#[0-9A-F]{6}$')

    def test_plan_payload_states(self):
        items = [new_item('Finished', done=True)] + [
            new_item(task) for task in ('First', 'Second', 'Third', 'Fourth')
        ]
        note = make_note(serialize_items(items), kind='plan', color='teal')
        partial = build_island_payload(note, translate=str)
        self.assertEqual(partial['kind'], 'progress')
        self.assertEqual(partial['progress'], 1 / 5)
        self.assertEqual(partial['subtitle'], 'Completed 1/5 · First')
        self.assertEqual(partial['body'], '○ First\n○ Second\n○ Third')
        self.assertEqual(partial['actions'], [
            {'id': 'expand', 'label': 'Expand'},
            {'id': 'complete_next', 'label': 'Complete next'},
            {'id': 'home', 'label': 'Dashboard'},
        ])
        self.assertEqual(partial['accentHex'], '#5DD6C8')
        self.assertEqual(partial['iconName'], 'view-list-symbolic')
        self.assertEqual(partial['sourceLabel'], 'PinPlan · Plan')

        empty = build_island_payload(note, [], translate=str)
        self.assertEqual(empty['kind'], 'status')
        self.assertNotIn('progress', empty)
        self.assertEqual(empty['subtitle'], 'Completed 0/0')
        self.assertEqual(empty['body'], '')

        done = build_island_payload(note, items[:1], translate=lambda text: 'T ' + text)
        self.assertEqual(done['kind'], 'progress')
        self.assertEqual(done['progress'], 1.0)
        self.assertEqual(done['subtitle'], 'T Completed 1/1')
        self.assertEqual(done['body'], 'T All tasks completed')
        self.assertEqual(done['replyPlaceholder'], 'T Quick add task…')
        for payload in (empty, done):
            self.assertEqual([action['id'] for action in payload['actions']], ['expand', 'home'])


class IslandBridgeTests(unittest.TestCase):
    def setUp(self):
        translation = patch('betternotes.i18n._', side_effect=str)
        translation.start()
        self.addCleanup(translation.stop)
        self.expand = Mock()
        self.complete = Mock()
        self.home = Mock()
        self.reply = Mock()
        self.dismissed = Mock()
        self.lost = Mock()
        self.bridge = IslandBridge(self.expand, self.complete, self.home, self.reply,
                                   self.dismissed, self.lost)

    def signal(self, name, *args):
        self.bridge._on_signal(None, None, None, None, name,
                               GLib.Variant('(' + 's' * len(args) + ')', args))

    def test_action_and_reply_dispatch(self):
        app_id = island_app_id('abc')
        for action in ('expand', 'complete_next', 'home', 'unknown'):
            self.signal('ActionInvoked', app_id, action)
        self.signal('ActionInvoked', 'other-app', 'expand')
        self.signal('ReplySubmitted', app_id, '  写论文  ')
        self.signal('ReplySubmitted', app_id, '   ')
        self.signal('ReplySubmitted', 'pinplan:note:', 'ignored')
        self.expand.assert_called_once_with('abc')
        self.complete.assert_called_once_with('abc')
        self.home.assert_called_once_with()
        self.reply.assert_called_once_with('abc', '写论文')

    def test_direct_expand_dispatch_only_for_docked_note(self):
        direct = Mock()
        self.bridge._on_direct_expand = direct
        self.signal('DirectActivate', island_app_id('abc'), 'expand')
        direct.assert_not_called()
        with patch.object(self.bridge, '_call', return_value=True):
            self.bridge.dock_note(make_note())
            self.signal('DirectActivate', island_app_id('abc'), 'complete_next')
            self.signal('DirectActivate', 'other-app', 'expand')
            self.signal('DirectActivate', island_app_id('abc'), 'expand')
            self.bridge.undock_note('abc')
            self.signal('DirectActivate', island_app_id('abc'), 'expand')
        direct.assert_called_once_with('abc')
        self.expand.assert_not_called()

    def test_dismissal_and_service_loss(self):
        with patch.object(self.bridge, '_call', return_value=True):
            for note_id in ('abc', 'other'):
                self.assertTrue(self.bridge.dock_note(make_note(note_id=note_id)))
            self.signal('ActivityDismissed', island_app_id('abc'), 'cleared')
            self.assertTrue(self.bridge.is_docked('abc'))
            self.dismissed.assert_not_called()
            self.signal('ActivityDismissed', island_app_id('abc'), 'user')
            self.signal('ActivityDismissed', island_app_id('abc'), 'user')
            self.dismissed.assert_called_once_with('abc')
            self.signal('NameOwnerChanged', ISLAND_BUS_NAME, '', ':1.2')
            self.signal('NameOwnerChanged', 'unrelated', ':1.2', '')
            self.lost.assert_not_called()
            self.signal('NameOwnerChanged', ISLAND_BUS_NAME, ':1.2', '')
            self.signal('NameOwnerChanged', ISLAND_BUS_NAME, ':1.2', '')
            self.lost.assert_called_once_with(['other'])
            self.assertEqual(self.bridge.docked_ids(), set())

    def test_bus_calls_and_subscription_cleanup(self):
        connection = Mock()
        connection.signal_subscribe.side_effect = range(1, 6)
        connection.call_sync.return_value = GLib.Variant('(b)', (True,))
        note = make_note('hello')
        with patch.object(Gio, 'bus_get_sync', return_value=connection) as get_bus:
            get_bus.assert_not_called()
            self.assertFalse(self.bridge.update_note(note))
            self.assertTrue(self.bridge.dock_note(note))
            self.assertTrue(self.bridge.update_note(note))
            self.bridge.docked_ids().clear()
            self.assertTrue(self.bridge.is_docked(note.id))
            self.assertTrue(self.bridge.undock_note(note.id))
            self.signal('ActivityDismissed', island_app_id(note.id), 'cleared')
            self.dismissed.assert_not_called()
            self.assertEqual(self.bridge._clearing_ids, set())
            self.assertTrue(self.bridge.dock_note(note))
            self.bridge.close()
            self.bridge.close()
        get_bus.assert_called_once_with(Gio.BusType.SESSION, None)
        subscriptions = [call.args for call in connection.signal_subscribe.call_args_list]
        self.assertEqual([args[2] for args in subscriptions],
                         ['ActionInvoked', 'DirectActivate', 'ActivityDismissed', 'ReplySubmitted', 'NameOwnerChanged'])
        self.assertEqual(subscriptions[-1][4], ISLAND_BUS_NAME)
        owner, upsert, _, _, clear, *_ = [call.args for call in connection.call_sync.call_args_list]
        self.assertEqual((owner[3], owner[4].unpack(), owner[7]),
                         ('NameHasOwner', (ISLAND_BUS_NAME,), 500))
        self.assertEqual(upsert[:4],
                         (ISLAND_BUS_NAME, ISLAND_OBJECT_PATH, ISLAND_INTERFACE, 'UpsertActivity'))
        app_id, payload = upsert[4].unpack()
        self.assertEqual(app_id, island_app_id(note.id))
        self.assertEqual(json.loads(payload)['body'], 'hello')
        self.assertEqual(upsert[7], 1000)
        self.assertEqual((clear[3], clear[4].unpack()), ('ClearActivity', (app_id,)))
        self.assertEqual([call.args[0] for call in connection.signal_unsubscribe.call_args_list],
                         [1, 2, 3, 4, 5])
        self.assertEqual(self.bridge.docked_ids(), set())

    def test_bus_unavailable(self):
        with patch.object(Gio, 'bus_get_sync', side_effect=GLib.Error('no bus')):
            self.assertFalse(self.bridge.is_available())
            self.assertFalse(self.bridge.dock_note(make_note()))
            self.assertFalse(self.bridge.undock_note('abc'))
            self.bridge.close()


class QuickActionTests(unittest.TestCase):
    def test_plan_stats_and_complete_next(self):
        items = [
            new_item('Done', done=True, due='2026-11-30'),
            new_item('Overdue', due='2026-12-01'),
            new_item('Today', due='2026-12-02'),
            new_item('Future', due='2026-12-03'),
            new_item('No date'),
        ]
        self.assertEqual(plan_stats(items, '2026-12-02'), {
            'done': 1, 'total': 5, 'overdue': 1, 'due_today': 1,
            'next_task': 'Overdue',
        })
        updated, completed = complete_next_item(items)
        self.assertEqual(completed, updated[1])
        self.assertEqual([item['done'] for item in updated], [True, True, False, False, False])
        self.assertFalse(items[1]['done'])
        self.assertIsNot(updated[0], items[0])
        self.assertEqual(complete_next_item(items[:1]), (items[:1], None))
        self.assertEqual(plan_stats([])['next_task'], '')

    def test_append_quick_item(self):
        items = [new_item('Existing')]
        unchanged, item = append_quick_item(items, '  ')
        self.assertEqual(unchanged, items)
        self.assertIsNot(unchanged, items)
        self.assertIsNone(item)
        updated, item = append_quick_item(items, '  写论文  ', '2026-12-02')
        self.assertEqual((item['text'], item['done'], item['due']),
                         ('写论文', False, '2026-12-02'))
        self.assertEqual(updated, [items[0], item])
        self.assertEqual(len(items), 1)
        self.assertEqual(append_quick_item([], 'Task', 'invalid')[1]['due'], '')

    def test_append_plain_line_preserves_formatting(self):
        block = {'type': 'bullet', 'runs': [{'text': 'Keep', 'tags': ['bold']}]}
        original = json.dumps({'blocks': [block]})
        added = {'type': 'paragraph', 'runs': [{'text': '新行', 'tags': []}]}
        self.assertEqual(json.loads(append_plain_line_to_serialized(original, '  新行  ')),
                         {'blocks': [block, added]})
        self.assertEqual(append_plain_line_to_serialized(original, '   '), original)
        self.assertEqual(json.loads(append_plain_line_to_serialized('', '新行')),
                         {'blocks': [added]})
        for plain in ('First\nSecond', '42'):
            blocks = json.loads(append_plain_line_to_serialized(plain, '新行'))['blocks']
            self.assertEqual([entry['runs'][0]['text'] for entry in blocks],
                             plain.split('\n') + ['新行'])
