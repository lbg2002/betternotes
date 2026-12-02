# SPDX-License-Identifier: GPL-3.0-or-later
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree

from betternotes.application import BetterNotesApp, GLib, Gtk
from betternotes.island_bridge import (
    ISLAND_BUS_NAME, IslandBridge, build_due_alert_payload, build_focus_payload,
    focus_app_id, focus_note_id_from_app_id,
)
from betternotes.markdown_preview import (
    render_markdown, render_markdown_interactive, toggle_markdown_checkbox,
)
from betternotes.note_store import NoteStore
from betternotes.plan import (
    cycle_priority, new_item, parse_items, plan_items_to_lines, plan_to_markdown,
    serialize_items, sort_plan_items,
)
from betternotes.rich_text_serializer import (
    BLOCK_TYPES, TAG_NAMES, count_text_stats, deserialize_to_buffer, get_plain_text,
    plain_lines_to_serialized, serialize_buffer, serialized_to_markdown, update_tag_theme,
)


def buffer_text(buffer):
    return buffer.get_text(*buffer.get_bounds(), True)


class RichTextTests(unittest.TestCase):
    def test_block_and_inline_tags_round_trip_with_live_theme(self):
        blocks = [
            {'type': kind, 'runs': [{'text': kind, 'tags': sorted(TAG_NAMES)}]}
            for kind in sorted(BLOCK_TYPES)
        ]
        buffer = Gtk.TextBuffer()
        deserialize_to_buffer(buffer, json.dumps({'blocks': blocks}), dark=True)
        table = buffer.get_tag_table()
        for name in TAG_NAMES | (BLOCK_TYPES - {'paragraph'}) | {'find-match', 'find-current'}:
            self.assertIsNotNone(table.lookup(name), name)
        code = table.lookup('code')
        dark = code.get_property('background-rgba')
        update_tag_theme(buffer)
        self.assertNotEqual(code.get_property('background-rgba'), dark)
        self.assertEqual(json.loads(serialize_buffer(buffer)), {'blocks': blocks})

    def test_markdown_and_stats(self):
        def block(kind, text, tags=()):
            return {'type': kind, 'runs': [{'text': text, 'tags': tags}]}

        content = json.dumps({'blocks': [
            block('h1', 'Title'), block('h2', 'Subheading'), block('quote', 'quoted'),
            block('ordered', 'one', ['bold']), block('ordered', 'two', ['italic']),
            block('bullet', ' item ', ['strikethrough']), block('ordered', 'code', ['code']),
        ]})
        self.assertEqual(serialized_to_markdown(content),
                         '# Title\n## Subheading\n> quoted\n1. **one**\n2. *two*\n-  ~~item~~ \n1. `code`')
        self.assertEqual(serialized_to_markdown('123'), '123')
        self.assertEqual(get_plain_text(plain_lines_to_serialized(['你好', '', 'abc'])), '你好\n\nabc')
        self.assertEqual(count_text_stats('你好abc 42\n日本語'), {'chars': 11, 'words': 7, 'lines': 2})
        self.assertEqual(count_text_stats(''), {'chars': 0, 'words': 0, 'lines': 0})


class InteractiveMarkdownTests(unittest.TestCase):
    def test_ranges_and_rerender(self):
        source = ('# 你好\n- [ ] [例](https://example.org) and [two](http://example.net)\n'
                  '~~~\n- [x] hidden [fake](https://example.org)\n~~~\n  2) [X] done')
        buffer = Gtk.TextBuffer()
        render_markdown(buffer, source)
        light_text = buffer_text(buffer)
        table = buffer.get_tag_table()
        light_colors = {name: table.lookup(name).get_property('foreground-rgba') for name in
                        ('md-code', 'md-block-code', 'md-muted', 'md-link', 'md-quote')}
        ranges = render_markdown_interactive(buffer, source, dark=True)
        self.assertEqual(buffer_text(buffer), light_text)
        for name, color in light_colors.items():
            self.assertNotEqual(table.lookup(name).get_property('foreground-rgba'), color, name)
        self.assertEqual([(light_text[a:b], url) for a, b, url in ranges['links']],
                         [('例', 'https://example.org'), ('two', 'http://example.net')])
        self.assertEqual([(light_text[a:b], line, done)
                          for a, b, line, done in ranges['checkboxes']],
                         [('☐', 1, False), ('☑', 5, True)])

    def test_toggle_keeps_source_format(self):
        source = '  - [ ] task\r\n* [X] done\r\n~~~\r\n- [ ] literal\r\n~~~\r\n'
        self.assertEqual(toggle_markdown_checkbox(source, 0), source.replace('[ ] task', '[x] task'))
        self.assertEqual(toggle_markdown_checkbox(source, 1), source.replace('[X] done', '[ ] done'))
        self.assertEqual(toggle_markdown_checkbox('- [ ]', 0), '- [x]')
        for index in (-1, 2, 3, 99):
            self.assertEqual(toggle_markdown_checkbox(source, index), source)


