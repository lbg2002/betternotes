# SPDX-License-Identifier: GPL-3.0-or-later
import unittest
from gi.repository import Gio
from betternotes.desktop_policy import load_policy


class DesktopPolicyTests(unittest.TestCase):
    def test_missing_schema_defaults(self):
        self.assertEqual(load_policy(None, 'note'), (True, False))

    def test_defaults_without_policy_key(self):
        # Missing schema must not break editing on older installs.
        settings = Gio.Settings.new('org.gnome.desktop.interface') if (
            Gio.SettingsSchemaSource.get_default().lookup('org.gnome.desktop.interface', True)
        ) else None
        self.assertEqual(load_policy(settings, 'note'), (True, False))
