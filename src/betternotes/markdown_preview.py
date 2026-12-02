# SPDX-License-Identifier: GPL-3.0-or-later
"""Tiny dependency-free Markdown preview for PinPlan sticky notes.

Source stays in the *existing* rich-text editor/JSON format. This module
only creates a read-only Gtk.TextBuffer view: no HTML engine, WebKit, CSS
downloads, external resources, or changes to persisted note content.

Supported: headings, emphasis, code, links (URL shown), blockquotes,
horizontal rules, bullet/numbered/task lists, fenced blocks, simple tables.
"""
import re

_INLINE = re.compile(
    r'\[([^\]\n]{1,160})\]\((https?://[^\s)\n]{1,500})\)'
    r'|\x60([^\x60\n]+)\x60'
    r'|\*\*(.+?)\*\*|__(.+?)__'
    r'|~~(.+?)~~'
    r'|(?<!\*)\*(?!\*)(.+?)\*(?!\*)'
    r'|(?<!_)_(?!_)(.+?)_(?!_)'
)
_HEAD = re.compile(r'^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$')
_BULLET = re.compile(r'^\s{0,8}[-+*]\s+(.*)$')
_ORDERED = re.compile(r'^\s{0,8}(\d{1,4})[.)]\s+(.*)$')
_QUOTE = re.compile(r'^\s{0,3}>\s?(.*)$')
_RULE = re.compile(r'^\s{0,3}(?:-{3,}|\*{3,}|_{3,})\s*$')
_TABLE_DIVIDER = re.compile(r'^\s*\|?\s*:?-{3,}:?(?:\s*\|\s*:?-{3,}:?)+\s*\|?\s*$')
_TASK = re.compile(r'^\[([ xX])\]\s+(.*)$')
_TASK_MARKER = re.compile(r'^\[([ xX])\](?=\s|$)')
_FENCE = re.compile(r'^\s{0,3}(?:\x60{3,}|~{3,})')


def _inline(text, style=()):
    """Yield (visible text, tag tuple). Never evaluate Markdown as markup."""
    pos = 0
    for match in _INLINE.finditer(text):
        if match.start() > pos:
            yield text[pos:match.start()], style
        groups = match.groups()
        if groups[0] is not None:
            # Links remain fully legible without clickable web content.
            yield groups[0], style + ('md-link',)
            yield ' (' + groups[1] + ')', style + ('md-muted',)
        elif groups[2] is not None:
            yield groups[2], style + ('md-code',)
        elif groups[3] is not None or groups[4] is not None:
            yield groups[3] if groups[3] is not None else groups[4], style + ('md-bold',)
        elif groups[5] is not None:
            yield groups[5], style + ('md-strike',)
        else:
            yield groups[6] if groups[6] is not None else groups[7], style + ('md-italic',)
        pos = match.end()
    if pos < len(text):
        yield text[pos:], style


def parse_markdown(source):
    """Return a flat stream of (visible text, tag tuple), easy to unit test."""
    return _parse_markdown(source)


def _parse_markdown(source, task_lines=None):
    if not source:
        return []
    output = []
    fenced = False
    lines = source.split('\n')
    for i, original in enumerate(lines):
        line = original
        style = ()
        prefix = ''
        if _FENCE.match(line):
            fenced = not fenced
            # Skip the language hint / closing fence, not the block contents.
            if i != len(lines) - 1:
                output.append(('\n', ()))
            continue
        if fenced:
            output.append((line, ('md-block-code',)))
        elif _RULE.fullmatch(line):
            output.append(('────────────────────', ('md-muted',)))
        elif _TABLE_DIVIDER.fullmatch(line):
            # Table alignment separator is structural, not content.
            pass
        else:
            heading = _HEAD.match(line)
            quote = _QUOTE.match(line)
            bullet = _BULLET.match(line)
            ordered = _ORDERED.match(line)
            if heading:
                line = heading.group(2)
                style = ('md-h' + str(len(heading.group(1))),)
            elif quote:
                line = quote.group(1)
                prefix = '▏ '
                style = ('md-quote',)
            elif bullet or ordered:
                line = (bullet or ordered).group(1 if bullet else 2)
                task = _TASK.match(line)
                if task:
                    if task_lines is not None:
                        task_lines[len(output)] = (i, task.group(1).lower() == 'x')
                    prefix = '☑ ' if task.group(1).lower() == 'x' else '☐ '
                    line = task.group(2)
                else:
                    prefix = '• ' if bullet else ordered.group(1) + '. '
                style = ('md-list',)
            elif line.strip().startswith('|') and line.strip().endswith('|'):
                # Lightweight single-line table representation, no HTML engine.
                line = '  │  '.join(cell.strip() for cell in line.strip().strip('|').split('|'))
                style = ('md-table',)
            if prefix:
                output.append((prefix, style))
            output.extend(_inline(line, style))
        if i < len(lines) - 1:
            output.append(('\n', ()))
    return output


