# SPDX-License-Identifier: GPL-3.0-or-later

import os
import sqlite3
import uuid
from datetime import datetime, timedelta

from gi.repository import GLib

from betternotes.note import Note, Tag
from betternotes.constants import TRASH_RETENTION_DAYS
from betternotes.plan import (
    parse_items, plan_items_to_lines, serialize_items, text_to_plan_items,
)
from betternotes.rich_text_serializer import get_plain_text, plain_lines_to_serialized


class NoteStore:

    def __init__(self, db_path=None):
        if db_path is None:
            data_dir = os.path.join(GLib.get_user_data_dir(), 'betternotes')
            os.makedirs(data_dir, exist_ok=True)
            db_path = os.path.join(data_dir, 'notes.db')

        self._db = sqlite3.connect(db_path)
        self._db.execute('PRAGMA journal_mode=WAL')
        self._db.execute('PRAGMA foreign_keys=ON')
        self._db.row_factory = sqlite3.Row
        self._create_tables()
        self._purge_old_trash()

    def _create_tables(self):
        has_fts = self._db.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'notes_fts'"
        ).fetchone()
        self._db.executescript('''
            CREATE TABLE IF NOT EXISTS notes (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL DEFAULT '',
                color TEXT NOT NULL DEFAULT 'yellow',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                trashed_at TEXT,
                kind TEXT NOT NULL DEFAULT 'note'
            );

            CREATE TABLE IF NOT EXISTS window_session (
                note_id TEXT PRIMARY KEY REFERENCES notes(id) ON DELETE CASCADE,
                width INTEGER NOT NULL DEFAULT 420,
                height INTEGER NOT NULL DEFAULT 520,
                state TEXT NOT NULL DEFAULT 'expanded',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS tags (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL UNIQUE
            );

            CREATE TABLE IF NOT EXISTS note_tags (
                note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
                tag_id TEXT NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
                PRIMARY KEY (note_id, tag_id)
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
                title, content, content=notes, content_rowid=rowid
            );

            CREATE TRIGGER IF NOT EXISTS notes_ai AFTER INSERT ON notes BEGIN
                INSERT INTO notes_fts(rowid, title, content)
                VALUES (new.rowid, new.title, new.content);
            END;

            CREATE TRIGGER IF NOT EXISTS notes_ad AFTER DELETE ON notes BEGIN
                INSERT INTO notes_fts(notes_fts, rowid, title, content)
                VALUES ('delete', old.rowid, old.title, old.content);
            END;

            CREATE TRIGGER IF NOT EXISTS notes_au AFTER UPDATE ON notes BEGIN
                INSERT INTO notes_fts(notes_fts, rowid, title, content)
                VALUES ('delete', old.rowid, old.title, old.content);
                INSERT INTO notes_fts(rowid, title, content)
                VALUES (new.rowid, new.title, new.content);
            END;
        ''')
        # Safe, additive migration for existing note databases.
        columns = {row[1] for row in self._db.execute('PRAGMA table_info(notes)')}
        if 'kind' not in columns:
            self._db.execute("ALTER TABLE notes ADD COLUMN kind TEXT NOT NULL DEFAULT 'note'")
        if 'pinned' not in columns:
            self._db.execute('ALTER TABLE notes ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0')
        if not has_fts:
            self._db.execute("INSERT INTO notes_fts(notes_fts) VALUES ('rebuild')")
        self._db.commit()

    # --- Notes CRUD ---

    def create_note(self, title='', content='', color='yellow', kind='note') -> Note:
        if kind not in ('note', 'plan'):
            raise ValueError('Unknown note kind')
        note_id = str(uuid.uuid4())
        now = datetime.now().isoformat()
        self._db.execute(
            'INSERT INTO notes (id, title, content, color, created_at, updated_at, kind) '
            'VALUES (?, ?, ?, ?, ?, ?, ?)',
            (note_id, title, content, color, now, now, kind),
        )
        self._db.commit()
        return Note(
            id=note_id, title=title, content=content, color=color,
            created_at=now, updated_at=now, kind=kind,
        )

    def get_note(self, note_id) -> Note | None:
        row = self._db.execute(
            'SELECT * FROM notes WHERE id = ?', (note_id,)
        ).fetchone()
        if row is None:
            return None
        return self._row_to_note(row)

    def get_all_notes(self, include_trashed=False) -> list[Note]:
        if include_trashed:
            rows = self._db.execute(
                'SELECT * FROM notes ORDER BY pinned DESC, updated_at DESC'
            ).fetchall()
        else:
            rows = self._db.execute(
                'SELECT * FROM notes WHERE trashed_at IS NULL '
                'ORDER BY pinned DESC, updated_at DESC'
            ).fetchall()
        return [self._row_to_note(row) for row in rows]

    def get_trashed_notes(self) -> list[Note]:
        rows = self._db.execute(
            'SELECT * FROM notes WHERE trashed_at IS NOT NULL '
            'ORDER BY trashed_at DESC'
        ).fetchall()
        return [self._row_to_note(row) for row in rows]

    def update_note(self, note_id, **fields):
        if not fields:
            return
        fields['updated_at'] = datetime.now().isoformat()
        set_clause = ', '.join(f'{k} = ?' for k in fields)
        values = list(fields.values()) + [note_id]
        self._db.execute(
            f'UPDATE notes SET {set_clause} WHERE id = ?', values
        )
        self._db.commit()

    def convert_note_kind(self, note_id: str) -> Note | None:
        note = self.get_note(note_id)
        if note is None:
            return None
        if note.kind == 'note':
            kind = 'plan'
            content = serialize_items(text_to_plan_items(get_plain_text(note.content)))
        elif note.kind == 'plan':
            kind = 'note'
            content = plain_lines_to_serialized(plan_items_to_lines(parse_items(note.content)))
        else:
            return None
        self.update_note(note_id, kind=kind, content=content)
        return self.get_note(note_id)

    def save_window_state(self, note_id: str, width: int, height: int, state: str = 'expanded'):
        if state not in ('expanded', 'ball', 'pill', 'island'):
            raise ValueError('Unknown window state')
        self._db.execute(
            'INSERT INTO window_session (note_id, width, height, state, updated_at) '
            'VALUES (?, ?, ?, ?, ?) ON CONFLICT(note_id) DO UPDATE SET '
            'width=excluded.width, height=excluded.height, state=excluded.state, '
            'updated_at=excluded.updated_at',
            (note_id, max(200, width), max(200, height), state, datetime.now().isoformat()),
        )
        self._db.commit()

    def remove_window_state(self, note_id: str):
        self._db.execute('DELETE FROM window_session WHERE note_id = ?', (note_id,))
        self._db.commit()

    def get_saved_window_states(self) -> list[dict]:
        rows = self._db.execute(
            'SELECT ws.note_id, ws.width, ws.height, ws.state FROM window_session ws '
            'JOIN notes n ON n.id = ws.note_id WHERE n.trashed_at IS NULL '
            'ORDER BY ws.updated_at ASC, ws.rowid ASC'
        )
        return [dict(row) for row in rows]

    def clear_window_states(self):
        self._db.execute('DELETE FROM window_session')
        self._db.commit()

    def set_pinned(self, note_id: str, pinned: bool):
        self._db.execute(
            'UPDATE notes SET pinned = ? WHERE id = ?', (int(bool(pinned)), note_id)
        )
        self._db.commit()

    def toggle_pin(self, note_id: str) -> bool:
        row = self._db.execute(
            'UPDATE notes SET pinned = NOT pinned WHERE id = ? RETURNING pinned',
            (note_id,),
        ).fetchone()
        self._db.commit()
        return bool(row and row['pinned'])

    def trash_note(self, note_id):
        now = datetime.now().isoformat()
        self._db.execute(
            'UPDATE notes SET trashed_at = ?, updated_at = ? WHERE id = ?',
            (now, now, note_id),
        )
        self._db.commit()

    def restore_note(self, note_id):
        now = datetime.now().isoformat()
        self._db.execute(
            'UPDATE notes SET trashed_at = NULL, updated_at = ? WHERE id = ?',
            (now, note_id),
        )
        self._db.commit()

    def delete_note(self, note_id):
        self._db.execute('DELETE FROM notes WHERE id = ?', (note_id,))
        self._db.commit()

    def trash_notes(self, note_ids):
        if not note_ids:
            return
        placeholders = ','.join('?' * len(note_ids))
        now = datetime.now().isoformat()
        self._db.execute(
            f'UPDATE notes SET trashed_at = ?, updated_at = ? '
            f'WHERE id IN ({placeholders})',
            [now, now] + list(note_ids),
        )
        self._db.commit()

    def restore_notes(self, note_ids):
        if not note_ids:
            return
        placeholders = ','.join('?' * len(note_ids))
        now = datetime.now().isoformat()
        self._db.execute(
            f'UPDATE notes SET trashed_at = NULL, updated_at = ? '
            f'WHERE id IN ({placeholders})',
            [now] + list(note_ids),
        )
        self._db.commit()

    def delete_notes(self, note_ids):
        if not note_ids:
            return
        placeholders = ','.join('?' * len(note_ids))
        self._db.execute(
            f'DELETE FROM notes WHERE id IN ({placeholders})',
            list(note_ids),
        )
        self._db.commit()

    def empty_trash(self):
        self._db.execute('DELETE FROM notes WHERE trashed_at IS NOT NULL')
        self._db.commit()

    def _purge_old_trash(self):
        cutoff = (datetime.now() - timedelta(days=TRASH_RETENTION_DAYS)).isoformat()
        self._db.execute(
            'DELETE FROM notes WHERE trashed_at IS NOT NULL AND trashed_at < ?',
            (cutoff,),
        )
        self._db.commit()

    # --- Search ---

    def search_notes(self, query) -> list[Note]:
        if not query or not query.strip():
            return self.get_all_notes()
        query = query.strip()
        escaped = query.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        pattern = f'%{escaped}%'
        fts_query = '"' + query.replace('"', '""') + '"*'
        like_matches = r'''
            n.title LIKE ? ESCAPE '\'
            OR n.content LIKE ? ESCAPE '\'
            OR EXISTS (
                SELECT 1 FROM note_tags nt JOIN tags t ON t.id = nt.tag_id
                WHERE nt.note_id = n.id AND t.name LIKE ? ESCAPE '\'
            )
        '''
        sql = 'SELECT n.* FROM notes n WHERE n.trashed_at IS NULL AND ({}) '
        sql += 'ORDER BY n.pinned DESC, n.updated_at DESC'
        try:
            rows = self._db.execute(
                sql.format('n.rowid IN (SELECT rowid FROM notes_fts WHERE notes_fts MATCH ?) OR '
                           + like_matches),
                (fts_query, pattern, pattern, pattern),
            ).fetchall()
        except sqlite3.OperationalError:
            rows = self._db.execute(
                sql.format(like_matches), (pattern, pattern, pattern)
            ).fetchall()
        return [self._row_to_note(row) for row in rows]

    # --- Tags ---

    def create_tag(self, name) -> Tag:
        tag_id = str(uuid.uuid4())
        self._db.execute(
            'INSERT OR IGNORE INTO tags (id, name) VALUES (?, ?)',
            (tag_id, name),
        )
        self._db.commit()
        row = self._db.execute(
            'SELECT * FROM tags WHERE name = ?', (name,)
        ).fetchone()
        return Tag(id=row['id'], name=row['name'])

    def get_all_tags(self) -> list[Tag]:
        rows = self._db.execute(
            'SELECT t.*, COUNT(n.id) as note_count '
            'FROM tags t '
            'LEFT JOIN note_tags nt ON t.id = nt.tag_id '
            'LEFT JOIN notes n ON nt.note_id = n.id AND n.trashed_at IS NULL '
            'GROUP BY t.id ORDER BY t.name'
        ).fetchall()
        return [Tag(id=r['id'], name=r['name'], note_count=r['note_count']) for r in rows]

    def add_tag_to_note(self, note_id, tag_name):
        tag = self.create_tag(tag_name)
        self._db.execute(
            'INSERT OR IGNORE INTO note_tags (note_id, tag_id) VALUES (?, ?)',
            (note_id, tag.id),
        )
        self._db.commit()

    def remove_tag_from_note(self, note_id, tag_name):
        self._db.execute(
            'DELETE FROM note_tags WHERE note_id = ? AND tag_id = '
            '(SELECT id FROM tags WHERE name = ?)',
            (note_id, tag_name),
        )
        self._db.commit()

    def get_tags_for_note(self, note_id) -> list[str]:
        rows = self._db.execute(
            'SELECT t.name FROM tags t '
            'JOIN note_tags nt ON t.id = nt.tag_id '
            'WHERE nt.note_id = ? ORDER BY t.name',
            (note_id,),
        ).fetchall()
        return [r['name'] for r in rows]

    def get_notes_by_tag(self, tag_name) -> list[Note]:
        rows = self._db.execute(
            'SELECT n.* FROM notes n '
            'JOIN note_tags nt ON n.id = nt.note_id '
            'JOIN tags t ON nt.tag_id = t.id '
            'WHERE t.name = ? AND n.trashed_at IS NULL '
            'ORDER BY n.pinned DESC, n.updated_at DESC',
            (tag_name,),
        ).fetchall()
        return [self._row_to_note(row) for row in rows]

    def delete_tag(self, tag_name):
        self._db.execute('DELETE FROM tags WHERE name = ?', (tag_name,))
        self._db.commit()

    # --- Helpers ---

    def _row_to_note(self, row) -> Note:
        note = Note(
            id=row['id'],
            title=row['title'],
            content=row['content'],
            color=row['color'],
            created_at=row['created_at'],
            updated_at=row['updated_at'],
            trashed_at=row['trashed_at'],
            kind=row['kind'],
            pinned=bool(row['pinned']),
        )
        note.tags = self.get_tags_for_note(note.id)
        return note

    def close(self):
        self._db.close()
