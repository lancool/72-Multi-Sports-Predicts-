import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dotenv import dotenv_values

import configure_webhook
import webhook_app


class WebhookSecretTests(unittest.TestCase):
    def test_pythonanywhere_webhook_url_uses_account_home_name(self):
        with patch(
            "configure_webhook.Path.home",
            return_value=Path("/home/test-user"),
        ), patch("builtins.input", return_value="") as prompt:
            url = configure_webhook.get_webhook_url()

        self.assertEqual(
            url,
            "https://test-user.pythonanywhere.com/telegram/webhook",
        )
        prompt.assert_called_once()

    def test_missing_secret_is_generated_and_saved_to_env(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            env_file = Path(temp_dir) / ".env"
            with patch.object(configure_webhook, "ENV_FILE", env_file), patch.dict(
                os.environ,
                {"TELEGRAM_WEBHOOK_SECRET": ""},
            ), patch.object(
                configure_webhook.secrets,
                "token_urlsafe",
                return_value="generated_secret-123",
            ):
                secret, generated = configure_webhook.get_webhook_secret()

            self.assertEqual(secret, "generated_secret-123")
            self.assertTrue(generated)
            self.assertEqual(
                dotenv_values(env_file)["TELEGRAM_WEBHOOK_SECRET"],
                "generated_secret-123",
            )

    def test_webhook_loads_secret_written_after_app_startup(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            env_file = Path(temp_dir) / ".env"
            env_file.write_text(
                "TELEGRAM_WEBHOOK_SECRET=generated_secret-123\n",
                encoding="utf-8",
            )
            with patch.object(webhook_app, "WEBHOOK_SECRET", ""), patch.object(
                webhook_app,
                "ENV_FILE",
                env_file,
            ):
                self.assertEqual(
                    webhook_app.get_webhook_secret(),
                    "generated_secret-123",
                )


if __name__ == "__main__":
    unittest.main()
