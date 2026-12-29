import atexit
import asyncio
import hmac
import logging
import os
import re
import threading
from urllib.parse import urlsplit

from flask import jsonify, request
from telegram import Update
from werkzeug.middleware.proxy_fix import ProxyFix

from bot import build_application
from webapp import _environment_settings, create_app

logger = logging.getLogger(__name__)


def register_telegram_webhook(flask_app, telegram_app, loop, webhook_secret: str) -> None:
    def receive_webhook():
        supplied_secret = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if not hmac.compare_digest(webhook_secret, supplied_secret):
            return jsonify({"error": "Unauthorized"}), 403
        payload = request.get_json()
        if not isinstance(payload, dict):
            return jsonify({"error": "Invalid update"}), 400
        update = Update.de_json(payload, telegram_app.bot)
        if update is None:
            return jsonify({"error": "Invalid update"}), 400
        loop.call_soon_threadsafe(telegram_app.update_queue.put_nowait, update)
        return "", 200

    flask_app.add_url_rule(
        "/telegram/webhook",
        endpoint="telegram_webhook",
        view_func=receive_webhook,
        methods=["POST"],
    )


def create_hosted_app():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    if not token:
        raise RuntimeError("Задай TELEGRAM_BOT_TOKEN в секретах Render.")

    webhook_secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", webhook_secret):
        raise RuntimeError(
            "Задай TELEGRAM_WEBHOOK_SECRET (32–256 символов: буквы, цифры, _ или -)."
        )

    external_url = os.environ.get("RENDER_EXTERNAL_URL", "").rstrip("/")
    if not external_url.startswith("https://"):
        raise RuntimeError("Render должен предоставить HTTPS-адрес в RENDER_EXTERNAL_URL.")
    trusted_host = urlsplit(external_url).hostname
    if not trusted_host:
        raise RuntimeError("Не удалось определить домен Render для защиты запросов.")

    database, user_id, password, secret_key = _environment_settings()
    flask_app = create_app(
        database,
        user_id,
        password,
        secret_key,
        local_only=False,
        cookie_secure=True,
        trusted_host=trusted_host,
    )
    flask_app.wsgi_app = ProxyFix(
        flask_app.wsgi_app,
        x_for=1,
        x_proto=1,
        x_host=1,
    )
    telegram_app = build_application(token)
    loop = asyncio.new_event_loop()
    ready = threading.Event()
    startup_errors: list[BaseException] = []

    async def initialize_telegram() -> None:
        await telegram_app.initialize()
        await telegram_app.start()
        await telegram_app.bot.set_webhook(
            url=f"{external_url}/telegram/webhook",
            secret_token=webhook_secret,
            allowed_updates=Update.ALL_TYPES,
        )

    async def stop_telegram() -> None:
        await telegram_app.stop()
        await telegram_app.shutdown()

    def run_event_loop() -> None:
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(initialize_telegram())
            ready.set()
            loop.run_forever()
        except BaseException as error:
            startup_errors.append(error)
            ready.set()
        finally:
            if telegram_app.running:
                try:
                    loop.run_until_complete(stop_telegram())
                except Exception:
                    logger.exception("Could not shut down Telegram application cleanly")
            loop.close()

    telegram_thread = threading.Thread(
        target=run_event_loop,
        name="telegram-webhook-worker",
        daemon=True,
    )
    telegram_thread.start()
    if not ready.wait(timeout=45):
        raise RuntimeError("Telegram bot startup timed out.")
    if startup_errors:
        raise RuntimeError("Telegram bot failed to start.") from startup_errors[0]

    register_telegram_webhook(flask_app, telegram_app, loop, webhook_secret)

    def shutdown() -> None:
        if loop.is_running():
            future = asyncio.run_coroutine_threadsafe(stop_telegram(), loop)
            try:
                future.result(timeout=10)
            except Exception:
                logger.exception("Could not stop Telegram application cleanly")
            loop.call_soon_threadsafe(loop.stop)
            telegram_thread.join(timeout=10)

    atexit.register(shutdown)
    logger.info("Telegram webhook configured at %s/telegram/webhook", external_url)
    return flask_app