class PlanTests(unittest.TestCase):
    def test_priority_sort_and_exports(self):
        items = [
            new_item('done', done=True, priority='high'), new_item('normal', priority='invalid'),
            new_item('later', due='2026-12-20', priority='high'),
            new_item('medium', priority='medium'), new_item('undated', priority='high'),
            new_item('earlier', due='2026-12-01', priority='high'),
            new_item('tie', due='2026-12-01', priority='high'), new_item('also done', done=True),
        ]
        self.assertEqual(parse_items(serialize_items(items)), items)
        self.assertEqual(parse_items('{"items":[{"text":"legacy"}]}')[0]['priority'], 'normal')
        self.assertEqual([cycle_priority(p) for p in ('normal', 'medium', 'high')],
                         ['medium', 'high', 'normal'])
        self.assertEqual([item['text'] for item in sort_plan_items(items)],
                         ['earlier', 'tie', 'later', 'undated', 'medium', 'normal', 'done', 'also done'])
        self.assertEqual(items[0]['text'], 'done')
        self.assertEqual(plan_to_markdown('Plan', [items[0], items[3], items[2]]),
                         '# Plan\n\n- [x] done [高]\n- [ ] medium [中]\n- [ ] later [高] 📅 2026-12-20')
        self.assertEqual(plan_items_to_lines([items[0], items[2]]), ['[x] done', '• later (2026-12-20)'])


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.store = NoteStore(':memory:')
        self.addCleanup(self.store.close)

    def test_window_state_upsert_filter_and_cascade(self):
        first, second = self.store.create_note(), self.store.create_note()
        save = self.store.save_window_state
        save(first.id, 10, 520, 'ball')
        save(second.id, 400, 30, 'island')
        self.assertEqual(self.store.get_saved_window_states(), [
            {'note_id': first.id, 'width': 200, 'height': 520, 'state': 'ball'},
            {'note_id': second.id, 'width': 400, 'height': 200, 'state': 'island'},
        ])
        with self.assertRaises(ValueError):
            save(first.id, 200, 200, 'invalid')
        save(first.id, 450, 530, 'pill')
        self.assertEqual([s['note_id'] for s in self.store.get_saved_window_states()],
                         [second.id, first.id])
        self.store.trash_note(second.id)
        self.assertEqual(len(self.store.get_saved_window_states()), 1)
        self.store.delete_note(second.id)
        self.assertEqual(self.store._db.execute('SELECT count(*) FROM window_session').fetchone()[0], 1)
        self.store.remove_window_state(first.id)
        self.assertEqual(self.store.get_saved_window_states(), [])
        save(first.id, 450, 530)
        self.store.clear_window_states()
        self.assertEqual(self.store.get_saved_window_states(), [])

    def test_conversion_uses_plain_text_and_task_markers(self):
        lines = [' - [X] first ', '', '1. second', '* [ ] third', '• fourth', '[x] fifth']
        note = self.store.create_note(title='Keep title', content=plain_lines_to_serialized(lines))
        plan = self.store.convert_note_kind(note.id)
        self.assertEqual((plan.title, plan.kind), ('Keep title', 'plan'))
        self.assertEqual([(item['text'], item['done']) for item in parse_items(plan.content)],
                         [('first', True), ('second', False), ('third', False), ('fourth', False),
                          ('fifth', True)])
        result = self.store.convert_note_kind(plan.id)
        self.assertEqual(result.kind, 'note')
        self.assertEqual(get_plain_text(result.content), '[x] first\n• second\n• third\n• fourth\n[x] fifth')
        self.assertIsNone(self.store.convert_note_kind('missing'))


