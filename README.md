# Multi-Sport Match Predictor

The bot uses Telegram webhooks. It does not call `getUpdates` or run a polling
loop. Telegram sends an HTTPS request when a user sends a message or taps a
button; fixture and odds requests happen only while handling that update.

## PythonAnywhere setup

1. Clone this repository into your PythonAnywhere home directory and install
   `requirements.txt` in the virtualenv configured for your web app.
2. Create or use a PythonAnywhere web app, then set its WSGI file to import
   `webhook_app:app`. Before importing the app, add the project directory to
   `sys.path` and set these environment variables in the private WSGI config:

   ```python
   import os
   import sys

   project_home = "/home/<username>/72-Multi-Sports-Predicts-"
   if project_home not in sys.path:
       sys.path.insert(0, project_home)

   os.environ["TELEGRAM_TOKEN"] = "<bot token>"
   os.environ["ODDS_API_KEY"] = "<The Odds API key>"
   os.environ["ODDS_API_REGIONS"] = "eu"
   os.environ["TELEGRAM_WEBHOOK_SECRET"] = "<random letters, digits, _ or ->"
   os.environ["BOT_PERSISTENCE_FILE"] = "/home/<username>/bot_user_data.pickle"
   os.environ["ODDS_CACHE_FILE"] = "/home/<username>/odds_cache.json"

   from webhook_app import app as application
   ```

   Replace `<username>` and the secret values. Keep tokens and keys out of this
   repository. The PythonAnywhere WSGI file is server-side configuration; do
   not share screenshots containing its secrets.
3. Reload the web app and confirm
   `https://<username>.pythonanywhere.com/health` returns `{"status":"ok"}`.
4. Stop any old process polling with this Telegram token. From a PythonAnywhere
   console in the project directory, run `python configure_webhook.py`. Enter
   the same webhook secret used in the WSGI file and the URL
   `https://<username>.pythonanywhere.com/telegram/webhook`.
5. Test `/start` in Telegram. The endpoint checks Telegram's secret-token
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
