# SPDX-License-Identifier: GPL-3.0-or-later

from datetime import date, timedelta
import re
import time

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

from betternotes.auto_save import AutoSave
from betternotes.colors import COLOR_NAMES
from betternotes.constants import APP_ID
from betternotes.i18n import _
from betternotes.rich_text_serializer import (
    COLOR_TAGS,
    HIGHLIGHT_TAGS,
    TAG_NAMES,
    _ensure_tags,
    count_text_stats,
    deserialize_to_buffer,
    serialize_buffer,
    serialized_to_markdown,
    update_tag_theme,
)
from betternotes.rich_text_toolbar import RichTextToolbar
from betternotes.markdown_preview import (
    render_markdown_interactive,
    toggle_markdown_checkbox,
)
from betternotes.plan import (
    cycle_priority,
    new_item,
    parse_items,
    plan_stats,
    plan_to_markdown,
    serialize_items,
    sort_plan_items,
)

_BLOCK_TAG_NAMES = ('h1', 'h2', 'quote', 'bullet', 'ordered')
_ORDERED_LINE_RE = re.compile(r'^(\d+)\.\s+')


class CompactNoteWindow(Gtk.Window):
    """Small, independent always-on-top handle for a hidden note editor.

    The editor stays alive (and retains its size, scroll position and text).
    Keeping the handle in a separate undecorated toplevel avoids trying to
    resize a mapped Adw.Window below its minimum headerbar dimensions.
    """

    def __init__(self, original, shape):
        super().__init__(application=original._app, decorated=False, resizable=False)
        self._original = original
        self._shape = shape if shape in ('ball', 'pill') else 'ball'
        self._drag_started = False
        self._drag_moving = False
        self.add_css_class('pinplan-compact-window')
        self.set_title(original._note.title or _('Untitled Note'))
        self.set_default_size(58 if self._shape == 'ball' else 212,
                              58 if self._shape == 'ball' else 46)

        button = Gtk.Button()
        button.add_css_class('pinplan-compact-handle')
        button.add_css_class('pinplan-compact-' + self._shape)
        button.add_css_class('pinplan-mini-' + original._note.color)
        button.set_tooltip_text(_('Click to expand · right-click for main window'))
        if self._shape == 'ball':
            button.set_child(Gtk.Image.new_from_icon_name(
                'view-list-symbolic' if original._note.kind == 'plan'
                else 'document-edit-symbolic'))
        else:
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            box.set_halign(Gtk.Align.CENTER)
            box.append(Gtk.Image.new_from_icon_name(
                'view-list-symbolic' if original._note.kind == 'plan'
                else 'document-edit-symbolic'))
            title = Gtk.Label(label=original._note.title or _('Untitled Note'),
                              ellipsize=Pango.EllipsizeMode.END, max_width_chars=12)
            box.append(title)
            if original._note.kind == 'plan':
                items = getattr(original, '_plan_items', None)
                if items is None:
                    items = parse_items(original._note.content)
                stats = plan_stats(items)
                if stats['total'] > 0:
                    badge = Gtk.Label(label=f"{stats['done']}/{stats['total']}")
                    badge.add_css_class('pinplan-mini-badge')
                    box.append(badge)
            button.set_child(box)
        self.set_child(button)
        button.connect('clicked', self._on_clicked)
        drag = Gtk.GestureDrag()
        drag.connect('drag-begin', self._on_drag_begin)
        drag.connect('drag-update', self._on_drag_update)
        button.add_controller(drag)
        # Even when minimized to a circle, the dashboard remains reachable.
        secondary = Gtk.GestureClick()
        secondary.set_button(Gdk.BUTTON_SECONDARY)
        secondary.connect('pressed', self._on_compact_secondary_click)
        button.add_controller(secondary)

    def _on_compact_secondary_click(self, gesture, n_press, x, y):
        self._original._app.show_main_window()

    def _on_drag_begin(self, gesture, start_x, start_y):
        self._drag_started = False
        self._drag_moving = False

    def _on_drag_update(self, gesture, dx, dy):
        if self._drag_started or abs(dx) + abs(dy) < 7:
            return
        self._drag_started = True
        surface = self.get_surface()
        if surface is None or not isinstance(surface, Gdk.Toplevel):
            return
        ok, x, y = gesture.get_start_point()
        if not ok:
            return
        event = gesture.get_current_event()
        when = event.get_time() if event else Gdk.CURRENT_TIME
        # Native compositor/WM move, rather than manually changing coordinates.
        # GDK expects surface-local press coordinates.
        surface.begin_move(gesture.get_device(), Gdk.BUTTON_PRIMARY, x, y, when)
        self._drag_moving = True

    def _on_clicked(self, button):
        if self._drag_started:
            self._drag_started = False
            return
        if self._original:
            self._original._restore_from_compact()


