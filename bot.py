import asyncio
import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests
from dotenv import load_dotenv
from telegram import Bot, BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import InvalidToken, TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    PicklePersistence,
    filters,
)

load_dotenv(Path(__file__).resolve().with_name(".env"), override=False)

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
ODDS_API_KEY = (
    os.environ.get("ODDS_API_KEY")
    or os.environ.get("THE_ODDS_API_KEY")
    or ""
).strip()
ODDS_API_BASE = "https://api.the-odds-api.com/v4"
ODDS_API_REGIONS = os.environ.get("ODDS_API_REGIONS", "eu").strip() or "eu"
ODDS_CACHE_FILE = Path(os.environ.get("ODDS_CACHE_FILE", "odds_cache.json"))
BOT_PERSISTENCE_FILE = Path(
    os.environ.get("BOT_PERSISTENCE_FILE", "bot_user_data.pickle")
)

SPORT_PREFIXES = {
    "football": ("soccer_",),
    "basketball": ("basketball_",),
    "volleyball": ("volleyball_",),
    "rugby": ("rugbyunion_", "rugbyleague_", "rugby_"),
    "hockey": ("icehockey_",),
}
SPORTS_META = {
    "football": ("Football", "Manchester City vs Chelsea"),
    "basketball": ("Basketball", "Los Angeles Lakers vs Boston Celtics"),
    "volleyball": ("Volleyball", "Perugia vs Civitanova"),
    "rugby": ("Rugby", "Leinster vs Toulouse"),
    "hockey": ("Hockey", "Toronto Maple Leafs vs Boston Bruins"),
}
TIMEZONE_CHOICES = (
    ("UTC", "UTC"),
    ("Europe/London", "London"),
    ("Europe/Amsterdam", "Central Europe"),
    ("America/New_York", "New York"),
    ("America/Los_Angeles", "Los Angeles"),
    ("Asia/Kolkata", "India"),
    ("Asia/Tokyo", "Tokyo"),
    ("Australia/Sydney", "Sydney"),
)
FIXTURES_PER_PAGE = 10
UPCOMING_DAYS_AHEAD = 3
SPORT_CACHE_SECONDS = 6 * 60 * 60
EVENT_CACHE_SECONDS = 15 * 60
ODDS_CACHE_SECONDS = 30 * 60
ODDS_API_MAX_RETRIES = 2
REPORT_SEPARATOR = "——————————————————————————"
GOAL_TOTAL_POINTS = (0.5, 1.5, 2.5, 3.5)

WELCOME_TEXT = (
    "Welcome to Multi-Sport Match Predictor\n"
    "--------------------\n"
    "Default Sport: Football\n\n"
    "What to do:\n"
    "1. Pick a sport below (Football, Basketball, Volleyball, Rugby, or Hockey).\n"
    "2. Browse fixtures, or use /predict with full team names as listed.\n\n"
    "Select a sport below to get started:"
)
ABOUT_TEXT = (
    "About Multi-Sport Match Predictor\n"
    "--------------------\n"
    "Uses The Odds API for scheduled events and available head-to-head odds across supported leagues. "
    "Football reports also include odds-implied double-chance probabilities and available goal totals. "
    "Suggested picks pair the best-probability double chance with the best eligible goal-total option; "
    "Over 3.5 is excluded, while Under 3.5 remains eligible. "
    "Competition and market availability depends on the provider's current coverage and your account.\n\n"
    "Fixture dates and kickoff times use your saved timezone. Set it on first use or change it with "
    "/changetimezone. The bookmaker region setting is separate.\n\n"
    "Odds-implied probabilities are estimates, not guarantees or betting advice."
)
COMMANDS_TEXT = (
    "Available Commands\n"
    "--------------------\n"
    "/start - Open the welcome screen and sport menu\n"
    "/predict Full Team Name vs Full Team Name - Analyze an upcoming matchup\n"
    "/changetimezone - Choose your fixture display timezone\n"
    "/about - View bot description\n"
    "/commands - Show this command list\n\n"
    "Examples:\n"
    "- /predict Manchester City vs Chelsea (use full names as shown in fixtures)\n"
    "- /predict Los Angeles Lakers vs Boston Celtics\n"
    "- /predict Toronto Maple Leafs vs Boston Bruins\n"
    "- /changetimezone"
)

logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)


class SportsDataError(Exception):
    """A safe, user-displayable provider/API error."""


def _read_cache_file() -> dict:
    try:
        with ODDS_CACHE_FILE.open(encoding="utf-8") as cache_file:
            data = json.load(cache_file)
        if isinstance(data, dict) and data.get("version") == 1:
            return data
    except FileNotFoundError:
        pass
    except (OSError, json.JSONDecodeError):
        logging.warning("The Odds API JSON cache could not be read; starting empty.")
    return {"version": 1, "sports": {}, "events": {}, "odds": {}}


