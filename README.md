# Multi-Sport Match Predictor

The bot runs on your own computer or server using Telegram long polling. It
needs no public URL. Keep the process running to receive messages.

## Setup

1. Install Python 3.10 or newer and clone this repository onto your server.
2. Create and activate a virtual environment, then install dependencies:

   ```sh
   python -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements.txt
   ```

3. Copy `.env.example` to `.env` and set your credentials:

   ```env
   TELEGRAM_TOKEN=your-telegram-bot-token
   ODDS_API_KEY=your-the-odds-api-key
   ODDS_API_REGIONS=eu
   ```

   Keep `.env` private; it is excluded from Git. The bot checks both
   credentials with their providers before it starts polling.
4. Start the bot:

   ```sh
   .venv/bin/python bot.py
   ```

Use your server's process manager (for example, systemd or Supervisor) to start
the bot on boot and restart it if it exits. Configure it to use the same
`.venv/bin/python` interpreter so it can find the installed dependencies.

The Odds API region defaults to `eu`. User data and the odds cache are stored
in `bot_user_data.pickle` and `odds_cache.json` in the working directory unless
you configure different paths with environment variables.

## Bot features

- Browse today's and upcoming fixtures in supported sports.
- Request a matchup prediction with `/predict Team A vs Team B`.
- Football reports include odds-implied double chances (1X, 12, X2) and available
  over/under goal totals (such as 0.5, 1.5, and 2.5).
- Set a preferred display timezone with `/changetimezone`.
- Use `/about` and `/commands` for in-bot information.

Double-chance probabilities are derived from the home/draw/away odds. Goal
totals use The Odds API's available totals market; availability varies by
match, region, and bookmaker, and requesting the additional market may use
more API quota.