def render_markdown(buffer, source, dark=False):
    """Build a read-only GTK buffer using Pango tags; never touch editor buffer."""
    _render_segments(buffer, parse_markdown(source), dark)


def _render_segments(buffer, segments, dark):
    from gi.repository import Pango

    code_colors = {
        'background': '#334155' if dark else '#dddddd',
        'foreground': '#f1f5f9' if dark else '#272727',
    }
    tags = {
        'md-h1': {'weight': 700, 'scale': 1.7},
        'md-h2': {'weight': 700, 'scale': 1.4},
        'md-h3': {'weight': 700, 'scale': 1.2},
        'md-h4': {'weight': 700, 'scale': 1.1},
        'md-h5': {'weight': 700},
        'md-h6': {'weight': 700},
        'md-bold': {'weight': 700},
        'md-italic': {'style': Pango.Style.ITALIC},
        'md-strike': {'strikethrough': True},
        'md-code': {'family': 'monospace', **code_colors},
        'md-block-code': {'family': 'monospace', **code_colors},
        'md-link': {'underline': Pango.Underline.SINGLE,
                    'foreground': '#60a5fa' if dark else '#2563eb'},
        'md-muted': {'foreground': '#94a3b8' if dark else '#666666'},
        'md-quote': {'style': Pango.Style.ITALIC,
                     'foreground': '#cbd5e1' if dark else '#475569'},
        'md-list': {},
        'md-table': {'family': 'monospace'},
    }
    buffer.set_text('')
    table = buffer.get_tag_table()
    for name, props in tags.items():
        tag = table.lookup(name)
        if tag is None:
            buffer.create_tag(name, **props)
        else:
            for prop in props.keys() & {'background', 'foreground'}:
                tag.set_property(prop, props[prop])
    for value, names in segments:
        if not value:
            continue
        start = buffer.get_end_iter().get_offset()
        buffer.insert(buffer.get_end_iter(), value)
        begin = buffer.get_iter_at_offset(start)
        end = buffer.get_end_iter()
        for name in names:
            buffer.apply_tag_by_name(name, begin, end)


def render_markdown_interactive(buffer, source, dark=False) -> dict:
    task_lines = {}
    segments = _parse_markdown(source, task_lines)
    _render_segments(buffer, segments, dark)

    links, checkboxes = [], []
    offset = 0
    for index, (value, tags) in enumerate(segments):
        end = offset + len(value)
        if 'md-link' in tags:
            # The parser emits the visible URL immediately after every link label.
            url = segments[index + 1][0][2:-1]
            links.append((offset, end, url))
        if index in task_lines:
            line_index, checked = task_lines[index]
            checkboxes.append((offset, offset + 1, line_index, checked))
        offset = end
    return {'links': links, 'checkboxes': checkboxes}


def toggle_markdown_checkbox(source: str, line_index: int) -> str:
    lines = source.split('\n')
    if not 0 <= line_index < len(lines):
        return source
    line = lines[line_index]
    list_item = _BULLET.match(line) or _ORDERED.match(line)
    if list_item is None:
        return source
    body_group = list_item.lastindex
    task = _TASK_MARKER.match(list_item[body_group])
    if task is None:
        return source

    if sum(bool(_FENCE.match(previous)) for previous in lines[:line_index]) % 2:
        return source
    offset = list_item.start(body_group) + task.start(1)
    mark = 'x' if task[1] == ' ' else ' '
    lines[line_index] = line[:offset] + mark + line[offset + 1:]
    return '\n'.join(lines)
