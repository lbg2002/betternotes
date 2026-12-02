# SPDX-License-Identifier: GPL-3.0-or-later
"""
Rich text serialization between GtkTextBuffer and JSON.

JSON format:
{
  "blocks": [
    {
      "type": "paragraph",
      "runs": [
        {"text": "hello ", "tags": []},
        {"text": "world", "tags": ["bold", "italic"]}
      ]
    }
  ]
}

"""

import json
import re


INLINE_TAG_NAMES = {'bold', 'italic', 'underline', 'strikethrough', 'code'}
HIGHLIGHT_TAGS = {'hl-yellow', 'hl-green', 'hl-pink', 'hl-blue'}
COLOR_TAGS = {'fg-red', 'fg-blue', 'fg-green', 'fg-muted'}
TAG_NAMES = INLINE_TAG_NAMES | HIGHLIGHT_TAGS | COLOR_TAGS
_BLOCK_TAGS = ('h1', 'h2', 'quote', 'bullet', 'ordered')
BLOCK_TYPES = {'paragraph', *_BLOCK_TAGS}

_THEME_COLORS = {
    'code': {'background': ('#e2e8f0', '#334155'), 'foreground': ('#0f172a', '#f1f5f9')},
    'hl-yellow': {'background': ('#fef08a', '#713f12')},
    'hl-green': {'background': ('#bbf7d0', '#14532d')},
    'hl-pink': {'background': ('#fbcfe8', '#831843')},
    'hl-blue': {'background': ('#bfdbfe', '#1e3a8a')},
    'fg-red': {'foreground': ('#dc2626', '#f87171')},
    'fg-blue': {'foreground': ('#2563eb', '#60a5fa')},
    'fg-green': {'foreground': ('#16a34a', '#4ade80')},
    'fg-muted': {'foreground': ('#64748b', '#94a3b8')},
    'quote': {'foreground': ('#475569', '#94a3b8')},
}


def serialize_buffer(text_buffer) -> str:
    """Serialize a GtkTextBuffer to JSON string."""
    blocks = []
    start = text_buffer.get_start_iter()
    end = text_buffer.get_end_iter()

    if start.equal(end):
        return json.dumps({'blocks': []})

    full_text = text_buffer.get_text(start, end, True)
    lines = full_text.split('\n')

    line_start = text_buffer.get_start_iter()

    for line_idx, line_text in enumerate(lines):
        line_end = line_start.copy()
        line_end.forward_chars(len(line_text))

        runs = _extract_runs(text_buffer, line_start, line_end)

        block_type = 'paragraph'
        for name in _BLOCK_TAGS:
            tag = text_buffer.get_tag_table().lookup(name)
            if tag and line_start.has_tag(tag):
                block_type = name
                break

        blocks.append({'type': block_type, 'runs': runs})

        # Move past the newline
        if line_idx < len(lines) - 1:
            line_start = line_end.copy()
            line_start.forward_char()
        else:
            line_start = line_end

    return json.dumps({'blocks': blocks})


def _extract_runs(text_buffer, start, end):
    """Extract formatted text runs from a range in the buffer."""
    runs = []
    if start.equal(end):
        return [{'text': '', 'tags': []}]

    it = start.copy()
    while it.compare(end) < 0:
        # Get active tags at this position
        active_tags = _get_tag_names(it)

        # Find how far this tag combination extends
        run_end = it.copy()
        while run_end.compare(end) < 0:
            if not run_end.forward_to_tag_toggle(None):
                run_end = end.copy()
                break
            if run_end.compare(end) >= 0:
                run_end = end.copy()
                break
            # Check if tags actually changed
            if _get_tag_names(run_end) != active_tags:
                break

        text = text_buffer.get_text(it, run_end, True)
        if text:
            runs.append({'text': text, 'tags': sorted(active_tags)})

        it = run_end.copy()

    if not runs:
        runs = [{'text': '', 'tags': []}]

    return runs


def _get_tag_names(text_iter):
    """Get recognized formatting tag names at a text iterator position."""
    tags = text_iter.get_tags()
    names = set()
    for tag in tags:
        name = tag.get_property('name')
        if name in TAG_NAMES:
            names.add(name)
    return names


def deserialize_to_buffer(text_buffer, json_str, dark=False):
    """Deserialize JSON string into a GtkTextBuffer, applying formatting tags."""
    text_buffer.set_text('')
    _ensure_tags(text_buffer, dark=dark)
    update_tag_theme(text_buffer, dark=dark)

    if not json_str:
        return

    blocks = _serialized_blocks(json_str)
    if blocks is None:
        text_buffer.set_text(json_str)
        return

    for block_idx, block in enumerate(blocks):
        block_start_offset = text_buffer.get_end_iter().get_offset()
        block_type = block.get('type', 'paragraph')

        for run in block.get('runs', []):
            text = run.get('text', '')
            if not text:
                continue

            start_offset = text_buffer.get_end_iter().get_offset()
            text_buffer.insert(text_buffer.get_end_iter(), text)

            # Apply formatting tags
            run_start = text_buffer.get_iter_at_offset(start_offset)
            run_end = text_buffer.get_end_iter()
            for tag_name in run.get('tags', []):
                if tag_name in TAG_NAMES:
                    tag = text_buffer.get_tag_table().lookup(tag_name)
                    if tag:
                        text_buffer.apply_tag(tag, run_start, run_end)

        line_end_offset = text_buffer.get_char_count()
        if block_idx < len(blocks) - 1:
            text_buffer.insert(text_buffer.get_end_iter(), '\n')
            if block_start_offset == line_end_offset:
                line_end_offset += 1
        if block_type in _BLOCK_TAGS:
            text_buffer.apply_tag_by_name(
                block_type, text_buffer.get_iter_at_offset(block_start_offset),
                text_buffer.get_iter_at_offset(line_end_offset),
            )