def _get_cache_data() -> dict:
    global _cache_data
    if _cache_data is None:
        _cache_data = _read_cache_file()
    return _cache_data


def _write_cache_file() -> None:
    try:
        cache = _get_cache_data()
        now = time.time()
        for category, entries in cache.items():
            if not isinstance(entries, dict):
                continue
            cache[category] = {
                key: value
                for key, value in entries.items()
                if not isinstance(value, dict) or value.get("expires_at", 0) > now
            }
        ODDS_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = ODDS_CACHE_FILE.with_name(
            f"{ODDS_CACHE_FILE.name}.{threading.get_ident()}.tmp"
        )
        with temporary_path.open("w", encoding="utf-8") as cache_file:
            json.dump(cache, cache_file, separators=(",", ":"))
        os.replace(temporary_path, ODDS_CACHE_FILE)
    except OSError:
        logging.warning("The Odds API JSON cache could not be written.")


def cache_get(category: str, key: str):
    with _cache_lock:
        entry = _get_cache_data().setdefault(category, {}).get(key)
        if not isinstance(entry, dict):
            return None
        if entry.get("expires_at", 0) <= time.time():
            return None
        return entry.get("value")


def cache_set(category: str, key: str, value, ttl_seconds: int) -> None:
    with _cache_lock:
        _get_cache_data().setdefault(category, {})[key] = {
            "expires_at": time.time() + ttl_seconds,
            "value": value,
        }
        _write_cache_file()


_cache_lock = threading.Lock()
_cache_data: dict | None = None


def clamp_prob(value: float, low: float = 1.0, high: float = 96.0) -> float:
    return max(low, min(high, float(value)))


def normalize_team_name(name: str) -> str:
    return " ".join(str(name).lower().replace("-", " ").replace("_", " ").split())


def fixture_matches_names(event: dict, team1: str, team2: str) -> bool:
    names = {
        normalize_team_name(event.get("home_team", "")),
        normalize_team_name(event.get("away_team", "")),
    }
    return names == {normalize_team_name(team1), normalize_team_name(team2)}


def odds_api_get(path: str, params: dict | None = None):
    if not ODDS_API_KEY:
        raise SportsDataError("ODDS_API_KEY is missing from the service environment.")
    query = dict(params or {})
    query["apiKey"] = ODDS_API_KEY
    for attempt in range(ODDS_API_MAX_RETRIES + 1):
        try:
            response = requests.get(
                f"{ODDS_API_BASE}{path}",
                params=query,
                timeout=20,
            )
        except requests.RequestException as exc:
            logging.error(
                "The Odds API request failed (%s).",
                type(exc).__name__,
            )
            raise SportsDataError(
                "The sports data provider could not be reached."
            ) from None
        if response.status_code != 429 or attempt == ODDS_API_MAX_RETRIES:
            break
        try:
            retry_after = float(response.headers.get("Retry-After", ""))
            if retry_after <= 0:
                raise ValueError
        except (AttributeError, TypeError, ValueError):
            retry_after = float(2 ** attempt)
        logging.warning(
            "The Odds API rate-limited a request; retrying in %.1f seconds.",
            retry_after,
        )
        time.sleep(retry_after)

    if not response.ok:
        message = ""
        try:
            body = response.json()
            if isinstance(body, dict):
                message = str(
                    body.get("message")
                    or body.get("error")
                    or body.get("detail")
                    or ""
                )
            elif isinstance(body, str):
                message = body
        except ValueError:
            message = str(getattr(response, "text", "") or "")
        if ODDS_API_KEY:
            message = message.replace(ODDS_API_KEY, "[redacted]")
        message = " ".join(message.split())[:300]
        logging.warning(
            "The Odds API returned HTTP %s%s",
            response.status_code,
            f": {message}" if message else ".",
        )
        details = f": {message}" if message else ""
        raise SportsDataError(
            f"The Odds API request failed (HTTP {response.status_code}){details}"
        )
    headers = getattr(response, "headers", {})
    remaining = headers.get("x-requests-remaining")
    used = headers.get("x-requests-used")
    if remaining is not None or used is not None:
        logging.info(
            "The Odds API quota: %s remaining, %s used.",
            remaining if remaining is not None else "unknown",
            used if used is not None else "unknown",
        )
    try:
        return response.json()
    except ValueError:
        raise SportsDataError("The Odds API returned invalid JSON.") from None


def get_active_sports() -> list[dict]:
    cached = cache_get("sports", "active")
    if cached is not None:
        return cached
    data = odds_api_get("/sports")
    if not isinstance(data, list):
        raise SportsDataError("The Odds API returned an unexpected sports list.")
    sports = [
        item for item in data
        if isinstance(item, dict) and item.get("active") and item.get("key")
    ]
    cache_set("sports", "active", sports, SPORT_CACHE_SECONDS)
    return sports


