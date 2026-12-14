# SPDX-License-Identifier: GPL-3.0-or-later
import unittest
from betternotes.window_backend import configure_display_backend


class DisplayBackendTests(unittest.TestCase):
    def test_wayland_with_xwayland(self):
        env = {'DISPLAY': ':0', 'WAYLAND_DISPLAY': 'wayland-0'}
        configure_display_backend(env)
        self.assertEqual(env['GDK_BACKEND'], 'x11,wayland')

    def test_session_type_detection(self):
        env = {'DISPLAY': ':1', 'XDG_SESSION_TYPE': 'wayland'}
        configure_display_backend(env)
        self.assertEqual(env['GDK_BACKEND'], 'x11,wayland')

    def test_explicit_override(self):
        env = {'DISPLAY': ':0', 'WAYLAND_DISPLAY': 'wayland-0',
               'GDK_BACKEND': 'wayland'}
        configure_display_backend(env)
        self.assertEqual(env['GDK_BACKEND'], 'wayland')

    def test_other_sessions_unchanged(self):
        for env in ({}, {'DISPLAY': ':0'}, {'WAYLAND_DISPLAY': 'wayland-0'}):
            before = dict(env)
            configure_display_backend(env)
            self.assertEqual(env, before)
