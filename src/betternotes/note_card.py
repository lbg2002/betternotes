# SPDX-License-Identifier: GPL-3.0-or-later

from datetime import date, datetime, timedelta

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango
from betternotes.i18n import _
from betternotes.plan import parse_items, plan_stats

CARD_WIDTH = 228
CARD_HEIGHT = 218
PREVIEW_MAX_CHARS = 96
PREVIEW_MAX_LINES = 5


def _format_updated_at(value: str) -> str:
    if not value:
        return ''
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return ''
    today = date.today()
    if dt.date() == today:
        return dt.strftime('%H:%M')
    if dt.year == today.year:
        return dt.strftime('%m-%d')
    return dt.strftime('%Y-%m')


class NoteCard(Gtk.Overlay):
    """Beautified fixed-size card widget for displaying a note or plan in the grid."""

    __gsignals__ = {
        'activated': (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'long-pressed': (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'trash-requested': (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'restore-requested': (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'delete-requested': (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'pin-requested': (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'island-requested': (GObject.SignalFlags.RUN_LAST, None, (str,)),
    }

    def __init__(self, note, is_trash=False, **kwargs):
        super().__init__(**kwargs)
        self._note = note
        self._is_trash = is_trash
        self._selected = False

        self.set_size_request(CARD_WIDTH, CARD_HEIGHT)
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self.set_valign(Gtk.Align.START)
        self.set_halign(Gtk.Align.START)

        frame = Gtk.Frame()
        frame.set_overflow(Gtk.Overflow.HIDDEN)
        frame.add_css_class('note-card')
        frame.add_css_class(f'note-color-{note.color}-card')
        if getattr(note, 'pinned', False):
            frame.add_css_class('note-card-pinned')
        self._frame = frame

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        # Subtle color accent top strip
        accent_bar = Gtk.Box()
        accent_bar.add_css_class('note-card-accent')
        accent_bar.add_css_class(f'note-card-accent-{note.color}')
        outer.append(accent_bar)

        inner = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=6,
            vexpand=True,
        )
        inner.add_css_class('note-card-content')

        # Card meta header: kind badge + pin indicator + date
        meta_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        meta_row.add_css_class('card-meta-row')

        kind_badge = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        kind_badge.add_css_class('card-kind-badge')
        kind_badge.add_css_class(
            'card-kind-plan' if note.kind == 'plan' else 'card-kind-note'
        )
        kind_icon = Gtk.Image.new_from_icon_name(
            'view-list-symbolic' if note.kind == 'plan' else 'document-edit-symbolic'
        )
        kind_icon.set_pixel_size(12)
        kind_badge.append(kind_icon)
        kind_badge.append(Gtk.Label(
            label=_('Plan') if note.kind == 'plan' else _('Note')
        ))
        meta_row.append(kind_badge)

        spacer = Gtk.Box(hexpand=True)
        meta_row.append(spacer)

        if getattr(note, 'pinned', False):
            pin_icon = Gtk.Image.new_from_icon_name('view-pin-symbolic')
            pin_icon.set_pixel_size(13)
            pin_icon.add_css_class('card-pin-badge')
            pin_icon.set_tooltip_text(_('Pinned'))
            meta_row.append(pin_icon)

        date_text = _format_updated_at(note.updated_at)
        if date_text:
            date_lbl = Gtk.Label(label=date_text)
            date_lbl.add_css_class('card-date-label')
            meta_row.append(date_lbl)

        inner.append(meta_row)

        # Title
        title = note.title or _('Untitled Note')
        title_label = Gtk.Label(
            label=title,
            xalign=0,
            ellipsize=Pango.EllipsizeMode.END,
            max_width_chars=22,
        )
        title_label.add_css_class('note-card-title')
        inner.append(title_label)

        divider = Gtk.Separator()
        divider.add_css_class('card-divider')
        inner.append(divider)

        has_more = False
        if note.kind == 'plan':
            has_more = self._build_plan_preview(inner, note)
        else:
            has_more = self._build_note_preview(inner, note)

        # Tags (compact pills)
        if note.tags:
            tag_spacer = Gtk.Box(vexpand=True)
            inner.append(tag_spacer)
            tags_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            tags_row.add_css_class('card-tags-row')
            for tag_name in note.tags[:3]:
                chip = Gtk.Label(
                    label=f'#{tag_name}',
                    ellipsize=Pango.EllipsizeMode.END,
                    max_width_chars=10,
                )
                chip.add_css_class('card-tag-pill')
                tags_row.append(chip)
            if len(note.tags) > 3:
                extra = Gtk.Label(label=f'+{len(note.tags) - 3}')
                extra.add_css_class('card-tag-pill')
                tags_row.append(extra)
            inner.append(tags_row)

        outer.append(inner)

        if has_more and note.kind != 'plan':
            more_bar = Gtk.Box(hexpand=True)
            more_bar.add_css_class('note-card-more')
            more_bar.add_css_class(f'note-card-more-{note.color}')
            dots = Gtk.Label(label='\u2026', xalign=0.5)
            dots.add_css_class('note-card-more-label')
            dots.set_hexpand(True)
            more_bar.append(dots)
            outer.append(more_bar)

        frame.set_child(outer)
        self.set_child(frame)

        # Checkmark overlay (top-right corner, hidden by default)
        self._check = Gtk.Image.new_from_icon_name('object-select-symbolic')
        self._check.add_css_class('note-card-check')
        self._check.set_halign(Gtk.Align.END)
        self._check.set_valign(Gtk.Align.START)
        self._check.set_margin_top(10)
        self._check.set_margin_end(10)
        self._check.set_visible(False)
        self.add_overlay(self._check)

        click = Gtk.GestureClick()
        click.connect('released', self._on_click)
        self.add_controller(click)

        long_press = Gtk.GestureLongPress()
        long_press.set_delay_factor(1.0)
        long_press.connect('pressed', self._on_long_press)
        self.add_controller(long_press)

        self._setup_context_menu()

    def _build_note_preview(self, container, note) -> bool:
        preview = note.preview_text
        has_more = False
        if not preview:
            empty_lbl = Gtk.Label(label=_('Empty note'), xalign=0)
            empty_lbl.add_css_class('card-empty-hint')
            container.append(empty_lbl)
            return False

        lines = preview.split('\n')
        if len(lines) > PREVIEW_MAX_LINES:
            lines = lines[:PREVIEW_MAX_LINES]
            has_more = True
        truncated = '\n'.join(lines)
        if len(truncated) > PREVIEW_MAX_CHARS:
            truncated = truncated[:PREVIEW_MAX_CHARS].rstrip() + '…'
            has_more = True

        preview_label = Gtk.Label(
            label=truncated,
            xalign=0,
            yalign=0,
            wrap=True,
            wrap_mode=Pango.WrapMode.WORD_CHAR,
            lines=4,
            ellipsize=Pango.EllipsizeMode.END,
            max_width_chars=24,
        )
        preview_label.add_css_class('note-card-preview')
        container.append(preview_label)
        return has_more

    def _build_plan_preview(self, container, note) -> bool:
        items = parse_items(note.content)
        stats = plan_stats(items)
        if not items:
            empty_lbl = Gtk.Label(label=_('No tasks yet'), xalign=0)
            empty_lbl.add_css_class('card-empty-hint')
            container.append(empty_lbl)
            return False

        today = date.today().isoformat()
        list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        list_box.add_css_class('card-plan-list')
        list_box.set_vexpand(True)

        # Show unfinished items first, then completed items up to 3 rows.
        ordered = [i for i in items if not i['done']] + [i for i in items if i['done']]
        max_rows = 3 if note.tags else 4
        for item in ordered[:max_rows]:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            row.add_css_class('card-plan-row')
            if item['done']:
                row.add_css_class('card-plan-row-done')

            glyph = Gtk.Label(label='✓' if item['done'] else '○')
            glyph.add_css_class('card-plan-glyph')
            if item['done']:
                glyph.add_css_class('card-plan-glyph-done')
            row.append(glyph)

            priority = item.get('priority', 'normal')
            if not item['done'] and priority in ('high', 'medium'):
                prio_dot = Gtk.Box()
                prio_dot.add_css_class('card-priority-dot')
                prio_dot.add_css_class(f'card-priority-{priority}')
                prio_dot.set_valign(Gtk.Align.CENTER)
                row.append(prio_dot)

            escaped = GLib.markup_escape_text(item['text'] or _('New task'))
            lbl = Gtk.Label(
                xalign=0,
                hexpand=True,
                ellipsize=Pango.EllipsizeMode.END,
                max_width_chars=20,
            )
            lbl.set_markup(f'<s>{escaped}</s>' if item['done'] else escaped)
            lbl.add_css_class('card-plan-text')
            row.append(lbl)

            due = item.get('due', '')
            if due and not item['done']:
                if due < today:
                    dot = Gtk.Label(label='!')
                    dot.add_css_class('card-due-overdue')
                    row.append(dot)
                elif due == today:
                    dot = Gtk.Label(label='●')
                    dot.add_css_class('card-due-today')
                    row.append(dot)

            list_box.append(row)

        if len(items) > max_rows:
            more_lbl = Gtk.Label(
                label=_('+{count} more').format(count=len(items) - max_rows),
                xalign=0,
            )
            more_lbl.add_css_class('card-plan-more')
            list_box.append(more_lbl)

        container.append(list_box)

        # Compact progress footer inside card
        progress_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        progress_row.add_css_class('card-plan-footer')

        bar = Gtk.ProgressBar(hexpand=True, valign=Gtk.Align.CENTER)
        bar.set_fraction(stats['done'] / stats['total'] if stats['total'] else 0)
        bar.add_css_class('card-plan-progress')
        progress_row.append(bar)

        counter = Gtk.Label(label=f"{stats['done']}/{stats['total']}")
        counter.add_css_class('card-plan-counter')
        if stats['total'] > 0 and stats['done'] == stats['total']:
            counter.add_css_class('card-plan-counter-done')
        progress_row.append(counter)

        container.append(progress_row)
        return len(items) > max_rows

    def _on_click(self, gesture, n_press, x, y):
        if n_press == 1:
            self.emit('activated', self._note.id)

    def _on_long_press(self, gesture, x, y):
        self.emit('long-pressed', self._note.id)

    def _setup_context_menu(self):
        menu = Gio.Menu()
        if self._is_trash:
            menu.append(_('Restore'), 'card.restore')
            menu.append(_('Delete Permanently'), 'card.delete')
        else:
            menu.append(_('Open'), 'card.open')
            menu.append(
                _('Unpin') if getattr(self._note, 'pinned', False) else _('Pin to top'),
                'card.pin',
            )
            menu.append(_('Send to Dynamic Island'), 'card.island')
            menu.append(_('Move to Trash'), 'card.trash')

        action_group = Gio.SimpleActionGroup()

        if self._is_trash:
            restore_action = Gio.SimpleAction.new('restore', None)
            restore_action.connect('activate', lambda *a: self.emit('restore-requested', self._note.id))
            action_group.add_action(restore_action)

            delete_action = Gio.SimpleAction.new('delete', None)
            delete_action.connect('activate', lambda *a: self.emit('delete-requested', self._note.id))
            action_group.add_action(delete_action)
        else:
            open_action = Gio.SimpleAction.new('open', None)
            open_action.connect('activate', lambda *a: self.emit('activated', self._note.id))
            action_group.add_action(open_action)

            pin_action = Gio.SimpleAction.new('pin', None)
            pin_action.connect('activate', lambda *a: self.emit('pin-requested', self._note.id))
            action_group.add_action(pin_action)

            island_action = Gio.SimpleAction.new('island', None)
            island_action.connect('activate', lambda *a: self.emit('island-requested', self._note.id))
            action_group.add_action(island_action)

            trash_action = Gio.SimpleAction.new('trash', None)
            trash_action.connect('activate', lambda *a: self.emit('trash-requested', self._note.id))
            action_group.add_action(trash_action)

        self.insert_action_group('card', action_group)

        popover = Gtk.PopoverMenu(menu_model=menu)
        popover.set_parent(self)
        popover.set_has_arrow(False)

        right_click = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        right_click.connect('released', self._on_right_click, popover)
        self.add_controller(right_click)

    def _on_right_click(self, gesture, n_press, x, y, popover):
        rect = Gdk.Rectangle()
        rect.x = int(x)
        rect.y = int(y)
        rect.width = 1
        rect.height = 1
        popover.set_pointing_to(rect)
        popover.popup()

    @property
    def note_id(self):
        return self._note.id

    @property
    def selected(self):
        return self._selected

    @selected.setter
    def selected(self, value):
        self._selected = value
        if value:
            self._frame.add_css_class('note-card-selected')
            self._check.set_visible(True)
        else:
            self._frame.remove_css_class('note-card-selected')
            self._check.set_visible(False)
