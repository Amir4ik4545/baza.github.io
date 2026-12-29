import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


class KnowledgeBase:
    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path)

    def _connect(self) -> sqlite3.Connection:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.database_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        with self._connection() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS subjects (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    name_key TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (user_id, name_key)
                );

                CREATE TABLE IF NOT EXISTS topics (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    name_key TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (subject_id, name_key)
                );

                CREATE TABLE IF NOT EXISTS notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    subject_id INTEGER NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
                    topic_id INTEGER REFERENCES topics(id) ON DELETE SET NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE INDEX IF NOT EXISTS idx_notes_user_created
                    ON notes(user_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_notes_subject
                    ON notes(user_id, subject_id);
                """
            )
            note_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(notes)").fetchall()
            }
            if "topic_id" not in note_columns:
                connection.execute(
                    "ALTER TABLE notes ADD COLUMN topic_id INTEGER REFERENCES topics(id) ON DELETE SET NULL"
                )

    def add_subject(self, user_id: int, name: str) -> tuple[int, bool]:
        clean_name = name.strip()
        name_key = clean_name.casefold()
        with self._connection() as connection:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO subjects (user_id, name, name_key)
                VALUES (?, ?, ?)
                """,
                (user_id, clean_name, name_key),
            )
            row = connection.execute(
                "SELECT id FROM subjects WHERE user_id = ? AND name_key = ?",
                (user_id, name_key),
            ).fetchone()
            if row is None:
                raise RuntimeError("Subject insert failed")
            return int(row["id"]), cursor.rowcount == 1

    def list_subjects(self, user_id: int) -> list[sqlite3.Row]:
        with self._connection() as connection:
            return list(
                connection.execute(
                    """
                    SELECT s.id, s.name, COUNT(n.id) AS note_count
                    FROM subjects AS s
                    LEFT JOIN notes AS n
                        ON n.subject_id = s.id AND n.user_id = s.user_id
                    WHERE s.user_id = ?
                    GROUP BY s.id
                    ORDER BY s.name COLLATE NOCASE
                    """,
                    (user_id,),
                ).fetchall()
            )

    def add_note(
        self,
        user_id: int,
        subject_id: int,
        title: str,
        content: str,
        topic_id: int | None = None,
    ) -> int:
        with self._connection() as connection:
            subject = connection.execute(
                "SELECT id FROM subjects WHERE id = ? AND user_id = ?",
                (subject_id, user_id),
            ).fetchone()
            if subject is None:
                raise ValueError("Subject not found")
            if topic_id is not None:
                topic = connection.execute(
                    """
                    SELECT id FROM topics
                    WHERE id = ? AND user_id = ? AND subject_id = ?
                    """,
                    (topic_id, user_id, subject_id),
                ).fetchone()
                if topic is None:
                    raise ValueError("Topic not found")
            cursor = connection.execute(
                """
                INSERT INTO notes (user_id, subject_id, topic_id, title, content)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, subject_id, topic_id, title.strip(), content.strip()),
            )
            return int(cursor.lastrowid)

    def add_topic(self, user_id: int, subject_id: int, name: str) -> tuple[int, bool]:
        clean_name = name.strip()
        name_key = clean_name.casefold()
        with self._connection() as connection:
            subject = connection.execute(
                "SELECT id FROM subjects WHERE id = ? AND user_id = ?",
                (subject_id, user_id),
            ).fetchone()
            if subject is None:
                raise ValueError("Subject not found")
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO topics (user_id, subject_id, name, name_key)
                VALUES (?, ?, ?, ?)
                """,
                (user_id, subject_id, clean_name, name_key),
            )
            row = connection.execute(
                "SELECT id FROM topics WHERE subject_id = ? AND name_key = ?",
                (subject_id, name_key),
            ).fetchone()
            if row is None:
                raise RuntimeError("Topic insert failed")
            return int(row["id"]), cursor.rowcount == 1

    def update_note(
        self,
        user_id: int,
        note_id: int,
        title: str,
        content: str,
        topic_id: int | None,
    ) -> bool:
        with self._connection() as connection:
            note = connection.execute(
                "SELECT subject_id FROM notes WHERE id = ? AND user_id = ?",
                (note_id, user_id),
            ).fetchone()
            if note is None:
                return False
            if topic_id is not None:
                topic = connection.execute(
                    """
                    SELECT id FROM topics
                    WHERE id = ? AND user_id = ? AND subject_id = ?
                    """,
                    (topic_id, user_id, note["subject_id"]),
                ).fetchone()
                if topic is None:
                    raise ValueError("Topic not found")
            connection.execute(
                """
                UPDATE notes SET title = ?, content = ?, topic_id = ?
                WHERE id = ? AND user_id = ?
                """,
                (title.strip(), content.strip(), topic_id, note_id, user_id),
            )
            return True

    def delete_note(self, user_id: int, note_id: int) -> bool:
        with self._connection() as connection:
            cursor = connection.execute(
                "DELETE FROM notes WHERE id = ? AND user_id = ?",
                (note_id, user_id),
            )
            return cursor.rowcount == 1

    def get_library(self, user_id: int) -> list[dict]:
        with self._connection() as connection:
            subjects = connection.execute(
                """
                SELECT id, name FROM subjects
                WHERE user_id = ?
                ORDER BY name COLLATE NOCASE
                """,
                (user_id,),
            ).fetchall()
            library = []
            for subject in subjects:
                topics = connection.execute(
                    """
                    SELECT id, name FROM topics
                    WHERE user_id = ? AND subject_id = ?
                    ORDER BY name COLLATE NOCASE
                    """,
                    (user_id, subject["id"]),
                ).fetchall()
                notes = connection.execute(
                    """
                    SELECT id, topic_id, title, content, created_at
                    FROM notes
                    WHERE user_id = ? AND subject_id = ?
                    ORDER BY created_at DESC, id DESC
                    """,
                    (user_id, subject["id"]),
                ).fetchall()
                topic_map = {
                    int(topic["id"]): {
                        "id": int(topic["id"]),
                        "name": topic["name"],
                        "notes": [],
                    }
                    for topic in topics
                }
                ungrouped = []
                for note in notes:
                    item = {
                        "id": int(note["id"]),
                        "title": note["title"],
                        "content": note["content"],
                        "created_at": note["created_at"],
                    }
                    if note["topic_id"] is None:
                        ungrouped.append(item)
                    else:
                        topic_map[int(note["topic_id"])]["notes"].append(item)
                topic_list = list(topic_map.values())
                if ungrouped:
                    topic_list.append(
                        {"id": None, "name": "Без темы", "notes": ungrouped}
                    )
                library.append(
                    {
                        "id": int(subject["id"]),
                        "name": subject["name"],
                        "topics": topic_list,
                    }
                )
            return library

    def get_note(self, user_id: int, note_id: int) -> sqlite3.Row | None:
        with self._connection() as connection:
            return connection.execute(
                """
                SELECT n.id, n.title, n.content, n.created_at, s.name AS subject
                FROM notes AS n
                JOIN subjects AS s ON s.id = n.subject_id
                WHERE n.user_id = ? AND n.id = ?
                """,
                (user_id, note_id),
            ).fetchone()

    def list_notes(self, user_id: int, limit: int = 30) -> list[sqlite3.Row]:
        with self._connection() as connection:
            return list(
                connection.execute(
                    """
                    SELECT n.id, n.title, n.created_at, s.name AS subject
                    FROM notes AS n
                    JOIN subjects AS s ON s.id = n.subject_id
                    WHERE n.user_id = ?
                    ORDER BY n.created_at DESC, n.id DESC
                    LIMIT ?
                    """,
                    (user_id, limit),
                ).fetchall()
            )

    def search_notes(self, user_id: int, query: str, limit: int = 20) -> list[sqlite3.Row]:
        needle = query.casefold()
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT n.id, n.title, n.content, n.created_at, s.name AS subject
                FROM notes AS n
                JOIN subjects AS s ON s.id = n.subject_id
                WHERE n.user_id = ?
                ORDER BY n.created_at DESC, n.id DESC
                """,
                (user_id,),
            ).fetchall()
        return [
            row
            for row in rows
            if needle in row["title"].casefold() or needle in row["content"].casefold()
        ][:limit]