def sport_keys(sport: str) -> list[str]:
    prefixes = SPORT_PREFIXES.get(sport)
    if not prefixes:
        return []
    return sorted({
        item["key"]
        for item in get_active_sports()
        if item.get("active")
        and any(item["key"].startswith(prefix) for prefix in prefixes)
    })


def fetch_events_for_key(key: str) -> list[dict]:
    cached = cache_get("events", key)
    if cached is not None:
        return cached

    result = odds_api_get(
        f"/sports/{key}/events",
        {"dateFormat": "iso"},
    )
    if not isinstance(result, list):
        raise SportsDataError(f"The Odds API returned invalid events for {key}.")
    events = [
        event for event in result
        if isinstance(event, dict)
        and event.get("id")
        and event.get("home_team")
        and event.get("away_team")
        and event.get("commence_time")
    ]
    cache_set("events", key, events, EVENT_CACHE_SECONDS)
    return events


def fetch_events(sport: str) -> list[dict]:
    keys = sport_keys(sport)
    if not keys:
        label = SPORTS_META[sport][0]
        raise SportsDataError(
            f"The Odds API currently has no active {label} leagues available for this account."
        )

    events: dict[str, dict] = {}
    errors: list[tuple[str, str]] = []
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = {executor.submit(fetch_events_for_key, key): key for key in keys}
        for future in as_completed(futures):
            try:
                for event in future.result():
                    events[event["id"]] = event
            except SportsDataError as exc:
                errors.append((futures[future], str(exc)))
                logging.warning(
                    "Could not load events for provider league %s: %s",
                    futures[future],
                    exc,
                )

    if errors and not events:
        first_key, first_error = errors[0]
        raise SportsDataError(
            f"Could not load {SPORTS_META[sport][0]} events from The Odds API. "
            f"League {first_key} returned: {first_error}"
        )
    if errors:
        logging.warning(
            "%s of %s %s leagues failed; returning available events.",
            len(errors),
            len(keys),
            SPORTS_META[sport][0].lower(),
        )
    return sorted(events.values(), key=lambda event: parse_event_time(event["commence_time"]))


