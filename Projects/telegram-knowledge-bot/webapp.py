import hmac
import logging
import os
import threading
import time
from pathlib import Path
from secrets import token_urlsafe

from flask import Flask, jsonify, redirect, render_template, request, session, url_for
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


def create_app(
    database: KnowledgeBase,
    user_id: int,
    app_password: str,
    secret_key: str,
    *,
    local_only: bool = True,
    cookie_secure: bool = False,
    trusted_host: str | None = None,
) -> Flask:
    if len(app_password) < 16:
        raise ValueError("APP_PASSWORD должен содержать не менее 16 символов.")
    if len(secret_key) < 32:
        raise ValueError("SECRET_KEY должен содержать не менее 32 символов.")

    app = Flask(__name__, template_folder="web", static_folder=None)
    app.secret_key = secret_key
    trusted_hosts = (
        [trusted_host]
        if trusted_host
        else (["127.0.0.1", "localhost"] if local_only else None)
    )
    app.config.update(
        MAX_CONTENT_LENGTH=2 * 1024 * 1024,
        PERMANENT_SESSION_LIFETIME=60 * 60 * 8,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=cookie_secure,
        TRUSTED_HOSTS=trusted_hosts,
    )
    failed_logins: dict[str, list[float]] = {}
    login_lock = threading.Lock()

    @app.before_request
    def protect_app():
        if local_only and request.remote_addr not in {"127.0.0.1", "::1"}:
            return jsonify({"error": "Приложение доступно только на этом компьютере."}), 403

        public_endpoints = {"login", "health", "telegram_webhook"}
        if request.endpoint not in public_endpoints and not session.get("authenticated"):
            if request.path.startswith("/api/") or request.path == "/logout":
                return jsonify({"error": "Войдите в приложение заново."}), 401
            return redirect(url_for("login"))

        if (
            session.get("authenticated")
            and request.method in {"POST", "PUT", "PATCH", "DELETE"}
            and request.endpoint != "telegram_webhook"
        ):
            expected = session.get("csrf_token", "")
            supplied = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token", "")
            if not expected or not hmac.compare_digest(expected, supplied):
                return jsonify({"error": "Проверка запроса не пройдена. Обновите страницу."}), 400
        return None

    @app.errorhandler(HTTPException)
    def handle_http_error(error: HTTPException):
        return jsonify({"error": error.description}), error.code

    @app.errorhandler(ValueError)
    def handle_validation_error(error: ValueError):
        return jsonify({"error": str(error)}), 400

    @app.get("/health")
    def health():
        return jsonify({"ok": True})

    @app.route("/login", methods=["GET", "POST"])
    def login():
        now = time.monotonic()
        client_key = request.remote_addr or "unknown"
        with login_lock:
            attempts = [
                timestamp
                for timestamp in failed_logins.get(client_key, [])
                if now - timestamp < 900
            ]
            failed_logins[client_key] = attempts
        if len(attempts) >= 5:
            return render_template("login.html", csrf_token=session.get("login_csrf", "")), 429

        if request.method == "GET":
            session["login_csrf"] = token_urlsafe(32)
            return render_template("login.html", csrf_token=session["login_csrf"])

        expected_csrf = session.get("login_csrf", "")
        supplied_csrf = request.form.get("csrf_token", "")
        if not expected_csrf or not hmac.compare_digest(expected_csrf, supplied_csrf):
            session["login_csrf"] = token_urlsafe(32)
            return render_template(
                "login.html",
                csrf_token=session["login_csrf"],
                error="Форма устарела. Обнови страницу и попробуй снова.",
            ), 400

        password = request.form.get("password", "")
        if not hmac.compare_digest(app_password, password):
            with login_lock:
                failed_logins.setdefault(client_key, []).append(now)
            return render_template(
                "login.html",
                csrf_token=session["login_csrf"],
                error="Неверный пароль.",
            ), 401

        with login_lock:
            failed_logins.pop(client_key, None)
        session.clear()
        session.permanent = True
        session["authenticated"] = True
        session["csrf_token"] = token_urlsafe(32)
        return redirect(url_for("index"))

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.get("/")
    def index():
        csrf_token = session.get("csrf_token")
        if not csrf_token:
            csrf_token = token_urlsafe(32)
            session["csrf_token"] = csrf_token
        return render_template("index.html", csrf_token=csrf_token)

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


def _environment_settings() -> tuple[KnowledgeBase, int, str, str]:
    raw_user_id = os.environ.get("KNOWLEDGE_USER_ID", "").strip()
    if not raw_user_id.isdigit() or int(raw_user_id) < 1:
        raise RuntimeError("Задай KNOWLEDGE_USER_ID — узнай его командой /id в Telegram.")
    app_password = os.environ.get("APP_PASSWORD", "")
    secret_key = os.environ.get("SECRET_KEY", "")
    if len(app_password) < 16:
        raise RuntimeError("Задай APP_PASSWORD длиной не менее 16 символов.")
    if len(secret_key) < 32:
        raise RuntimeError("Задай SECRET_KEY длиной не менее 32 символов.")

    database = KnowledgeBase(
        os.environ.get("DATABASE_PATH", str(BASE_DIR / "data" / "knowledge.sqlite3"))
    )
    database.initialize()
    return database, int(raw_user_id), app_password, secret_key


def main() -> None:
    database, user_id, app_password, secret_key = _environment_settings()
    app = create_app(
        database,
        user_id,
        app_password,
        secret_key,
        local_only=True,
        cookie_secure=False,
    )
    logger.info("Локальное мини-приложение доступно по адресу http://127.0.0.1:5000")
    app.run(host="127.0.0.1", port=5000, debug=False)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main()
