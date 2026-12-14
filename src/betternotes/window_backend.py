# SPDX-License-Identifier: GPL-3.0-or-later
"""Choose a display backend before importing GTK."""
def configure_display_backend(env):
    # Native GNOME Wayland has no client-controlled always-on-top API.
    # Prefer XWayland when available, but respect explicit user overrides
    # and keep native Wayland as a fallback if XWayland cannot initialize.
    if (env.get('DISPLAY') and
            (env.get('WAYLAND_DISPLAY') or env.get('XDG_SESSION_TYPE') == 'wayland')):
        env.setdefault('GDK_BACKEND', 'x11,wayland')