def _ensure_tags(text_buffer, dark=False):
    """Ensure all formatting tags exist in the buffer's tag table."""
    from gi.repository import Pango

    table = text_buffer.get_tag_table()
    tag_props = {
        'bold': {'weight': 700},
        'italic': {'style': Pango.Style.ITALIC},
        'underline': {'underline': Pango.Underline.SINGLE},
        'strikethrough': {'strikethrough': True},
        'code': {'family': 'monospace'},
        'bullet': {},
        'ordered': {},
        'h1': {'weight': 700, 'scale': 1.45},
        'h2': {'weight': 700, 'scale': 1.22},
        'quote': {'style': Pango.Style.ITALIC, 'left_margin': 20},
        'find-match': {'background': '#fde047', 'foreground': '#111827'},
        'find-current': {'background': '#f97316', 'foreground': '#ffffff'},
    }
    for name, colors in _THEME_COLORS.items():
        tag_props.setdefault(name, {}).update(
            (prop, values[bool(dark)]) for prop, values in colors.items()
        )
    for name, props in tag_props.items():
        if table.lookup(name) is None:
            text_buffer.create_tag(name, **props)


def update_tag_theme(text_buffer, dark=False):
    table = text_buffer.get_tag_table()
    for name, colors in _THEME_COLORS.items():
        tag = table.lookup(name)
        if tag is not None:
            for prop, values in colors.items():
                tag.set_property(prop, values[bool(dark)])


def _serialized_blocks(content):
    try:
        data = json.loads(content)
    except (ValueError, TypeError):
        return None
    blocks = data.get('blocks') if isinstance(data, dict) else None
    return blocks if isinstance(blocks, list) else None


def get_plain_text(json_str) -> str:
    """Extract plain text from rich-text JSON (for search indexing)."""
    if not json_str:
        return ''
    blocks = _serialized_blocks(json_str)
    if blocks is None:
        return json_str
    return '\n'.join(''.join(run.get('text', '') for run in block.get('runs', []))
                     for block in blocks)


def serialized_to_markdown(json_str: str) -> str:
    blocks = _serialized_blocks(json_str)
    if blocks is None:
        return json_str or ''

    prefixes = {'h1': '# ', 'h2': '## ', 'quote': '> ', 'bullet': '- '}
    lines = []
    ordered = 0
    for block in blocks:
        kind = block.get('type')
        ordered = ordered + 1 if kind == 'ordered' else 0
        prefix = f'{ordered}. ' if ordered else prefixes.get(kind, '')
        runs = []
        for run in block.get('runs', []):
            text = run.get('text', '')
            if not text:
                continue
            tags = run.get('tags', [])
            if 'code' in tags:
                ticks = re.findall(r'`+', text)
                fence = '`' * (1 + max(map(len, ticks), default=0))
                if text.startswith(('`', ' ')) or text.endswith(('`', ' ')):
                    text = f' {text} '
                text = f'{fence}{text}{fence}'
            for name, marker in (('italic', '*'), ('bold', '**'), ('strikethrough', '~~')):
                if name in tags:
                    # Markdown emphasis markers must sit inside edge whitespace.
                    core = text.strip()
                    if core:
                        start = len(text) - len(text.lstrip())
                        end = start + len(core)
                        text = f'{text[:start]}{marker}{core}{marker}{text[end:]}'
            runs.append(text)
        lines.append(prefix + ''.join(runs))
    return '\n'.join(lines)


def _paragraph(text):
    return {'type': 'paragraph', 'runs': [{'text': text, 'tags': []}]}


def plain_lines_to_serialized(lines: list[str]) -> str:
    return json.dumps({'blocks': [_paragraph(text) for text in lines]}, ensure_ascii=False)


# Han, kana, Hangul, and Bopomofo are counted one character at a time.
_CJK = re.compile(
    r'[々〆〇\u3041-\u3096\u309d-\u309f\u30a1-\u30fa\u30fc-\u30ff'
    r'\u3105-\u312f\u3131-\u318e\u31a0-\u31bf\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff'
    r'\u1100-\u11ff\uac00-\ud7ff\uf900-\ufaff\U00020000-\U000323af]'
)


def count_text_stats(text: str) -> dict:
    cjk_count = len(_CJK.findall(text))
    other_tokens = _CJK.sub(' ', text).split()
    return {
        'chars': len(text.replace('\n', '')),
        'words': cjk_count + sum(any(char.isalnum() for char in token) for token in other_tokens),
        'lines': len(text.splitlines()),
    }


def append_plain_line_to_serialized(content: str, line: str) -> str:
    clean_line = line.strip()
    if not clean_line:
        return content

    try:
        data = json.loads(content)
    except (ValueError, TypeError):
        data = None
    if not isinstance(data, dict) or not isinstance(data.get('blocks'), list):
        data = {'blocks': [_paragraph(text) for text in content.split('\n')] if content else []}
    data['blocks'].append(_paragraph(clean_line))
    return json.dumps(data, ensure_ascii=False)
