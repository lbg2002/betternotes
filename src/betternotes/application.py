# SPDX-License-Identifier: GPL-3.0-or-later

import os
import time
from datetime import date
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from betternotes.constants import APP_ID
from betternotes.desktop_policy import BRIDGE_NAME
from betternotes.i18n import _
from betternotes.island_bridge import IslandBridge
from betternotes.note_store import NoteStore
from betternotes.main_window import MainWindow
from betternotes.plan import (
    append_quick_item, complete_next_item, new_item, parse_items, serialize_items,
)
from betternotes.rich_text_serializer import append_plain_line_to_serialized
from betternotes.font_settings import make_font_css


class BetterNotesApp(Adw.Application):

    __gsignals__ = {
        'note-content-changed': (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'note-changed': (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'note-created': (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'note-trashed': (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'note-restored': (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'note-deleted': (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'desktop-bridge-changed': (GObject.SignalFlags.RUN_LAST, None, (bool,)),
    }

    def __init__(self, version='0.7.2', **kwargs):
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
            **kwargs,
        )
        self.version = version
        self.store = None
        self._note_windows = {}
        self._island_held_ids = set()
        self.island_bridge = None
        self._reminded_this_session = set()
        self._focus_sessions = {}
        self._session_restored = False
        self._quitting = False
        self.desktop_bridge_available = False
        self._desktop_watch = None

    def do_startup(self):
        Adw.Application.do_startup(self)
        self.store = NoteStore()
        self._desktop_watch = Gio.bus_watch_name(
            Gio.BusType.SESSION, BRIDGE_NAME, Gio.BusNameWatcherFlags.NONE,
            lambda *_: self._desktop_bridge_changed(True),
            lambda *_: self._desktop_bridge_changed(False))
        # Gio dispatches subscriptions on the GLib context where they are
        # registered. The bridge is used from the application's main thread.
        self.island_bridge = IslandBridge(
            on_expand=self._on_island_expand,
            on_direct_expand=self._on_island_direct_expand,
            on_complete_next=self._on_island_complete_next,
            on_open_home=self._on_island_open_home,
            on_reply=self._on_island_reply,
            on_dismissed=self._on_island_dismissed,
            on_service_lost=self._on_island_service_lost,
            on_finish_focus=self._on_island_finish_focus,
            on_cancel_focus=self._on_island_cancel_focus,
        )
        self._load_css()
        self._setup_live_fonts()
        self._setup_actions()
        self._setup_shortcuts()
        # Lightweight reminder checks only while the application is running.
        GLib.timeout_add_seconds(10, self._check_due_tasks, False)
        GLib.timeout_add_seconds(900, self._check_due_tasks, True)

    def _desktop_bridge_changed(self, available):
        if self.desktop_bridge_available != available:
            self.desktop_bridge_available = available
            self.emit('desktop-bridge-changed', available)

    def _load_css(self):
        css_provider = Gtk.CssProvider()
        loaded = False

        # Try gresource first
        try:
            resources = Gio.resources_lookup_data(
                '/com/github/paperhead/BetterNotes/style.css',
                Gio.ResourceLookupFlags.NONE,
            )
            if resources:
                css_provider.load_from_resource('/com/github/paperhead/BetterNotes/style.css')
                loaded = True
        except GLib.Error:
            pass

        # Fallback: load from filesystem (dev mode)
        if not loaded:
            search_paths = [
                # Installed location next to the module
                os.path.join(os.path.dirname(os.path.dirname(
                    os.path.abspath(__file__))), 'style.css'),
                # Source tree
                os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
                    os.path.abspath(__file__)))), 'data', 'resources', 'style.css'),
            ]
            for css_path in search_paths:
                if os.path.exists(css_path):
                    css_provider.load_from_path(css_path)
                    break

        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            css_provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

    def _setup_live_fonts(self):
        """One provider per app: updating it restyles *existing* note windows."""
        self._font_provider = Gtk.CssProvider()
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, self._font_provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1,
            )
        self._font_settings = self._get_settings()
        if self._font_settings:
            self._font_settings.connect('changed::font-family', self._font_setting_changed)
            self._font_settings.connect('changed::font-size', self._font_setting_changed)
            if self._font_settings.props.settings_schema.has_key('note-opacity'):
                self._font_settings.connect('changed::note-opacity', self._note_opacity_changed)
        self._apply_font_settings()

    def _font_setting_changed(self, settings, key):
        self._apply_font_settings()

    def _apply_font_settings(self):
        settings = getattr(self, '_font_settings', None)
        family = settings.get_string('font-family') if settings else ''
        size = settings.get_int('font-size') if settings else 14
        self._font_provider.load_from_data(make_font_css(family, size).encode('utf-8'))

    def get_note_opacity(self) -> float:
        settings = getattr(self, '_font_settings', None) or self._get_settings()
        if settings is None or not settings.props.settings_schema.has_key('note-opacity'):
            return 1.0
        return max(60, min(100, settings.get_int('note-opacity'))) / 100.0

    def _note_opacity_changed(self, settings, key):
        opacity = self.get_note_opacity()
        for win in self._note_windows.values():
            win.set_opacity(opacity)

    def _setup_actions(self):
        actions = [
            ('new-note', self._on_new_note, None),
            ('new-plan', self._on_new_plan, None),
            ('new-plan-daily', self._on_new_plan_daily, None),
            ('new-plan-weekly', self._on_new_plan_weekly, None),
            ('new-plan-study', self._on_new_plan_study, None),
            ('export-backup', self._on_export_backup, None),
            ('import-backup', self._on_import_backup, None),
            ('about', self._on_about, None),
            ('quit', self._on_quit, None),
            ('preferences', self._on_preferences, None),
            ('shortcuts', self._on_shortcuts, None),
        ]
        for name, callback, param_type in actions:
            action = Gio.SimpleAction.new(name, param_type)
            action.connect('activate', callback)
            self.add_action(action)

    def _setup_shortcuts(self):
        self.set_accels_for_action('app.new-note', ['<Control>n'])
        self.set_accels_for_action('app.new-plan', ['<Control><Shift>n'])
        self.set_accels_for_action('app.quit', ['<Control>q'])
        self.set_accels_for_action('app.shortcuts', ['<Control>question'])
        self.set_accels_for_action('app.preferences', ['<Control>comma'])

    def do_activate(self):
        self.show_main_window()
        if not self._session_restored:
            self.restore_saved_session()

    def restore_saved_session(self):
        if self._session_restored:
            return
        self._session_restored = True
        settings = getattr(self, '_font_settings', None) or self._get_settings()
        if (settings is not None and settings.props.settings_schema.has_key('restore-open-notes')
                and not settings.get_boolean('restore-open-notes')):
            return
        for saved in self.store.get_saved_window_states():
            win = self.open_note(saved['note_id'])
            if win is None:
                continue
            win.set_default_size(saved['width'], saved['height'])
            if saved['state'] in ('ball', 'pill', 'island'):
                win._collapse_to_compact(force_shape=saved['state'])


    def show_main_window(self):
        """Focus the existing main window or reopen it after being closed.

        get_active_window() may be a pinned note or a minimized ball, so
        inspect ALL app windows instead of constructing duplicate dashboards.
        """
        for win in self.get_windows():
            if isinstance(win, MainWindow):
                win.present()
                return win
        win = MainWindow(application=self)
        win.present()
        return win

    def open_note(self, note_id):
        from betternotes.note_window import NoteWindow

        if note_id in self._note_windows:
            win = self._note_windows[note_id]
            if getattr(win, '_island_docked', False):
                win._restore_from_island()
                return win
            if getattr(win, '_compact_window', None) is not None:
                win._restore_from_compact()
                return win
            if hasattr(win, 'restore_if_collapsed'):
                win.restore_if_collapsed()
            elif hasattr(win, '_restore_from_compact'):
                win._restore_from_compact()
            win.present()
            return win

        note = self.store.get_note(note_id)
        if note is None or note.is_trashed:
            return

        win = NoteWindow(application=self, note=note)
        self._note_windows[note_id] = win
        win.connect('close-request', self._on_note_window_closed, note_id)
        for prop in ('visible', 'default-width', 'default-height'):
            win.connect(f'notify::{prop}', self._on_window_state_changed, note_id)
        win.set_opacity(self.get_note_opacity())
        win.present()
        return win

    def record_window_state(self, note_id: str, width: int, height: int, state: str = 'expanded'):
        self.store.save_window_state(note_id, width, height, state)

    def clear_window_state(self, note_id: str):
        if not self._quitting:
            self.store.remove_window_state(note_id)

    def _on_window_state_changed(self, win, param, note_id):
        if not self._quitting and self._note_windows.get(note_id) is win:
            self._record_open_window(win, note_id)

    def _record_open_window(self, win, note_id):
        width, height = win.get_default_size()
        if win._island_docked:
            state = 'island'
        elif win._compact_window is not None:
            state = win._compact_window._shape
        elif win.get_visible():
            state = 'expanded'
        else:
            return
        self.record_window_state(note_id, width, height, state)

    def convert_note_kind(self, note_id: str):
        win = self._note_windows.get(note_id)
        if hasattr(win, '_auto_save'):
            win._auto_save.save_now()
        self.close_note_window(note_id)
        note = self.store.convert_note_kind(note_id)
        if note is not None:
            self.stop_task_focus(note_id)
            self.emit('note-changed', note_id)
            self.open_note(note_id)
        return note

    def toggle_note_pin(self, note_id) -> bool:
        pinned = self.store.toggle_pin(note_id)
        win = self._note_windows.get(note_id)
        if win is not None:
            win._note.pinned = pinned
            if hasattr(win, '_update_pin_ui'):
                win._update_pin_ui()
        self.emit('note-changed', note_id)
        return pinned

    def mark_island_docked(self, note_id):
        if note_id not in self._island_held_ids:
            self.hold()
            self._island_held_ids.add(note_id)

    def unmark_island_docked(self, note_id):
        if note_id in self._island_held_ids:
            self._island_held_ids.remove(note_id)
            self.release()

    def _on_island_expand(self, note_id):
        if note_id not in self._note_windows and self.island_bridge.is_docked(note_id):
            self.island_bridge.undock_note(note_id)
        self.open_note(note_id)
        self.unmark_island_docked(note_id)

    def _on_island_direct_expand(self, note_id):
        if self._quitting:
            return
        win = self._note_windows.get(note_id)
        if win is not None and win._island_docked:
            # Shell owns the user-click focus timestamp and exact activation.
            # Do not ask GTK for background activation (which may toast).
            win._restore_from_island(shell_activation=True)
        elif win is None:
            self._on_island_expand(note_id)

    def start_task_focus(self, note_id: str, item_id: str, minutes: int) -> dict | None:
        if self._quitting or not isinstance(minutes, int):
            return None
        duration_ms = minutes * 60 * 1000
        if not 0 < duration_ms <= 0xFFFFFFFF:
            return None
        win = self._note_windows.get(note_id)
        note = self._load_island_note(note_id, win)
        if note is None or note.kind != 'plan':
            return None
        item = next((item for item in parse_items(note.content)
                     if item['id'] == item_id and not item['done']), None)
        if item is None:
            return None

        self.stop_task_focus(note_id)
        end_ms = int(time.time() * 1000) + duration_ms
        self.hold()
        session = {
            'item_id': item_id, 'item_text': item['text'], 'end_ms': end_ms,
            'duration_ms': duration_ms,
            'timer_id': GLib.timeout_add(duration_ms, self._expire_task_focus, note_id),
        }
        self._focus_sessions[note_id] = session
        if self.island_bridge is not None:
            self.island_bridge.start_focus(note, item['text'], duration_ms, end_ms)
        self._task_focus_changed(note_id)
        return session.copy()

    def get_task_focus(self, note_id: str) -> dict | None:
        session = self._focus_sessions.get(note_id)
        return session.copy() if session is not None else None

    def stop_task_focus(self, note_id: str, complete_item: bool = False):
        session = self._focus_sessions.pop(note_id, None)
        if session is None:
            return
        try:
            if session['timer_id'] is not None:
                GLib.source_remove(session['timer_id'])
            if self.island_bridge is not None:
                self.island_bridge.stop_focus(note_id)
            if complete_item:
                self._complete_focused_item(note_id, session['item_id'])
            self._task_focus_changed(note_id)
        finally:
            self.release()

    def _complete_focused_item(self, note_id, item_id):
        win = self._note_windows.get(note_id)
        if hasattr(win, '_plan_find'):
            item = win._plan_find(item_id)
            if item is not None and not item['done']:
                item['done'] = True
                win._plan_refresh()
                win._save_note()
            return
        note = self._load_island_note(note_id, win)
        if note is None or note.kind != 'plan':
            return
        items = parse_items(note.content)
        item = next((item for item in items if item['id'] == item_id), None)
        if item is not None and not item['done']:
            item['done'] = True
            self._save_island_content(note, serialize_items(items), win, items)

    def _task_focus_changed(self, note_id):
        win = self._note_windows.get(note_id)
        if hasattr(win, '_update_focus_ui'):
            win._update_focus_ui()
        self.emit('note-changed', note_id)

    def _expire_task_focus(self, note_id):
        session = self._focus_sessions.get(note_id)
        if session is not None:
            session['timer_id'] = None
            self.stop_task_focus(note_id, complete_item=True)
            notification = Gio.Notification.new(_('Focus session complete'))
            notification.set_body(session['item_text'])
            self.send_notification('pinplan-focus-' + note_id, notification)
        return GLib.SOURCE_REMOVE

    def _on_island_finish_focus(self, note_id):
        self.stop_task_focus(note_id, complete_item=True)

    def _on_island_cancel_focus(self, note_id):
        self.stop_task_focus(note_id, complete_item=False)

    def _on_island_dismissed(self, note_id):
        win = self._note_windows.get(note_id)
        try:
            if hasattr(win, '_restore_from_island'):
                win._restore_from_island(already_dismissed=True)
        finally:
            self.unmark_island_docked(note_id)

    def _on_island_open_home(self):
        self.show_main_window()

    def _on_island_complete_next(self, note_id):
        win = self._note_windows.get(note_id)
        if hasattr(win, 'complete_next_plan_item'):
            win.complete_next_plan_item()
            return
        note = self._load_island_note(note_id, win)
        if note is None or note.kind != 'plan':
            return
        items, completed = complete_next_item(parse_items(note.content))
        if completed is not None:
            self._save_island_content(note, serialize_items(items), win, items)

    def _on_island_reply(self, note_id, text):
        win = self._note_windows.get(note_id)
        if hasattr(win, 'append_quick_reply'):
            win.append_quick_reply(text)
            return
        note = self._load_island_note(note_id, win)
        if note is None:
            return
        if note.kind == 'plan':
            items, created = append_quick_item(parse_items(note.content), text)
            if created is not None:
                self._save_island_content(note, serialize_items(items), win, items)
        else:
            content = append_plain_line_to_serialized(note.content, text)
            if content != note.content:
                self._save_island_content(note, content, win)

    def _load_island_note(self, note_id, win):
        if hasattr(win, '_auto_save'):
            win._auto_save.save_now()
        note = self.store.get_note(note_id)
        return note if note is not None and not note.is_trashed else None

    def _save_island_content(self, note, content, win, items=None):
        self.store.update_note(note.id, content=content)
        updated_note = self.store.get_note(note.id)
        if hasattr(win, '_load_note'):
            win._note.content = updated_note.content
            win._load_note()
        self.emit('note-content-changed', note.id)
        if self.island_bridge is not None:
            self.island_bridge.update_note(updated_note, items)

    def _on_island_service_lost(self, note_ids):
        for note_id in note_ids:
            self.unmark_island_docked(note_id)
            win = self._note_windows.get(note_id)
            if hasattr(win, '_handle_island_lost'):
                win._handle_island_lost()
            elif hasattr(win, '_restore_from_island'):
                win._restore_from_island(already_dismissed=True)
            elif win is not None:
                self.open_note(note_id)

    def _close_island_bridge(self):
        if self.island_bridge is not None:
            self.island_bridge.close()
        for note_id in self._island_held_ids.copy():
            self.unmark_island_docked(note_id)

    def do_shutdown(self):
        if self._desktop_watch is not None:
            Gio.bus_unwatch_name(self._desktop_watch)
            self._desktop_watch = None
        self._quitting = True
        self._stop_all_task_focus()
        self._close_island_bridge()
        Adw.Application.do_shutdown(self)

    def _on_note_window_closed(self, win, note_id):
        self._note_windows.pop(note_id, None)
        self.clear_window_state(note_id)
        return False

    def close_note_window(self, note_id):
        win = self._note_windows.pop(note_id, None)
        if win:
            win.close()

    def _get_settings(self):
        schema_source = Gio.SettingsSchemaSource.get_default()
        if schema_source and schema_source.lookup(APP_ID, True):
            return Gio.Settings.new(APP_ID)
        return None

    def _on_new_note(self, action, param):
        self._create_note('note')

    def _on_new_plan(self, action, param):
        self._create_note('plan')

    def _on_new_plan_daily(self, action, param):
        self._create_note('plan', 'daily')

    def _on_new_plan_weekly(self, action, param):
        self._create_note('plan', 'weekly')

    def _on_new_plan_study(self, action, param):
        self._create_note('plan', 'study')

    def _create_note(self, kind, template=None):
        from betternotes.colors import DEFAULT_COLOR

        color = DEFAULT_COLOR
        settings = self._get_settings()
        if settings:
            color = settings.get_string('default-color') or DEFAULT_COLOR

        templates = {
            'daily': (_('Daily plan'), [_('Most important task'), _('Focus work'), _('Daily review')]),
            'weekly': (_('Weekly plan'), [_('Monday goals'), _('Midweek review'), _('Weekly summary')]),
            'study': (_('Study plan'), [_('Read material'), _('Practice'), _('Review notes')]),
        }
        title, items = templates.get(
            template, (_('New plan') if kind == 'plan' else '', [])
        )
        content = serialize_items([new_item(text) for text in items]) if template else ''
        note = self.store.create_note(title=title, content=content, color=color,
                                      kind=kind)
        self.emit('note-created', note.id)
        self.open_note(note.id)

    def _on_export_backup(self, action, param):
        import json
        from betternotes.backup import make_archive
        dialog = Gtk.FileDialog(title=_('Export backup'), initial_name='pinplan-backup.json')
        dialog.save(self.get_active_window(), None, self._backup_save_done)

    def _backup_save_done(self, dialog, result):
        import json
        from betternotes.backup import make_archive
        try:
            chosen = dialog.save_finish(result)
            if not chosen or not chosen.get_path():
                return
            for win in list(self._note_windows.values()):
                if hasattr(win, '_auto_save'):
                    win._auto_save.save_now()
            archive = make_archive(self.store)
            with open(chosen.get_path(), 'w', encoding='utf-8') as file:
                json.dump(archive, file, ensure_ascii=False, indent=2)
            self._backup_notice(_('Backup exported'))
        except GLib.Error:
            return  # User cancelled the file dialog.
        except (OSError, ValueError) as exc:
            self._backup_notice(_('Backup failed: ') + str(exc))

    def _on_import_backup(self, action, param):
        dialog = Gtk.FileDialog(title=_('Import backup'))
        dialog.open(self.get_active_window(), None, self._backup_open_done)

    def _backup_open_done(self, dialog, result):
        import json
        from betternotes.backup import restore_archive
        try:
            chosen = dialog.open_finish(result)
            if not chosen or not chosen.get_path():
                return
            # Flush in-flight edits before restoring additional records.
            for win in list(self._note_windows.values()):
                if hasattr(win, '_auto_save'):
                    win._auto_save.save_now()
            if os.path.getsize(chosen.get_path()) > 20 * 1024 * 1024:
                raise ValueError(_('Backup file is too large'))
            with open(chosen.get_path(), encoding='utf-8') as file:
                archive = json.load(file)
            restored = restore_archive(self.store, archive)
            self.emit('note-created', '')
            self._backup_notice(_('Imported {count} notes').format(count=restored))
        except GLib.Error:
            return
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self._backup_notice(_('Import failed: ') + str(exc))

    def _backup_notice(self, message):
        win = next((win for win in self.get_windows() if isinstance(win, MainWindow)), None)
        if win:
            win._show_toast(message)

    def _check_due_tasks(self, repeat=True):
        today = date.today().isoformat()
        if not self.store:
            return GLib.SOURCE_REMOVE
        for note in self.store.get_all_notes():
            if note.kind != 'plan':
                continue
            for item in parse_items(note.content):
                due = item.get('due', '')
                if item['done'] or not due or due > today:
                    continue
                key = (note.id, item['id'], due)
                if key in self._reminded_this_session:
                    continue
                self._reminded_this_session.add(key)
                notification = Gio.Notification.new(_('Plan due'))
                notification.set_body(
                    (note.title or _('Untitled Note')) + ' · ' + item['text']
                )
                self.send_notification('pinplan-' + note.id + '-' + item['id'],
                                       notification)
                if self.island_bridge is not None:
                    self.island_bridge.send_due_alert(note, item['text'], due)
        return GLib.SOURCE_CONTINUE if repeat else GLib.SOURCE_REMOVE

    def _on_about(self, action, param):
        about = Adw.AboutDialog(
            application_name='PinPlan · 轻笺',
            application_icon=APP_ID,
            developer_name='Paperhead',
            version=self.version,
            developers=['Paperhead'],
            copyright='Copyright 2026 0xpaperhead',
            license_type=Gtk.License.GPL_3_0,
        )
        about.present(self.get_active_window())

    def _stop_all_task_focus(self):
        for note_id in list(self._focus_sessions):
            self.stop_task_focus(note_id)

    def _on_quit(self, action, param):
        self._quitting = True
        self._stop_all_task_focus()
        for note_id, win in self._note_windows.items():
            self._record_open_window(win, note_id)
        self._close_island_bridge()
        for win in list(self._note_windows.values()):
            win.close()
        self.quit()

    def _on_preferences(self, action, param):
        from betternotes.preferences import PreferencesWindow
        win = PreferencesWindow(version=self.version)
        win.present(self.get_active_window())

    def _on_shortcuts(self, action, param):
        from betternotes.shortcuts import ShortcutsWindow
        win = ShortcutsWindow(transient_for=self.get_active_window())
        win.present()
