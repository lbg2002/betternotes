# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only per-window GTK D-Bus action for the PinPlan GNOME companion."""
from gi.repository import Gio, GLib

BRIDGE_NAME = 'io.github.lbg2002.PinPlanDesktop'
ACTION = 'pinplan-desktop'
POLICY_KEY = 'desktop-window-policies'


def load_policy(settings, note_id):
    if settings is None or not settings.props.settings_schema.has_key(POLICY_KEY):
        return True, False
    return tuple(settings.get_value(POLICY_KEY).unpack().get(note_id, (True, False)))


def save_policy(settings, note_id, above, sticky):
    if settings is None or not settings.props.settings_schema.has_key(POLICY_KEY):
        return
    policies = settings.get_value(POLICY_KEY).unpack()
    if tuple(policies.get(note_id, (True, False))) == (above, sticky):
        return
    policies[note_id] = (above, sticky)
    settings.set_value(POLICY_KEY, GLib.Variant('a{s(bb)}', policies))


def install_action(window, note_id, role, above, sticky):
    action = Gio.SimpleAction.new_stateful(
        ACTION, None, GLib.Variant('(ssbb)', (note_id, role, above, sticky)))
    # External D-Bus clients may inspect but cannot change window policy.
    action.connect('change-state', lambda *_: None)
    action.connect('activate', lambda *_: None)
    window.add_action(action)
    return action


def update_action(action, note_id, role, above, sticky):
    action.set_state(GLib.Variant('(ssbb)', (note_id, role, above, sticky)))