def parse_event_time(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return datetime.max.replace(tzinfo=timezone.utc)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def get_timezone(timezone_name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(timezone_name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def valid_timezone_name(timezone_name: str) -> bool:
    try:
        ZoneInfo(timezone_name)
        return True
    except (ZoneInfoNotFoundError, ValueError):
        return False


def events_for_date(
    sport: str,
    date_str: str,
    timezone_name: str = "UTC",
) -> list[dict]:
    selected_zone = get_timezone(timezone_name)
    return [
        event for event in fetch_events(sport)
        if parse_event_time(event["commence_time"]).astimezone(selected_zone).strftime("%Y-%m-%d") == date_str
    ]


def upcoming_events(
    sport: str,
    days_ahead: int = UPCOMING_DAYS_AHEAD,
    timezone_name: str = "UTC",
) -> list[dict]:
    selected_zone = get_timezone(timezone_name)
    today = datetime.now(selected_zone).date()
    end_date = today + timedelta(days=days_ahead)
    return [
        event for event in fetch_events(sport)
        if today < parse_event_time(event["commence_time"]).astimezone(selected_zone).date() <= end_date
    ]


def event_odds(sport_key: str, event_id: str, commence_time: str | None = None):
    markets = "h2h,totals" if sport_key.startswith("soccer_") else "h2h"
    cache_key = f"{sport_key}:{event_id}:{ODDS_API_REGIONS}:{markets}"
    cached = cache_get("odds", cache_key)
    if cached is not None:
        return cached
    result = odds_api_get(
        f"/sports/{sport_key}/events/{event_id}/odds",
        {
            "regions": ODDS_API_REGIONS,
            "markets": markets,
            "oddsFormat": "decimal",
            "dateFormat": "iso",
        },
    )
    if isinstance(result, list):
        odds = result[0] if result else {}
    else:
        odds = result if isinstance(result, dict) else {}
    ttl = ODDS_CACHE_SECONDS
    if commence_time:
        seconds_to_start = (parse_event_time(commence_time) - datetime.now(timezone.utc)).total_seconds()
        ttl = max(1, min(ttl, int(seconds_to_start))) if seconds_to_start > 0 else 60
    cache_set("odds", cache_key, odds, ttl)
    return odds


def event_probabilities(event: dict, odds_data: dict) -> dict[str, float]:
    per_bookmaker: list[dict[str, float]] = []
    home = normalize_team_name(event.get("home_team", ""))
    away = normalize_team_name(event.get("away_team", ""))

    for bookmaker in odds_data.get("bookmakers", []):
        for market in bookmaker.get("markets", []):
            if market.get("key") != "h2h":
                continue
            implied: dict[str, float] = {}
            for outcome in market.get("outcomes", []):
                try:
                    price = float(outcome.get("price", 0))
                except (TypeError, ValueError):
                    continue
                if price <= 1:
                    continue
                name = normalize_team_name(outcome.get("name", ""))
                if name == home:
                    implied["home"] = 1 / price
                elif name == away:
                    implied["away"] = 1 / price
                elif name in {"draw", "the draw", "tie"}:
                    implied["draw"] = 1 / price
            if "home" in implied and "away" in implied:
                total = sum(implied.values())
                per_bookmaker.append({
                    outcome: probability / total
                    for outcome, probability in implied.items()
                })
            break

    if not per_bookmaker:
        return {}
    outcomes = set().union(*(book.keys() for book in per_bookmaker))
    return {
        outcome: sum(book.get(outcome, 0.0) for book in per_bookmaker) / len(per_bookmaker)
        for outcome in outcomes
    }


def goal_total_probabilities(odds_data: dict) -> dict[float, dict[str, float]]:
    per_line: dict[float, list[dict[str, float]]] = {}
    for bookmaker in odds_data.get("bookmakers", []):
        bookmaker_lines: dict[float, dict[str, float]] = {}
        for market in bookmaker.get("markets", []):
            if market.get("key") != "totals":
                continue
            for outcome in market.get("outcomes", []):
                try:
                    point = float(outcome.get("point"))
                    price = float(outcome.get("price", 0))
                except (TypeError, ValueError):
                    continue
                if point not in GOAL_TOTAL_POINTS:
                    continue
                side = str(outcome.get("name", "")).strip().lower()
                if price <= 1 or side not in {"over", "under"}:
                    continue
                bookmaker_lines.setdefault(point, {})[side] = 1 / price
            break

        for point, implied in bookmaker_lines.items():
            if "over" not in implied or "under" not in implied:
                continue
            total = implied["over"] + implied["under"]
            per_line.setdefault(point, []).append({
                side: probability / total
                for side, probability in implied.items()
            })

    return {
        point: {
            side: sum(book[side] for book in books) / len(books)
            for side in ("over", "under")
        }
        for point, books in sorted(per_line.items())
    }


def goal_total_label(point: float, side: str) -> str:
    boundary = int(point + 0.5)
    if side == "over":
        range_label = f"{boundary}+"
    else:
        range_label = str(boundary - 1) if boundary == 1 else f"0-{boundary - 1}"
    return f"{side.title()} {point:g} goals ({range_label})"


def suggested_pick(
    double_chance: tuple[str, str, float] | None,
    goal_totals: dict[float, dict[str, float]],
) -> str | None:
    if double_chance is None:
        return None

    eligible_goals = [
        (goal_total_label(point, side), probability)
        for point, sides in goal_totals.items()
        for side, probability in sides.items()
        if side in {"over", "under"}
        and not (point == 3.5 and side == "over")
    ]
    if not eligible_goals:
        return None

    goal_label, goal_probability = max(eligible_goals, key=lambda pick: pick[1])
    code, label, probability = double_chance
    return (
        f"💯 Suggested Pick: {code} ({label}) ({probability * 100:.1f}%) + "
        f"{goal_label} ({goal_probability * 100:.1f}%)"
    )


def analyze_event(event: dict, sport: str, timezone_name: str = "UTC") -> str:
    odds_data = event_odds(
        event["sport_key"],
        event["id"],
        event["commence_time"],
    )
    probabilities = event_probabilities(event, odds_data)
    home, away = event["home_team"], event["away_team"]
    commence = parse_event_time(event["commence_time"]).astimezone(
        get_timezone(timezone_name)
    )
    tz_label = commence.tzname() or timezone_name
    title = event.get("sport_title") or SPORTS_META[sport][0]
    lines = [
        f"🏟️ {home} vs {away} ⚽",
        f"⚔️ {title} | {commence.strftime('%Y-%m-%d %H:%M')} "
        f"{tz_label} ({timezone_name})",
        REPORT_SEPARATOR,
    ]
    if not probabilities:
        lines.extend([
            f"Head-to-head odds are unavailable for the selected region ({ODDS_API_REGIONS}).",
            "No match outcome pick is reported without head-to-head odds.",
        ])
        best_double_chance = None
    else:
        lines.append("Odds-Implied Probabilities (average across available bookmakers):")
        lines.append(REPORT_SEPARATOR)
        outcome_icons = {
            "home": "🏡",
            "draw": "🤝",
            "away": "🛫",
        }
        for outcome, label in (("home", home), ("draw", "Draw"), ("away", away)):
            if outcome in probabilities:
                lines.append(
                    f"{outcome_icons[outcome]} {label}: "
                    f"{probabilities[outcome] * 100:.1f}%"
                )
        if "draw" in probabilities:
            double_chances = [
                ("1X", "Home or Draw", probabilities["home"] + probabilities["draw"]),
                ("12", "Home or Away", probabilities["home"] + probabilities["away"]),
                ("X2", "Draw or Away", probabilities["draw"] + probabilities["away"]),
            ]
            best_double_chance = max(double_chances, key=lambda outcome: outcome[2])
        elif sport == "football":
            lines.append("- Double-chance probabilities unavailable (draw odds missing).")
            best_double_chance = None
        else:
            best_double_chance = None

        best_outcome = max(probabilities, key=probabilities.get)
        best_name = {
            "home": home,
            "away": away,
            "draw": "Draw",
        }[best_outcome]
        if sport == "football" and "draw" in probabilities:
            lines.append(REPORT_SEPARATOR)
            lines.append("- Double chance (odds-implied):")
            double_chance_icons = {
                "1X": "1️⃣❎",
                "12": "↔️",
                "X2": "❎2️⃣",
            }
            for code, label, probability in double_chances:
                lines.append(
                    f"  {double_chance_icons[code]} {code} ({label}): "
                    f"{probability * 100:.1f}%"
                )
            lines.append(REPORT_SEPARATOR)
            double_code, double_label, double_probability = best_double_chance
            lines.append(
                f"Most likely outcome by available odds: {best_name} "
                f"({probabilities[best_outcome] * 100:.1f}%). ✅"
            )
            lines.append(
                f"Double chance: {double_code} ({double_label}) "
                f"({double_probability * 100:.1f}%) ✅"
            )
        else:
            lines.append(REPORT_SEPARATOR)
            lines.append(
                f"Most likely outcome by available odds: {best_name} "
                f"({probabilities[best_outcome] * 100:.1f}%). ✅"
            )

    if sport == "football":
        lines.append(REPORT_SEPARATOR)
        goal_totals = goal_total_probabilities(odds_data)
        pick = suggested_pick(best_double_chance, goal_totals)
        if pick:
            lines.append(pick)
            lines.append(
                "Percentages are individual markets, not a calculated "
                "combined-pick probability."
            )
        else:
            lines.append(
                "Suggested Pick unavailable: double-chance and eligible "
                "goal-total odds are required."
            )
        lines.append(REPORT_SEPARATOR)
        lines.append("🥅 Goal totals (odds-implied, average across available bookmakers):")
        if goal_totals:
            for point, sides in goal_totals.items():
                lines.append(
                    f"🥅 {goal_total_label(point, 'over')}: "
                    f"{sides['over'] * 100:.1f}%"
                    f" | {goal_total_label(point, 'under')}: "
                    f"{sides['under'] * 100:.1f}%"
                )
        else:
            lines.append("- Goal-total odds are unavailable for this match/region.")

    lines.append(REPORT_SEPARATOR)
    bookmakers = len(odds_data.get("bookmakers", []))
    lines.append(f"Bookmakers: {bookmakers} | Region(s): {ODDS_API_REGIONS}")
    lines.extend([
        REPORT_SEPARATOR,
        "🔞 Bet responsibly.",
        "⚠️ No outcome is guaranteed.",
    ])
    return "\n".join(lines)


def find_event_for_match(sport: str, team1: str, team2: str):
    return next(
        (
            event for event in fetch_events(sport)
            if fixture_matches_names(event, team1, team2)
        ),
        None,
    )


def event_button_label(
    event: dict,
    timezone_name: str = "UTC",
) -> str:
    local_time = parse_event_time(event["commence_time"]).astimezone(
        get_timezone(timezone_name)
    )
    prefix = f"[{local_time.strftime('%m-%d %H:%M')}] "
    teams = f"{event['home_team']} vs {event['away_team']}"
    available = max(1, 58 - len(prefix))
    if len(teams) > available:
        teams = teams[:available - 3].rstrip() + "..."
    return prefix + teams


def main_sport_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("Football", callback_data="sport:football"),
            InlineKeyboardButton("Basketball", callback_data="sport:basketball"),
        ],
        [
            InlineKeyboardButton("Volleyball", callback_data="sport:volleyball"),
            InlineKeyboardButton("Rugby", callback_data="sport:rugby"),
        ],
        [InlineKeyboardButton("Hockey", callback_data="sport:hockey")],
        [
            InlineKeyboardButton("About", callback_data="info:about"),
            InlineKeyboardButton("Commands", callback_data="info:commands"),
        ],
    ])


