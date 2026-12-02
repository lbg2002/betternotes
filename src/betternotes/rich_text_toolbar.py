# SPDX-License-Identifier: GPL-3.0-or-later

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')

from gi.repository import GObject, Gtk
from betternotes.i18n import _
from betternotes.rich_text_serializer import COLOR_TAGS, HIGHLIGHT_TAGS


class RichTextToolbar(Gtk.Box):
    """Non-focus-stealing rich formatting toolbar for sticky notes."""

    __gsignals__ = {
        'format-toggled': (GObject.SignalFlags.RUN_LAST, None, (str, bool)),
        'block-style-requested': (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'clear-formatting-requested': (GObject.SignalFlags.RUN_LAST, None, ()),
    }

    def __init__(self, **kwargs):
        super().__init__(
            orientation=Gtk.Orientation.HORIZONTAL,
            spacing=3,
            **kwargs,
        )
        self.add_css_class('rich-text-toolbar')

        self._buttons = {}
        self._block_buttons = {}
        self._updating = False

        inline_items = [
            ('bold', 'format-text-bold-symbolic', f"{_('Bold')} (Ctrl+B)"),
            ('italic', 'format-text-italic-symbolic', f"{_('Italic')} (Ctrl+I)"),
            ('underline', 'format-text-underline-symbolic', f"{_('Underline')} (Ctrl+U)"),
            ('strikethrough', 'format-text-strikethrough-symbolic', f"{_('Strikethrough')} (Ctrl+D)"),
            ('code', 'applications-engineering-symbolic', f"{_('Inline code')} (Ctrl+Shift+C)"),
        ]

        for name, icon, tooltip in inline_items:
            btn = Gtk.ToggleButton(
                icon_name=icon,
                tooltip_text=tooltip,
                focus_on_click=False,
            )
            btn.connect('toggled', self._on_toggled, name)
            self.append(btn)
            self._buttons[name] = btn

        # Highlight color picker menu
        self._hl_btn = Gtk.MenuButton(
            tooltip_text=f"{_('Highlight')} (Ctrl+Shift+H)",
            focus_on_click=False,
        )
        self._hl_btn.add_css_class('flat')
        hl_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=3)
        hl_box.append(Gtk.Image.new_from_icon_name('document-edit-symbolic'))
        self._hl_indicator = Gtk.Box()
        self._hl_indicator.add_css_class('toolbar-color-dot')
        self._hl_indicator.add_css_class('swatch-yellow')
        hl_box.append(self._hl_indicator)
        self._hl_btn.set_child(hl_box)
        self._hl_btn.set_popover(self._build_highlight_popover())
        self.append(self._hl_btn)

        # Text accent color picker menu
        self._fg_btn = Gtk.MenuButton(
            tooltip_text=_('Text color'),
            focus_on_click=False,
        )
        self._fg_btn.add_css_class('flat')
        fg_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=3)
        fg_lbl = Gtk.Label(label='A')
        fg_lbl.add_css_class('toolbar-fg-glyph')
        fg_box.append(fg_lbl)
        self._fg_indicator = Gtk.Box()
        self._fg_indicator.add_css_class('toolbar-color-dot')
        self._fg_indicator.add_css_class('swatch-red')
        fg_box.append(self._fg_indicator)
        self._fg_btn.set_child(fg_box)
        self._fg_btn.set_popover(self._build_color_popover())
        self.append(self._fg_btn)

        self.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

        # Block styles
        block_items = [
            ('h1', None, 'H1', _('Heading 1')),
            ('h2', None, 'H2', _('Heading 2')),
            ('bullet', 'view-list-symbolic', None, _('Bullet List')),
            ('ordered', 'view-sort-ascending-symbolic', None, _('Ordered list')),
            ('quote', 'format-justify-left-symbolic', None, _('Quote')),
        ]
        for btype, icon, text_lbl, tooltip in block_items:
            btn = Gtk.ToggleButton(
                tooltip_text=tooltip,
                focus_on_click=False,
            )
            if icon:
                btn.set_icon_name(icon)
            else:
                lbl = Gtk.Label(label=text_lbl)
                lbl.add_css_class('toolbar-heading-label')
                btn.set_child(lbl)
            btn.connect('toggled', self._on_block_toggled, btype)
            self.append(btn)
            self._block_buttons[btype] = btn

        self.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

        clear_btn = Gtk.Button(
            icon_name='edit-clear-symbolic',
            tooltip_text=f"{_('Clear formatting')} (Ctrl+\\)",
            focus_on_click=False,
        )
        clear_btn.add_css_class('flat')
        clear_btn.connect('clicked', lambda b: self.emit('clear-formatting-requested'))
        self.append(clear_btn)

    def _build_highlight_popover(self):
        popover = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.set_margin_top(6)
        box.set_margin_bottom(6)
        box.set_margin_start(6)
        box.set_margin_end(6)

        specs = [
            ('hl-yellow', 'swatch-yellow', _('Yellow highlight')),
            ('hl-green', 'swatch-green', _('Green highlight')),
            ('hl-pink', 'swatch-pink', _('Pink highlight')),
            ('hl-blue', 'swatch-blue', _('Blue highlight')),
        ]
        for tag_name, css_cls, tip in specs:
            btn = Gtk.Button(tooltip_text=tip, focus_on_click=False)
            btn.add_css_class('swatch-btn')
            dot = Gtk.Box()
            dot.add_css_class('swatch-dot')
            dot.add_css_class(css_cls)
            btn.set_child(dot)
            btn.connect('clicked', self._on_exclusive_tag_chosen, popover, tag_name, HIGHLIGHT_TAGS)
            box.append(btn)

        clear = Gtk.Button(
            icon_name='edit-clear-symbolic',
            tooltip_text=_('No highlight'),
            focus_on_click=False,
        )
        clear.add_css_class('flat')
        clear.connect('clicked', self._on_exclusive_tag_chosen, popover, None, HIGHLIGHT_TAGS)
        box.append(clear)

        popover.set_child(box)
        return popover

    def _build_color_popover(self):
        popover = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.set_margin_top(6)
        box.set_margin_bottom(6)
        box.set_margin_start(6)
        box.set_margin_end(6)

        specs = [
            ('fg-red', 'swatch-red', _('Red text')),
            ('fg-blue', 'swatch-blue-fg', _('Blue text')),
            ('fg-green', 'swatch-green-fg', _('Green text')),
            ('fg-muted', 'swatch-muted', _('Muted text')),
        ]
        for tag_name, css_cls, tip in specs:
            btn = Gtk.Button(tooltip_text=tip, focus_on_click=False)
            btn.add_css_class('swatch-btn')
            dot = Gtk.Box()
            dot.add_css_class('swatch-dot')
            dot.add_css_class(css_cls)
            btn.set_child(dot)
            btn.connect('clicked', self._on_exclusive_tag_chosen, popover, tag_name, COLOR_TAGS)
            box.append(btn)

        clear = Gtk.Button(
            icon_name='edit-clear-symbolic',
            tooltip_text=_('Default color'),
            focus_on_click=False,
        )
        clear.add_css_class('flat')
        clear.connect('clicked', self._on_exclusive_tag_chosen, popover, None, COLOR_TAGS)
        box.append(clear)

        popover.set_child(box)
        return popover

    def _on_exclusive_tag_chosen(self, button, popover, chosen_tag, group_tags):
        popover.popdown()
        if chosen_tag is None:
            for name in group_tags:
                self.emit('format-toggled', name, False)
        else:
            for name in group_tags:
                if name != chosen_tag:
                    self.emit('format-toggled', name, False)
            self.emit('format-toggled', chosen_tag, True)

    def _on_toggled(self, button, format_name):
        if not self._updating:
            self.emit('format-toggled', format_name, button.get_active())

    def _on_block_toggled(self, button, block_type):
        if not self._updating:
            self.emit('block-style-requested', block_type)

    def update_state(self, active_formats):
        """Update toggle button states based on cursor position or pending style."""
        self._updating = True
        try:
            for name, btn in self._buttons.items():
                btn.set_active(name in active_formats)
            for btype, btn in self._block_buttons.items():
                btn.set_active(btype in active_formats)

            hl_active = any(tag in active_formats for tag in HIGHLIGHT_TAGS)
            if hl_active:
                self._hl_btn.add_css_class('formatting-active')
            else:
                self._hl_btn.remove_css_class('formatting-active')

            fg_active = any(tag in active_formats for tag in COLOR_TAGS)
            if fg_active:
                self._fg_btn.add_css_class('formatting-active')
            else:
                self._fg_btn.remove_css_class('formatting-active')
        finally:
            self._updating = False
