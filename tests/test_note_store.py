# SPDX-License-Identifier: GPL-3.0-or-later
import sqlite3
import tempfile
import unittest
from pathlib import Path

from betternotes.backup import make_archive, restore_archive
from betternotes.note_store import NoteStore


class NoteStoreTests(unittest.TestCase):
    def setUp(self):
        self.store = NoteStore(':memory:')
        self.addCleanup(self.store.close)

    def test_legacy_pin_migration(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'notes.db'
            connection = sqlite3.connect(path)
            with connection:
                connection.execute("""
                    CREATE TABLE notes (
                        id TEXT PRIMARY KEY, title TEXT NOT NULL, content TEXT NOT NULL,
                        color TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                        trashed_at TEXT, kind TEXT NOT NULL DEFAULT 'note'
                    )
                """)
                connection.execute("""
                    INSERT INTO notes VALUES ('legacy', 'Original title', 'Content',
                        'yellow', '2026-10-01', '2026-10-01', NULL, 'note')
                """)
            connection.close()

            store = NoteStore(path)
            try:
                self.assertIs(store.get_note('legacy').pinned, False)
                self.assertTrue(store.toggle_pin('legacy'))
            finally:
                store.close()
            reopened = NoteStore(path)
            try:
                self.assertIs(reopened.get_note('legacy').pinned, True)
                self.assertEqual(reopened.search_notes('Original')[0].id, 'legacy')
            finally:
                reopened.close()

    def test_pin_order_for_active_all_and_tagged_notes(self):
        older, newer, latest, trashed = [
            self.store.create_note(title='Shared') for _ in range(4)
        ]
        for note in (older, newer, latest, trashed):
            self.store.add_tag_to_note(note.id, 'shared')
        for note in (older, newer, trashed):
            self.store.set_pinned(note.id, True)
        self.store.trash_note(trashed.id)
        expected = [newer.id, older.id, latest.id]
        self.assertEqual([note.id for note in self.store.get_all_notes()], expected)
        self.assertEqual([note.id for note in self.store.get_notes_by_tag('shared')], expected)
        self.assertEqual([note.id for note in self.store.search_notes('Shared')], expected)
        self.assertEqual([note.id for note in self.store.get_all_notes(include_trashed=True)],
                         [trashed.id] + expected)
        self.assertFalse(self.store.toggle_pin(older.id))
        self.assertFalse(self.store.get_note(older.id).pinned)
        self.assertTrue(self.store.toggle_pin(older.id))
        self.assertFalse(self.store.toggle_pin('missing'))

    def test_tag_counts_exclude_trash(self):
        active = self.store.create_note()
        trashed = self.store.create_note()
        self.store.add_tag_to_note(active.id, 'shared')
        self.store.add_tag_to_note(trashed.id, 'shared')
        self.store.add_tag_to_note(trashed.id, 'trash-only')
        self.store.trash_note(trashed.id)
        self.assertEqual({tag.name: tag.note_count for tag in self.store.get_all_tags()},
                         {'shared': 1, 'trash-only': 0})

    def test_search_combines_fts_literal_substrings_and_tags(self):
        note = self.store.create_note(title='本周研究计划',
                                      content=r'Alpha beta StrInG 100% value_under C:\work ["]')
        self.store.add_tag_to_note(note.id, '每日研究记录')
        self.store.add_tag_to_note(note.id, '另一个研究主题')
        self.store.add_tag_to_note(note.id, 'UniqueTag')
        plain = self.store.create_note(title='100x valueXunder')
        trashed = self.store.create_note(title='本周研究计划')
        self.store.trash_note(trashed.id)
        for query in ('研究', '究计', 'string', 'IQUEtag', '%', '_', '\\', '["]', '"', 'alpha bet'):
            with self.subTest(query=query):
                self.assertEqual([found.id for found in self.store.search_notes(query)], [note.id])
        self.assertEqual({found.id for found in self.store.search_notes('   ')},
                         {note.id, plain.id})

    def test_backups_preserve_pin_and_accept_legacy_notes(self):
        pinned = self.store.create_note(title='Pinned')
        legacy = self.store.create_note(title='Legacy')
        self.store.set_pinned(pinned.id, True)
        archive = make_archive(self.store)
        records = {record['id']: record for record in archive['notes']}
        self.assertIs(records[pinned.id]['pinned'], True)
        self.assertIs(records[legacy.id].pop('pinned'), False)
        target = NoteStore(':memory:')
        self.addCleanup(target.close)
        for invalid in (1, 'true', None):
            with self.subTest(invalid=invalid):
                records[pinned.id]['pinned'] = invalid
                with self.assertRaises(ValueError):
                    restore_archive(target, archive)
                self.assertEqual(target.get_all_notes(), [])
        records[pinned.id]['pinned'] = True
        self.assertEqual(restore_archive(target, archive), 2)
        self.assertIs(target.get_note(pinned.id).pinned, True)
        self.assertIs(target.get_note(legacy.id).pinned, False)