class NoteWindow(Adw.Window):

    def __init__(self, application, note, **kwargs):
        super().__init__(
            application=application,
            **kwargs,
        )
        self._app = application
        self._note = note
        self._updating_toolbar = False
        self._updating_pin = False
        # Window stacking is independent from the gallery's persisted pin.
        self._window_above = True
        self._above_source = None
        self._above_process = None
        self._compact_window = None
        self._compact_closing = False
        self._island_docked = False
        self._color_buttons = {}

        # Rich-text editor state
        self._pending_formats = set()
        self._loading_buffer = False
        self._applying_pending = False
        self._composing = False
        self._insert_start_offset = 0
        self._selection_popover = None
        self._selection_pop_timer = None
        self._selection_pop_buttons = {}
        self._find_matches = []
        self._find_index = -1
        self._preview_interactive = {'links': [], 'checkboxes': []}
        self._focus_tick_id = None

        self._style_manager = Adw.StyleManager.get_default()
        self.set_default_size(460 if note.kind == 'plan' else 420, 530)
        self.set_title(note.title or _('Untitled Note'))
        if hasattr(application, 'get_note_opacity'):
            self.set_opacity(application.get_note_opacity())

        self._build_ui()
        self._load_note()
        self._apply_color(note.color)

        self._auto_save = AutoSave(self._save_note)

        self._setup_actions()
        self._setup_key_controller()
        self._note_changed_handler_id = self._app.connect(
            'note-changed', self._on_app_note_changed,
        )
        self._dark_handler_id = self._style_manager.connect(
            'notify::dark', self._on_theme_changed,
        )

        # Keep note windows always on top via _NET_WM_STATE_ABOVE.
        self.connect('map', self._on_map_keep_above)

    # Standalone Python script that opens its own X connection and sends
    # the proper EWMH ClientMessage to request always-on-top from the WM.
    _KEEP_ABOVE_SCRIPT = '''
import ctypes, ctypes.util, sys, os
xid = int(sys.argv[1])
above = sys.argv[2] == '1'
xlib = ctypes.cdll.LoadLibrary(ctypes.util.find_library("X11"))
xlib.XOpenDisplay.restype = ctypes.c_void_p
xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
dpy = xlib.XOpenDisplay(os.environ.get("DISPLAY","").encode() or None)
if not dpy:
    sys.exit(1)
xlib.XInternAtom.restype = ctypes.c_ulong
xlib.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
xlib.XDefaultRootWindow.restype = ctypes.c_ulong
xlib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
wm_state = xlib.XInternAtom(dpy, b"_NET_WM_STATE", False)
wm_above = xlib.XInternAtom(dpy, b"_NET_WM_STATE_ABOVE", False)
root = xlib.XDefaultRootWindow(dpy)
# XClientMessageEvent: use ctypes Structure for correct layout
class XClientMessageEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
        ("message_type", ctypes.c_ulong),
        ("format", ctypes.c_int),
        ("data", ctypes.c_long * 5),
    ]
class XEvent(ctypes.Union):
    _fields_ = [
        ("xclient", XClientMessageEvent),
        ("pad", ctypes.c_char * 192),
    ]
ev = XEvent()
ev.xclient.type = 33  # ClientMessage
ev.xclient.serial = 0
ev.xclient.send_event = 1
ev.xclient.display = dpy
ev.xclient.window = xid
ev.xclient.message_type = wm_state
ev.xclient.format = 32
ev.xclient.data[0] = 1 if above else 0  # ADD or REMOVE
ev.xclient.data[1] = wm_above
ev.xclient.data[2] = 0
ev.xclient.data[3] = 1  # source: application
ev.xclient.data[4] = 0
mask = (1 << 20) | (1 << 19)  # SubstructureRedirect | SubstructureNotify
xlib.XSendEvent.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long, ctypes.POINTER(XEvent)]
xlib.XSendEvent.restype = ctypes.c_int
xlib.XSendEvent(dpy, root, False, mask, ctypes.byref(ev))
xlib.XFlush.argtypes = [ctypes.c_void_p]
xlib.XFlush(dpy)
xlib.XCloseDisplay.argtypes = [ctypes.c_void_p]
xlib.XCloseDisplay(dpy)
'''

    def _on_map_keep_above(self, widget):
        supported = self._x11_window_id(self) is not None
        self._window_above_switch.set_sensitive(supported)
        self._window_above_switch.set_tooltip_text(
            None if supported else _('Window pinning requires X11/XWayland'))
        if supported:
            self._schedule_window_above()

    def _on_window_above_changed(self, switch, pspec):
        self._window_above = switch.get_active()
        if self.get_mapped():
            self._schedule_window_above()

    def _schedule_window_above(self):
        # Coalesce rapid changes and wait for the WM to manage new windows.
        if self._above_source is not None:
            GLib.source_remove(self._above_source)
        self._above_source = GLib.timeout_add(250, self._apply_always_on_top)

    def _apply_always_on_top(self):
        if not self.get_mapped():
            self._above_source = None
            return GLib.SOURCE_REMOVE
        # Serialize X requests so a rapid toggle cannot apply stale state last.
        if self._above_process is not None and self._above_process.poll() is None:
            return GLib.SOURCE_CONTINUE
        self._above_source = None
        self._above_process = self._request_window_above(self, self._window_above)
        return GLib.SOURCE_REMOVE

    @staticmethod
    def _x11_window_id(window):
        surface = window.get_surface()
        if surface is None:
            return None
        try:
            gi.require_version('GdkX11', '4.0')
            from gi.repository import GdkX11
            if isinstance(surface, GdkX11.X11Surface):
                return surface.get_xid()
        except (ValueError, ImportError):
            pass
        return None

    def _request_window_above(self, window, above):
        import subprocess
        import sys

        if not window.get_mapped():
            return None
        xid = self._x11_window_id(window)
        if xid is None:
            return None
        try:
            return subprocess.Popen(
                [sys.executable, '-c', self._KEEP_ABOVE_SCRIPT, str(xid),
                 '1' if above else '0'],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except OSError:
            return None

    def _keep_window_above(self, window):
        # Compact handles remain floating even when the editor is unpinned.
        self._request_window_above(window, True)
        return GLib.SOURCE_REMOVE

    def _is_dark_theme(self) -> bool:
        return bool(self._style_manager and self._style_manager.get_dark())

    def _on_theme_changed(self, style_manager, pspec):
        dark = self._is_dark_theme()
        if self._note.kind == 'note':
            update_tag_theme(self._buffer, dark=dark)
            if (hasattr(self, '_markdown_preview_button')
                    and self._markdown_preview_button.get_active()):
                self._refresh_markdown_preview()

    def _sync_session_state(self):
        if (hasattr(self._app, '_record_open_window')
                and self._note.id in getattr(self._app, '_note_windows', {})):
            self._app._record_open_window(self, self._note.id)

    def _collapse_to_compact(self, button=None, force_shape=None):
        """Instantly replace the editor with a compact floating handle or Dynamic Island."""
        if self._compact_window is not None or self._island_docked:
            return
        if self._selection_popover is not None:
            self._selection_popover.popdown()
        if hasattr(self, '_auto_save'):
            self._auto_save.save_now()
        settings = self._app._get_settings()
        shape = force_shape or (settings.get_string('compact-shape') if settings else 'ball')
        if shape == 'island':
            if self._collapse_to_island():
                return
            shape = 'pill'
        compact = CompactNoteWindow(self, shape)
        self._compact_closing = False
        self._compact_window = compact
        compact.connect('map', self._on_compact_mapped)
        compact.connect('close-request', self._on_compact_close_requested)
        self.set_visible(False)
        compact.present()
        self._sync_session_state()

    def _collapse_to_island(self) -> bool:
        bridge = getattr(self._app, 'island_bridge', None)
        if bridge is None:
            return False
        items = self._plan_items if self._note.kind == 'plan' else None
        if not bridge.dock_note(self._note, items):
            return False
        self._island_docked = True
        if hasattr(self._app, 'mark_island_docked'):
            self._app.mark_island_docked(self._note.id)
        self.set_visible(False)
        self._sync_session_state()
        return True

    def _restore_from_island(self, already_dismissed=False):
        was_docked = self._island_docked
        self._island_docked = False
        if hasattr(self._app, 'unmark_island_docked'):
            self._app.unmark_island_docked(self._note.id)
        if was_docked and not already_dismissed:
            bridge = getattr(self._app, 'island_bridge', None)
            if bridge is not None:
                bridge.undock_note(self._note.id)
        self.present()
        self._sync_session_state()

    def _handle_island_lost(self):
        self._island_docked = False
        if hasattr(self._app, 'unmark_island_docked'):
            self._app.unmark_island_docked(self._note.id)
        self.present()
        self._sync_session_state()

    def restore_if_collapsed(self):
        if self._island_docked:
            self._restore_from_island(already_dismissed=False)
        elif self._compact_window is not None:
            self._restore_from_compact()

    def complete_next_plan_item(self):
        if self._note.kind != 'plan':
            return
        target = next((item for item in self._plan_items if not item['done']), None)
        if target is None:
            return
        target['done'] = True
        self._plan_refresh()
        self._save_note()

    def append_quick_reply(self, text):
        clean = (text or '').strip()
        if not clean:
            return
        if self._note.kind == 'plan':
            self._plan_items.append(new_item(clean))
            self._plan_refresh()
            self._save_note()
        else:
            end_iter = self._buffer.get_end_iter()
            prefix = '\n' if self._buffer.get_char_count() > 0 else ''
            self._buffer.insert(end_iter, prefix + clean)
            self._save_note()

    def _on_compact_mapped(self, window):
        GLib.timeout_add(250, self._keep_window_above, window)

    def _on_compact_close_requested(self, compact):
        if not self._compact_closing and self._compact_window is compact:
            self._compact_window = None
            self.present()
        return False

    def _restore_from_compact(self):
        """Reveal the original editor immediately; let Mutter place it."""
        compact = self._compact_window
        if compact is None:
            return
        self._compact_window = None
        self._compact_closing = True
        try:
            compact.close()
        finally:
            self._compact_closing = False
        self.present()
        self._sync_session_state()

    def _build_ui(self):
        main_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        # Header bar
        self._header = Adw.HeaderBar()
        self._header.add_css_class('flat')

        color_btn = Gtk.MenuButton(
            icon_name='preferences-color-symbolic',
            tooltip_text=_('Change Color'),
        )
        color_btn.set_popover(self._build_color_popover())
        self._header.pack_start(color_btn)

        collapse = Gtk.Button(icon_name='go-down-symbolic',
                              tooltip_text=_('Collapse to floating handle'))
        collapse.add_css_class('flat')
        collapse.connect('clicked', self._collapse_to_compact)
        collapse_menu_gesture = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        collapse_menu_gesture.connect('pressed', self._on_collapse_menu, collapse)
        collapse.add_controller(collapse_menu_gesture)
        self._collapse_btn = collapse
        self._header.pack_start(collapse)

        home_btn = Gtk.Button(icon_name='go-home-symbolic',
                              tooltip_text=_('Open main window'))
        home_btn.add_css_class('flat')
        home_btn.connect('clicked', self._open_main_window)
        self._header.pack_start(home_btn)

        # More menu (Opacity slider, Convert note/plan, Copy/Export Markdown)
        more_btn = Gtk.MenuButton(
            icon_name='view-more-symbolic',
            tooltip_text=_('More actions'),
        )
        more_btn.add_css_class('flat')
        more_btn.set_popover(self._build_more_popover())
        self._header.pack_end(more_btn)

        trash_btn = Gtk.Button(
            icon_name='user-trash-symbolic',
            tooltip_text=_('Move to Trash'),
        )
        trash_btn.connect('clicked', self._on_trash)
        self._header.pack_end(trash_btn)

        self._pin_btn = Gtk.ToggleButton(
            icon_name='view-pin-symbolic',
            tooltip_text=_('Pin in note list'),
        )
        self._pin_btn.add_css_class('flat')
        self._pin_btn.add_css_class('note-pin-button')
        self._pin_btn.connect('toggled', self._on_pin_toggled)
        self._update_pin_ui()
        self._header.pack_end(self._pin_btn)

        tags_btn = Gtk.Button(
            icon_name='tag-symbolic',
            tooltip_text=_('Manage Tags'),
        )
        tags_btn.connect('clicked', self._on_manage_tags)
        self._header.pack_end(tags_btn)

        if self._note.kind == 'note':
            self._markdown_preview_button = Gtk.ToggleButton(
                icon_name='view-reveal-symbolic',
                tooltip_text=f"{_('Preview Markdown')} (Ctrl+Shift+M)",
            )
            self._markdown_preview_button.add_css_class('flat')
            self._markdown_preview_button.connect('toggled',
                                                  self._toggle_markdown_preview)
            self._header.pack_end(self._markdown_preview_button)
            format_btn = Gtk.Button(icon_name='format-text-bold-symbolic',
                                    tooltip_text=_('Show formatting toolbar'))
            format_btn.connect('clicked', self._toggle_format_toolbar)
            self._header.pack_end(format_btn)

        main_box.append(self._header)

        # Title entry
        self._title_entry = Gtk.Entry(
            placeholder_text=_('Note title...'),
        )
        self._title_entry.add_css_class('note-title-entry')
        self._title_entry.connect('changed', self._on_content_changed)
        self._title_entry.get_delegate().connect(
            'preedit-changed', self._on_preedit_changed,
        )
        main_box.append(self._title_entry)

        if self._note.kind == 'plan':
            self._build_plan_ui(main_box)
        else:
            self._build_note_editor_ui(main_box)

        # Tags display bar
        self._tags_bar = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            max_children_per_line=10,
            min_children_per_line=1,
            row_spacing=4,
            column_spacing=6,
        )
        self._tags_bar.add_css_class('note-tags-bar')
        self._tags_bar.set_visible(False)
        main_box.append(self._tags_bar)

        self.set_content(main_box)

    def _build_more_popover(self):
        popover = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_top(10)
        box.set_margin_bottom(10)
        box.set_margin_start(10)
        box.set_margin_end(10)
        box.set_size_request(220, -1)

        # Window stacking and gallery sorting are intentionally independent.
        above_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        above_row.append(Gtk.Label(label=_('Keep window above'), xalign=0, hexpand=True))
        self._window_above_switch = Gtk.Switch(active=self._window_above)
        self._window_above_switch.connect('notify::active', self._on_window_above_changed)
        above_row.append(self._window_above_switch)
        box.append(above_row)

        # Opacity slider
        opacity_row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        opacity_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        opacity_header.append(Gtk.Label(label=_('Window opacity'), xalign=0, hexpand=True))
        cur_pct = round(self.get_opacity() * 100)
        self._opacity_value_lbl = Gtk.Label(label=f'{cur_pct}%')
        self._opacity_value_lbl.add_css_class('dim-label')
        opacity_header.append(self._opacity_value_lbl)
        opacity_row.append(opacity_header)

        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 60, 100, 5)
        scale.set_value(cur_pct)
        scale.set_draw_value(False)
        scale.connect('value-changed', self._on_opacity_scale_changed)
        self._opacity_scale = scale
        opacity_row.append(scale)
        box.append(opacity_row)

        box.append(Gtk.Separator())

        convert_lbl = (
            _('Convert to Note') if self._note.kind == 'plan' else _('Convert to Plan')
        )
        convert_btn = Gtk.Button()
        convert_btn.add_css_class('flat')
        cbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        cbox.append(Gtk.Image.new_from_icon_name('view-refresh-symbolic'))
        cbox.append(Gtk.Label(label=convert_lbl, xalign=0, hexpand=True))
        convert_btn.set_child(cbox)
        convert_btn.connect('clicked', lambda b: (popover.popdown(), self._on_convert_kind()))
        box.append(convert_btn)

        copy_md_btn = Gtk.Button()
        copy_md_btn.add_css_class('flat')
        mbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        mbox.append(Gtk.Image.new_from_icon_name('edit-copy-symbolic'))
        mbox.append(Gtk.Label(label=_('Copy as Markdown'), xalign=0, hexpand=True))
        copy_md_btn.set_child(mbox)
        copy_md_btn.connect('clicked', lambda b: (popover.popdown(), self._copy_as_markdown()))
        box.append(copy_md_btn)

        export_md_btn = Gtk.Button()
        export_md_btn.add_css_class('flat')
        ebox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        ebox.append(Gtk.Image.new_from_icon_name('document-save-symbolic'))
        ebox.append(Gtk.Label(label=_('Export Markdown…'), xalign=0, hexpand=True))
        export_md_btn.set_child(ebox)
        export_md_btn.connect('clicked', lambda b: (popover.popdown(), self._export_markdown()))
        box.append(export_md_btn)

        popover.set_child(box)
        return popover

    def _on_opacity_scale_changed(self, scale):
        pct = int(round(scale.get_value()))
        if hasattr(self, '_opacity_value_lbl'):
            self._opacity_value_lbl.set_label(f'{pct}%')
        self.set_opacity(pct / 100.0)
        settings = self._app._get_settings()
        if settings and settings.props.settings_schema.has_key('note-opacity'):
            settings.set_int('note-opacity', pct)

    def _on_convert_kind(self):
        if hasattr(self._app, 'convert_note_kind'):
            self._app.convert_note_kind(self._note.id)

    def _note_as_markdown(self) -> str:
        if self._note.kind == 'plan':
            return plan_to_markdown(self._title_entry.get_text() or _('Untitled Note'),
                                    self._plan_items)
        self._auto_save.save_now()
        md = serialized_to_markdown(serialize_buffer(self._buffer))
        title = (self._title_entry.get_text() or '').strip()
        if title and not md.lstrip().startswith('#'):
            return f'# {title}\n\n{md}' if md else f'# {title}'
        return md

    def _copy_as_markdown(self):
        md = self._note_as_markdown()
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set(md)
        if hasattr(self._app, '_backup_notice'):
            self._app._backup_notice(_('Copied as Markdown'))

    def _export_markdown(self):
        title = (self._title_entry.get_text() or 'note').strip() or 'note'
        safe = re.sub(r'[\\/:*?"<>|]+', '-', title)[:60]
        dialog = Gtk.FileDialog(title=_('Export Markdown…'), initial_name=f'{safe}.md')
        dialog.save(self, None, self._export_markdown_done)

    def _export_markdown_done(self, dialog, result):
        try:
            chosen = dialog.save_finish(result)
            if not chosen or not chosen.get_path():
                return
            with open(chosen.get_path(), 'w', encoding='utf-8') as f:
                f.write(self._note_as_markdown())
            if hasattr(self._app, '_backup_notice'):
                self._app._backup_notice(_('Exported Markdown'))
        except GLib.Error:
            return
        except OSError:
            return

    # ------------------------------------------------------------------
    # Rich-text editor + Floating Selection Popover + Find Bar
    # ------------------------------------------------------------------

    def _build_note_editor_ui(self, main_box):
        self._toolbar = RichTextToolbar()
        self._toolbar.connect('format-toggled', self._on_format_toggled)
        self._toolbar.connect('block-style-requested', self._on_block_style_requested)
        self._toolbar.connect('clear-formatting-requested', self._on_clear_formatting)
        self._toolbar_sep = Gtk.Separator()
        self._toolbar.set_visible(self._format_visible())
        self._toolbar_sep.set_visible(self._format_visible())
        main_box.append(self._toolbar)
        main_box.append(self._toolbar_sep)

        # In-note find bar (Ctrl+F)
        self._find_revealer = Gtk.Revealer(
            transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN,
        )
        find_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        find_bar.add_css_class('note-find-bar')
        self._find_entry = Gtk.SearchEntry(
            placeholder_text=_('Find in note…'),
            hexpand=True,
        )
        self._find_entry.connect('search-changed', self._on_find_changed)
        self._find_entry.connect('activate', lambda e: self._find_step(1))
        find_key = Gtk.EventControllerKey()
        find_key.connect('key-pressed', self._on_find_key)
        self._find_entry.add_controller(find_key)
        find_bar.append(self._find_entry)

        self._find_count_lbl = Gtk.Label(label='')
        self._find_count_lbl.add_css_class('note-find-count')
        find_bar.append(self._find_count_lbl)

        prev_btn = Gtk.Button(icon_name='go-up-symbolic', tooltip_text=_('Previous match'))
        prev_btn.add_css_class('flat')
        prev_btn.connect('clicked', lambda b: self._find_step(-1))
        find_bar.append(prev_btn)

        next_btn = Gtk.Button(icon_name='go-down-symbolic', tooltip_text=_('Next match'))
        next_btn.add_css_class('flat')
        next_btn.connect('clicked', lambda b: self._find_step(1))
        find_bar.append(next_btn)

        close_find = Gtk.Button(icon_name='window-close-symbolic', tooltip_text=_('Close find bar'))
        close_find.add_css_class('flat')
        close_find.connect('clicked', lambda b: self._close_find_bar())
        find_bar.append(close_find)

        self._find_revealer.set_child(find_bar)
        main_box.append(self._find_revealer)

        scrolled = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        self._text_view = Gtk.TextView(
            wrap_mode=Gtk.WrapMode.WORD_CHAR,
            left_margin=14, right_margin=14,
            top_margin=10, bottom_margin=10,
        )
        self._text_view.add_css_class('note-text-view')
        self._buffer = self._text_view.get_buffer()
        _ensure_tags(self._buffer, dark=self._is_dark_theme())
        self._buffer.connect('insert-text', self._on_before_insert_text)
        self._buffer.connect_after('insert-text', self._on_after_insert_text)
        self._buffer.connect('changed', self._on_content_changed)
        self._text_view.connect('preedit-changed', self._on_preedit_changed)
        self._buffer.connect('mark-set', self._on_cursor_moved)

        # Hide selection popover on focus loss
        text_focus = Gtk.EventControllerFocus()
        text_focus.connect('leave', lambda c: self._hide_selection_popover())
        self._text_view.add_controller(text_focus)

        scrolled.set_child(self._text_view)
        self._note_editor_scroll = scrolled

        self._build_selection_popover()

        # Read-only interactive Markdown preview
        preview_scroll = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        preview = Gtk.TextView(
            editable=False, cursor_visible=False,
            wrap_mode=Gtk.WrapMode.WORD_CHAR,
            left_margin=14, right_margin=14,
            top_margin=10, bottom_margin=10,
        )
        preview.add_css_class('note-text-view')
        preview.add_css_class('markdown-preview')
        preview.set_focusable(False)
        preview_click = Gtk.GestureClick(button=Gdk.BUTTON_PRIMARY)
        preview_click.connect('released', self._on_preview_clicked)
        preview.add_controller(preview_click)
        self._markdown_view = preview
        preview_scroll.set_child(preview)

        self._markdown_stack = Gtk.Stack(vexpand=True, hexpand=True)
        self._markdown_stack.add_named(scrolled, 'source')
        self._markdown_stack.add_named(preview_scroll, 'preview')
        self._markdown_stack.set_visible_child_name('source')
        main_box.append(self._markdown_stack)

        # Compact status footer
        status_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        status_bar.add_css_class('note-status-bar')
        self._note_stats_lbl = Gtk.Label(xalign=0, hexpand=True)
        self._note_stats_lbl.add_css_class('note-stats-label')
        status_bar.append(self._note_stats_lbl)
        main_box.append(status_bar)

    def _build_selection_popover(self):
        popover = Gtk.Popover()
        popover.set_parent(self._text_view)
        popover.set_autohide(False)
        popover.set_can_focus(False)
        popover.set_position(Gtk.PositionType.TOP)
        popover.add_css_class('selection-format-popover')

        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        bar.add_css_class('selection-format-bar')
        self._selection_pop_buttons = {}

        toggles = [
            ('bold', 'format-text-bold-symbolic', _('Bold')),
            ('italic', 'format-text-italic-symbolic', _('Italic')),
            ('strikethrough', 'format-text-strikethrough-symbolic', _('Strikethrough')),
            ('code', 'applications-engineering-symbolic', _('Inline code')),
        ]
        for fmt, icon, tip in toggles:
            btn = Gtk.ToggleButton(
                icon_name=icon,
                tooltip_text=tip,
                focus_on_click=False,
            )
            btn.add_css_class('flat')
            btn.add_css_class('selection-format-btn')
            btn.connect('toggled', self._on_selection_pop_toggled, fmt)
            bar.append(btn)
            self._selection_pop_buttons[fmt] = btn

        bar.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

        # Quick Yellow & Green highlights
        for hl_tag, swatch_cls, tip in (
            ('hl-yellow', 'swatch-yellow', _('Yellow highlight')),
            ('hl-green', 'swatch-green', _('Green highlight')),
        ):
            btn = Gtk.ToggleButton(tooltip_text=tip, focus_on_click=False)
            btn.add_css_class('flat')
            btn.add_css_class('selection-format-btn')
            dot = Gtk.Box()
            dot.add_css_class('swatch-dot')
            dot.add_css_class(swatch_cls)
            btn.set_child(dot)
            btn.connect('toggled', self._on_selection_pop_exclusive, hl_tag, HIGHLIGHT_TAGS)
            bar.append(btn)
            self._selection_pop_buttons[hl_tag] = btn

        # Quick Red accent text
        fg_btn = Gtk.ToggleButton(tooltip_text=_('Red text'), focus_on_click=False)
        fg_btn.add_css_class('flat')
        fg_btn.add_css_class('selection-format-btn')
        dot = Gtk.Box()
        dot.add_css_class('swatch-dot')
        dot.add_css_class('swatch-red')
        fg_btn.set_child(dot)
        fg_btn.connect('toggled', self._on_selection_pop_exclusive, 'fg-red', COLOR_TAGS)
        bar.append(fg_btn)
        self._selection_pop_buttons['fg-red'] = fg_btn

        clear_btn = Gtk.Button(
            icon_name='edit-clear-symbolic',
            tooltip_text=_('Clear formatting'),
            focus_on_click=False,
        )
        clear_btn.add_css_class('flat')
        clear_btn.add_css_class('selection-format-btn')
        clear_btn.connect('clicked', lambda b: self._on_clear_formatting(None))
        bar.append(clear_btn)

        popover.set_child(bar)
        self._selection_popover = popover

    def _on_selection_pop_toggled(self, button, fmt):
        if self._updating_toolbar:
            return
        self._apply_inline_format(fmt, button.get_active())

    def _on_selection_pop_exclusive(self, button, chosen_tag, group_tags):
        if self._updating_toolbar:
            return
        active = button.get_active()
        if active:
            for tag_name in group_tags:
                if tag_name != chosen_tag:
                    self._apply_inline_format(tag_name, False)
        self._apply_inline_format(chosen_tag, active)

    def _schedule_selection_popover(self):
        if self._selection_pop_timer is not None:
            GLib.source_remove(self._selection_pop_timer)
            self._selection_pop_timer = None
        if (self._note.kind != 'note'
                or self._markdown_stack.get_visible_child_name() != 'source'
                or not self._buffer.get_has_selection()):
            self._hide_selection_popover()
            return
        self._selection_pop_timer = GLib.timeout_add(120, self._show_selection_popover)

    def _show_selection_popover(self):
        self._selection_pop_timer = None
        if (self._selection_popover is None
                or not self._text_view.get_mapped()
                or self._markdown_stack.get_visible_child_name() != 'source'):
            return GLib.SOURCE_REMOVE
        bounds = self._buffer.get_selection_bounds()
        if not bounds:
            self._selection_popover.popdown()
            return GLib.SOURCE_REMOVE
        start, end = bounds
        if start.equal(end):
            self._selection_popover.popdown()
            return GLib.SOURCE_REMOVE

        self._update_selection_pop_states(start)
        loc = self._text_view.get_iter_location(start)
        end_loc = self._text_view.get_iter_location(end)
        wx, wy = self._text_view.buffer_to_window_coords(
            Gtk.TextWindowType.WIDGET, loc.x, loc.y,
        )
        ex, ey = self._text_view.buffer_to_window_coords(
            Gtk.TextWindowType.WIDGET, end_loc.x, end_loc.y,
        )
        w = self._text_view.get_width() or 360
        h = self._text_view.get_height() or 360
        mid_x = max(16, min(w - 16, int((wx + ex) / 2) if wy == ey else int(wx)))
        target_y = max(4, min(h - 4, int(wy)))
        rect = Gdk.Rectangle()
        rect.x = mid_x
        rect.y = target_y
        rect.width = 1
        rect.height = max(1, loc.height)
        self._selection_popover.set_pointing_to(rect)
        self._selection_popover.popup()
        return GLib.SOURCE_REMOVE

    def _hide_selection_popover(self):
        if self._selection_pop_timer is not None:
            GLib.source_remove(self._selection_pop_timer)
            self._selection_pop_timer = None
        if self._selection_popover is not None:
            self._selection_popover.popdown()

    def _update_selection_pop_states(self, start_iter):
        if not self._selection_pop_buttons:
            return
        active = {
            tag.get_property('name')
            for tag in start_iter.get_tags()
            if tag.get_property('name') in TAG_NAMES
        }
        prev = self._updating_toolbar
        self._updating_toolbar = True
        try:
            for fmt, btn in self._selection_pop_buttons.items():
                btn.set_active(fmt in active)
        finally:
            self._updating_toolbar = prev

    def _open_find_bar(self):
        if self._note.kind != 'note':
            return
        if self._markdown_preview_button.get_active():
            self._markdown_preview_button.set_active(False)
        self._find_revealer.set_reveal_child(True)
        self._find_entry.grab_focus()
        self._find_entry.select_region(0, -1)
        self._run_find()

    def _close_find_bar(self):
        if not hasattr(self, '_find_revealer'):
            return
        self._find_revealer.set_reveal_child(False)
        self._clear_find_highlights()
        self._find_count_lbl.set_label('')
        self._text_view.grab_focus()

    def _on_find_key(self, controller, keyval, keycode, state):
        if keyval == Gdk.KEY_Escape:
            self._close_find_bar()
            return Gdk.EVENT_STOP
        return Gdk.EVENT_PROPAGATE

    def _on_find_changed(self, entry):
        self._run_find()

    def _clear_find_highlights(self):
        start = self._buffer.get_start_iter()
        end = self._buffer.get_end_iter()
        for name in ('find-match', 'find-current'):
            tag = self._buffer.get_tag_table().lookup(name)
            if tag is not None:
                self._buffer.remove_tag(tag, start, end)
        self._find_matches = []
        self._find_index = -1

    def _run_find(self):
        self._clear_find_highlights()
        query = self._find_entry.get_text() if hasattr(self, '_find_entry') else ''
        if not query:
            self._find_count_lbl.set_label('')
            return
        text = self._buffer.get_text(
            self._buffer.get_start_iter(), self._buffer.get_end_iter(), True,
        )
        pattern = re.escape(query)
        matches = [(m.start(), m.end()) for m in re.finditer(pattern, text, re.IGNORECASE)]
        match_tag = self._buffer.get_tag_table().lookup('find-match')
        for s_off, e_off in matches:
            if match_tag is not None:
                self._buffer.apply_tag(
                    match_tag,
                    self._buffer.get_iter_at_offset(s_off),
                    self._buffer.get_iter_at_offset(e_off),
                )
        self._find_matches = matches
        if not matches:
            self._find_count_lbl.set_label(_('No matches'))
            return
        self._find_index = 0
        self._highlight_current_match()

    def _find_step(self, delta: int):
        if not self._find_matches:
            self._run_find()
            return
        self._find_index = (self._find_index + delta) % len(self._find_matches)
        self._highlight_current_match()

    def _highlight_current_match(self):
        cur_tag = self._buffer.get_tag_table().lookup('find-current')
        if cur_tag is not None:
            self._buffer.remove_tag(
                cur_tag, self._buffer.get_start_iter(), self._buffer.get_end_iter(),
            )
        if not (0 <= self._find_index < len(self._find_matches)):
            return
        s_off, e_off = self._find_matches[self._find_index]
        s_iter = self._buffer.get_iter_at_offset(s_off)
        e_iter = self._buffer.get_iter_at_offset(e_off)
        if cur_tag is not None:
            self._buffer.apply_tag(cur_tag, s_iter, e_iter)
        self._text_view.scroll_to_iter(s_iter, 0.15, False, 0.0, 0.5)
        self._find_count_lbl.set_label(
            f'{self._find_index + 1}/{len(self._find_matches)}'
        )

    def _update_note_stats(self):
        if self._note.kind != 'note' or not hasattr(self, '_note_stats_lbl'):
            return
        text = self._buffer.get_text(
            self._buffer.get_start_iter(), self._buffer.get_end_iter(), True,
        )
        stats = count_text_stats(text)
        self._note_stats_lbl.set_label(
            _('{chars} chars · {lines} lines').format(
                chars=stats['chars'], lines=stats['lines'],
            )
        )

    def _on_before_insert_text(self, buf, location, text, length):
        self._insert_start_offset = location.get_offset()

    def _on_after_insert_text(self, buf, location, text, length):
        if (self._loading_buffer or self._composing
                or not self._pending_formats or not text):
            return
        self._applying_pending = True
        try:
            start = buf.get_iter_at_offset(self._insert_start_offset)
            end = location.copy()
            for tag_name in list(self._pending_formats):
                if tag_name in TAG_NAMES:
                    tag = buf.get_tag_table().lookup(tag_name)
                    if tag is not None:
                        buf.apply_tag(tag, start, end)
        finally:
            self._applying_pending = False

    def _open_main_window(self, button=None):
        self._app.show_main_window()

    def _on_collapse_menu(self, gesture, n_press, x, y, anchor):
        popover = Gtk.Popover()
        popover.set_parent(anchor)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.set_margin_top(6)
        box.set_margin_bottom(6)
        box.set_margin_start(6)
        box.set_margin_end(6)

        settings = self._app._get_settings()
        current_shape = settings.get_string('compact-shape') if settings else 'ball'
        options = [
            ('ball', 'media-record-symbolic', _('Collapse to floating ball')),
            ('pill', 'view-paged-symbolic', _('Collapse to rounded bar')),
            ('island', 'starred-symbolic', _('Collapse to Dynamic Island')),
        ]
        for shape_id, icon_name, label_text in options:
            row_btn = Gtk.Button()
            row_btn.add_css_class('flat')
            row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            row_box.append(Gtk.Image.new_from_icon_name(icon_name))
            lbl = Gtk.Label(label=label_text, xalign=0, hexpand=True)
            row_box.append(lbl)
            if shape_id == current_shape:
                check = Gtk.Image.new_from_icon_name('object-select-symbolic')
                check.add_css_class('accent')
                row_box.append(check)
            row_btn.set_child(row_box)
            row_btn.connect('clicked', self._on_collapse_choice, popover, shape_id)
            box.append(row_btn)

        popover.set_child(box)
        popover.connect('closed', lambda obj: obj.unparent())
        popover.popup()

    def _on_collapse_choice(self, button, popover, shape_id):
        popover.popdown()
        self._collapse_to_compact(force_shape=shape_id)

    def _on_app_note_changed(self, app, note_id):
        if note_id != self._note.id:
            return
        latest = self._app.store.get_note(note_id)
        if latest is not None:
            self._note.pinned = latest.pinned
            self._update_pin_ui()
        if self._note.kind == 'plan':
            self._update_focus_ui()

    def _on_pin_toggled(self, toggle):
        if self._updating_pin:
            return
        if hasattr(self._app, 'toggle_note_pin'):
            pinned = self._app.toggle_note_pin(self._note.id)
            self._note.pinned = pinned
        self._update_pin_ui()

    def _update_pin_ui(self):
        if not hasattr(self, '_pin_btn'):
            return
        self._updating_pin = True
        try:
            pinned = bool(getattr(self._note, 'pinned', False))
            self._pin_btn.set_active(pinned)
            if pinned:
                self._pin_btn.add_css_class('note-pin-active')
                self._pin_btn.set_tooltip_text(_('Unpin from note list'))
            else:
                self._pin_btn.remove_css_class('note-pin-active')
                self._pin_btn.set_tooltip_text(_('Pin in note list'))
        finally:
            self._updating_pin = False

    def _refresh_markdown_preview(self):
        source = self._buffer.get_text(
            self._buffer.get_start_iter(),
            self._buffer.get_end_iter(), True,
        )
        self._preview_interactive = render_markdown_interactive(
            self._markdown_view.get_buffer(), source, dark=self._is_dark_theme(),
        )

    def _toggle_markdown_preview(self, button):
        if self._note.kind != 'note':
            return
        enabled = button.get_active()
        if enabled:
            self._hide_selection_popover()
            if hasattr(self, '_find_revealer') and self._find_revealer.get_reveal_child():
                self._close_find_bar()
            self._refresh_markdown_preview()
            self._markdown_stack.set_visible_child_name('preview')
        else:
            self._markdown_stack.set_visible_child_name('source')
            self._text_view.grab_focus()
        self._toolbar.set_visible(not enabled and self._format_visible())
        self._toolbar_sep.set_visible(not enabled and self._format_visible())
        button.set_icon_name('document-edit-symbolic' if enabled
                             else 'view-reveal-symbolic')
        button.set_tooltip_text(_('Edit Markdown') if enabled
                                else f"{_('Preview Markdown')} (Ctrl+Shift+M)")

    def _on_preview_clicked(self, gesture, n_press, x, y):
        bx, by = self._markdown_view.window_to_buffer_coords(
            Gtk.TextWindowType.WIDGET, int(x), int(y),
        )
        ok, it = self._markdown_view.get_iter_at_location(bx, by)
        if not ok:
            return
        offset = it.get_offset()
        for start_off, end_off, line_idx, _checked in self._preview_interactive.get('checkboxes', []):
            if start_off <= offset <= end_off + 1:
                source = self._buffer.get_text(
                    self._buffer.get_start_iter(), self._buffer.get_end_iter(), True,
                )
                updated = toggle_markdown_checkbox(source, line_idx)
                if updated != source:
                    self._loading_buffer = True
                    try:
                        self._buffer.set_text(updated)
                    finally:
                        self._loading_buffer = False
                    self._save_note()
                    self._refresh_markdown_preview()
                return
        for start_off, end_off, url in self._preview_interactive.get('links', []):
            if start_off <= offset <= end_off:
                Gtk.UriLauncher.new(url).launch(self, None, None)
                return

    # ------------------------------------------------------------------
    # Plan checklist UI + Priority + Sort + Pomodoro Focus
    # ------------------------------------------------------------------

    def _build_plan_ui(self, parent):
        self._plan_items = []
        self._plan_widgets = {}
        self._plan_undo_stack = []
        self._plan_refresh_busy = False
        self._plan_editing_uid = None
        self._plan_pending_uid = None

        footer_summary = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        footer_summary.add_css_class('plan-footer-summary')
        self._plan_progress = Gtk.Label(xalign=0, hexpand=True)
        self._plan_progress.add_css_class('plan-progress')
        footer_summary.append(self._plan_progress)

        self._plan_focus_pill = Gtk.Button()
        self._plan_focus_pill.add_css_class('flat')
        self._plan_focus_pill.add_css_class('plan-focus-pill')
        self._plan_focus_pill.set_tooltip_text(_('Stop focus'))
        self._plan_focus_pill.set_visible(False)
        self._plan_focus_pill.connect('clicked', self._on_stop_focus_clicked)
        footer_summary.append(self._plan_focus_pill)

        self._plan_pct_badge = Gtk.Label(label='')
        self._plan_pct_badge.add_css_class('plan-progress-badge')
        self._plan_pct_badge.set_visible(False)
        footer_summary.append(self._plan_pct_badge)

        self._plan_sort_btn = Gtk.Button(icon_name='view-sort-descending-symbolic')
        self._plan_sort_btn.add_css_class('flat')
        self._plan_sort_btn.add_css_class('plan-sort-btn')
        self._plan_sort_btn.set_tooltip_text(_('Sort tasks'))
        self._plan_sort_btn.connect('clicked', self._plan_sort)
        footer_summary.append(self._plan_sort_btn)

        self._plan_undo_button = Gtk.Button(icon_name='edit-undo-symbolic')
        self._plan_undo_button.add_css_class('flat')
        self._plan_undo_button.add_css_class('plan-undo-button')
        self._plan_undo_button.set_tooltip_text(_('Undo deleted task'))
        self._plan_undo_button.set_visible(False)
        self._plan_undo_button.connect('clicked', self._plan_undo)
        footer_summary.append(self._plan_undo_button)

        self._plan_fold = Gtk.ToggleButton(icon_name='view-conceal-symbolic')
        self._plan_fold.add_css_class('flat')
        self._plan_fold.add_css_class('plan-fold')
        settings = self._app._get_settings()
        self._plan_fold.set_active(
            settings.get_boolean('hide-completed') if settings else False
        )
        self._plan_fold.set_icon_name(
            'view-reveal-symbolic' if self._plan_fold.get_active()
            else 'view-conceal-symbolic'
        )
        self._plan_fold.set_tooltip_text(
            _('Show completed') if self._plan_fold.get_active()
            else _('Hide completed')
        )
        self._plan_fold.connect('toggled', self._plan_fold_toggled)
        footer_summary.append(self._plan_fold)

        scroll = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        self._plan_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        self._plan_box.add_css_class('plan-items')
        self._plan_box.set_vexpand(True)
        blank_click = Gtk.GestureClick()
        blank_click.connect('released', self._plan_blank_clicked)
        self._plan_box.add_controller(blank_click)
        scroll.set_child(self._plan_box)

        overlay = Gtk.Overlay()
        overlay.set_child(scroll)
        add_btn = Gtk.Button(icon_name='list-add-symbolic')
        add_btn.add_css_class('circular')
        add_btn.add_css_class('suggested-action')
        add_btn.add_css_class('plan-add-fab')
        add_btn.set_tooltip_text(_('Add task'))
        add_btn.set_halign(Gtk.Align.END)
        add_btn.set_valign(Gtk.Align.END)
        add_btn.set_margin_end(14)
        add_btn.set_margin_bottom(14)
        add_btn.connect('clicked', self._plan_add)
        overlay.add_overlay(add_btn)
        parent.append(overlay)

        footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        footer.add_css_class('plan-footer')
        self._plan_progress_bar = Gtk.ProgressBar()
        self._plan_progress_bar.add_css_class('plan-completion-progress')
        footer.append(self._plan_progress_bar)
        footer.append(footer_summary)
        parent.append(footer)

    def _plan_blank_clicked(self, gesture, count, x, y):
        picked = self._plan_box.pick(x, y, Gtk.PickFlags.DEFAULT)
        if picked is self._plan_box or picked is None:
            for uid, widgets in list(self._plan_widgets.items()):
                if widgets[1].get_visible():
                    self._plan_finish_edit(None, uid)

    def _plan_find(self, uid):
        return next((item for item in self._plan_items if item['id'] == uid), None)

    def _plan_markup(self, item):
        escaped = GLib.markup_escape_text(item['text'] or _('New task'))
        text = '<s>' + escaped + '</s>' if item['done'] else escaped
        due = item.get('due')
        if due:
            today = date.today().isoformat()
            tomorrow = (date.today() + timedelta(days=1)).isoformat()
            if not item['done'] and due < today:
                badge = f"<span foreground='#d93025' weight='bold'>⚠ {_('Overdue')} · {GLib.markup_escape_text(due)}</span>"
            elif not item['done'] and due == today:
                badge = f"<span foreground='#d97706' weight='bold'>● {_('Today')} · {GLib.markup_escape_text(due)}</span>"
            elif not item['done'] and due == tomorrow:
                badge = f"<span foreground='#2563eb'>◐ {_('Tomorrow')} · {GLib.markup_escape_text(due)}</span>"
            else:
                badge = f"<span alpha='72%'>📅 {GLib.markup_escape_text(due)}</span>"
            text += '\n<small>' + badge + '</small>'
        return text

    def _plan_progress_update(self):
        done = sum(bool(item['done']) for item in self._plan_items)
        total = len(self._plan_items)
        self._plan_progress.set_label(
            _('Completed {done}/{total}').format(done=done, total=total)
        )
        if hasattr(self, '_plan_pct_badge'):
            if total == 0:
                self._plan_pct_badge.set_visible(False)
            elif done == total:
                self._plan_pct_badge.set_label('✓ ' + _('All done'))
                self._plan_pct_badge.add_css_class('plan-all-done-badge')
                self._plan_pct_badge.set_visible(True)
            else:
                pct = round((done / total) * 100)
                self._plan_pct_badge.set_label(f'{pct}%')
                self._plan_pct_badge.remove_css_class('plan-all-done-badge')
                self._plan_pct_badge.set_visible(True)
        if hasattr(self, '_plan_sort_btn'):
            self._plan_sort_btn.set_sensitive(total > 1)
        self._plan_fold.set_sensitive(done > 0)
        self._plan_progress_bar.set_fraction(done / total if total else 0)

    def _plan_fold_toggled(self, toggle):
        toggle.set_icon_name(
            'view-reveal-symbolic' if toggle.get_active()
            else 'view-conceal-symbolic'
        )
        toggle.set_tooltip_text(
            _('Show completed') if toggle.get_active() else _('Hide completed')
        )
        settings = self._app._get_settings()
        if settings:
            settings.set_boolean('hide-completed', toggle.get_active())
        self._plan_refresh()

    def _plan_sort(self, button=None):
        if len(self._plan_items) < 2:
            return
        self._plan_items = sort_plan_items(self._plan_items)
        self._plan_refresh()
        self._on_content_changed()

    def _plan_cycle_priority(self, button, uid):
        item = self._plan_find(uid)
        if item is None:
            return
        item['priority'] = cycle_priority(item.get('priority', 'normal'))
        self._plan_refresh()
        self._on_content_changed()

    def _on_stop_focus_clicked(self, button=None):
        if hasattr(self._app, 'stop_task_focus'):
            self._app.stop_task_focus(self._note.id, complete_item=False)

    def _plan_open_focus_menu(self, button, uid):
        item = self._plan_find(uid)
        if item is None or item['done']:
            return
        popover = Gtk.Popover()
        popover.set_parent(button)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.set_margin_top(6)
        box.set_margin_bottom(6)
        box.set_margin_start(6)
        box.set_margin_end(6)

        active = (self._app.get_task_focus(self._note.id)
                  if hasattr(self._app, 'get_task_focus') else None)
        if active and active.get('item_id') == uid:
            stop_btn = Gtk.Button(label=_('Stop focus'))
            stop_btn.add_css_class('destructive-action')
            stop_btn.connect('clicked', lambda b: (popover.popdown(), self._on_stop_focus_clicked()))
            box.append(stop_btn)
        else:
            for mins, label_txt in ((15, _('15 min')), (25, _('25 min')), (45, _('45 min'))):
                b = Gtk.Button(label=f'⏱ {label_txt}')
                b.add_css_class('flat')
                b.connect('clicked', self._on_start_focus_choice, popover, uid, mins)
                box.append(b)

        popover.set_child(box)
        popover.connect('closed', lambda obj: obj.unparent())
        popover.popup()

    def _on_start_focus_choice(self, button, popover, uid, minutes):
        popover.popdown()
        if hasattr(self, '_auto_save'):
            self._auto_save.save_now()
        if hasattr(self._app, 'start_task_focus'):
            self._app.start_task_focus(self._note.id, uid, minutes)

    def _update_focus_ui(self):
        if self._note.kind != 'plan' or not hasattr(self, '_plan_focus_pill'):
            return
        session = (self._app.get_task_focus(self._note.id)
                   if hasattr(self._app, 'get_task_focus') else None)
        if session is None:
            self._plan_focus_pill.set_visible(False)
            if self._focus_tick_id is not None:
                GLib.source_remove(self._focus_tick_id)
                self._focus_tick_id = None
            return
        self._refresh_focus_countdown_label(session)
        self._plan_focus_pill.set_visible(True)
        if self._focus_tick_id is None:
            self._focus_tick_id = GLib.timeout_add_seconds(1, self._on_focus_tick)

    def _refresh_focus_countdown_label(self, session):
        rem_sec = max(0, int((session['end_ms'] - int(time.time() * 1000)) / 1000))
        mins, secs = divmod(rem_sec, 60)
        self._plan_focus_pill.set_label(f'⏱ {mins:02d}:{secs:02d}')

    def _on_focus_tick(self):
        if self._note.kind != 'plan':
            self._focus_tick_id = None
            return GLib.SOURCE_REMOVE
        session = (self._app.get_task_focus(self._note.id)
                   if hasattr(self._app, 'get_task_focus') else None)
        if session is None:
            self._plan_focus_pill.set_visible(False)
            self._focus_tick_id = None
            return GLib.SOURCE_REMOVE
        self._refresh_focus_countdown_label(session)
        return GLib.SOURCE_CONTINUE

    def _plan_refresh(self):
        if self._plan_refresh_busy:
            return
        self._plan_refresh_busy = True
        try:
            self._plan_editing_uid = None
            self._plan_render_items()
        finally:
            self._plan_refresh_busy = False

    def _plan_render_items(self):
        child = self._plan_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self._plan_box.remove(child)
            child = nxt
        self._plan_widgets = {}
        collapsed = self._plan_fold.get_active()
        focus_session = (self._app.get_task_focus(self._note.id)
                         if hasattr(self._app, 'get_task_focus') else None)
        focused_id = focus_session.get('item_id') if focus_session else None

        for item in self._plan_items:
            if collapsed and item['done']:
                continue
            uid = item['id']
            priority = item.get('priority', 'normal')
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            row.add_css_class('plan-item')
            if item['done']:
                row.add_css_class('plan-item-done')
            elif priority in ('high', 'medium'):
                row.add_css_class(f'plan-priority-{priority}')

            check = Gtk.CheckButton()
            check.set_active(item['done'])
            check.set_tooltip_text(_('Toggle completed'))
            check.connect('toggled', self._plan_toggle, uid)
            row.append(check)

            label = Gtk.Label(xalign=0, hexpand=True, wrap=True)
            label.set_markup(self._plan_markup(item))
            label.add_css_class('plan-label')

            text_btn = Gtk.Button()
            text_btn.set_child(label)
            text_btn.set_hexpand(True)
            text_btn.add_css_class('flat')
            text_btn.add_css_class('plan-text-button')
            text_btn.set_tooltip_text(_('Click to edit · drag to reorder'))
            text_btn.connect('clicked', self._plan_start_edit, uid)
            drag = Gtk.DragSource()
            drag.set_actions(Gdk.DragAction.MOVE)
            drag.connect('prepare', self._plan_drag_prepare, uid)
            text_btn.add_controller(drag)
            drop = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE)
            drop.connect('drop', self._plan_drop, uid)
            text_btn.add_controller(drop)
            context = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
            context.connect('pressed', self._plan_open_date_menu, uid, text_btn)
            text_btn.add_controller(context)
            row.append(text_btn)

            entry = Gtk.Entry(text=item['text'], hexpand=True)
            entry.set_placeholder_text(_('New task'))
            entry.set_visible(False)
            entry.connect('changed', self._plan_text_changed, uid, label)
            entry.get_delegate().connect('preedit-changed', self._on_preedit_changed)
            entry.connect('activate', self._plan_enter, uid)
            entry_key = Gtk.EventControllerKey()
            entry_key.connect('key-pressed', self._plan_entry_key_pressed, uid, entry)
            entry.add_controller(entry_key)
            focus = Gtk.EventControllerFocus()
            focus.connect('leave', lambda controller, key=uid: self._plan_finish_edit(None, key))
            entry.add_controller(focus)
            row.append(entry)
            self._plan_widgets[uid] = (label, entry)

            prio_tip = {
                'high': _('High priority'),
                'medium': _('Medium priority'),
                'normal': _('Cycle priority'),
            }.get(priority, _('Cycle priority'))
            prio_btn = Gtk.Button(tooltip_text=prio_tip)
            prio_btn.add_css_class('flat')
            prio_btn.add_css_class('plan-priority-btn')
            if priority in ('high', 'medium'):
                prio_btn.add_css_class(f'plan-priority-btn-{priority}')
            dot = Gtk.Box()
            dot.add_css_class('plan-priority-dot')
            dot.add_css_class(f'plan-priority-dot-{priority}')
            prio_btn.set_child(dot)
            prio_btn.connect('clicked', self._plan_cycle_priority, uid)
            row.append(prio_btn)

            if not item['done']:
                focus_btn = Gtk.Button(icon_name='alarm-symbolic')
                focus_btn.add_css_class('flat')
                focus_btn.add_css_class('plan-focus-btn')
                if uid == focused_id:
                    focus_btn.add_css_class('plan-focus-btn-active')
                focus_btn.set_tooltip_text(_('Focus timer'))
                focus_btn.connect('clicked', self._plan_open_focus_menu, uid)
                row.append(focus_btn)

            date_btn = Gtk.Button(icon_name='x-office-calendar-symbolic')
            date_btn.add_css_class('flat')
            date_btn.add_css_class('plan-date-btn')
            if item.get('due'):
                date_btn.add_css_class('plan-date-btn-active')
            date_btn.set_tooltip_text(_('Set due date'))
            date_btn.connect('clicked', lambda b, key=uid: self._plan_open_date_menu(None, 1, 0, 0, key, b))
            row.append(date_btn)

            delete = Gtk.Button(icon_name='user-trash-symbolic')
            delete.add_css_class('flat')
            delete.add_css_class('plan-delete')
            delete.set_tooltip_text(_('Delete task'))
            delete.connect('clicked', self._plan_delete, uid)
            row.append(delete)
            self._plan_box.append(row)
        self._plan_progress_update()

    def _plan_entry_key_pressed(self, controller, keyval, keycode, state, uid, entry):
        mods = state & Gtk.accelerator_get_default_mod_mask()
        if mods == Gdk.ModifierType.ALT_MASK and keyval in (Gdk.KEY_Up, Gdk.KEY_Down):
            delta = -1 if keyval == Gdk.KEY_Up else 1
            self._plan_move_item(uid, delta)
            return Gdk.EVENT_STOP
        if not mods and keyval in (Gdk.KEY_Up, Gdk.KEY_Down):
            visible_ids = [i['id'] for i in self._plan_items if i['id'] in self._plan_widgets]
            if uid in visible_ids:
                idx = visible_ids.index(uid)
                nxt = idx - 1 if keyval == Gdk.KEY_Up else idx + 1
                if 0 <= nxt < len(visible_ids):
                    target_uid = visible_ids[nxt]
                    self._plan_finish_edit(entry, uid)
                    GLib.idle_add(self._plan_activate_editor, target_uid)
                    return Gdk.EVENT_STOP
        if keyval == Gdk.KEY_BackSpace and not entry.get_text():
            visible_ids = [i['id'] for i in self._plan_items if i['id'] in self._plan_widgets]
            prev_uid = None
            if uid in visible_ids:
                idx = visible_ids.index(uid)
                if idx > 0:
                    prev_uid = visible_ids[idx - 1]
            self._plan_delete(None, uid)
            if prev_uid:
                GLib.idle_add(self._plan_activate_editor, prev_uid)
            return Gdk.EVENT_STOP
        return Gdk.EVENT_PROPAGATE

    def _plan_move_item(self, uid, delta):
        idx = next((i for i, item in enumerate(self._plan_items) if item['id'] == uid), None)
        if idx is None:
            return
        new_idx = idx + delta
        if not (0 <= new_idx < len(self._plan_items)):
            return
        item = self._plan_items.pop(idx)
        self._plan_items.insert(new_idx, item)
        self._plan_refresh()
        self._on_content_changed()
        GLib.idle_add(self._plan_activate_editor, uid)

    def _plan_drag_prepare(self, source, x, y, uid):
        return Gdk.ContentProvider.new_for_value(uid)

    def _plan_drop(self, target, dragged_uid, x, y, dest_uid):
        if not isinstance(dragged_uid, str):
            return False
        positions = {item['id']: i for i, item in enumerate(self._plan_items)}
        if dragged_uid not in positions or dest_uid not in positions:
            return False
        old, new = positions[dragged_uid], positions[dest_uid]
        if old == new:
            return True
        item = self._plan_items.pop(old)
        self._plan_items.insert(new, item)
        self._plan_refresh()
        self._on_content_changed()
        return True

    def _plan_open_date_menu(self, gesture, count, x, y, uid, button):
        item = self._plan_find(uid)
        if item is None:
            return
        popover = Gtk.Popover()
        popover.set_parent(button)
        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        layout.set_margin_top(8)
        layout.set_margin_bottom(8)
        layout.set_margin_start(8)
        layout.set_margin_end(8)
        label = Gtk.Label(label=_('Choose due date'))
        layout.append(label)
        calendar = Gtk.Calendar()
        layout.append(calendar)
        calendar.connect('day-selected', self._plan_date_chosen, uid, popover)
        clear = Gtk.Button(label=_('Clear due date'))
        clear.connect('clicked', self._plan_clear_date, uid, popover)
        layout.append(clear)
        popover.set_child(layout)
        popover.connect('closed', lambda obj: obj.unparent())
        popover.popup()

    def _plan_date_chosen(self, calendar, uid, popover):
        item = self._plan_find(uid)
        if item is not None:
            item['due'] = calendar.get_date().format('%Y-%m-%d')
            popover.popdown()
            GLib.idle_add(self._plan_refresh)
            self._on_content_changed()

    def _plan_clear_date(self, button, uid, popover):
        item = self._plan_find(uid)
        if item is not None:
            item['due'] = ''
            popover.popdown()
            GLib.idle_add(self._plan_refresh)
            self._on_content_changed()

    def _plan_toggle(self, check, uid):
        item = self._plan_find(uid)
        if item is None:
            return
        item['done'] = check.get_active()
        self._plan_refresh()
        self._on_content_changed()

    def _plan_text_changed(self, entry, uid, label):
        item = self._plan_find(uid)
        if item is not None:
            item['text'] = entry.get_text()
            label.set_markup(self._plan_markup(item))
            self._on_content_changed()

    def _plan_start_edit(self, button, uid):
        GLib.idle_add(self._plan_activate_editor, uid)

    def _plan_activate_editor(self, uid):
        if self._plan_refresh_busy:
            return GLib.SOURCE_REMOVE
        if self._plan_pending_uid == uid:
            self._plan_pending_uid = None
        widgets = self._plan_widgets.get(uid)
        if not widgets:
            return GLib.SOURCE_REMOVE
        label, entry = widgets
        if entry.get_visible():
            entry.grab_focus()
            return GLib.SOURCE_REMOVE
        previous = self._plan_editing_uid
        if previous and previous != uid:
            self._plan_finish_edit(None, previous)
        label.get_parent().set_visible(False)
        entry.set_visible(True)
        self._plan_editing_uid = uid
        entry.grab_focus()
        entry.select_region(-1, -1)
        return GLib.SOURCE_REMOVE

    def _plan_enter(self, entry, uid):
        item = self._plan_find(uid)
        add_next = item is not None and bool(item['text'].strip())
        self._plan_finish_edit(entry, uid)
        if add_next:
            self._plan_add(None)

    def _plan_finish_edit(self, entry, uid):
        if self._plan_refresh_busy:
            return
        widgets = self._plan_widgets.get(uid)
        if not widgets:
            return
        label, field = widgets
        if not field.get_visible():
            return
        field.set_visible(False)
        label.get_parent().set_visible(True)
        if self._plan_editing_uid == uid:
            self._plan_editing_uid = None
        item = self._plan_find(uid)
        if item is not None and not item['text'].strip():
            GLib.idle_add(self._plan_remove_empty_draft, uid)
        else:
            self._on_content_changed()

    def _plan_remove_empty_draft(self, uid):
        if self._plan_refresh_busy:
            return GLib.SOURCE_CONTINUE
        item = self._plan_find(uid)
        widgets = self._plan_widgets.get(uid)
        if self._plan_pending_uid == uid:
            self._plan_pending_uid = None
        if (item is not None and not item['text'].strip()
                and (not widgets or not widgets[1].get_visible())):
            self._plan_items = [i for i in self._plan_items if i['id'] != uid]
            self._plan_refresh()
            self._on_content_changed()
        return GLib.SOURCE_REMOVE

    def _plan_add(self, button):
        if self._plan_pending_uid:
            pending = self._plan_find(self._plan_pending_uid)
            if pending is not None and not pending['text'].strip():
                return
            self._plan_pending_uid = None
        for uid, (label, entry) in list(self._plan_widgets.items()):
            if entry.get_visible():
                item = self._plan_find(uid)
                if item is not None and not item['text'].strip():
                    entry.grab_focus()
                    return
                self._plan_finish_edit(None, uid)
        item = new_item()
        self._plan_items.append(item)
        self._plan_pending_uid = item['id']
        self._plan_refresh()
        GLib.idle_add(self._plan_activate_editor, item['id'])

    def _plan_delete(self, button, uid):
        for index, item in enumerate(self._plan_items):
            if item['id'] == uid:
                self._plan_undo_stack.append((index, dict(item)))
                self._plan_undo_stack = self._plan_undo_stack[-20:]
                self._plan_items.pop(index)
                self._plan_undo_button.set_visible(True)
                self._plan_refresh()
                self._on_content_changed()
                return

    def _plan_undo(self, button):
        if not self._plan_undo_stack:
            return
        index, item = self._plan_undo_stack.pop()
        if not self._plan_find(item['id']):
            self._plan_items.insert(min(index, len(self._plan_items)), item)
        self._plan_undo_button.set_visible(bool(self._plan_undo_stack))
        self._plan_refresh()
        self._on_content_changed()

    # ------------------------------------------------------------------
    # Colors, saving, formatting, tags, shortcuts
    # ------------------------------------------------------------------

    def _format_visible(self):
        settings = self._app._get_settings()
        return settings.get_boolean('show-format-toolbar') if settings else False

    def _toggle_format_toolbar(self, button):
        if self._markdown_preview_button.get_active():
            return
        visible = not self._toolbar.get_visible()
        self._toolbar.set_visible(visible)
        self._toolbar_sep.set_visible(visible)
        settings = self._app._get_settings()
        if settings:
            settings.set_boolean('show-format-toolbar', visible)

    def _build_color_popover(self):
        popover = Gtk.Popover()
        grid = Gtk.FlowBox(
            max_children_per_line=4,
            selection_mode=Gtk.SelectionMode.NONE,
            homogeneous=True,
            row_spacing=6,
            column_spacing=6,
        )
        grid.set_margin_top(6)
        grid.set_margin_bottom(6)
        grid.set_margin_start(6)
        grid.set_margin_end(6)
        grid.set_size_request(164, -1)

        self._color_buttons = {}
        for color_name in COLOR_NAMES:
            btn = Gtk.Button()
            btn.set_size_request(32, 32)
            btn.add_css_class('color-button')
            btn.add_css_class(f'color-{color_name}')
            btn.set_tooltip_text(_(color_name.capitalize()))
            btn.connect('clicked', self._on_color_selected, color_name, popover)
            self._color_buttons[color_name] = btn
            grid.append(btn)

        popover.set_child(grid)
        return popover

    def _load_note(self):
        self._title_entry.set_text(self._note.title or '')
        if self._note.kind == 'plan':
            self._plan_items = parse_items(self._note.content)
            self._plan_refresh()
            self._update_focus_ui()
        else:
            self._loading_buffer = True
            try:
                if self._note.content:
                    deserialize_to_buffer(
                        self._buffer, self._note.content, dark=self._is_dark_theme(),
                    )
                else:
                    self._buffer.set_text('')
                    _ensure_tags(self._buffer, dark=self._is_dark_theme())
            finally:
                self._loading_buffer = False
            self._update_note_stats()
        self._update_tags_bar()
        self._update_pin_ui()

    def _apply_color(self, color_name):
        for c in COLOR_NAMES:
            self.remove_css_class(f'note-color-{c}')
        self.add_css_class(f'note-color-{color_name}')
        for name, btn in self._color_buttons.items():
            if name == color_name:
                btn.add_css_class('color-button-active')
            else:
                btn.remove_css_class('color-button-active')
        self._note.color = color_name

    def _on_color_selected(self, btn, color_name, popover):
        popover.popdown()
        self._apply_color(color_name)
        self._app.store.update_note(self._note.id, color=color_name)
        self._app.emit('note-changed', self._note.id)
        if self._island_docked and getattr(self._app, 'island_bridge', None):
            items = self._plan_items if self._note.kind == 'plan' else None
            self._app.island_bridge.update_note(self._note, items)

    def _on_content_changed(self, *args):
        if self._note.kind == 'note':
            self._update_note_stats()
        if hasattr(self, '_auto_save'):
            self._auto_save.trigger()

    def _on_preedit_changed(self, widget, text):
        self._composing = bool(text)
        if hasattr(self, '_auto_save'):
            self._auto_save.set_composing(bool(text))

    def _save_note(self):
        title = self._title_entry.get_text()
        content = (serialize_items(self._plan_items) if self._note.kind == 'plan'
                   else serialize_buffer(self._buffer))
        if title == self._note.title and content == self._note.content:
            return
        self._app.store.update_note(self._note.id, title=title, content=content)
        self.set_title(title or _('Untitled Note'))
        self._note.title = title
        self._note.content = content
        self._app.emit('note-content-changed', self._note.id)
        if self._island_docked and getattr(self._app, 'island_bridge', None):
            items = self._plan_items if self._note.kind == 'plan' else None
            self._app.island_bridge.update_note(self._note, items)

    def _on_cursor_moved(self, buffer, iter_, mark):
        name = mark.get_name()
        if name == 'insert' and not self._applying_pending:
            self._pending_formats = {
                t.get_property('name')
                for t in iter_.get_tags()
                if t.get_property('name') in TAG_NAMES
            }
            self._update_toolbar_state()
        if name in ('insert', 'selection_bound'):
            self._schedule_selection_popover()

    def _update_toolbar_state(self):
        insert = self._buffer.get_iter_at_mark(self._buffer.get_insert())
        if self._buffer.get_has_selection():
            start, _end = self._buffer.get_selection_bounds()
            active = {
                t.get_property('name')
                for t in start.get_tags()
                if t.get_property('name') in TAG_NAMES
            }
        else:
            active = set(self._pending_formats)
        for tag in insert.get_tags():
            name = tag.get_property('name')
            if name in _BLOCK_TAG_NAMES:
                active.add(name)
        self._toolbar.update_state(active)

    def _apply_inline_format(self, format_name: str, is_active: bool):
        tag = self._buffer.get_tag_table().lookup(format_name)
        if tag is None:
            return
        bounds = self._buffer.get_selection_bounds()
        if bounds:
            start, end = bounds
            self._buffer.begin_user_action()
            try:
                if is_active:
                    self._buffer.apply_tag(tag, start, end)
                else:
                    self._buffer.remove_tag(tag, start, end)
            finally:
                self._buffer.end_user_action()
            self._update_toolbar_state()
            if self._selection_popover and self._selection_popover.get_visible():
                self._update_selection_pop_states(start)
            self._on_content_changed()
        else:
            if is_active:
                if format_name in HIGHLIGHT_TAGS:
                    self._pending_formats -= HIGHLIGHT_TAGS
                elif format_name in COLOR_TAGS:
                    self._pending_formats -= COLOR_TAGS
                self._pending_formats.add(format_name)
            else:
                self._pending_formats.discard(format_name)
            self._update_toolbar_state()

    def _on_format_toggled(self, toolbar, format_name, is_active):
        if format_name == 'bullet':
            self._toggle_block_style('bullet')
            return
        self._apply_inline_format(format_name, is_active)

    def _on_block_style_requested(self, toolbar, block_type):
        self._toggle_block_style(block_type)

    def _on_clear_formatting(self, toolbar=None):
        self._pending_formats.clear()
        bounds = self._buffer.get_selection_bounds()
        self._buffer.begin_user_action()
        try:
            if bounds:
                start, end = bounds
                for name in TAG_NAMES:
                    tag = self._buffer.get_tag_table().lookup(name)
                    if tag is not None:
                        self._buffer.remove_tag(tag, start, end)
            else:
                insert = self._buffer.get_iter_at_mark(self._buffer.get_insert())
                line_num = insert.get_line()
                _, line_start = self._buffer.get_iter_at_line(line_num)
                _, line_end = self._buffer.get_iter_at_line(line_num)
                if not line_end.ends_line():
                    line_end.forward_to_line_end()
                for btype in ('h1', 'h2', 'quote'):
                    tag = self._buffer.get_tag_table().lookup(btype)
                    if tag is not None:
                        self._buffer.remove_tag(tag, line_start, line_end)
        finally:
            self._buffer.end_user_action()
        self._update_toolbar_state()
        self._hide_selection_popover()
        self._on_content_changed()

    def _line_bounds(self, line_num: int):
        _, line_start = self._buffer.get_iter_at_line(line_num)
        _, line_end = self._buffer.get_iter_at_line(line_num)
        if not line_end.ends_line():
            line_end.forward_to_line_end()
        return line_start, line_end

    def _next_ordered_number(self, line_num: int) -> int:
        if line_num <= 0:
            return 1
        prev_start, prev_end = self._line_bounds(line_num - 1)
        ordered_tag = self._buffer.get_tag_table().lookup('ordered')
        if ordered_tag and prev_start.has_tag(ordered_tag):
            prev_text = self._buffer.get_text(prev_start, prev_end, True)
            m = _ORDERED_LINE_RE.match(prev_text)
            if m:
                return int(m.group(1)) + 1
        return 1

    def _toggle_block_style(self, block_type: str):
        if block_type not in _BLOCK_TAG_NAMES:
            return
        insert = self._buffer.get_iter_at_mark(self._buffer.get_insert())
        line_num = insert.get_line()
        line_start, line_end = self._line_bounds(line_num)

        active_type = None
        for btype in _BLOCK_TAG_NAMES:
            tag = self._buffer.get_tag_table().lookup(btype)
            if tag and line_start.has_tag(tag):
                active_type = btype
                break

        self._buffer.begin_user_action()
        try:
            # Remove existing block tag and list prefix if switching away
            if active_type is not None:
                old_tag = self._buffer.get_tag_table().lookup(active_type)
                if old_tag:
                    self._buffer.remove_tag(old_tag, line_start, line_end)
                text = self._buffer.get_text(line_start, line_end, True)
                if active_type == 'bullet' and text.startswith('\u2022 '):
                    _, p_end = self._buffer.get_iter_at_line(line_num)
                    p_end.forward_chars(2)
                    _, p_start = self._buffer.get_iter_at_line(line_num)
                    self._buffer.delete(p_start, p_end)
                elif active_type == 'ordered':
                    m = _ORDERED_LINE_RE.match(text)
                    if m:
                        _, p_end = self._buffer.get_iter_at_line(line_num)
                        p_end.forward_chars(m.end())
                        _, p_start = self._buffer.get_iter_at_line(line_num)
                        self._buffer.delete(p_start, p_end)

            if active_type != block_type:
                if block_type == 'bullet':
                    _, p_start = self._buffer.get_iter_at_line(line_num)
                    self._buffer.insert(p_start, '\u2022 ')
                elif block_type == 'ordered':
                    num = self._next_ordered_number(line_num)
                    _, p_start = self._buffer.get_iter_at_line(line_num)
                    self._buffer.insert(p_start, f'{num}. ')
                new_start, new_end = self._line_bounds(line_num)
                new_tag = self._buffer.get_tag_table().lookup(block_type)
                if new_tag:
                    self._buffer.apply_tag(new_tag, new_start, new_end)
        finally:
            self._buffer.end_user_action()

        self._update_toolbar_state()
        self._on_content_changed()

    def _toggle_bullet(self):
        self._toggle_block_style('bullet')

    def _on_trash(self, btn):
        self._auto_save.save_now()
        self._app.store.trash_note(self._note.id)
        self._app.emit('note-trashed', self._note.id)
        self.close()

    def _on_manage_tags(self, btn):
        dialog = Adw.AlertDialog(
            heading=_('Manage Tags'),
            body=_('Enter tags separated by commas:'),
        )
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('save', _('Save'))
        dialog.set_response_appearance('save', Adw.ResponseAppearance.SUGGESTED)

        entry = Gtk.Entry(
            text=', '.join(self._note.tags),
            hexpand=True,
        )
        dialog.set_extra_child(entry)
        dialog.connect('response', self._on_tags_response, entry)
        dialog.present(self)

    def _on_tags_response(self, dialog, response, entry):
        if response != 'save':
            return

        new_tags = {t.strip() for t in entry.get_text().split(',') if t.strip()}
        old_tags = set(self._note.tags)

        for tag in old_tags - new_tags:
            self._app.store.remove_tag_from_note(self._note.id, tag)
        for tag in new_tags - old_tags:
            self._app.store.add_tag_to_note(self._note.id, tag)

        self._note.tags = sorted(new_tags)
        self._update_tags_bar()
        self._app.emit('note-changed', self._note.id)

    def _update_tags_bar(self):
        child = self._tags_bar.get_first_child()
        while child:
            next_child = child.get_next_sibling()
            self._tags_bar.remove(child)
            child = next_child

        if not self._note.tags:
            self._tags_bar.set_visible(False)
            return

        self._tags_bar.set_visible(True)
        for tag_name in self._note.tags:
            label = Gtk.Label(label=f'#{tag_name}')
            label.add_css_class('tag-chip')
            label.add_css_class('note-tag-pill')
            self._tags_bar.append(label)

    def _setup_actions(self):
        if self._note.kind == 'plan':
            return
        action_group = Gio.SimpleActionGroup()
        format_actions = [
            ('bold', self._action_format, 'bold'),
            ('italic', self._action_format, 'italic'),
            ('underline', self._action_format, 'underline'),
            ('strikethrough', self._action_format, 'strikethrough'),
            ('code', self._action_format, 'code'),
            ('highlight', self._action_format, 'hl-yellow'),
        ]
        for name, callback, fmt in format_actions:
            action = Gio.SimpleAction.new(name, None)
            action.connect('activate', callback, fmt)
            action_group.add_action(action)

        clear_action = Gio.SimpleAction.new('clear-format', None)
        clear_action.connect('activate', lambda a, p: self._on_clear_formatting())
        action_group.add_action(clear_action)

        find_action = Gio.SimpleAction.new('find', None)
        find_action.connect('activate', lambda a, p: self._open_find_bar())
        action_group.add_action(find_action)

        preview_action = Gio.SimpleAction.new('toggle-preview', None)
        preview_action.connect(
            'activate',
            lambda a, p: self._markdown_preview_button.set_active(
                not self._markdown_preview_button.get_active()
            ),
        )
        action_group.add_action(preview_action)

        self.insert_action_group('win', action_group)

        self._app.set_accels_for_action('win.bold', ['<Control>b'])
        self._app.set_accels_for_action('win.italic', ['<Control>i'])
        self._app.set_accels_for_action('win.underline', ['<Control>u'])
        self._app.set_accels_for_action('win.strikethrough', ['<Control>d'])
        self._app.set_accels_for_action('win.code', ['<Control><Shift>c'])
        self._app.set_accels_for_action('win.highlight', ['<Control><Shift>h'])
        self._app.set_accels_for_action('win.clear-format', ['<Control>backslash'])
        self._app.set_accels_for_action('win.find', ['<Control>f'])
        self._app.set_accels_for_action('win.toggle-preview', ['<Control><Shift>m'])

    def _action_format(self, action, param, format_name):
        bounds = self._buffer.get_selection_bounds()
        if bounds:
            start, _end = bounds
            tag = self._buffer.get_tag_table().lookup(format_name)
            if tag is None:
                return
            self._apply_inline_format(format_name, not start.has_tag(tag))
        else:
            self._apply_inline_format(format_name, format_name not in self._pending_formats)

    def _setup_key_controller(self):
        if self._note.kind == 'plan':
            return
        key_controller = Gtk.EventControllerKey()
        key_controller.connect('key-pressed', self._on_key_pressed)
        self._text_view.add_controller(key_controller)

    def _on_key_pressed(self, controller, keyval, keycode, state):
        if keyval == Gdk.KEY_Escape and hasattr(self, '_find_revealer'):
            if self._find_revealer.get_reveal_child():
                self._close_find_bar()
                return Gdk.EVENT_STOP

        # Markdown line-start auto triggers on Space
        if keyval == Gdk.KEY_space and not self._composing:
            insert = self._buffer.get_iter_at_mark(self._buffer.get_insert())
            line_num = insert.get_line()
            line_start, _line_end = self._line_bounds(line_num)
            prefix = self._buffer.get_text(line_start, insert, True)
            trigger_map = {
                '-': 'bullet',
                '*': 'bullet',
                '>': 'quote',
                '#': 'h1',
                '##': 'h2',
            }
            chosen = trigger_map.get(prefix)
            if chosen is None and re.fullmatch(r'\d+\.', prefix):
                chosen = 'ordered'
            if chosen is not None:
                self._buffer.begin_user_action()
                try:
                    self._buffer.delete(line_start, insert)
                    if chosen == 'bullet':
                        _, p = self._buffer.get_iter_at_line(line_num)
                        self._buffer.insert(p, '\u2022 ')
                    elif chosen == 'ordered':
                        _, p = self._buffer.get_iter_at_line(line_num)
                        self._buffer.insert(p, f'{prefix} ')
                    ls, le = self._line_bounds(line_num)
                    tag = self._buffer.get_tag_table().lookup(chosen)
                    if tag:
                        self._buffer.apply_tag(tag, ls, le)
                finally:
                    self._buffer.end_user_action()
                self._update_toolbar_state()
                self._on_content_changed()
                return Gdk.EVENT_STOP

        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            insert = self._buffer.get_iter_at_mark(self._buffer.get_insert())
            line_num = insert.get_line()
            line_start, line_end = self._line_bounds(line_num)

            bullet_tag = self._buffer.get_tag_table().lookup('bullet')
            if bullet_tag and line_start.has_tag(bullet_tag):
                text = self._buffer.get_text(line_start, line_end, True)
                self._buffer.begin_user_action()
                try:
                    if text.strip() == '\u2022':
                        self._buffer.delete(line_start, line_end)
                        self._buffer.remove_tag(bullet_tag, line_start, line_end)
                        return Gdk.EVENT_STOP
                    self._buffer.insert_at_cursor('\n\u2022 ')
                    new_insert = self._buffer.get_iter_at_mark(self._buffer.get_insert())
                    nls = new_insert.copy()
                    nls.set_line_offset(0)
                    self._buffer.apply_tag(bullet_tag, nls, new_insert)
                finally:
                    self._buffer.end_user_action()
                return Gdk.EVENT_STOP

            ordered_tag = self._buffer.get_tag_table().lookup('ordered')
            if ordered_tag and line_start.has_tag(ordered_tag):
                text = self._buffer.get_text(line_start, line_end, True)
                m = _ORDERED_LINE_RE.match(text)
                self._buffer.begin_user_action()
                try:
                    if m and text[m.end():].strip() == '':
                        self._buffer.delete(line_start, line_end)
                        self._buffer.remove_tag(ordered_tag, line_start, line_end)
                        return Gdk.EVENT_STOP
                    next_num = int(m.group(1)) + 1 if m else 1
                    self._buffer.insert_at_cursor(f'\n{next_num}. ')
                    new_insert = self._buffer.get_iter_at_mark(self._buffer.get_insert())
                    nls = new_insert.copy()
                    nls.set_line_offset(0)
                    self._buffer.apply_tag(ordered_tag, nls, new_insert)
                finally:
                    self._buffer.end_user_action()
                return Gdk.EVENT_STOP

        return Gdk.EVENT_PROPAGATE

    def do_close_request(self):
        if self._above_source is not None:
            GLib.source_remove(self._above_source)
            self._above_source = None
        if self._focus_tick_id is not None:
            GLib.source_remove(self._focus_tick_id)
            self._focus_tick_id = None
        self._hide_selection_popover()
        if self._selection_popover is not None:
            self._selection_popover.unparent()
            self._selection_popover = None
        if getattr(self, '_dark_handler_id', None) and self._style_manager:
            self._style_manager.disconnect(self._dark_handler_id)
            self._dark_handler_id = None
        handler_id = getattr(self, '_note_changed_handler_id', None)
        if handler_id:
            self._app.disconnect(handler_id)
            self._note_changed_handler_id = None
        if self._island_docked:
            self._island_docked = False
            if hasattr(self._app, 'unmark_island_docked'):
                self._app.unmark_island_docked(self._note.id)
            bridge = getattr(self._app, 'island_bridge', None)
            if bridge is not None:
                bridge.undock_note(self._note.id)
        compact = self._compact_window
        if compact is not None:
            self._compact_window = None
            self._compact_closing = True
            compact.close()
            self._compact_closing = False
        if hasattr(self, '_auto_save'):
            self._auto_save.save_now()
        return False
