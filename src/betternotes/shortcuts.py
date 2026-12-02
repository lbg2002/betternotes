# SPDX-License-Identifier: GPL-3.0-or-later

import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk
from betternotes.i18n import _


class ShortcutsWindow(Gtk.ShortcutsWindow):

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

        section = Gtk.ShortcutsSection(visible=True, section_name='shortcuts')

        # General group
        general = Gtk.ShortcutsGroup(title=_('General'), visible=True)
        general.append(Gtk.ShortcutsShortcut(
            title=_('New note'),
            accelerator='<Control>n',
            visible=True,
        ))
        general.append(Gtk.ShortcutsShortcut(
            title=_('New plan'),
            accelerator='<Control><Shift>n',
            visible=True,
        ))
        general.append(Gtk.ShortcutsShortcut(
            title=_('Preferences'),
            accelerator='<Control>comma',
            visible=True,
        ))
        general.append(Gtk.ShortcutsShortcut(
            title=_('Keyboard Shortcuts'),
            accelerator='<Control>question',
            visible=True,
        ))
        general.append(Gtk.ShortcutsShortcut(
            title=_('Select All (in selection mode)'),
            accelerator='<Control>a',
            visible=True,
        ))
        general.append(Gtk.ShortcutsShortcut(
            title=_('Exit Selection Mode'),
            accelerator='Escape',
            visible=True,
        ))
        general.append(Gtk.ShortcutsShortcut(
            title=_('Quit'),
            accelerator='<Control>q',
            visible=True,
        ))
        section.append(general)

        # Formatting group
        formatting = Gtk.ShortcutsGroup(title=_('Text Formatting'), visible=True)
        formatting.append(Gtk.ShortcutsShortcut(
            title=_('Bold'),
            accelerator='<Control>b',
            visible=True,
        ))
        formatting.append(Gtk.ShortcutsShortcut(
            title=_('Italic'),
            accelerator='<Control>i',
            visible=True,
        ))
        formatting.append(Gtk.ShortcutsShortcut(
            title=_('Underline'),
            accelerator='<Control>u',
            visible=True,
        ))
        formatting.append(Gtk.ShortcutsShortcut(
            title=_('Strikethrough'),
            accelerator='<Control>d',
            visible=True,
        ))
        formatting.append(Gtk.ShortcutsShortcut(
            title=_('Inline code shortcut'),
            accelerator='<Control><Shift>c',
            visible=True,
        ))
        formatting.append(Gtk.ShortcutsShortcut(
            title=_('Yellow highlight shortcut'),
            accelerator='<Control><Shift>h',
            visible=True,
        ))
        formatting.append(Gtk.ShortcutsShortcut(
            title=_('Clear formatting'),
            accelerator='<Control>backslash',
            visible=True,
        ))
        section.append(formatting)

        # Checklist & Window group
        notes_group = Gtk.ShortcutsGroup(title=_('Checklist & Window'), visible=True)
        notes_group.append(Gtk.ShortcutsShortcut(
            title=_('Find in note'),
            accelerator='<Control>f',
            visible=True,
        ))
        notes_group.append(Gtk.ShortcutsShortcut(
            title=_('Toggle Markdown preview'),
            accelerator='<Control><Shift>m',
            visible=True,
        ))
        notes_group.append(Gtk.ShortcutsShortcut(
            title=_('Reorder checklist item'),
            accelerator='<Alt>Up <Alt>Down',
            visible=True,
        ))
        section.append(notes_group)

        self.add_section(section)
