import asyncio
import hmac
import logging
import os
from pathlib import Path

from dotenv import dotenv_values, load_dotenv
from filelock import FileLock, Timeout
from flask import Flask, jsonify, request
from telegram import Update

load_dotenv(Path(__file__).resolve().with_name(".env"), override=False)

import bot

ENV_FILE = Path(__file__).resolve().with_name(".env")
WEBHOOK_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
PERSISTENCE_LOCK_FILE = Path(
    os.environ.get(
        "BOT_PERSISTENCE_LOCK_FILE",
        f"{bot.BOT_PERSISTENCE_FILE}.lock",
    )
)
WEBHOOK_PATH = "/telegram/webhook"

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024


def get_webhook_secret() -> str:
    if WEBHOOK_SECRET:
        return WEBHOOK_SECRET
    return (dotenv_values(ENV_FILE).get("TELEGRAM_WEBHOOK_SECRET") or "").strip()


async def process_update_payload(payload: dict) -> None:
    application = bot.build_application()
    initialized = False
    try:
        await application.initialize()
        initialized = True
        update = Update.de_json(payload, application.bot)
        await application.process_update(update)
    finally:
        if initialized:
            await application.shutdown()


@app.get("/health")
def health():
    return jsonify({"status": "ok"})


@app.post(WEBHOOK_PATH)
def telegram_webhook():
    secret = get_webhook_secret()
    if not secret:
        logging.error("TELEGRAM_WEBHOOK_SECRET is not configured.")
        return jsonify({"error": "Webhook is not configured."}), 503

    provided_secret = request.headers.get(
        "X-Telegram-Bot-Api-Secret-Token",
        "",
    )
    if not hmac.compare_digest(provided_secret, secret):
        return jsonify({"error": "Unauthorized."}), 403

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Expected a Telegram update object."}), 400

    PERSISTENCE_LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(PERSISTENCE_LOCK_FILE), timeout=55):
            asyncio.run(process_update_payload(payload))
    except Timeout:
        logging.warning("Timed out waiting to process a Telegram update.")
        return jsonify({"error": "Bot is busy; retry the update."}), 503
    except Exception:
        logging.exception("Failed to process a Telegram webhook update.")
        return jsonify({"error": "Could not process update."}), 500
    return "", 200