class IslandFocusTests(unittest.TestCase):
    def test_payloads(self):
        note = SimpleNamespace(title='', color='bad', id='note-id')
        with patch('betternotes.island_bridge.time.time', return_value=12):
            focus = build_focus_payload(note, '', 60000, 72000, str.upper)
            due = build_due_alert_payload(note, 'Read', '2026-12-02', str.upper)
        self.assertEqual(focus, {
            'kind': 'timer', 'desktopEntry': 'com.github.paperhead.BetterNotes',
            'title': 'FOCUS SESSION', 'subtitle': 'FOCUSING · UNTITLED NOTE',
            'body': 'POMODORO COUNTDOWN IN PROGRESS', 'iconName': 'alarm-symbolic',
            'accentHex': '#F5C842', 'sourceLabel': 'PINPLAN · FOCUS', 'durationMs': 60000,
            'countdownEndMs': 72000, 'playing': True, 'priority': 90, 'updatedAtMs': 12000,
            'actions': [{'id': 'finish_focus', 'label': 'DONE'}, {'id': 'expand', 'label': 'EXPAND'},
                        {'id': 'cancel_focus', 'label': 'STOP'}],
        })
        self.assertEqual(due, {
            'kind': 'alert', 'desktopEntry': 'com.github.paperhead.BetterNotes', 'title': 'PLAN DUE',
            'subtitle': '2026-12-02', 'body': 'Read', 'iconName': 'alarm-symbolic',
            'accentHex': '#F5C842', 'sourceLabel': 'PINPLAN · PLAN', 'priority': 88,
            'ttlMs': 12000, 'updatedAtMs': 12000,
            'actions': [{'id': 'expand', 'label': 'EXPAND'},
                        {'id': 'complete_next', 'label': 'COMPLETE NEXT'}],
        })

    @patch('betternotes.i18n.language', return_value='en')
    def test_dispatch_and_cleanup(self, _language):
        expand, finish, cancel, complete = Mock(), Mock(), Mock(), Mock()
        bridge = IslandBridge(on_expand=expand, on_finish_focus=finish, on_cancel_focus=cancel,
                              on_complete_next=complete)
        note = SimpleNamespace(id='test', title='', color='blue')
        app_id = focus_app_id(note.id)
        self.assertEqual(focus_note_id_from_app_id(app_id), note.id)
        self.assertIsNone(focus_note_id_from_app_id(focus_app_id('')))

        def signal(name, *args):
            bridge._on_signal(None, None, None, None, name,
                              GLib.Variant('(' + 's' * len(args) + ')', args))

        with patch.object(bridge, '_call', return_value=True) as call:
            self.assertTrue(bridge.start_focus(note, 'Read', 60000, 72000))
            for action, callback in [('expand', expand), ('finish_focus', finish),
                                     ('cancel_focus', cancel)]:
                signal('ActionInvoked', app_id, action)
                callback.assert_called_once_with(note.id)
            cancel.reset_mock()
            signal('ActivityDismissed', app_id, 'user')
            self.assertFalse(bridge.is_focusing(note.id))
            cancel.assert_called_once_with(note.id)
            self.assertTrue(bridge.send_due_alert(note, 'Read', '2026-12-02'))
            due_id, payload = call.call_args.args[5]
            self.assertEqual(json.loads(payload)['kind'], 'alert')
            signal('ActionInvoked', due_id, 'complete_next')
            complete.assert_called_once_with(note.id)
            bridge.start_focus(note, 'Read', 60000, 72000)
            signal('NameOwnerChanged', ISLAND_BUS_NAME, ':1.1', '')
            self.assertFalse(bridge.is_focusing(note.id))
            bridge.start_focus(note, 'Read', 60000, 72000)
            bridge.close()
            self.assertFalse(bridge.is_focusing(note.id))
            self.assertEqual(call.call_args.args[3:6], ('ClearActivity', '(s)', (app_id,)))