def sport_action_keyboard(sport: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("Today's Fixtures", callback_data=f"today:{sport}:0"),
            InlineKeyboardButton("Upcoming Matches", callback_data=f"upcoming:{sport}:0"),
        ],
        [
            InlineKeyboardButton("/predict Matchup", callback_data=f"askpred:{sport}"),
            InlineKeyboardButton("Change Sport", callback_data="menu:main"),
        ],
    ])


def back_to_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Back to Menu", callback_data="menu:main")],
    ])


def timezone_keyboard() -> InlineKeyboardMarkup:
    rows = []
    for index in range(0, len(TIMEZONE_CHOICES), 2):
        rows.append([
            InlineKeyboardButton(
                label,
                callback_data=f"timezone:{zone_name}",
            )
            for zone_name, label in TIMEZONE_CHOICES[index:index + 2]
        ])
    return InlineKeyboardMarkup(rows)


def timezone_prompt_text() -> str:
    return (
        "Choose the timezone to use for fixture dates and kickoff times.\n"
        "You can choose a button or enter an IANA timezone such as "
        "Europe/Paris or America/Chicago.\n\n"
        f"Odds/bookmaker region is {ODDS_API_REGIONS}; it is separate "
        "from your display timezone."
    )


def main_menu_text(context: ContextTypes.DEFAULT_TYPE) -> str:
    zone_name = context.user_data.get("timezone", "UTC")
    return f"{WELCOME_TEXT}\n\nDisplay timezone: {zone_name}"


