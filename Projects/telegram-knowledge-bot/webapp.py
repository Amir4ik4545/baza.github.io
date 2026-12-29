import logging
import os
from pathlib import Path

from flask import Flask, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

from storage import KnowledgeBase

logger = logging.getLogger(__name__)
BASE_DIR = Path(__file__).resolve().parent


def _required_text(data: dict, key: str, maximum: int) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Поле «{key}» обязательно.")
    value = value.strip()
    if len(value) > maximum:
        raise ValueError(f"Поле «{key}» не должно быть длиннее {maximum} символов.")
    return value


def _required_id(data: dict, key: str) -> int:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"Поле «{key}» должно содержать корректный ID.")
    return value


def _json_object() -> dict:
    data = request.get_json()
    if not isinstance(data, dict):
        raise ValueError("Ожидается JSON-объект.")
    return data


def create_app(database: KnowledgeBase, user_id: int) -> Flask:
    app = Flask(__name__, template_folder="web", static_folder="web")
    app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024

    @app.before_request
    def local_only():
        if request.remote_addr not in {"127.0.0.1", "::1"}:
            return jsonify({"error": "Приложение доступно только на этом компьютере."}), 403
        return None

    @app.errorhandler(HTTPException)
    def handle_http_error(error: HTTPException):
        return jsonify({"error": error.description}), error.code

    @app.errorhandler(ValueError)
    def handle_validation_error(error: ValueError):
        return jsonify({"error": str(error)}), 400

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/library")
    def get_library():
        return jsonify(database.get_library(user_id))

    @app.post("/api/subjects")
    def create_subject():
        data = _json_object()
        name = _required_text(data, "name", 64)
        subject_id, created = database.add_subject(user_id, name)
        return jsonify({"id": subject_id, "created": created}), 201 if created else 200

    @app.post("/api/topics")
    def create_topic():
        data = _json_object()
        subject_id = _required_id(data, "subject_id")
        name = _required_text(data, "name", 64)
        topic_id, created = database.add_topic(user_id, subject_id, name)
        return jsonify({"id": topic_id, "created": created}), 201 if created else 200

    @app.post("/api/notes")
    def create_note():
        data = _json_object()
        subject_id = _required_id(data, "subject_id")
        topic_id = data.get("topic_id")
        if topic_id is not None and (
            isinstance(topic_id, bool) or not isinstance(topic_id, int) or topic_id < 1
        ):
            raise ValueError("Поле «topic_id» должно содержать корректный ID.")
        title = _required_text(data, "title", 200)
        content = _required_text(data, "content", 1_000_000)
        note_id = database.add_note(
            user_id, subject_id, title, content, topic_id=topic_id
        )
        return jsonify({"id": note_id}), 201

    @app.put("/api/notes/<int:note_id>")
    def edit_note(note_id: int):
        data = _json_object()
        topic_id = data.get("topic_id")
        if topic_id is not None and (
            isinstance(topic_id, bool) or not isinstance(topic_id, int) or topic_id < 1
        ):
            raise ValueError("Поле «topic_id» должно содержать корректный ID.")
        title = _required_text(data, "title", 200)
        content = _required_text(data, "content", 1_000_000)
        if not database.update_note(user_id, note_id, title, content, topic_id):
            return jsonify({"error": "Заметка не найдена."}), 404
        return jsonify({"ok": True})

    @app.delete("/api/notes/<int:note_id>")
    def remove_note(note_id: int):
        if not database.delete_note(user_id, note_id):
            return jsonify({"error": "Заметка не найдена."}), 404
        return jsonify({"ok": True})

    return app


def main() -> None:
    raw_user_id = os.environ.get("KNOWLEDGE_USER_ID", "").strip()
    if not raw_user_id.isdigit() or int(raw_user_id) < 1:
        raise RuntimeError(
            "Задай KNOWLEDGE_USER_ID — узнай свой ID командой /id в Telegram. "
            "Инструкция есть в README.md."
        )
    database = KnowledgeBase(
        os.environ.get("DATABASE_PATH", str(BASE_DIR / "data" / "knowledge.sqlite3"))
    )
    database.initialize()
    app = create_app(database, int(raw_user_id))
    logger.info("Локальное мини-приложение доступно по адресу http://127.0.0.1:5000")
    app.run(host="127.0.0.1", port=5000, debug=False)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
