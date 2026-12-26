# SPDX-License-Identifier: GPL-3.0-or-later
"""Minimal GTK/XWayland UI smoke test for CI (run inside Xvfb + D-Bus)."""
from betternotes.application import BetterNotesApp
from betternotes.note_window import NoteWindow
from betternotes.plan import parse_items
from betternotes.rich_text_serializer import get_plain_text
from betternotes.preferences import PreferencesWindow
from gi.repository import Pango, GLib, Gdk, Gio
import time


def pump_for(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)
        time.sleep(0.025)


def wait_for(predicate, seconds=3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


app = BetterNotesApp()
assert app.register(None), 'Unable to register GTK app'
note = app.store.create_note(title='Test Plan', kind='plan', color='blue')
window = NoteWindow(application=app, note=note)
window.present()
assert wait_for(lambda: window.get_surface() is not None)
# Test the actual exported GTK action contract; native Shell placement is a
# separate GNOME/Wayland integration test, not an Xvfb assertion.
assert window.get_action_state('pinplan-desktop').unpack() == (note.id, 'expanded', True, False)
remote = Gio.DBusActionGroup.get(
    app.get_dbus_connection(), app.get_dbus_connection().get_unique_name(),
    app.get_dbus_object_path() + '/window/' + str(window.get_id()))
remote.list_actions()
assert wait_for(lambda: remote.has_action('pinplan-desktop')), 'GTK must export the real per-window action over D-Bus'
assert remote.get_action_state('pinplan-desktop').unpack() == (note.id, 'expanded', True, False)
assert not app.store.get_note(note.id).pinned
window._window_above_switch.set_active(False)
window._window_sticky_switch.set_active(True)
assert window.get_action_state('pinplan-desktop').unpack() == (note.id, 'expanded', False, True)
assert wait_for(lambda: remote.get_action_state('pinplan-desktop').unpack() == (note.id, 'expanded', False, True))
remote.change_action_state('pinplan-desktop', GLib.Variant('(ssbb)', (note.id, 'expanded', True, False)))
pump_for(0.15)
assert window.get_action_state('pinplan-desktop').unpack() == (note.id, 'expanded', False, True)
window.change_action_state('pinplan-desktop', GLib.Variant('(ssbb)', (note.id, 'expanded', True, False)))
assert window.get_action_state('pinplan-desktop').unpack() == (note.id, 'expanded', False, True)
window._window_above_switch.set_active(True)
window._window_sticky_switch.set_active(False)
assert hasattr(window, '_plan_box')
assert window._plan_progress.get_parent().has_css_class('plan-footer-summary')
assert window._plan_fold.get_label() is None
assert window._plan_progress_bar.get_parent().has_css_class('plan-footer')
# Reproduce the crash: two rapid taps before GTK processes focus changes.
window._plan_add(None)
window._plan_add(None)
assert len(window._plan_items) == 1, 'Double click must create one draft'
item = window._plan_items[0]
assert wait_for(lambda: window._plan_widgets[item['id']][1].get_visible())
window._plan_add(None)
assert len(window._plan_items) == 1, 'Repeat tap on empty editor must be safe'
window._plan_widgets[item['id']][1].set_text('Test checkbox item')
window._plan_finish_edit(window._plan_widgets[item['id']][1], item['id'])
assert not window._plan_widgets[item['id']][1].get_visible(), 'Editor should leave on Enter'
window._plan_start_edit(None, item['id'])
window._plan_start_edit(None, item['id'])
assert wait_for(lambda: window._plan_widgets[item['id']][1].get_visible())
window._plan_finish_edit(None, item['id'])
assert not window._plan_widgets[item['id']][1].get_visible()
row = window._plan_box.get_first_child()
checkbox = row.get_first_child()
checkbox.set_active(True)
assert window._plan_items[0]['done'] is True
assert window._plan_progress_bar.get_fraction() == 1
assert '<s>' in window._plan_widgets[item['id']][0].get_label()
assert window._plan_box.get_first_child().has_css_class('plan-item-done')
window._plan_add(None)
assert wait_for(lambda: window._plan_widgets[window._plan_items[-1]['id']][1].get_visible())
window._plan_drop(None, window._plan_items[1]['id'], 0, 0, window._plan_items[0]['id'])
assert window._plan_items[0]['text'] == ''
window._plan_widgets[window._plan_items[0]['id']][1].set_text('Dragged item')
window._plan_finish_edit(None, window._plan_items[0]['id'])
window._plan_fold.set_active(True)
assert window._plan_fold.get_active()
assert window._plan_box.get_first_child().get_next_sibling() is None
window._plan_fold.set_active(False)
window._save_note()
stored = app.store.get_note(note.id)
assert stored.kind == 'plan'
assert len(parse_items(stored.content)) == 2
assert any(i['done'] for i in parse_items(stored.content))
removed_id = window._plan_items[0]['id']
window._plan_delete(None, removed_id)
assert window._plan_undo_button.get_visible()
window._save_note()
assert len(parse_items(app.store.get_note(note.id).content)) == 1
window._plan_undo(None)
assert window._plan_find(removed_id) is not None
assert len(window._plan_items) == 2
assert not window._plan_undo_button.get_visible()

# Enter should commit text and open a new task, not keep the old row editing.
window._plan_add(None)
current_id = window._plan_items[-1]['id']
assert wait_for(lambda: window._plan_widgets[current_id][1].get_visible())
field = window._plan_widgets[current_id][1]
field.set_text('Write the paper')
window._plan_enter(field, current_id)
assert wait_for(lambda: window._plan_widgets[window._plan_items[-1]['id']][1].get_visible())
assert window._plan_find(current_id)['text'] == 'Write the paper'
assert not window._plan_widgets[current_id][1].get_visible()
assert len(window._plan_items) == 4
assert window._plan_widgets[window._plan_items[-1]['id']][1].get_visible()
# Blank trailing draft disappears when clicking out of the editor.
window._plan_finish_edit(None, window._plan_items[-1]['id'])
assert wait_for(lambda: len(window._plan_items) == 3)

# Immediate collapse/restore: no coordinate matching, no invisible
# staging, and no timers that defer interaction. Both modes are regression
# tested since GNOME users reported 2-3 second waits and visible jumps.
settings = app._get_settings()
settings.set_string('compact-shape', 'ball')
window.present()
assert wait_for(lambda: window.get_surface() is not None)
before = time.monotonic()
window._collapse_to_compact()
elapsed = time.monotonic() - before
assert elapsed < 0.5, f'Collapse blocked for {elapsed:.3f}s'
assert window._compact_window is not None
assert not window.get_visible(), 'Full note should hide on first click'
ball = window._compact_window
assert ball.get_action_state('pinplan-desktop').unpack() == (note.id, 'ball', True, False)
assert ball._shape == 'ball'
assert ball.get_visible()
assert ball.get_opacity() == 1.0
assert not ball.get_decorated()

before = time.monotonic()
ball._on_clicked(None)
elapsed = time.monotonic() - before
assert elapsed < 0.5, f'Expand blocked for {elapsed:.3f}s'
assert window._compact_window is None
assert window.get_visible()
assert window.get_opacity() == 1.0
assert not hasattr(window, '_prepare_compact')
assert not hasattr(window, '_prepare_expanded')
assert not hasattr(window, '_watch_restore_position')
assert not hasattr(window, '_finish_restore_near_handle')

# Same immediate switch for the user's rounded rectangle preference.
settings.set_string('compact-shape', 'pill')
window._collapse_to_compact()
pill = window._compact_window
assert pill is not None and pill._shape == 'pill'
assert not window.get_visible()
assert pill.get_visible()
window._restore_from_compact()
assert window.get_visible()
assert window._compact_window is None

legacy = app.store.create_note(title='Old note', kind='note')
note_window = NoteWindow(application=app, note=legacy)
assert hasattr(note_window, '_text_view')
note_window._save_note()
# Pasted Markdown gets a read-only preview without converting or losing
# the source syntax in the original rich-text JSON/SQLite persistence.
markdown = """# 研究计划
**重点** 和 *补充*
- [x] 文献
```python
print(1)
```"""
note_window._buffer.set_text(markdown)
note_window._save_note()
source_before = app.store.get_note(legacy.id).content
note_window._markdown_preview_button.set_active(True)
assert note_window._markdown_stack.get_visible_child_name() == 'preview'
preview_buffer = note_window._markdown_view.get_buffer()
preview_text = preview_buffer.get_text(
    preview_buffer.get_start_iter(), preview_buffer.get_end_iter(), True
)
assert '研究计划' in preview_text and '重点' in preview_text and '# 研究计划' not in preview_text
assert '☑ 文献' in preview_text
assert note_window._buffer.get_text(
    note_window._buffer.get_start_iter(), note_window._buffer.get_end_iter(), True
) == markdown
note_window._save_note()
assert app.store.get_note(legacy.id).content == source_before
note_window._markdown_preview_button.set_active(False)
assert note_window._markdown_stack.get_visible_child_name() == 'source'
assert note_window._text_view.get_editable()

# Closing dashboard while a sticky window remains open must not lock user out.
from betternotes.main_window import MainWindow
first_main = app.show_main_window()
assert isinstance(first_main, MainWindow)
assert app.show_main_window() is first_main, 'Should reuse an existing dashboard'
first_main.close()
assert wait_for(lambda: first_main not in app.get_windows())
window._open_main_window()  # plan window home button
reopened = [w for w in app.get_windows() if isinstance(w, MainWindow)]
assert len(reopened) == 1
note_window._open_main_window()  # regular note home button
assert len([w for w in app.get_windows() if isinstance(w, MainWindow)]) == 1
reopened[0].close()


note_window.present()
note_window._collapse_to_compact()
assert note_window._compact_window is not None
assert not note_window.get_visible()
note_window._restore_from_compact()
assert note_window._compact_window is None
assert note_window.get_visible()

# An IME composition can outlast the autosave timeout.
note_id = note_window._note.id
note_window._buffer.set_text('中文输入')
note_window._text_view.emit('preedit-changed', 'pin')
pump_for(0.7)
assert '中文输入' not in get_plain_text(app.store.get_note(note_id).content)
note_window._text_view.emit('preedit-changed', '')
assert wait_for(lambda: '中文输入' in get_plain_text(app.store.get_note(note_id).content))

# Global typography changes should affect already-open editor windows.
settings = app._get_settings()
assert settings is not None, 'CI must expose compiled GSettings schema'
prefs = PreferencesWindow(version=app.version)
assert prefs._check_button.get_sensitive()
prefs._show_update((None, False))
assert prefs._update_row.get_subtitle()
assert prefs._check_button.get_sensitive()
# The install action lives in the release dialog. Verify both choices without
# launching a package manager or requiring a real GitHub release.
from betternotes.updates import Release
from unittest.mock import patch
candidate = Release("9.9.9", "test.deb", "https://example.invalid", "0"*64, "Fix <layout>")
with patch.object(PreferencesWindow, 'get_root', return_value=window), \
        patch('betternotes.preferences.Adw.AlertDialog') as dialog_type, \
        patch.object(prefs, '_install_update') as install:
    prefs._show_update((candidate, True))
    dialog = dialog_type.return_value
    responses = [call.args[0] for call in dialog.add_response.call_args_list]
    assert responses == ['later', 'install']
    child = dialog.set_extra_child.call_args.args[0].get_child()
    label = child if hasattr(child, 'get_text') else child.get_child()
    assert label.get_text() == candidate.notes
    respond = dialog.connect.call_args.args[1]
    respond(dialog, 'later')
    install.assert_not_called()
    prefs._show_update((candidate, True))
    dialog.connect.call_args.args[1](dialog, 'install')
    install.assert_called_once_with(candidate)
assert prefs._font_button.get_font_desc() is not None
settings.set_int('font-size', 20)
settings.set_string('font-family', 'Noto Sans CJK SC')
assert settings.get_int('font-size') == 20
assert settings.get_string('font-family') == 'Noto Sans CJK SC'
prefs._font_button.set_font_desc(Pango.FontDescription.from_string('Monospace'))
assert settings.get_string('font-family') == 'Monospace'
prefs._on_reset_typography(None)
assert settings.get_string('font-family') == ''
assert settings.get_int('font-size') == 14
prefs.close()

# New plans should have an editable title from first creation.
count_before = len(app.store.get_all_notes())
app._create_note('plan')
assert len(app.store.get_all_notes()) == count_before + 1
last_plan = app.store.get_all_notes()[0]
assert last_plan.title, 'Creating plan must not leave an empty title'
assert last_plan.kind == 'plan'
app.close_note_window(last_plan.id)

# Test Dynamic Island mode falls back cleanly to pill when LiquidShell is unavailable.
settings.set_string('compact-shape', 'island')
window._collapse_to_compact()
assert window._island_docked or window._compact_window is not None
if window._compact_window is not None:
    assert window._compact_window._shape == 'pill'
window.restore_if_collapsed()
assert window.get_visible()
assert not window._island_docked
assert window._compact_window is None

# A direct Shell request must restore the exact retained editor once, without GTK present.
from unittest.mock import patch
from betternotes.island_bridge import island_app_id
retained = app.open_note(note.id)
with patch.object(app.island_bridge, '_call', return_value=True):
    assert retained._collapse_to_island()
    assert not retained.get_visible()
    with patch.object(retained, 'present', wraps=retained.present) as present:
        for _ in range(2):
            app.island_bridge._on_signal(None, None, None, None, 'DirectActivate',
                GLib.Variant('(ss)', (island_app_id(note.id), 'expand')))
        present.assert_not_called()
    assert app._note_windows[note.id] is retained
    assert retained.get_visible() and not retained._island_docked
    assert not app.island_bridge.is_docked(note.id)
retained.close()

# Pin toggling and MainWindow kind filter + plan card rendering.
assert app.toggle_note_pin(note.id) is True
assert window._note.pinned is True
assert window._pin_btn.get_active() is True
from betternotes.note_card import NoteCard
plan_card = NoteCard(app.store.get_note(note.id))
assert plan_card.note_id == note.id
main_dash = app.show_main_window()
main_dash._kind_buttons['plan'][0].set_active(True)
assert main_dash._kind_filter == 'plan'
main_dash._kind_buttons['all'][0].set_active(True)
main_dash.close()

# v0.6.0: Pending input formatting, highlight, block style, find bar, priority & conversion.
note_window.present()
assert wait_for(lambda: note_window.get_surface() is not None)
note_window._buffer.set_text('')
note_window._action_format(None, None, 'bold')
assert 'bold' in note_window._pending_formats
note_window._buffer.insert_at_cursor('加粗局部文字')
bold_tag = note_window._buffer.get_tag_table().lookup('bold')
check_iter = note_window._buffer.get_start_iter()
assert bold_tag is not None and check_iter.has_tag(bold_tag)
note_window._on_format_toggled(None, 'hl-yellow', True)
assert 'hl-yellow' in note_window._pending_formats
note_window._buffer.insert_at_cursor('高亮')
note_window._toggle_block_style('h1')
h1_tag = note_window._buffer.get_tag_table().lookup('h1')
assert h1_tag is not None and note_window._buffer.get_start_iter().has_tag(h1_tag)
note_window._save_note()
assert 'hl-yellow' in app.store.get_note(note_window._note.id).content

# Find bar search and clear
note_window._open_find_bar()
assert note_window._find_revealer.get_reveal_child()
note_window._find_entry.set_text('加粗')
assert wait_for(lambda: len(note_window._find_matches) == 1)
note_window._close_find_bar()
assert not note_window._find_revealer.get_reveal_child()

# Plan priority cycling & smart sort
p_item = window._plan_items[0]
window._plan_cycle_priority(None, p_item['id'])
assert window._plan_find(p_item['id'])['priority'] == 'medium'
window._plan_sort()
assert len(window._plan_items) >= 1

# Note -> Plan conversion
conv_id = note_window._note.id
note_window.close()
app.open_note(conv_id)
converted = app.convert_note_kind(conv_id)
assert converted is not None and converted.kind == 'plan'
assert wait_for(lambda: conv_id in app._note_windows)
app.close_note_window(conv_id)

window.close()
app.store.close()
print('GTK plan and regular note UI smoke test passed')