def reset_user_session(user_data: dict) -> None:
    timezone_name = user_data.get("timezone")
    user_data.clear()
    if timezone_name and valid_timezone_name(timezone_name):
        user_data["timezone"] = timezone_name
    user_data["sport"] = "football"


async def change_timezone_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    context.user_data["awaiting_timezone"] = True
    context.user_data["awaiting_predict"] = False
    await update.message.reply_text(
        timezone_prompt_text(),
        reply_markup=timezone_keyboard(),
    )


async def save_timezone(
    timezone_name: str,
    context: ContextTypes.DEFAULT_TYPE,
    message=None,
    query=None,
):
    if not valid_timezone_name(timezone_name):
        error = "I couldn't recognize that timezone. Choose a button or use an IANA name like Europe/Paris."
        if query:
            await query.edit_message_text(error, reply_markup=timezone_keyboard())
        else:
            await message.reply_text(error, reply_markup=timezone_keyboard())
        return

    context.user_data["timezone"] = timezone_name
    context.user_data["awaiting_timezone"] = False
    context.user_data["awaiting_predict"] = False
    await context.application.update_persistence()
    text = f"Timezone saved: {timezone_name}\n\n{main_menu_text(context)}"
    if query:
        await query.edit_message_text(text, reply_markup=main_sport_keyboard())
    else:
        await message.reply_text(text, reply_markup=main_sport_keyboard())


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    reset_user_session(context.user_data)
    if "timezone" not in context.user_data:
        context.user_data["awaiting_timezone"] = True
        await update.message.reply_text(
            timezone_prompt_text(),
            reply_markup=timezone_keyboard(),
        )
        return
    await update.message.reply_text(
        main_menu_text(context),
        reply_markup=main_sport_keyboard(),
    )


async def about_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(ABOUT_TEXT, reply_markup=back_to_menu_keyboard())


async def commands_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(COMMANDS_TEXT, reply_markup=back_to_menu_keyboard())


async def predict_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    sport = context.user_data.get("sport", "football")
    text = " ".join(context.args).strip()
    if " vs " not in text.lower():
        await update.message.reply_text(
            f"Current sport: {SPORTS_META[sport][0]}\n"
            "Use full team names as shown in the fixture list:\n"
            "/predict Manchester City vs Chelsea",
            reply_markup=sport_action_keyboard(sport),
        )
        return
    await run_manual_prediction(
        update,
        sport,
        text,
        context.user_data.get("timezone", "UTC"),
    )


async def text_matchup_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("awaiting_timezone"):
        await save_timezone(
            (update.message.text or "").strip(),
            context,
            message=update.message,
        )
        return
    if not context.user_data.get("awaiting_predict"):
        return
    text = (update.message.text or "").strip()
    if " vs " not in text.lower():
        await update.message.reply_text("Please use the format: Team A vs Team B")
        return
    context.user_data["awaiting_predict"] = False
    await run_manual_prediction(
        update,
        context.user_data.get("sport", "football"),
        text,
        context.user_data.get("timezone", "UTC"),
    )


async def run_manual_prediction(
    update: Update,
    sport: str,
    query_text: str,
    timezone_name: str,
):
    team1, team2 = [part.strip() for part in query_text.split(" vs ", 1)]
    if not team1 or not team2:
        await update.message.reply_text("Please provide both team names.")
        return
    label = SPORTS_META[sport][0]
    message = await update.message.reply_text(
        f"Finding {label} matchup: {team1} vs {team2}..."
    )
    try:
        event = await asyncio.to_thread(find_event_for_match, sport, team1, team2)
        if event is None:
            report = f"No upcoming {label} event found for {team1} vs {team2}."
        else:
            report = await asyncio.to_thread(
                analyze_event,
                event,
                sport,
                timezone_name,
            )
    except SportsDataError as exc:
        report = str(exc)
    await message.edit_text(report, reply_markup=sport_action_keyboard(sport))


