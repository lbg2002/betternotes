# SPDX-License-Identifier: GPL-3.0-or-later

from threading import Thread

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from betternotes.colors import COLOR_NAMES
from betternotes.constants import APP_ID
from betternotes.i18n import _
from betternotes.font_settings import sanitize_family
from betternotes import updates


class PreferencesWindow(Adw.PreferencesDialog):

    def __init__(self, version='dev', **kwargs):
        super().__init__(**kwargs)
        self.set_title(_('Preferences'))

        self._version = version
        self._settings = None
        self._resetting_font = False
        schema_source = Gio.SettingsSchemaSource.get_default()
        if schema_source and schema_source.lookup(APP_ID, True):
            self._settings = Gio.Settings.new(APP_ID)

        self._build_ui()
        self._build_about_page()

    def _build_about_page(self):
        page = Adw.PreferencesPage(title=_('About'), icon_name='help-about-symbolic')
        group = Adw.PreferencesGroup(title='PinPlan · 轻笺')
        group.add(Adw.ActionRow(title=_('Current version'), subtitle=self._version))

        self._update_row = Adw.ActionRow(title=_('Updates'))
        self._check_button = Gtk.Button(label=_('Check for updates'), valign=Gtk.Align.CENTER)
        self._check_button.set_sensitive(self._version != 'dev')
        self._check_button.connect('clicked', self._check_updates)
        self._update_row.add_suffix(self._check_button)
        group.add(self._update_row)
        page.add(group)
        self.add(page)

    def _run_update_task(self, operation, complete, error_message):
        def worker():
            try:
                result = operation()
            except Exception as error:
                GLib.idle_add(self._update_failed, error_message, str(error))
            else:
                GLib.idle_add(complete, result)

        Thread(target=worker, daemon=True).start()

    def _check_updates(self, button):
        self._check_button.set_sensitive(False)
        self._update_row.set_tooltip_text(None)
        self._update_row.set_subtitle(_('Checking GitHub for updates…'))
        self._run_update_task(self._find_update, self._show_update,
                              _('Could not check for updates'))

    def _find_update(self):
        release = updates.check_for_update(self._version)
        return release, release is not None and updates.can_install_update()

    def _show_update(self, result):
        release, can_install = result
        self._check_button.set_sensitive(True)
        if release is None:
            self._update_row.set_subtitle(_('You are up to date.'))
            return
        title = _('Version %s is available.') % release.version
        self._update_row.set_subtitle(title)
        if not self.get_root():
            return
        dialog = Adw.AlertDialog(heading=title, body=f'{self._version} → {release.version}')
        notes = Gtk.Label(label=release.notes or _('No release notes provided.'),
                          wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                          selectable=True, xalign=0, max_width_chars=48)
        scroll = Gtk.ScrolledWindow(child=notes, propagate_natural_height=True,
                                    max_content_height=260,
                                    hscrollbar_policy=Gtk.PolicyType.NEVER)
        dialog.set_extra_child(scroll)
        dialog.add_response('later', _('Later'))
        dialog.set_close_response('later')
        if can_install:
            dialog.add_response('install', _('Update now'))
            dialog.set_response_appearance('install', Adw.ResponseAppearance.SUGGESTED)
        else:
            dialog.set_body(_('Use your software manager to update this installation.'))
            dialog.add_response('details', _('GitHub Releases'))

        def respond(widget, response):
            if response == 'install' and can_install:
                self._install_update(release)
            elif response == 'details':
                Gtk.UriLauncher(uri=updates.REPOSITORY + '/releases').launch(self.get_root(), None, None)

        dialog.connect('response', respond)
        dialog.present(self)

    def _install_update(self, release):
        self._check_button.set_sensitive(False)
        self._update_row.set_subtitle(_('Downloading and installing…'))
        self._run_update_task(lambda: updates.install_update(release), self._update_installed,
                              _('Could not install the update'))

    def _update_installed(self, installed):
        if installed:
            self._update_row.set_subtitle(_('Update installed. Quit and reopen PinPlan.'))
        else:
            self._update_row.set_subtitle(_('Installation canceled.'))
            self._check_button.set_sensitive(True)

    def _update_failed(self, message, detail):
        self._update_row.set_subtitle(message)
        self._update_row.set_tooltip_text(detail)
        self._check_button.set_sensitive(True)

    def _build_ui(self):
        # General page
        page = Adw.PreferencesPage(title=_('General'), icon_name='preferences-system-symbolic')

        # General & Appearance group
        appearance_group = Adw.PreferencesGroup(title=_('General & Appearance'))

        # Default color
        color_row = Adw.ComboRow(title=_('Default Note Color'))
        color_list = Gtk.StringList()
        for name in COLOR_NAMES:
            color_list.append(_(name.capitalize()))
        color_row.set_model(color_list)

        if self._settings:
            current = self._settings.get_string('default-color')
            try:
                idx = COLOR_NAMES.index(current)
                color_row.set_selected(idx)
            except ValueError:
                pass
            color_row.connect('notify::selected', self._on_color_changed)

        appearance_group.add(color_row)

        language_row = Adw.ComboRow(title=_('Language'),
                                   subtitle=_('Restart to apply language changes'))
        languages = ['system', 'zh_CN', 'en']
        model = Gtk.StringList()
        for item in [_('Follow system'), _('Chinese (Simplified)'), 'English']:
            model.append(item)
        language_row.set_model(model)
        if self._settings:
            saved = self._settings.get_string('ui-language')
            language_row.set_selected(languages.index(saved) if saved in languages else 0)
            language_row.connect('notify::selected',
                lambda row, spec: self._settings.set_string('ui-language', languages[row.get_selected()]))
        appearance_group.add(language_row)
        page.add(appearance_group)

        # Collapse & Editing group
        ui_group = Adw.PreferencesGroup(title=_('Collapse & Editing'))

        shape_values = ('ball', 'pill', 'island')
        shape_row = Adw.ComboRow(
            title=_('Collapse style'),
            subtitle=self._collapse_shape_subtitle(
                self._settings.get_string('compact-shape') if self._settings else 'ball'
            ),
        )
        shapes = Gtk.StringList()
        shapes.append(_('Ball'))
        shapes.append(_('Rounded rectangle'))
        shapes.append(_('Dynamic Island'))
        shape_row.set_model(shapes)
        if self._settings:
            selected = self._settings.get_string('compact-shape')
            shape_row.set_selected(shape_values.index(selected) if selected in shape_values else 0)
            shape_row.connect('notify::selected', self._on_collapse_shape_changed, shape_values)
        self._shape_row = shape_row
        ui_group.add(shape_row)

        format_row = Adw.SwitchRow(title=_('Show formatting toolbar'),
                                   subtitle=_('Compact mode'))
        if self._settings:
            self._settings.bind('show-format-toolbar', format_row, 'active',
                                Gio.SettingsBindFlags.DEFAULT)
        ui_group.add(format_row)

        restore_row = Adw.SwitchRow(
            title=_('Restore open notes on startup'),
            subtitle=_('Automatically reopen notes and collapse states from last session'),
        )
        if self._settings and self._settings.props.settings_schema.has_key('restore-open-notes'):
            self._settings.bind('restore-open-notes', restore_row, 'active',
                                Gio.SettingsBindFlags.DEFAULT)
        ui_group.add(restore_row)

        opacity_row = Adw.SpinRow(
            title=_('Default note opacity'),
            subtitle=_('Percentage — applies to all sticky note and plan windows'),
        )
        opacity_row.set_adjustment(Gtk.Adjustment(
            lower=60, upper=100, step_increment=5, page_increment=10, value=100,
        ))
        if self._settings and self._settings.props.settings_schema.has_key('note-opacity'):
            opacity_row.set_value(self._settings.get_int('note-opacity'))
            self._settings.bind('note-opacity', opacity_row, 'value',
                                Gio.SettingsBindFlags.DEFAULT)
        ui_group.add(opacity_row)
        page.add(ui_group)

        # Trash group
        trash_group = Adw.PreferencesGroup(title=_('Trash'))

        retention_row = Adw.SpinRow(
            title=_('Auto-delete after (days)'),
            subtitle=_('Trashed notes are permanently deleted after this many days'),
        )
        adjustment = Gtk.Adjustment(
            lower=1, upper=365, step_increment=1, page_increment=7, value=30,
        )
        retention_row.set_adjustment(adjustment)

        if self._settings:
            retention_row.set_value(self._settings.get_int('trash-retention-days'))
            retention_row.connect('notify::value', self._on_retention_changed)

        trash_group.add(retention_row)
        page.add(trash_group)

        # Typography applies immediately to note bodies, plan items and cards.
        # Gtk.FontDialogButton is available since GTK 4.10 (Ubuntu 24.04+).
        font_group = Adw.PreferencesGroup(title=_('Typography'))
        font_group.set_description(_('Applies to notes, checklists and previews'))

        family_row = Adw.ActionRow(title=_('Font family'),
                                   subtitle=_('Choose an installed system font'))
        self._font_button = Gtk.FontDialogButton.new(Gtk.FontDialog())
        self._font_button.set_use_font(False)
        self._font_button.set_use_size(False)
        self._font_button.set_valign(Gtk.Align.CENTER)
        stored_family = (
            sanitize_family(self._settings.get_string('font-family'))
            if self._settings else ''
        )
        self._font_button.set_font_desc(
            Pango.FontDescription.from_string(stored_family or 'Sans')
        )
        family_row.add_suffix(self._font_button)
        family_row.set_activatable_widget(self._font_button)
        self._font_button.connect('notify::font-desc', self._on_font_changed)
        font_group.add(family_row)

        size_row = Adw.SpinRow(
            title=_('Font size'),
            subtitle=_('Pixels — affects note text and plan items'),
        )
        size_row.set_adjustment(Gtk.Adjustment(
            lower=10, upper=32, step_increment=1, page_increment=2, value=14
        ))
        size_row.set_value(self._settings.get_int('font-size') if self._settings else 14)
        size_row.connect('notify::value', self._on_font_size_changed)
        self._size_row = size_row
        font_group.add(size_row)

        reset_row = Adw.ActionRow(title=_('System font and default size'),
                                  subtitle=_('Restore default typography'))
        reset_button = Gtk.Button(label=_('Reset typography'))
        reset_button.add_css_class('flat')
        reset_button.set_valign(Gtk.Align.CENTER)
        reset_button.connect('clicked', self._on_reset_typography)
        reset_row.add_suffix(reset_button)
        reset_row.set_activatable_widget(reset_button)
        font_group.add(reset_row)

        preview = Gtk.Label(label=_('Font preview: 论文计划 ABC 123'),
                            wrap=True, xalign=0)
        preview.add_css_class('plan-font-preview')
        preview.set_margin_top(6)
        preview.set_margin_bottom(6)
        font_group.add(preview)
        page.add(font_group)
        self.add(page)

    def _collapse_shape_subtitle(self, shape_value: str) -> str:
        if shape_value == 'island':
            app = Gio.Application.get_default()
            bridge = getattr(app, 'island_bridge', None) if app else None
            if bridge is not None and bridge.is_available():
                return _('Liquid Shell Dynamic Island detected')
            return _('Dynamic Island not detected; falls back to rounded bar')
        return _('Used when a note is collapsed')

    def _on_collapse_shape_changed(self, row, pspec, shape_values):
        idx = row.get_selected()
        if not (0 <= idx < len(shape_values)):
            return
        value = shape_values[idx]
        if self._settings:
            self._settings.set_string('compact-shape', value)
        row.set_subtitle(self._collapse_shape_subtitle(value))

    def _on_color_changed(self, row, pspec):
        if self._settings:
            idx = row.get_selected()
            if 0 <= idx < len(COLOR_NAMES):
                self._settings.set_string('default-color', COLOR_NAMES[idx])

    def _on_retention_changed(self, row, pspec):
        if self._settings:
            self._settings.set_int('trash-retention-days', int(row.get_value()))

    def _on_font_changed(self, picker, spec):
        if self._settings and not self._resetting_font:
            desc = picker.get_font_desc()
            if desc:
                family = sanitize_family(desc.get_family() or '')
                self._settings.set_string('font-family', family)

    def _on_font_size_changed(self, row, spec):
        if self._settings:
            self._settings.set_int('font-size', int(row.get_value()))

    def _on_reset_typography(self, button):
        if not self._settings:
            return
        self._resetting_font = True
        try:
            self._settings.reset('font-family')
            self._settings.reset('font-size')
            # Avoid writing "Sans" over the truly empty system-default setting.
            self._font_button.set_font_desc(Pango.FontDescription.from_string('Sans'))
            self._size_row.set_value(14)
        finally:
            self._resetting_font = False
