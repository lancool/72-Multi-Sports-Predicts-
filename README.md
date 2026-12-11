# Multi-Sport Match Predictor

The bot uses Telegram webhooks. It does not call `getUpdates` or run a polling
loop. Telegram sends an HTTPS request when a user sends a message or taps a
button; fixture and odds requests happen only while handling that update.

## PythonAnywhere setup

1. Clone this repository into your PythonAnywhere home directory and install
   `requirements.txt` in the virtualenv configured for your web app.
2. Copy `.env.example` to `.env` in the project directory and set
   `TELEGRAM_TOKEN` and `ODDS_API_KEY`. The webhook setup generates and saves
   its own secret; you do not need to configure it manually. Keep `.env`
   private; it is excluded from Git.
3. Create or use a PythonAnywhere web app, then set its WSGI file to import
   `webhook_app:app`. Add the project directory to `sys.path` before importing:

   ```python
   from pathlib import Path
   import sys

   project_home = str(Path.home() / "72-Multi-Sports-Predicts-")
   if project_home not in sys.path:
       sys.path.insert(0, project_home)

   from webhook_app import app as application
   ```

   The project path is based on the account's home directory, so no username
   replacement is needed. The app loads `.env` before reading bot settings.
4. Reload the web app and confirm
   the app's `/health` URL returns `{"status":"ok"}`.
5. Stop any old process polling with this Telegram token. From a PythonAnywhere
   console in the project directory, run `python configure_webhook.py`. Enter
   the public HTTPS webhook URL when prompted; the script suggests the standard
   PythonAnywhere URL using the account home directory. Accept it if it matches
   your app's URL, or enter your app's actual URL. The script registers the
   webhook and generates a secret in `.env` automatically; the endpoint reads
   it without requiring another reload.
6. Test `/start` in Telegram. The endpoint verifies Telegram's secret-token
   header. Odds region defaults to `eu`; user data and the Odds API cache use
   `bot_user_data.pickle` and `odds_cache.json` in the app's working directory
   unless you configure different paths.

The webhook setup script registers the bot command menu. Run it again if you
change the webhook URL. Telegram permits one update-delivery method per bot:
stop old polling processes before configuring the webhook.

PythonAnywhere free-account outbound network rules may prevent access to
`api.telegram.org` or The Odds API. Confirm both hosts are reachable from your
account before relying on this deployment; webhook delivery alone does not
remove the need for those outbound API calls.

## Render setup

The Render Blueprint now runs the same WSGI app as a free web service. Configure
`TELEGRAM_TOKEN` and `ODDS_API_KEY`, deploy, then run `configure_webhook.py` and
enter the service URL ending in `/telegram/webhook` when prompted. The setup
script generates the webhook secret automatically. Free Render instances can
sleep, so the first webhook after inactivity may be delayed. Their filesystem
is ephemeral; rerun webhook setup after a redeploy, and use persistent storage
if preferences and cache must survive restarts.
