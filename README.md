# Multi-Sport Match Predictor

The bot uses Telegram webhooks. It does not call `getUpdates` or run a polling
loop. Telegram sends an HTTPS request when a user sends a message or taps a
button; fixture and odds requests happen only while handling that update.

## PythonAnywhere setup

1. Clone this repository into your PythonAnywhere home directory and install
   `requirements.txt` in the virtualenv configured for your web app.
2. Copy `.env.example` to `.env` in the project directory, replace the
   placeholders, and add your Telegram token, Odds API key, webhook secret,
   webhook URL, and persistent file paths. Generate a secret with
   `python -c "import secrets; print(secrets.token_urlsafe(32))"`. Keep `.env`
   private; it is excluded from Git.
3. Create or use a PythonAnywhere web app, then set its WSGI file to import
   `webhook_app:app`. Add the project directory to `sys.path` before importing:

   ```python
   import sys

   project_home = "/home/<username>/72-Multi-Sports-Predicts-"
   if project_home not in sys.path:
       sys.path.insert(0, project_home)

   from webhook_app import app as application
   ```

   Replace `<username>` in `.env` and the WSGI config with your PythonAnywhere
   username. The app loads `.env` before reading bot settings.
4. Reload the web app and confirm
   `https://<username>.pythonanywhere.com/health` returns `{"status":"ok"}`.
5. Stop any old process polling with this Telegram token. From a PythonAnywhere
   console in the project directory, run `python configure_webhook.py`. It
   reads the token, secret, and URL from `.env` and registers the webhook.
6. Test `/start` in Telegram. The endpoint checks Telegram's secret-token
   header, and the user timezone and Odds API cache are stored under the paths
   configured above.

The webhook setup script registers the bot command menu. Run it again if you
change the webhook URL. Telegram permits one update-delivery method per bot:
stop old polling processes before configuring the webhook.

PythonAnywhere free-account outbound network rules may prevent access to
`api.telegram.org` or The Odds API. Confirm both hosts are reachable from your
account before relying on this deployment; webhook delivery alone does not
remove the need for those outbound API calls.

## Render setup

The Render Blueprint now runs the same WSGI app as a free web service. Configure
`TELEGRAM_TOKEN`, `ODDS_API_KEY`, and `TELEGRAM_WEBHOOK_SECRET`, deploy, then run
`configure_webhook.py` with the service URL ending in `/telegram/webhook`.
Free Render instances can sleep, so the first webhook after inactivity may be
delayed. Their filesystem is ephemeral; use a persistent host path for the
pickle and JSON files if preferences and cache must survive restarts.