def parse_page(parts: list[str]) -> int:
    try:
        return max(0, int(parts[2])) if len(parts) > 2 else 0
    except (TypeError, ValueError):
        return 0


async def show_events(
    query,
    context: ContextTypes.DEFAULT_TYPE,
    sport: str,
    page: int,
    events: list[dict],
    heading: str,
    is_upcoming: bool,
    timezone_name: str,
):
    if not events:
        await query.edit_message_text(
            f"No {SPORTS_META[sport][0]} fixtures found for this period.",
            reply_markup=sport_action_keyboard(sport),
        )
        return

    page_count = max(1, (len(events) + FIXTURES_PER_PAGE - 1) // FIXTURES_PER_PAGE)
    page = min(page, page_count - 1)
    start_index = page * FIXTURES_PER_PAGE
    page_events = events[start_index:start_index + FIXTURES_PER_PAGE]
    event_map = {}
    context.user_data["events_by_id"] = event_map
    keyboard = []
    for event in page_events:
        event_map[event["id"]] = event
        keyboard.append([
            InlineKeyboardButton(
                event_button_label(event, timezone_name),
                callback_data=f"fix:{sport}:{event['id']}",
            )
        ])

    navigation = []
    if page:
        callback = "upcoming" if is_upcoming else "today"
        navigation.append(
            InlineKeyboardButton("Prev", callback_data=f"{callback}:{sport}:{page - 1}")
        )
    if start_index + FIXTURES_PER_PAGE < len(events):
        callback = "upcoming" if is_upcoming else "today"
        navigation.append(
            InlineKeyboardButton("More", callback_data=f"{callback}:{sport}:{page + 1}")
        )
    if navigation:
        keyboard.append(navigation)
    keyboard.append([InlineKeyboardButton("Back", callback_data=f"sport:{sport}")])
    suffix = f" - Page {page + 1}/{page_count}" if page_count > 1 else ""
    await query.edit_message_text(
        f"{heading}{suffix}\nTap a match:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def button_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data or ""

    if data == "menu:main":
        reset_user_session(context.user_data)
        if "timezone" not in context.user_data:
            context.user_data["awaiting_timezone"] = True
            await query.edit_message_text(
                timezone_prompt_text(),
                reply_markup=timezone_keyboard(),
            )
            return
        await query.edit_message_text(
            main_menu_text(context),
            reply_markup=main_sport_keyboard(),
        )
        return
    if data.startswith("timezone:"):
        await save_timezone(
            data.split(":", 1)[1],
            context,
            query=query,
        )
        return
    if data == "info:about":
        await query.edit_message_text(ABOUT_TEXT, reply_markup=back_to_menu_keyboard())
        return
    if data == "info:commands":
        await query.edit_message_text(COMMANDS_TEXT, reply_markup=back_to_menu_keyboard())
        return

    if data.startswith("sport:") or data.startswith("askpred:"):
        action, sport = data.split(":", 1)
        if sport not in SPORTS_META:
            sport = "football"
        context.user_data["sport"] = sport
        context.user_data["awaiting_predict"] = action == "askpred"
        if action == "askpred":
            label, example = SPORTS_META[sport]
            markup = InlineKeyboardMarkup([
                [InlineKeyboardButton("Back", callback_data=f"sport:{sport}")]
            ])
            await query.edit_message_text(
                f"Predict {label} Matchup\n\n"
                f"Use the full team names shown in the fixture list.\n"
                f"Example: /predict {example}",
                reply_markup=markup,
            )
        else:
            await query.edit_message_text(
                f"{SPORTS_META[sport][0]} selected.\nChoose an option:",
                reply_markup=sport_action_keyboard(sport),
            )
        return

    if data.startswith("today:") or data.startswith("upcoming:"):
        parts = data.split(":")
        mode = parts[0]
        sport = parts[1] if len(parts) > 1 and parts[1] in SPORTS_META else "football"
        page = parse_page(parts)
        context.user_data["sport"] = sport
        label = SPORTS_META[sport][0]
        timezone_name = context.user_data.get("timezone", "UTC")
        selected_zone = get_timezone(timezone_name)
        try:
            if mode == "today":
                date_str = datetime.now(selected_zone).strftime("%Y-%m-%d")
                await query.edit_message_text(
                    f"Loading today's {label} fixtures ({date_str}, {timezone_name})..."
                )
                events = await asyncio.to_thread(
                    events_for_date,
                    sport,
                    date_str,
                    timezone_name,
                )
                await show_events(
                    query, context, sport, page, events,
                    f"Today's {label} Fixtures ({date_str}, {timezone_name})",
                    False,
                    timezone_name,
                )
            else:
                now = datetime.now(selected_zone)
                start_date = (now + timedelta(days=1)).strftime("%Y-%m-%d")
                end_date = (now + timedelta(days=UPCOMING_DAYS_AHEAD)).strftime("%Y-%m-%d")
                await query.edit_message_text(
                    f"Loading upcoming {label} fixtures "
                    f"({start_date} to {end_date}, {timezone_name})..."
                )
                events = await asyncio.to_thread(
                    upcoming_events,
                    sport,
                    UPCOMING_DAYS_AHEAD,
                    timezone_name,
                )
                await show_events(
                    query, context, sport, page, events,
                    f"Upcoming {label} Fixtures "
                    f"({start_date} to {end_date}, {timezone_name})",
                    True,
                    timezone_name,
                )
        except SportsDataError as exc:
            await query.edit_message_text(
                str(exc),
                reply_markup=sport_action_keyboard(sport),
            )
        return

    if data.startswith("fix:"):
        parts = data.split(":")
        if len(parts) != 3 or parts[1] not in SPORTS_META:
            await query.edit_message_text("Invalid match selection.", reply_markup=main_sport_keyboard())
            return
        _, sport, event_id = parts
        event = context.user_data.get("events_by_id", {}).get(event_id)
        if not event:
            await query.edit_message_text(
                "This fixture selection has expired. Please load the fixtures again.",
                reply_markup=sport_action_keyboard(sport),
            )
            return
        await query.edit_message_text(f"Analyzing {event['home_team']} vs {event['away_team']}...")
        try:
            report = await asyncio.to_thread(
                analyze_event,
                event,
                sport,
                context.user_data.get("timezone", "UTC"),
            )
        except SportsDataError as exc:
            report = str(exc)
        nav = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("Today's Fixtures", callback_data=f"today:{sport}:0"),
                InlineKeyboardButton("Upcoming Matches", callback_data=f"upcoming:{sport}:0"),
            ],
            [InlineKeyboardButton("Change Sport", callback_data="menu:main")],
        ])
        await query.edit_message_text(report, reply_markup=nav)


