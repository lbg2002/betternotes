# SPDX-License-Identifier: GPL-3.0-or-later
"""JSON checklist persistence. No new runtime dependencies or database table."""
import json
import re
from datetime import date
from uuid import uuid4


PRIORITY_LEVELS = ('normal', 'medium', 'high')


def valid_priority(value) -> str:
    return value if value in PRIORITY_LEVELS else 'normal'


def new_item(text='', done=False, due='', priority='normal'):
    return {
        'id': str(uuid4()), 'text': text, 'done': bool(done), 'due': due,
        'priority': valid_priority(priority),
    }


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
            'priority': valid_priority(raw.get('priority', 'normal')),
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


def cycle_priority(priority: str) -> str:
    index = PRIORITY_LEVELS.index(valid_priority(priority))
    return PRIORITY_LEVELS[(index + 1) % len(PRIORITY_LEVELS)]


def sort_plan_items(items) -> list:
    def sort_key(item):
        if item['done']:
            return (True, 0, False, '')
        priority = PRIORITY_LEVELS.index(valid_priority(item.get('priority')))
        due = item.get('due') or ''
        return (False, -priority, not due, due)

    return sorted(items, key=sort_key)


def plan_to_markdown(title: str, items: list) -> str:
    lines = []
    labels = {'high': ' [高]', 'medium': ' [中]'}
    for item in items:
        checkbox = '- [x] ' if item['done'] else '- [ ] '
        priority = labels.get(valid_priority(item.get('priority')), '')
        due = f" 📅 {item['due']}" if item.get('due') else ''
        lines.append(checkbox + item['text'] + priority + due)
    return f'# {title}\n\n' + '\n'.join(lines)


_LIST_PREFIX = re.compile(r'^(?:[-*+•]|\d+[.)])\s+')
_CHECKBOX_PREFIX = re.compile(r'^\[([ xX])\](?:\s+|$)')


def text_to_plan_items(text: str) -> list:
    items = []
    for line in text.splitlines():
        line = _LIST_PREFIX.sub('', line.strip(), count=1)
        checkbox = _CHECKBOX_PREFIX.match(line)
        if checkbox:
            line = line[checkbox.end():]
        if line:
            items.append(new_item(line, done=bool(checkbox and checkbox[1].lower() == 'x')))
    return items


def plan_items_to_lines(items: list) -> list[str]:
    return [
        ('[x] ' if item['done'] else '• ') + item['text']
        + (f" ({item['due']})" if item.get('due') else '')
        for item in items
    ]
