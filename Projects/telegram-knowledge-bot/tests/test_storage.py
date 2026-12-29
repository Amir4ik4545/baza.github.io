import sqlite3
import tempfile
import unittest
from pathlib import Path

from storage import KnowledgeBase


class KnowledgeBaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = KnowledgeBase(Path(self.temp_dir.name) / "knowledge.sqlite3")
        self.database.initialize()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_subjects_and_notes_are_isolated_by_user(self) -> None:
        subject_id, created = self.database.add_subject(10, "Кодинг")
        self.assertTrue(created)
        duplicate_id, duplicate_created = self.database.add_subject(10, "кодинг")
        self.assertEqual(subject_id, duplicate_id)
        self.assertFalse(duplicate_created)
        self.database.add_note(10, subject_id, "Python", "Словари и списки")

        self.assertEqual(len(self.database.list_subjects(10)), 1)
        self.assertEqual(self.database.list_subjects(20), [])
        self.assertIsNone(self.database.get_note(20, 1))
        self.assertEqual(len(self.database.search_notes(10, "СЛОВАРИ")), 1)

    def test_note_requires_subject_owned_by_same_user(self) -> None:
        subject_id, _ = self.database.add_subject(10, "Трейдинг")

        with self.assertRaises(ValueError):
            self.database.add_note(20, subject_id, "План", "Текст")

    def test_notes_are_grouped_by_owned_topics(self) -> None:
        subject_id, _ = self.database.add_subject(10, "Кодинг")
        topic_id, created = self.database.add_topic(10, subject_id, "Python")
        self.assertTrue(created)
        self.database.add_note(10, subject_id, "Списки", "Материал", topic_id)

        library = self.database.get_library(10)
        self.assertEqual(library[0]["topics"][0]["name"], "Python")
        self.assertEqual(library[0]["topics"][0]["notes"][0]["title"], "Списки")

        with self.assertRaises(ValueError):
            self.database.add_note(20, subject_id, "Чужая", "Заметка", topic_id)

    def test_initialize_migrates_existing_notes_to_an_unassigned_topic(self) -> None:
        legacy_path = Path(self.temp_dir.name) / "legacy.sqlite3"
        connection = sqlite3.connect(legacy_path)
        try:
            connection.executescript(
                """
                CREATE TABLE subjects (
                    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL,
                    name TEXT NOT NULL, name_key TEXT NOT NULL
                );
                CREATE TABLE notes (
                    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL,
                    subject_id INTEGER NOT NULL, title TEXT NOT NULL,
                    content TEXT NOT NULL, created_at TEXT NOT NULL
                );
                INSERT INTO subjects VALUES (1, 10, 'Кодинг', 'кодинг');
                INSERT INTO notes VALUES (1, 10, 1, 'Старый материал', 'Текст', '2026-01-01');
                """
            )
        finally:
            connection.close()

        migrated_database = KnowledgeBase(legacy_path)
        migrated_database.initialize()
        library = migrated_database.get_library(10)

        self.assertEqual(library[0]["topics"][0]["name"], "Без темы")
        self.assertEqual(
            library[0]["topics"][0]["notes"][0]["title"], "Старый материал"
        )


if __name__ == "__main__":
    unittest.main()
