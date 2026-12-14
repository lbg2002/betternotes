# SPDX-License-Identifier: GPL-3.0-or-later
"""Publish compact note and plan activities to LiquidShell."""

import json
import time
from uuid import uuid4

from betternotes.plan import parse_items, plan_stats

ISLAND_BUS_NAME = 'io.github.lbg2002.LiquidShell'
ISLAND_OBJECT_PATH = '/io/github/lbg2002/LiquidShell/Island'
ISLAND_INTERFACE = 'io.github.lbg2002.LiquidShell.Island'
APP_ID_PREFIX = 'pinplan:note:'
FOCUS_APP_ID_PREFIX = 'pinplan:focus:'
_DUE_APP_ID_PREFIX = 'pinplan:due:'
COLOR_ACCENT_HEX = {
    'yellow': '#F5C842',
    'blue': '#63B3FF',
    'green': '#5CD68A',
    'pink': '#F48FB1',
    'orange': '#FFB266',
    'purple': '#C99BFF',
    'red': '#FF7E82',
    'teal': '#5DD6C8',
}

DBUS_NAME = 'org.freedesktop.DBus'
DBUS_PATH = '/org/freedesktop/DBus'


def island_app_id(note_id: str) -> str:
    return APP_ID_PREFIX + note_id


def note_id_from_app_id(app_id: str) -> str | None:
    if isinstance(app_id, str) and app_id.startswith(APP_ID_PREFIX):
        return app_id[len(APP_ID_PREFIX):] or None
    return None


def focus_app_id(note_id: str) -> str:
    return FOCUS_APP_ID_PREFIX + note_id


def focus_note_id_from_app_id(app_id: str) -> str | None:
    if isinstance(app_id, str) and app_id.startswith(FOCUS_APP_ID_PREFIX):
        return app_id[len(FOCUS_APP_ID_PREFIX):] or None
    return None


def _truncate(text, limit):
    if len(text) <= limit:
        return text
    return text[:limit - 1].rstrip() + '…'


def build_island_payload(note, plan_items=None, translate=None) -> dict:
    if translate is None:
        from betternotes.i18n import _ as translate

    actions = [{'id': 'expand', 'label': translate('Expand')}]
    payload = {
        'desktopEntry': 'com.github.paperhead.BetterNotes',
        'title': note.title or translate('Untitled Note'),
        'accentHex': COLOR_ACCENT_HEX.get(note.color, COLOR_ACCENT_HEX['yellow']),
        'priority': 78,
        'directActivation': True,
        'updatedAtMs': int(time.time() * 1000),
        'kind': 'status',
        'actions': actions,
    }
    if note.kind == 'plan':
        if plan_items is None:
            plan_items = parse_items(note.content)
        stats = plan_stats(plan_items)
        done, total, next_task = stats['done'], stats['total'], stats['next_task']
        subtitle = translate('Completed {done}/{total}').format(done=done, total=total)
        if next_task:
            subtitle += f' · {next_task}'
        body = ''
        if total:
            payload['kind'] = 'progress'
            payload['progress'] = done / total
            if done < total:
                unfinished = [item['text'] for item in plan_items if not item['done']]
                body = '\n'.join(f'○ {task}' for task in unfinished[:3])
                actions.append({'id': 'complete_next', 'label': translate('Complete next')})
            else:
                body = translate('All tasks completed')
        payload.update(
            subtitle=subtitle,
            body=body,
            replyPlaceholder=translate('Quick add task…'),
            iconName='view-list-symbolic',
            sourceLabel=translate('PinPlan · Plan'),
        )
    else:
        lines = [line.strip() for line in note.preview_text.splitlines() if line.strip()]
        payload.update(
            subtitle=_truncate(lines[0], 60) if lines else translate('Sticky note'),
            body=_truncate('\n'.join(lines[:3]), 160),
            replyPlaceholder=translate('Quick append line…'),
            iconName='document-edit-symbolic',
            sourceLabel=translate('PinPlan · Note'),
        )
    actions.append({'id': 'home', 'label': translate('Dashboard')})
    return payload