BOT_COMMANDS = (
    BotCommand("start", "Welcome screen and sport menu"),
    BotCommand("predict", "Predict a specific matchup"),
    BotCommand("changetimezone", "Change your display timezone"),
    BotCommand("about", "About this bot"),
    BotCommand("commands", "List available commands"),
)


def build_application() -> Application:
    if not TELEGRAM_TOKEN:
        raise RuntimeError("TELEGRAM_TOKEN is missing from .env.")
    if not ODDS_API_KEY:
        raise RuntimeError("ODDS_API_KEY is missing from .env.")
    BOT_PERSISTENCE_FILE.parent.mkdir(parents=True, exist_ok=True)
    persistence = PicklePersistence(
        filepath=BOT_PERSISTENCE_FILE,
        update_interval=5,
    )
    application = (
        Application.builder()
        .token(TELEGRAM_TOKEN)
        .persistence(persistence)
        .build()
    )
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("changetimezone", change_timezone_command))
    application.add_handler(CommandHandler("about", about_command))
    application.add_handler(CommandHandler("commands", commands_command))
    application.add_handler(CommandHandler("predict", predict_command))
    application.add_handler(CallbackQueryHandler(button_router))
    application.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, text_matchup_handler)
    )
    return application


async def validate_telegram_token() -> None:
    telegram_bot = Bot(token=TELEGRAM_TOKEN)
    try:
        await telegram_bot.initialize()
    except InvalidToken as exc:
        raise RuntimeError(
            "TELEGRAM_TOKEN was rejected by Telegram; check the value in .env."
        ) from exc
    except TelegramError as exc:
        raise RuntimeError(
            "Could not verify TELEGRAM_TOKEN with Telegram."
        ) from exc
    else:
        await telegram_bot.shutdown()


def validate_credentials() -> None:
    if not TELEGRAM_TOKEN:
        raise RuntimeError("TELEGRAM_TOKEN is missing from .env.")
    if not ODDS_API_KEY:
        raise RuntimeError("ODDS_API_KEY is missing from .env.")

    asyncio.run(validate_telegram_token())
    try:
        odds_api_get("/sports")
    except SportsDataError as exc:
        raise RuntimeError(f"Could not verify ODDS_API_KEY: {exc}") from exc


def main() -> None:
    try:
        validate_credentials()
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from exc

    asyncio.set_event_loop(asyncio.new_event_loop())
    build_application().run_polling()


if __name__ == "__main__":
    main()