class ApplicationBackendTests(unittest.TestCase):
    def setUp(self):
        language = patch('betternotes.i18n.language', return_value='en')
        language.start()
        self.addCleanup(language.stop)
        self.app = BetterNotesApp()
        self.app.store = NoteStore(':memory:')
        self.addCleanup(self.app.store.close)
        self.app.island_bridge = Mock()
        self.app.send_notification = Mock()

    def test_focus_replacement_cancellation_and_expiry(self):
        first, second = new_item('First'), new_item('Second')
        note = self.app.store.create_note(kind='plan', content=serialize_items([first, second]))
        self.assertIsNone(self.app.start_task_focus(note.id, 'missing', 1))
        with patch.object(GLib, 'timeout_add', side_effect=[31, 32, 33]) as schedule, \
                patch.object(GLib, 'source_remove') as remove:
            self.app.start_task_focus(note.id, first['id'], 1)
            session = self.app.start_task_focus(note.id, second['id'], 2)
            self.assertEqual(session['duration_ms'], 120000)
            self.assertEqual(self.app.get_task_focus(note.id), session)
            remove.assert_called_once_with(31)
            self.app._on_island_cancel_focus(note.id)
            remove.assert_called_with(32)
            self.app.start_task_focus(note.id, second['id'], 1)
            _, callback, note_id = schedule.call_args.args
            self.assertEqual(callback(note_id), GLib.SOURCE_REMOVE)
            self.assertEqual(remove.call_count, 2)
        self.assertIsNone(self.app.get_task_focus(note.id))
        self.assertEqual([item['done'] for item in parse_items(self.app.store.get_note(note.id).content)],
                         [False, True])
        self.app.send_notification.assert_called_once()

    def test_focus_finish_in_open_window_and_due_alert(self):
        task = new_item('Review', due='2000-01-01')
        note = self.app.store.create_note(kind='plan', content=serialize_items([task]))
        win = self.app._note_windows[note.id] = Mock()
        win._plan_find.return_value = task
        self.app._check_due_tasks()
        self.app._check_due_tasks()
        self.app.island_bridge.send_due_alert.assert_called_once_with(note, 'Review', '2000-01-01')
        self.app.start_task_focus(note.id, task['id'], 1)
        self.app._on_island_finish_focus(note.id)
        win._plan_find.assert_called_once_with(task['id'])
        win._save_note.assert_called_once()
        self.assertTrue(task['done'])
        self.assertEqual(win._update_focus_ui.call_count, 2)

    def test_restore_once_and_preserve_windows_on_quit(self):
        note = self.app.store.create_note()
        self.app.record_window_state(note.id, 500, 600, 'pill')
        win = Mock()
        self.app.open_note = Mock(return_value=win)
        self.app.show_main_window = Mock()
        self.app._get_settings = Mock(return_value=None)
        self.app.do_activate()
        self.app.do_activate()
        self.app.open_note.assert_called_once_with(note.id)
        win.set_default_size.assert_called_once_with(500, 600)
        win._collapse_to_compact.assert_called_once_with(force_shape='pill')
        self.app._note_windows[note.id] = win
        win.get_default_size.return_value = (500, 600)
        win._island_docked = False
        win._compact_window._shape = 'pill'
        win.close.side_effect = lambda: self.app._on_note_window_closed(win, note.id)
        self.app.quit = Mock()
        self.app._on_quit(None, None)
        self.assertEqual(self.app.store.get_saved_window_states()[0]['state'], 'pill')
        win.close.assert_called_once()
        self.app.island_bridge.close.assert_called_once()

    def test_opacity_changes_and_restore_preference(self):
        settings = self.app._font_settings = Mock()
        settings.props.settings_schema.has_key.return_value = True
        settings.get_int.return_value = 55
        settings.get_boolean.return_value = False
        win = self.app._note_windows['example'] = Mock()
        self.app._note_opacity_changed(settings, 'note-opacity')
        win.set_opacity.assert_called_once_with(0.6)
        settings.get_int.return_value = 110
        self.assertEqual(self.app.get_note_opacity(), 1.0)
        self.app.store.save_window_state(self.app.store.create_note().id, 420, 520)
        self.app.open_note = Mock()
        self.app.restore_saved_session()
        self.app.open_note.assert_not_called()

    def test_conversion_flushes_window_before_reopening(self):
        note = self.app.store.create_note()
        win = self.app._note_windows[note.id] = Mock()
        win._auto_save.save_now.side_effect = lambda: self.app.store.update_note(
            note.id, content='- [x] saved',
        )
        self.app.open_note = Mock()
        converted = self.app.convert_note_kind(note.id)
        self.assertEqual(converted.kind, 'plan')
        self.assertTrue(parse_items(converted.content)[0]['done'])
        win.close.assert_called_once()
        self.app.open_note.assert_called_once_with(note.id)


class SchemaTests(unittest.TestCase):
    def test_window_preferences_defaults_and_range(self):
        path = Path(__file__).resolve().parents[1] / 'data/com.github.paperhead.BetterNotes.gschema.xml'
        schema = ElementTree.parse(path)
        restore = schema.find(".//key[@name='restore-open-notes']")
        opacity = schema.find(".//key[@name='note-opacity']")
        self.assertEqual((restore.get('type'), restore.findtext('default')), ('b', 'true'))
        self.assertEqual((opacity.get('type'), opacity.findtext('default')), ('i', '100'))
        self.assertEqual(opacity.find('range').attrib, {'min': '60', 'max': '100'})