def build_focus_payload(note, item_text: str, duration_ms: int, end_ms: int,
                        translate=None) -> dict:
    if translate is None:
        from betternotes.i18n import _ as translate

    return {
        'kind': 'timer',
        'desktopEntry': 'com.github.paperhead.BetterNotes',
        'title': item_text or note.title or translate('Focus session'),
        'subtitle': f"{translate('Focusing')} · {note.title or translate('Untitled Note')}",
        'body': translate('Pomodoro countdown in progress'),
        'iconName': 'alarm-symbolic',
        'accentHex': COLOR_ACCENT_HEX.get(note.color, '#F5C842'),
        'sourceLabel': translate('PinPlan · Focus'),
        'durationMs': int(duration_ms),
        'countdownEndMs': int(end_ms),
        'playing': True,
        'priority': 90,
        'updatedAtMs': int(time.time() * 1000),
        'actions': [
            {'id': 'finish_focus', 'label': translate('Done')},
            {'id': 'expand', 'label': translate('Expand')},
            {'id': 'cancel_focus', 'label': translate('Stop')},
        ],
    }


def build_due_alert_payload(note, item_text: str, due: str, translate=None) -> dict:
    if translate is None:
        from betternotes.i18n import _ as translate

    return {
        'kind': 'alert',
        'desktopEntry': 'com.github.paperhead.BetterNotes',
        'title': note.title or translate('Plan due'),
        'subtitle': due,
        'body': item_text,
        'iconName': 'alarm-symbolic',
        'accentHex': COLOR_ACCENT_HEX.get(note.color, '#F5C842'),
        'sourceLabel': translate('PinPlan · Plan'),
        'priority': 88,
        'ttlMs': 12000,
        'updatedAtMs': int(time.time() * 1000),
        'actions': [
            {'id': 'expand', 'label': translate('Expand')},
            {'id': 'complete_next', 'label': translate('Complete next')},
        ],
    }


