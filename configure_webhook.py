import asyncio
import getpass
import os
import re
import secrets
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv, set_key
from telegram import Bot

ENV_FILE = Path(__file__).resolve().with_name(".env")
load_dotenv(ENV_FILE, override=False)

from bot import BOT_COMMANDS
from webhook_app import WEBHOOK_PATH


def get_webhook_url() -> str:
    url = os.environ.get("TELEGRAM_WEBHOOK_URL", "").strip()
    if not url:
        home = Path.home()
        default_url = (
            f"https://{home.name}.pythonanywhere.com{WEBHOOK_PATH}"
            if home.parent == Path("/home")
            else ""
        )
        prompt = "Public HTTPS webhook URL"
        if default_url:
            prompt += f" [{default_url}]"
        url = input(f"{prompt} (must end with {WEBHOOK_PATH}): ").strip()
        url = url or default_url
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise SystemExit("Webhook URL must be a valid public HTTPS URL.")
    if parsed.path.rstrip("/") != WEBHOOK_PATH:
        raise SystemExit(f"Webhook URL path must be {WEBHOOK_PATH}.")
    if parsed.query or parsed.fragment:
        raise SystemExit("Webhook URL must not include a query or fragment.")
    return url


def get_webhook_secret() -> tuple[str, bool]:
    secret = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "").strip()
    generated = not secret
    if generated:
        secret = secrets.token_urlsafe(32)
        set_key(ENV_FILE, "TELEGRAM_WEBHOOK_SECRET", secret, quote_mode="never")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", secret):
        raise SystemExit("Webhook secret contains unsupported characters or length.")
    return secret, generated


async def configure_webhook(token: str, url: str, secret: str) -> None:
    telegram_bot = Bot(token=token)
    await telegram_bot.initialize()
    try:
        configured = await telegram_bot.set_webhook(
            url=url,
            secret_token=secret,
            allowed_updates=["message", "callback_query"],
        )
        if not configured:
            raise RuntimeError("Telegram did not confirm the webhook configuration.")
        await telegram_bot.set_my_commands(BOT_COMMANDS)
    finally:
        await telegram_bot.shutdown()


def main() -> None:
    token = (
        os.environ.get("TELEGRAM_TOKEN", "").strip()
        or getpass.getpass("Telegram bot token: ").strip()
    )
    if not token:
        raise SystemExit("A Telegram bot token is required.")

    url = get_webhook_url()
    secret, generated = get_webhook_secret()

    asyncio.run(configure_webhook(token, url, secret))
    print("Telegram webhook configured and bot commands registered.")
    if generated:
        print("A webhook secret was generated and saved to .env.")


if __name__ == "__main__":
    main()
