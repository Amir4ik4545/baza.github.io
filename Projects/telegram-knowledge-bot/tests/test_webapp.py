import tempfile
import unittest
from pathlib import Path

from storage import KnowledgeBase
from webapp import create_app


class WebAppTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = KnowledgeBase(Path(self.temp_dir.name) / "knowledge.sqlite3")
        self.database.initialize()
        self.app = create_app(self.database, 10)
        self.app.testing = True
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_subject_topic_and_notes_round_trip(self) -> None:
        subject_response = self.client.post(
            "/api/subjects", json={"name": "Кодинг"}
        )
        self.assertEqual(subject_response.status_code, 201)
        subject_id = subject_response.json["id"]

        topic_response = self.client.post(
            "/api/topics",
            json={"subject_id": subject_id, "name": "Python"},
        )
        self.assertEqual(topic_response.status_code, 201)
        topic_id = topic_response.json["id"]

        note_response = self.client.post(
            "/api/notes",
            json={
                "subject_id": subject_id,
                "topic_id": topic_id,
                "title": "Коллекции",
                "content": "Списки и словари",
            },
        )
        self.assertEqual(note_response.status_code, 201)
        note_id = note_response.json["id"]
        library = self.client.get("/api/library").json
        self.assertEqual(library[0]["topics"][0]["notes"][0]["id"], note_id)

        update_response = self.client.put(
            f"/api/notes/{note_id}",
            json={
                "topic_id": topic_id,
                "title": "Коллекции Python",
                "content": "Списки, словари и множества",
            },
        )
        self.assertEqual(update_response.status_code, 200)
        self.assertEqual(
            self.client.get("/api/library").json[0]["topics"][0]["notes"][0]["title"],
            "Коллекции Python",
        )

        self.assertEqual(self.client.delete(f"/api/notes/{note_id}").status_code, 200)
        self.assertEqual(
            self.client.get("/api/library").json[0]["topics"][0]["notes"], []
        )

    def test_api_rejects_another_users_subject_and_invalid_json_shape(self) -> None:
        other_subject_id, _ = self.database.add_subject(20, "Чужой предмет")
        response = self.client.post(
            "/api/topics",
            json={"subject_id": other_subject_id, "name": "Чужая тема"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            self.client.post("/api/subjects", json=[]).status_code, 400
        )

    def test_api_is_not_available_to_non_local_clients(self) -> None:
        response = self.client.get("/api/library", environ_base={"REMOTE_ADDR": "8.8.8.8"})
        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