class IslandBridge:
    def __init__(self, on_expand=None, on_complete_next=None, on_open_home=None,
                 on_reply=None, on_dismissed=None, on_service_lost=None,
                 on_finish_focus=None, on_cancel_focus=None, on_direct_expand=None):
        self._note_actions = {'expand': on_expand, 'complete_next': on_complete_next}
        self._focus_actions = {
            'expand': on_expand, 'finish_focus': on_finish_focus, 'cancel_focus': on_cancel_focus,
        }
        self._on_cancel_focus = on_cancel_focus
        self._on_direct_expand = on_direct_expand
        self._on_open_home = on_open_home
        self._on_reply = on_reply
        self._on_dismissed = on_dismissed
        self._on_service_lost = on_service_lost
        self._connection = None
        self._subscriptions = []
        self._docked_ids = set()
        self._clearing_ids = set()
        self._focus_ids = set()
        self._clearing_focus_ids = set()
        self._closed = False

    def _get_connection(self):
        if self._closed:
            return None
        if self._connection is not None:
            return self._connection
        try:
            from gi.repository import Gio

            self._connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            flags = Gio.DBusSignalFlags.NONE
            for signal in ('ActionInvoked', 'DirectActivate', 'ActivityDismissed', 'ReplySubmitted'):
                self._subscriptions.append(self._connection.signal_subscribe(
                    ISLAND_BUS_NAME, ISLAND_INTERFACE, signal, ISLAND_OBJECT_PATH,
                    None, flags, self._on_signal,
                ))
            self._subscriptions.append(self._connection.signal_subscribe(
                DBUS_NAME, DBUS_NAME, 'NameOwnerChanged', DBUS_PATH,
                ISLAND_BUS_NAME, flags, self._on_signal,
            ))
        except Exception:
            self._unsubscribe()
        return self._connection

    def _unsubscribe(self):
        if self._connection is not None:
            for subscription in self._subscriptions:
                self._connection.signal_unsubscribe(subscription)
        self._subscriptions.clear()
        self._connection = None

    def _call(self, bus_name, path, interface, method, signature, args, timeout):
        connection = self._get_connection()
        if connection is None:
            return False
        try:
            from gi.repository import Gio, GLib

            result = connection.call_sync(
                bus_name, path, interface, method, GLib.Variant(signature, args),
                GLib.VariantType.new('(b)'), Gio.DBusCallFlags.NONE, timeout, None,
            )
            return bool(result.unpack()[0])
        except Exception:
            return False

    def is_available(self) -> bool:
        return self._call(DBUS_NAME, DBUS_PATH, DBUS_NAME, 'NameHasOwner',
                          '(s)', (ISLAND_BUS_NAME,), 500)

    def _upsert_note(self, note, plan_items):
        return self._upsert_activity(island_app_id(note.id), build_island_payload(note, plan_items))

    def _upsert_activity(self, app_id, payload):
        payload = json.dumps(payload, ensure_ascii=False)
        return self._call(ISLAND_BUS_NAME, ISLAND_OBJECT_PATH, ISLAND_INTERFACE,
                          'UpsertActivity', '(ss)', (app_id, payload), 1000)

    def dock_note(self, note, plan_items=None) -> bool:
        if self.is_available() and self._upsert_note(note, plan_items):
            self._docked_ids.add(note.id)
            return True
        return False

    def update_note(self, note, plan_items=None) -> bool:
        return (self.is_docked(note.id) and self.is_available()
                and self._upsert_note(note, plan_items))

    def undock_note(self, note_id: str) -> bool:
        self._docked_ids.discard(note_id)
        self._clearing_ids.add(note_id)
        try:
            return self._call(ISLAND_BUS_NAME, ISLAND_OBJECT_PATH, ISLAND_INTERFACE,
                              'ClearActivity', '(s)', (island_app_id(note_id),), 1000)
        finally:
            self._clearing_ids.discard(note_id)

    def undock_all(self):
        for note_id in self.docked_ids():
            self.undock_note(note_id)

    def is_docked(self, note_id: str) -> bool:
        return note_id in self._docked_ids

    def docked_ids(self) -> set[str]:
        return self._docked_ids.copy()

    def start_focus(self, note, item_text: str, duration_ms: int, end_ms: int) -> bool:
        payload = build_focus_payload(note, item_text, duration_ms, end_ms)
        if self.is_available() and self._upsert_activity(focus_app_id(note.id), payload):
            self._focus_ids.add(note.id)
            return True
        return False

    def stop_focus(self, note_id: str) -> bool:
        self._focus_ids.discard(note_id)
        self._clearing_focus_ids.add(note_id)
        try:
            return self._call(ISLAND_BUS_NAME, ISLAND_OBJECT_PATH, ISLAND_INTERFACE,
                              'ClearActivity', '(s)', (focus_app_id(note_id),), 1000)
        finally:
            self._clearing_focus_ids.discard(note_id)

    def is_focusing(self, note_id: str) -> bool:
        return note_id in self._focus_ids

    def send_due_alert(self, note, item_text: str, due: str) -> bool:
        return self.is_available() and self._upsert_activity(
            f'{_DUE_APP_ID_PREFIX}{note.id}:{uuid4().hex}', build_due_alert_payload(note, item_text, due),
        )

    def close(self):
        if self._closed:
            return
        try:
            for note_id in self._focus_ids.copy():
                self.stop_focus(note_id)
            self.undock_all()
        finally:
            self._closed = True
            self._unsubscribe()

    def _on_signal(self, connection, sender, path, interface, signal, parameters):
        if self._closed:
            return
        args = parameters.unpack()
        if signal == 'NameOwnerChanged':
            name, _old_owner, new_owner = args
            if name == ISLAND_BUS_NAME and not new_owner:
                ids = list(self._docked_ids)
                self._docked_ids.clear()
                self._focus_ids.clear()
                if ids and self._on_service_lost:
                    self._on_service_lost(ids)
            return

        app_id, value = args
        if signal == 'DirectActivate':
            note_id = note_id_from_app_id(app_id)
            if note_id and value == 'expand' and self.is_docked(note_id):
                callback = self._on_direct_expand or self._note_actions.get('expand')
                if callback:
                    callback(note_id)
            return
        if note_id := focus_note_id_from_app_id(app_id):
            if signal == 'ActionInvoked':
                if callback := self._focus_actions.get(value):
                    callback(note_id)
            elif (signal == 'ActivityDismissed' and value == 'user'
                  and note_id in self._focus_ids and note_id not in self._clearing_focus_ids):
                self._focus_ids.remove(note_id)
                if self._on_cancel_focus:
                    self._on_cancel_focus(note_id)
            return
        if isinstance(app_id, str) and app_id.startswith(_DUE_APP_ID_PREFIX):
            note_id, _, _alert_id = app_id[len(_DUE_APP_ID_PREFIX):].rpartition(':')
            if note_id and signal == 'ActionInvoked' and (callback := self._note_actions.get(value)):
                callback(note_id)
            return
        note_id = note_id_from_app_id(app_id)
        if note_id is None:
            return
        if signal == 'ActionInvoked':
            if value == 'home' and self._on_open_home:
                self._on_open_home()
            elif callback := self._note_actions.get(value):
                callback(note_id)
        elif signal == 'ActivityDismissed':
            if value == 'user' and self.is_docked(note_id) and note_id not in self._clearing_ids:
                self._docked_ids.remove(note_id)
                if self._on_dismissed:
                    self._on_dismissed(note_id)
        elif signal == 'ReplySubmitted':
            if self._on_reply and isinstance(value, str) and value.strip():
                self._on_reply(note_id, value.strip())
