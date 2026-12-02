# SPDX-License-Identifier: GPL-3.0-or-later
"""JSON checklist persistence. No new runtime dependencies or database table."""
import json
from datetime import date
from uuid import uuid4


def new_item(text='', done=False, due=''):
    return {'id': str(uuid4()), 'text': text, 'done': bool(done), 'due': due}


def valid_due(value):
    if not isinstance(value, str) or not value:
        return ''
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return ''


def parse_items(content):
    if not content:
        return []
    try:
        payload = json.loads(content)
    except (ValueError, TypeError):
        return []
    if not isinstance(payload, dict) or not isinstance(payload.get('items'), list):
        return []
    result = []
    ids = set()
    for raw in payload['items']:
        if not isinstance(raw, dict):
            continue
        item_id = str(raw.get('id') or uuid4())
        if item_id in ids:
            item_id = str(uuid4())
        ids.add(item_id)
        result.append({
            'id': item_id,
            'text': str(raw.get('text', '')),
            'done': bool(raw.get('done', False)),
            'due': valid_due(raw.get('due', '')),
        })
    return result


def serialize_items(items):
    return json.dumps({'items': items}, ensure_ascii=False, separators=(',', ':'))


def preview_items(items):
    return '\n'.join(('[x] ' if i['done'] else '[ ] ') + i['text']
                     for i in items)


def plan_stats(items, today=None) -> dict:
    if today is None:
        today = date.today().isoformat()
    unfinished = [item for item in items if not item['done']]
    due_dates = [item['due'] for item in unfinished if item.get('due')]
    return {
        'done': len(items) - len(unfinished),
        'total': len(items),
        'overdue': sum(due < today for due in due_dates),
        'due_today': sum(due == today for due in due_dates),
        'next_task': unfinished[0]['text'] if unfinished else '',
    }


def complete_next_item(items) -> tuple[list, dict | None]:
    updated = [item.copy() for item in items]
    completed = next((item for item in updated if not item['done']), None)
    if completed is not None:
        completed['done'] = True
    return updated, completed


def append_quick_item(items, text, due='') -> tuple[list, dict | None]:
    updated = list(items)
    clean_text = text.strip()
    if not clean_text:
        return updated, None
    created = new_item(clean_text, done=False, due=valid_due(due))
    updated.append(created)
    return updated, created
