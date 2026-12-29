import re
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path

from server import register_telegram_webhook
from storage import KnowledgeBase
from webapp import create_app


class WebAppTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = KnowledgeBase(Path(self.temp_dir.name) / "knowledge.sqlite3")
        self.database.initialize()
        self.app = create_app(
            self.database,
            10,
            "test-only-password-long",
            "test-only-secret-key-with-at-least-32-chars",
            local_only=False,
        )
        self.app.testing = True
        self.client = self.app.test_client()
        login_page = self.client.get("/login")
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', login_page.get_data(as_text=True))
        self.assertIsNotNone(csrf)
        response = self.client.post(
            "/login",
            data={"csrf_token": csrf.group(1), "password": "test-only-password-long"},
        )
        self.assertEqual(response.status_code, 302)
        dashboard = self.client.get("/")
        dashboard_csrf = re.search(
            r'<meta name="csrf-token" content="([^"]+)"',
            dashboard.get_data(as_text=True),
        )
        self.assertIsNotNone(dashboard_csrf)
        self.headers = {"X-CSRF-Token": dashboard_csrf.group(1)}

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_login_can_retry_after_stale_csrf_form(self) -> None:
        client = self.app.test_client()
        client.get("/login")
        stale_response = client.post(
            "/login",
            data={"csrf_token": "stale-token", "password": "test-only-password-long"},
        )
        self.assertEqual(stale_response.status_code, 400)
        csrf = re.search(
            r'name="csrf_token" value="([^"]+)"',
            stale_response.get_data(as_text=True),
        )
        self.assertIsNotNone(csrf)

        response = client.post(
            "/login",
            data={"csrf_token": csrf.group(1), "password": "test-only-password-long"},
        )
        self.assertEqual(response.status_code, 302)

    def test_subject_topic_and_notes_round_trip(self) -> None:
        subject_response = self.client.post(
            "/api/subjects", json={"name": "Кодинг"}, headers=self.headers
        )
        self.assertEqual(subject_response.status_code, 201)
        subject_id = subject_response.json["id"]

        topic_response = self.client.post(
            "/api/topics",
            json={"subject_id": subject_id, "name": "Python"},
            headers=self.headers,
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
            headers=self.headers,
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
            headers=self.headers,
        )
        self.assertEqual(update_response.status_code, 200)
        self.assertEqual(
            self.client.get("/api/library").json[0]["topics"][0]["notes"][0]["title"],
            "Коллекции Python",
        )

        self.assertEqual(
            self.client.delete(
                f"/api/notes/{note_id}", headers=self.headers
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get("/api/library").json[0]["topics"][0]["notes"], []
        )

    def test_api_rejects_another_users_subject_and_invalid_json_shape(self) -> None:
        other_subject_id, _ = self.database.add_subject(20, "Чужой предмет")
        response = self.client.post(
            "/api/topics",
            json={"subject_id": other_subject_id, "name": "Чужая тема"},
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            self.client.post(
                "/api/subjects", json=[], headers=self.headers
            ).status_code,
            400,
        )

    def test_api_is_not_available_to_non_local_clients(self) -> None:
        local_app = create_app(
            self.database,
            10,
            "test-only-password-long",
            "test-only-secret-key-with-at-least-32-chars",
            local_only=True,
        )
        local_app.testing = True
        client = local_app.test_client()
        response = client.get(
            "/api/library", environ_base={"REMOTE_ADDR": "8.8.8.8"}
        )
        self.assertEqual(response.status_code, 403)

    def test_api_requires_login_and_csrf_for_changes(self) -> None:
        anonymous_client = self.app.test_client()
        self.assertEqual(anonymous_client.get("/api/library").status_code, 401)
        response = self.client.post("/api/subjects", json={"name": "Без CSRF"})
        self.assertEqual(response.status_code, 400)

        self.client.post("/logout", headers=self.headers)
        self.assertEqual(self.client.get("/api/library").status_code, 401)

    def test_webhook_checks_secret_before_queueing_updates(self) -> None:
        queued = []

        class FakeLoop:
            def call_soon_threadsafe(self, callback, update) -> None:
                callback(update)

        telegram_app = SimpleNamespace(bot=object(), update_queue=SimpleNamespace(put_nowait=queued.append))
        webhook_app = create_app(
            self.database,
            10,
            "test-only-password-long",
            "test-only-secret-key-with-at-least-32-chars",
            local_only=False,
        )
        register_telegram_webhook(
            webhook_app, telegram_app, FakeLoop(), "webhook-secret"
        )
        client = webhook_app.test_client()
        with patch("server.Update.de_json", return_value={"update_id": 1}) as decode:
            rejected = client.post(
                "/telegram/webhook",
                json={"update_id": 1},
                headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
            )
            self.assertEqual(rejected.status_code, 403)
            decode.assert_not_called()

            accepted = client.post(
                "/telegram/webhook",
                json={"update_id": 1},
                headers={"X-Telegram-Bot-Api-Secret-Token": "webhook-secret"},
            )
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(queued, [{"update_id": 1}])


if __name__ == "__main__":
    unittest.main()
