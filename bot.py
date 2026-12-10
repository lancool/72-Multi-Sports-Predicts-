import asyncio
import logging
import math
import os
from datetime import datetime, timedelta, timezone
import numpy as np
import requests
from scipy.stats import norm, poisson
from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

TELEGRAM_TOKEN = (
    os.environ.get("TELEGRAM_TOKEN")
    or "9156642475:AAHAeOSAF-wJJYuacrm_L6EEI9ZyOAI0sug"
).strip()
API_KEY = (
    os.environ.get("API_SPORTS_KEY")
    or "6f2cfb063d3e789460696121dfd1ca17"
).strip()
HEADERS = {"x-apisports-key": API_KEY}
MARKET_HEADERS = {"User-Agent": "Mozilla/5.0"}

URLS = {
    "football": "https://v3.football.api-sports.io",
    "basketball": "https://v1.basketball.api-sports.io",
    "volleyball": "https://v1.volleyball.api-sports.io",
    "rugby": "https://v1.rugby.api-sports.io",
    "hockey": "https://v1.hockey.api-sports.io",
}

SPORTS_ORDER = ["football", "basketball", "volleyball", "rugby", "hockey"]

SPORTS_META = {
    "football": ("Football", "Arsenal vs Chelsea"),
    "basketball": ("Basketball", "Lakers vs Celtics"),
    "volleyball": ("Volleyball", "Perugia vs Civitanova"),
    "rugby": ("Rugby", "Leinster vs Toulouse"),
    "hockey": ("Hockey", "Maple Leafs vs Bruins"),
}

MARKET_ALIASES = {
    "GOLD": ("GC=F", "Gold (XAU/USD)", "Commodity"),
    "XAU/USD": ("GC=F", "Gold (XAU/USD)", "Commodity"),
    "XAUUSD": ("GC=F", "Gold (XAU/USD)", "Commodity"),
    "SILVER": ("SI=F", "Silver (XAG/USD)", "Commodity"),
    "XAG/USD": ("SI=F", "Silver (XAG/USD)", "Commodity"),
    "XAGUSD": ("SI=F", "Silver (XAG/USD)", "Commodity"),
    "OIL": ("CL=F", "WTI Crude Oil", "Commodity"),
    "WTI": ("CL=F", "WTI Crude Oil", "Commodity"),
    "BRENT": ("BZ=F", "Brent Crude Oil", "Commodity"),
    "COPPER": ("HG=F", "Copper", "Commodity"),
    "NATGAS": ("NG=F", "Natural Gas", "Commodity"),
    "BTC": ("BTC-USD", "Bitcoin (BTC/USD)", "Crypto"),
    "BTC/USD": ("BTC-USD", "Bitcoin (BTC/USD)", "Crypto"),
    "BTCUSD": ("BTC-USD", "Bitcoin (BTC/USD)", "Crypto"),
    "ETH": ("ETH-USD", "Ethereum (ETH/USD)", "Crypto"),
    "ETH/USD": ("ETH-USD", "Ethereum (ETH/USD)", "Crypto"),
    "ETHUSD": ("ETH-USD", "Ethereum (ETH/USD)", "Crypto"),
    "SOL": ("SOL-USD", "Solana (SOL/USD)", "Crypto"),
    "SOL/USD": ("SOL-USD", "Solana (SOL/USD)", "Crypto"),
    "XRP": ("XRP-USD", "Ripple (XRP/USD)", "Crypto"),
    "XRP/USD": ("XRP-USD", "Ripple (XRP/USD)", "Crypto"),
    "EUR/USD": ("EURUSD=X", "EUR/USD", "Currency"),
    "EURUSD": ("EURUSD=X", "EUR/USD", "Currency"),
    "GBP/USD": ("GBPUSD=X", "GBP/USD", "Currency"),
    "GBPUSD": ("GBPUSD=X", "GBP/USD", "Currency"),
    "USD/JPY": ("USDJPY=X", "USD/JPY", "Currency"),
    "USDJPY": ("USDJPY=X", "USD/JPY", "Currency"),
    "USD/ZAR": ("USDZAR=X", "USD/ZAR", "Currency"),
    "USDZAR": ("USDZAR=X", "USD/ZAR", "Currency"),
    "AUD/USD": ("AUDUSD=X", "AUD/USD", "Currency"),
    "USD/CAD": ("USDCAD=X", "USD/CAD", "Currency"),
    "USD/CHF": ("USDCHF=X", "USD/CHF", "Currency"),
}

CRYPTO_BASES = {
    "BTC", "ETH", "SOL", "XRP", "BNB", "ADA", "DOGE", "AVAX", "DOT", "LINK", "LTC"
}

FOOTBALL_FEATURED = {39, 140, 135, 78, 61, 2, 3, 45, 48, 137, 81, 143}
BASKETBALL_FEATURED = {12, 120, 117, 104, 194, 202}
FIXTURES_PER_PAGE = 10
UPCOMING_DAYS_AHEAD = 3

WELCOME_TEXT = (
    "Welcome to Multi-Sport & Market Predictor\n"
    "--------------------\n"
    "Default Sport: Football\n\n"
    "What to do:\n"
    "1. Pick a sport below (Football, Basketball, Volleyball, Rugby, or Hockey).\n"
    "2. Tap Today's Fixtures, Upcoming Matches (after today), or use /predict Team A vs Team B.\n"
    "3. Use /addpair to save & analyze sports matchups, stocks, crypto, commodities, or forex pairs.\n\n"
    "Select an option below to get started:"
)

ABOUT_TEXT = (
    "About Multi-Sport & Market Predictor\n"
    "--------------------\n"
    "Description:\n"
    "Covers Football, Basketball, Volleyball, Rugby, and Hockey (API-Sports + Poisson/Normal models) "
    "plus Commodities, Stocks, Crypto, and Forex Pairs (live price, RSI & moving-average trend models).\n\n"
    "Note:\n"
    "All probabilities, ranges, and suggested picks are statistical estimates for informational use only."
)

COMMANDS_TEXT = (
    "Available Commands\n"
    "--------------------\n"
    "/start - Open the welcome screen and sport menu\n"
    "/predict Team A vs Team B - Analyze a sports matchup\n"
    "/addpair <pair> - Save & analyze a sports matchup, commodity, stock, crypto, or currency pair\n"
    "/pairs - View, analyze, or clear your saved pairs\n"
    "/about - View bot description and how predictions work\n"
    "/commands - Show this command list\n\n"
    "Examples:\n"
    "- /addpair Arsenal vs Chelsea\n"
    "- /addpair Gold\n"
    "- /addpair EUR/USD\n"
    "- /addpair BTC/USD\n"
    "- /addpair AAPL"
)

logging.basicConfig(
    format="%(asctime)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)


def clamp_prob(val: float, low: float = 1.0, high: float = 96.0) -> float:
    return max(low, min(high, float(val)))


def api_get(sport: str, endpoint: str, params: dict):
    if sport not in URLS:
        return []
    try:
        res = requests.get(
            f"{URLS[sport]}/{endpoint}",
            headers=HEADERS,
            params=params,
            timeout=12,
        )
        res.raise_for_status()
        data = res.json()
        if data.get("errors"):
            logging.warning("API warning (%s/%s): %s", sport, endpoint, data["errors"])
        return data.get("response", [])
    except Exception as exc:
        logging.error("API error (%s/%s): %s", sport, endpoint, exc)
        return []


def parse_pct(val) -> float:
    try:
        return float(str(val).replace("%", "").strip())
    except Exception:
        return 0.0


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
        [
            InlineKeyboardButton("Hockey", callback_data="sport:hockey"),
        ],
        [
            InlineKeyboardButton("Add Pair (Sports/Markets)", callback_data="pairs:ask"),
            InlineKeyboardButton("My Pairs", callback_data="pairs:list"),
        ],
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
            InlineKeyboardButton("Add Pair", callback_data="pairs:ask"),
        ],
        [
            InlineKeyboardButton("My Pairs", callback_data="pairs:list"),
            InlineKeyboardButton("Change Sport", callback_data="menu:main"),
        ],
    ])


def back_to_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Back to Menu", callback_data="menu:main")],
    ])


def resolve_market_symbol(raw_text: str) -> tuple[str, str, str]:
    cleaned = raw_text.strip().upper()
    if cleaned in MARKET_ALIASES:
        return MARKET_ALIASES[cleaned]

    if "/" in cleaned:
        left, right = [p.strip() for p in cleaned.split("/", 1)]
        if left in CRYPTO_BASES and right in ("USD", "USDT"):
            return f"{left}-USD", f"{left}/USD", "Crypto"
        if len(left) == 3 and len(right) == 3 and left.isalpha() and right.isalpha():
            return f"{left}{right}=X", f"{left}/{right}", "Currency"

    if cleaned.endswith("=F"):
        return cleaned, cleaned, "Commodity"
    if cleaned.endswith("=X"):
        pair = cleaned[:-2]
        label = f"{pair[:3]}/{pair[3:]}" if len(pair) == 6 else cleaned
        return cleaned, label, "Currency"
    if cleaned.endswith("-USD"):
        return cleaned, cleaned.replace("-", "/"), "Crypto"

    return cleaned, cleaned, "Stock / Market"


def analyze_market_asset(raw_input: str) -> str:
    symbol, display_name, category = resolve_market_symbol(raw_input)
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    try:
        res = requests.get(
            url,
            headers=MARKET_HEADERS,
            params={"range": "1mo", "interval": "1d"},
            timeout=12,
        )
        res.raise_for_status()
        payload = res.json()
        result_list = payload.get("chart", {}).get("result") or []
        if not result_list:
            return (
                f"Could not find market data for '{raw_input}'. "
                "Try a ticker like AAPL, BTC/USD, EUR/USD, or Gold."
            )

        result = result_list[0]
        meta = result.get("meta", {})
        quote = result.get("indicators", {}).get("quote", [{}])[0]
        closes = [float(c) for c in (quote.get("close") or []) if c is not None]
        highs = [float(h) for h in (quote.get("high") or []) if h is not None]
        lows = [float(l) for l in (quote.get("low") or []) if l is not None]

        if len(closes) < 5:
            return f"Not enough historical price data available for {display_name} ({symbol})."

        price = float(meta.get("regularMarketPrice") or closes[-1])
        prev_close = float(closes[-2]) if len(closes) >= 2 else price
        chg_pct = ((price - prev_close) / prev_close * 100.0) if prev_close else 0.0

        sma5 = float(np.mean(closes[-5:]))
        sma20 = float(np.mean(closes[-20:])) if len(closes) >= 20 else float(np.mean(closes))

        diffs = np.diff(closes[-15:])
        gains = np.where(diffs > 0, diffs, 0.0)
        losses = np.where(diffs < 0, -diffs, 0.0)
        avg_gain = float(np.mean(gains)) if len(gains) else 0.0
        avg_loss = float(np.mean(losses)) if len(losses) else 0.0
        if avg_loss == 0:
            rsi = 75.0 if avg_gain > 0 else 50.0
        else:
            rs = avg_gain / avg_loss
            rsi = 100.0 - (100.0 / (1.0 + rs))

        trend_score = 0.0
        trend_score += 12.0 if price > sma5 else -12.0
        trend_score += 14.0 if sma5 > sma20 else -14.0
        trend_score += (rsi - 50.0) * 0.45

        bull_prob = clamp_prob(50.0 + trend_score, 8.0, 92.0)
        bear_prob = clamp_prob(100.0 - bull_prob, 8.0, 92.0)

        if bull_prob >= 56.0:
            bias = f"Bullish / Buy Lean ({bull_prob:.1f}%)"
        elif bear_prob >= 56.0:
            bias = f"Bearish / Sell Lean ({bear_prob:.1f}%)"
        else:
            bias = f"Neutral / Range-Bound ({max(bull_prob, bear_prob):.1f}%)"

        n_range = min(len(highs), len(lows), 10)
        avg_spread = (
            float(np.mean([highs[-i] - lows[-i] for i in range(1, n_range + 1)]))
            if n_range > 0
            else price * 0.015
        )
        low_est = max(0.0, price - avg_spread * 0.6)
        high_est = price + avg_spread * 0.6

        dec = 4 if category == "Currency" and "JPY" not in display_name else 2
        currency_code = meta.get("currency", "USD")
        sign = "+" if chg_pct >= 0 else ""

        return "\n".join([
            f"{display_name} ({symbol})",
            f"Asset Class: {category} | Currency: {currency_code}",
            "--------------------",
            "Directional Probabilities:",
            f"- Bullish: {bull_prob:.1f}% | Bearish: {bear_prob:.1f}%",
            f"- Suggested Bias: {bias}",
            "",
            "Price & Technicals:",
            f"- Last Price: {price:.{dec}f} ({sign}{chg_pct:.2f}%)",
            f"- Est. Daily Range: {low_est:.{dec}f} - {high_est:.{dec}f}",
            f"- 5D / 20D Avg: {sma5:.{dec}f} / {sma20:.{dec}f}",
            f"- 14D RSI: {rsi:.1f}",
        ])
    except Exception as exc:
        logging.error("Market lookup error (%s): %s", symbol, exc)
        return (
            f"Could not fetch live market data for '{raw_input}'. "
            "Check the ticker/pair symbol and try again."
        )


def estimate_xg_from_probs(p_home: float, p_away: float) -> tuple[float, float]:
    diff = (p_home - p_away) / 100.0
    total_xg = clamp_prob(2.55 + abs(diff) * 0.65, 1.8, 3.6)
    share_h = clamp_prob(50.0 + diff * 42.0, 12.0, 88.0) / 100.0
    h_xg = max(0.25, total_xg * share_h)
    a_xg = max(0.20, total_xg * (1.0 - share_h))
    return h_xg, a_xg


def up_lead_probs(team_xg: float, opp_xg: float) -> tuple[float, float]:
    t_xg = max(0.05, team_xg)
    o_xg = max(0.05, opp_xg)

    p_ge1 = (1.0 - math.exp(-t_xg)) * 100.0
    p_ge2 = (1.0 - math.exp(-t_xg) * (1.0 + t_xg)) * 100.0

    gap = t_xg - o_xg
    edge_1 = 1.0 / (1.0 + math.exp(-1.15 * gap))
    edge_2 = 1.0 / (1.0 + math.exp(-1.35 * (gap - 0.15)))

    up1 = clamp_prob(0.55 * p_ge1 + 0.45 * (edge_1 * 100.0), 2.0, 96.0)
    up2 = clamp_prob(0.50 * p_ge2 + 0.50 * (edge_2 * 100.0), 1.0, 90.0)
    return up1, up2


def best_up_picks(
    home_name: str,
    away_name: str,
    home_xg: float,
    away_xg: float,
) -> tuple[str, str]:
    h_1up, h_2up = up_lead_probs(home_xg, away_xg)
    a_1up, a_2up = up_lead_probs(away_xg, home_xg)

    best_1up = (
        f"1UP: {home_name} ({h_1up:.1f}%)"
        if h_1up >= a_1up
        else f"1UP: {away_name} ({a_1up:.1f}%)"
    )
    best_2up = (
        f"2UP: {home_name} ({h_2up:.1f}%)"
        if h_2up >= a_2up
        else f"2UP: {away_name} ({a_2up:.1f}%)"
    )
    return best_1up, best_2up


def best_half_pick(
    home_name: str,
    away_name: str,
    home_xg: float,
    away_xg: float,
) -> str:
    def half_win_prob(t_xg: float, o_xg: float, share: float) -> float:
        t_lam = max(0.05, t_xg * share)
        o_lam = max(0.05, o_xg * share)
        tp = [poisson.pmf(i, t_lam) for i in range(6)]
        op = [poisson.pmf(j, o_lam) for j in range(6)]
        return sum(tp[i] * op[j] for i in range(6) for j in range(6) if i > j) * 100

    h_1h = half_win_prob(home_xg, away_xg, 0.45)
    h_2h = half_win_prob(home_xg, away_xg, 0.55)
    h_either = clamp_prob((1 - (1 - h_1h / 100) * (1 - h_2h / 100)) * 100, 2.0, 96.0)

    a_1h = half_win_prob(away_xg, home_xg, 0.45)
    a_2h = half_win_prob(away_xg, home_xg, 0.55)
    a_either = clamp_prob((1 - (1 - a_1h / 100) * (1 - a_2h / 100)) * 100, 2.0, 96.0)

    candidates = [
        (h_either, f"{home_name} to win either half ({h_either:.1f}%)"),
        (a_either, f"{away_name} to win either half ({a_either:.1f}%)"),
        (h_1h, f"{home_name} to win 1st half ({h_1h:.1f}%)"),
        (h_2h, f"{home_name} to win 2nd half ({h_2h:.1f}%)"),
        (a_1h, f"{away_name} to win 1st half ({a_1h:.1f}%)"),
        (a_2h, f"{away_name} to win 2nd half ({a_2h:.1f}%)"),
    ]
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


def build_clean_picks(
    home_name: str,
    away_name: str,
    p_home: float,
    p_draw: float,
    p_away: float,
    home_xg: float,
    away_xg: float,
    over_probs: dict,
) -> list:
    picks = []
    dc_1x = clamp_prob(p_home + p_draw, 1.0, 99.0)
    dc_x2 = clamp_prob(p_away + p_draw, 1.0, 99.0)
    total_xg = home_xg + away_xg

    h_1up, h_2up = up_lead_probs(home_xg, away_xg)
    a_1up, a_2up = up_lead_probs(away_xg, home_xg)

    if p_home >= 55 and p_home >= p_away + 15:
        main_pick = (
            f"Home Win ({home_name}) + Over 1.5 Goals ({p_home:.1f}%)"
            if over_probs.get(1.5, 0) >= 65
            else f"Home Win ({home_name}) ({p_home:.1f}%)"
        )
    elif p_away >= 55 and p_away >= p_home + 15:
        main_pick = (
            f"Away Win ({away_name}) + Over 1.5 Goals ({p_away:.1f}%)"
            if over_probs.get(1.5, 0) >= 65
            else f"Away Win ({away_name}) ({p_away:.1f}%)"
        )
    elif p_draw >= 33 and abs(p_home - p_away) <= 8:
        main_pick = f"Draw (X) ({p_draw:.1f}%)"
    else:
        if dc_1x >= dc_x2:
            main_pick = (
                f"1X + Over 1.5 Goals ({dc_1x:.1f}%)"
                if over_probs.get(1.5, 0) >= 65
                else f"1X ({dc_1x:.1f}%)"
            )
        else:
            main_pick = (
                f"X2 + Over 1.5 Goals ({dc_x2:.1f}%)"
                if over_probs.get(1.5, 0) >= 65
                else f"X2 ({dc_x2:.1f}%)"
            )
    picks.append(main_pick)

    if total_xg > 0:
        if max(h_2up, a_2up) >= 52:
            fav_2up = home_name if h_2up >= a_2up else away_name
            picks.append(f"2UP: {fav_2up} ({max(h_2up, a_2up):.1f}%)")
        elif over_probs.get(2.5, 0) >= 58:
            picks.append(f"Over 2.5 Goals ({over_probs[2.5]:.1f}%)")
        elif over_probs.get(1.5, 0) >= 70:
            picks.append(f"Over 1.5 Goals ({over_probs[1.5]:.1f}%)")
        elif over_probs.get(2.5, 0) < 42:
            picks.append(f"Under 2.5 Goals ({100 - over_probs[2.5]:.1f}%)")
        else:
            fav_1up = home_name if h_1up >= a_1up else away_name
            picks.append(f"1UP: {fav_1up} ({max(h_1up, a_1up):.1f}%)")

    return picks


def analyze_football_fixture(fixture: dict) -> str:
    fix_id = fixture["fixture"]["id"]
    fix_date = fixture["fixture"]["date"][:16].replace("T", " ") + " UTC"
    league_name = fixture["league"]["name"]
    home_team = fixture["teams"]["home"]
    away_team = fixture["teams"]["away"]

    pred_list = api_get("football", "predictions", {"fixture": fix_id})
    pred_data = pred_list[0] if pred_list else None

    lines = [
        f"{home_team['name']} vs {away_team['name']}",
        f"{league_name} | {fix_date}",
        "--------------------",
    ]

    home_xg = 0.0
    away_xg = 0.0
    p_home = 0.0
    p_draw = 0.0
    p_away = 0.0

    if pred_data:
        pct = pred_data["predictions"]["percent"]
        p_home = clamp_prob(parse_pct(pct.get("home")), 1.0, 96.0)
        p_draw = clamp_prob(parse_pct(pct.get("draw")), 1.0, 80.0)
        p_away = clamp_prob(parse_pct(pct.get("away")), 1.0, 96.0)

        dc_1x = clamp_prob(p_home + p_draw, 1.0, 99.0)
        dc_x2 = clamp_prob(p_away + p_draw, 1.0, 99.0)
        top_dc = f"1X ({dc_1x:.1f}%)" if dc_1x >= dc_x2 else f"X2 ({dc_x2:.1f}%)"

        lines.extend([
            "Win Probabilities:",
            f"- {home_team['name']}: {p_home:.1f}% | Draw: {p_draw:.1f}% | {away_team['name']}: {p_away:.1f}%",
            f"- Best Double Chance: {top_dc}",
            "",
        ])

        try:
            hg = pred_data["teams"]["home"]["league"]["goals"]
            ag = pred_data["teams"]["away"]["league"]["goals"]
            h_for = float(hg["for"]["average"].get("home") or hg["for"]["average"].get("total") or 0)
            h_ag = float(hg["against"]["average"].get("home") or hg["against"]["average"].get("total") or 0)
            a_for = float(ag["for"]["average"].get("away") or ag["for"]["average"].get("total") or 0)
            a_ag = float(ag["against"]["average"].get("away") or ag["against"]["average"].get("total") or 0)
            if (h_for + a_ag) > 0 and (a_for + h_ag) > 0:
                home_xg = (h_for + a_ag) / 2
                away_xg = (a_for + h_ag) / 2
        except Exception:
            pass

    if (home_xg <= 0 or away_xg <= 0) and (p_home > 0 or p_away > 0):
        home_xg, away_xg = estimate_xg_from_probs(p_home, p_away)

    if home_xg > 0 or away_xg > 0:
        max_g = 7
        hp = [poisson.pmf(i, home_xg) for i in range(max_g)]
        ap = [poisson.pmf(i, away_xg) for i in range(max_g)]
        matrix = np.outer(hp, ap)

        over_probs = {
            th: clamp_prob(
                sum(matrix[h][a] for h in range(max_g) for a in range(max_g) if h + a > th) * 100,
                1.0,
                99.0,
            )
            for th in (0.5, 1.5, 2.5, 3.5)
        }
        btts = clamp_prob(
            sum(matrix[h][a] for h in range(max_g) for a in range(max_g) if h > 0 and a > 0) * 100,
            1.0,
            98.0,
        )

        total_pmf = [
            (
                g_tot,
                clamp_prob(
                    sum(matrix[h][a] for h in range(max_g) for a in range(max_g) if h + a == g_tot) * 100,
                    0.5,
                    90.0,
                ),
            )
            for g_tot in range(7)
        ]
        best_exact_g, best_exact_p = max(total_pmf, key=lambda x: x[1])

        total_xg = home_xg + away_xg
        low_g = max(0, math.floor(total_xg - 0.85))
        high_g = max(low_g + 1, math.ceil(total_xg + 0.85))

        flat_idx = np.argsort(matrix.ravel())[::-1][:2]
        top_scores = ", ".join(
            f"{i // max_g}-{i % max_g} ({clamp_prob(matrix.ravel()[i] * 100, 0.5, 85.0):.1f}%)"
            for i in flat_idx
        )

        closeness = 1.0 - min(1.0, abs(p_home - p_away) / 100.0)
        est_cards = round(3.4 + closeness * 0.6, 1)

        picks = build_clean_picks(
            home_team["name"],
            away_team["name"],
            p_home,
            p_draw,
            p_away,
            home_xg,
            away_xg,
            over_probs,
        )
        best_1up, best_2up = best_up_picks(home_team["name"], away_team["name"], home_xg, away_xg)
        half_pick = best_half_pick(home_team["name"], away_team["name"], home_xg, away_xg)

        lines.extend([
            "Suggested Picks:",
            *[f"- {pk}" for pk in picks],
            "",
            "1UP & 2UP Leans:",
            f"- {best_1up}",
            f"- {best_2up}",
            "",
            "Goals & Outcomes:",
            f"- xG: {home_xg:.2f} - {away_xg:.2f} | Goal Range: {low_g}-{high_g}",
            f"- Exact Goals Lean: {best_exact_g} ({best_exact_p:.1f}%)",
            f"- Over/Under: O1.5 {over_probs[1.5]:.1f}% | O2.5 {over_probs[2.5]:.1f}% | BTTS {btts:.1f}%",
            f"- Top Scorelines: {top_scores}",
            "",
            "Half & Cards:",
            f"- Best Half Lean: {half_pick}",
            f"- Yellow Cards (Est.): ~{est_cards}",
        ])
    elif not pred_data:
        lines.append("Detailed stats are not yet available for this fixture.")

    return "\n".join(lines)


def find_football_match(t1: str, t2: str):
    r1 = api_get("football", "teams", {"search": t1})
    r2 = api_get("football", "teams", {"search": t2})
    if not r1 or not r2:
        return None
    id1, id2 = r1[0]["team"]["id"], r2[0]["team"]["id"]

    now_utc = datetime.now(timezone.utc)
    for offset in range(0, 4):
        d_str = (now_utc + timedelta(days=offset)).strftime("%Y-%m-%d")
        for fix in api_get("football", "fixtures", {"date": d_str}):
            if {fix["teams"]["home"]["id"], fix["teams"]["away"]["id"]} == {id1, id2}:
                return fix

    for fix in api_get("football", "fixtures", {"team": id1, "next": 15}):
        if {fix["teams"]["home"]["id"], fix["teams"]["away"]["id"]} == {id1, id2}:
            return fix
    return None


def extract_odds_pair(sport: str, param_key: str, match_id) -> tuple[float | None, float | None]:
    if not match_id:
        return None, None
    odds_data = api_get(sport, "odds", {param_key: match_id})
    if not odds_data:
        return None, None
    try:
        bets = odds_data[0]["bookmakers"][0]["bets"]
        for b in bets:
            if any(k in b.get("name", "") for k in ("Home/Away", "Moneyline", "Winner", "Match Winner")):
                vals = {
                    str(v.get("value", "")).strip(): float(v["odd"])
                    for v in b.get("values", [])
                    if v.get("odd")
                }
                if "Home" in vals and "Away" in vals and vals["Home"] > 1 and vals["Away"] > 1:
                    inv_h, inv_a = 1.0 / vals["Home"], 1.0 / vals["Away"]
                    tot = inv_h + inv_a
                    ph = clamp_prob((inv_h / tot) * 100.0, 2.0, 96.0)
                    return ph, clamp_prob(100.0 - ph, 2.0, 96.0)
                numeric_odds = [
                    float(v["odd"]) for v in b.get("values", []) if float(v.get("odd", 0)) > 1.0
                ]
                if len(numeric_odds) >= 2:
                    inv1, inv2 = 1.0 / numeric_odds[0], 1.0 / numeric_odds[1]
                    p1 = clamp_prob((inv1 / (inv1 + inv2)) * 100.0, 2.0, 96.0)
                    return p1, clamp_prob(100.0 - p1, 2.0, 96.0)
    except Exception:
        pass
    return None, None


def analyze_basketball_game(game: dict) -> str:
    game_id = game.get("id")
    g_date = str(game.get("date", ""))[:16].replace("T", " ") + " UTC"
    league = game.get("league", {}).get("name", "Basketball")
    league_id = game.get("league", {}).get("id")
    season = game.get("league", {}).get("season")
    home = game["teams"]["home"]
    away = game["teams"]["away"]

    lines = [
        f"{home['name']} vs {away['name']}",
        f"{league} | {g_date}",
        "--------------------",
    ]

    h_exp = 0.0
    a_exp = 0.0
    if league_id and season:
        h_stats = api_get("basketball", "statistics", {"league": league_id, "season": season, "team": home["id"]})
        a_stats = api_get("basketball", "statistics", {"league": league_id, "season": season, "team": away["id"]})
        if isinstance(h_stats, dict) and isinstance(a_stats, dict):
            try:
                h_for = float(h_stats["points"]["for"]["average"].get("home") or h_stats["points"]["for"]["average"]["all"] or 0)
                h_ag = float(h_stats["points"]["against"]["average"].get("home") or h_stats["points"]["against"]["average"]["all"] or 0)
                a_for = float(a_stats["points"]["for"]["average"].get("away") or a_stats["points"]["for"]["average"]["all"] or 0)
                a_ag = float(a_stats["points"]["against"]["average"].get("away") or a_stats["points"]["against"]["average"]["all"] or 0)
                if (h_for + a_ag) > 0 and (a_for + h_ag) > 0:
                    h_exp = (h_for + a_ag) / 2
                    a_exp = (a_for + h_ag) / 2
            except Exception:
                pass

    home_prob, away_prob = extract_odds_pair("basketball", "game", game_id)
    if home_prob is None and h_exp > 0 and a_exp > 0:
        diff = h_exp - a_exp
        home_prob = clamp_prob(norm.cdf(diff / 9.5) * 100, 2.0, 96.0)
        away_prob = clamp_prob(100.0 - home_prob, 2.0, 96.0)

    if home_prob is not None:
        fav = home["name"] if home_prob >= away_prob else away["name"]
        fav_pct = max(home_prob, away_prob)
        lines.extend([
            "Win Probabilities:",
            f"- {home['name']}: {home_prob:.1f}% | {away['name']}: {away_prob:.1f}%",
            f"- Suggested Pick: {fav} ({fav_pct:.1f}%)",
            "",
        ])

    if h_exp > 0 and a_exp > 0:
        tot_pts = h_exp + a_exp
        margin = h_exp - a_exp
        spread_str = f"{home['name']} -{margin:.1f}" if margin >= 0 else f"{away['name']} -{abs(margin):.1f}"
        lines.extend([
            "Points Outlook:",
            f"- Projected Score: {h_exp:.0f} - {a_exp:.0f}",
            f"- Predicted Total Range: {int(tot_pts - 8)} - {int(tot_pts + 8)} pts",
            f"- Spread Lean: {spread_str}",
        ])
    elif home_prob is None:
        lines.append("Detailed basketball stats/odds are not yet posted for this game.")

    return "\n".join(lines)


def find_basketball_match(t1: str, t2: str):
    r1 = api_get("basketball", "teams", {"search": t1})
    r2 = api_get("basketball", "teams", {"search": t2})
    if not r1 or not r2:
        return None
    id1, id2 = r1[0]["id"], r2[0]["id"]

    now_utc = datetime.now(timezone.utc)
    for offset in range(0, 4):
        d_str = (now_utc + timedelta(days=offset)).strftime("%Y-%m-%d")
        for g in api_get("basketball", "games", {"date": d_str}):
            if {g["teams"]["home"]["id"], g["teams"]["away"]["id"]} == {id1, id2}:
                return g
    return None


def analyze_volleyball_game(game: dict) -> str:
    game_id = game.get("id")
    g_date = str(game.get("date", ""))[:16].replace("T", " ") + " UTC"
    league = game.get("league", {}).get("name", "Volleyball")
    home = game["teams"]["home"]
    away = game["teams"]["away"]

    home_prob, away_prob = extract_odds_pair("volleyball", "game", game_id)
    if home_prob is None:
        home_prob = 54.0
        away_prob = 46.0

    fav = home["name"] if home_prob >= away_prob else away["name"]
    fav_pct = max(home_prob, away_prob)
    set_lean = "3-0 / 3-1 Sets" if fav_pct >= 68.0 else "Competitive Sets (Over 3.5 Sets)"

    return "\n".join([
        f"{home['name']} vs {away['name']}",
        f"{league} | {g_date}",
        "--------------------",
        "Win Probabilities:",
        f"- {home['name']}: {home_prob:.1f}% | {away['name']}: {away_prob:.1f}%",
        f"- Suggested Pick: {fav} ({fav_pct:.1f}%)",
        "",
        "Match Outlook:",
        f"- Set Lean: {set_lean}",
    ])


def find_volleyball_match(t1: str, t2: str):
    now_utc = datetime.now(timezone.utc)
    for offset in range(0, 4):
        d_str = (now_utc + timedelta(days=offset)).strftime("%Y-%m-%d")
        for g in api_get("volleyball", "games", {"date": d_str}):
            h_name = g.get("teams", {}).get("home", {}).get("name", "").lower()
            a_name = g.get("teams", {}).get("away", {}).get("name", "").lower()
            if (t1 in h_name and t2 in a_name) or (t1 in a_name and t2 in h_name):
                return g
    return None


def analyze_rugby_game(game: dict) -> str:
    game_id = game.get("id")
    g_date = str(game.get("date", ""))[:16].replace("T", " ") + " UTC"
    league = game.get("league", {}).get("name", "Rugby")
    home = game["teams"]["home"]
    away = game["teams"]["away"]

    home_prob, away_prob = extract_odds_pair("rugby", "game", game_id)
    if home_prob is None:
        home_prob = 55.0
        away_prob = 45.0

    fav = home["name"] if home_prob >= away_prob else away["name"]
    fav_pct = max(home_prob, away_prob)
    diff = (home_prob - away_prob) / 100.0
    h_pts = max(12.0, 26.0 + diff * 16.0)
    a_pts = max(10.0, 22.0 - diff * 14.0)
    tot_pts = h_pts + a_pts

    return "\n".join([
        f"{home['name']} vs {away['name']}",
        f"{league} | {g_date}",
        "--------------------",
        "Win Probabilities:",
        f"- {home['name']}: {home_prob:.1f}% | {away['name']}: {away_prob:.1f}%",
        f"- Suggested Pick: {fav} ({fav_pct:.1f}%)",
        "",
        "Points Outlook:",
        f"- Projected Score: {h_pts:.0f} - {a_pts:.0f}",
        f"- Predicted Total Range: {int(tot_pts - 8)} - {int(tot_pts + 8)} pts",
    ])


def find_rugby_match(t1: str, t2: str):
    now_utc = datetime.now(timezone.utc)
    for offset in range(0, 4):
        d_str = (now_utc + timedelta(days=offset)).strftime("%Y-%m-%d")
        for g in api_get("rugby", "games", {"date": d_str}):
            h_name = g.get("teams", {}).get("home", {}).get("name", "").lower()
            a_name = g.get("teams", {}).get("away", {}).get("name", "").lower()
            if (t1 in h_name and t2 in a_name) or (t1 in a_name and t2 in h_name):
                return g
    return None


def analyze_hockey_game(game: dict) -> str:
    game_id = game.get("id")
    g_date = str(game.get("date", ""))[:16].replace("T", " ") + " UTC"
    league = game.get("league", {}).get("name", "Hockey")
    home = game["teams"]["home"]
    away = game["teams"]["away"]

    home_prob, away_prob = extract_odds_pair("hockey", "game", game_id)
    if home_prob is None:
        home_prob = 53.0
        away_prob = 47.0

    fav = home["name"] if home_prob >= away_prob else away["name"]
    fav_pct = max(home_prob, away_prob)
    diff = (home_prob - away_prob) / 100.0
    h_g = max(1.5, 3.2 + diff * 1.4)
    a_g = max(1.2, 2.9 - diff * 1.2)
    tot_g = h_g + a_g

    return "\n".join([
        f"{home['name']} vs {away['name']}",
        f"{league} | {g_date}",
        "--------------------",
        "Win Probabilities:",
        f"- {home['name']}: {home_prob:.1f}% | {away['name']}: {away_prob:.1f}%",
        f"- Suggested Pick: {fav} ({fav_pct:.1f}%)",
        "",
        "Goals Outlook:",
        f"- Projected Score: {h_g:.1f} - {a_g:.1f}",
        f"- Predicted Total Range: {max(2, int(tot_g - 1.5))} - {int(tot_g + 2.0)} goals",
    ])


def find_hockey_match(t1: str, t2: str):
    now_utc = datetime.now(timezone.utc)
    for offset in range(0, 4):
        d_str = (now_utc + timedelta(days=offset)).strftime("%Y-%m-%d")
        for g in api_get("hockey", "games", {"date": d_str}):
            h_name = g.get("teams", {}).get("home", {}).get("name", "").lower()
            a_name = g.get("teams", {}).get("away", {}).get("name", "").lower()
            if (t1 in h_name and t2 in a_name) or (t1 in a_name and t2 in h_name):
                return g
    return None


def get_items_for_date(sport: str, date_str: str, include_day_tag: bool = False) -> list[tuple[str, int]]:
    items: list[tuple[str, int]] = []
    prefix = f"[{date_str[5:]}] " if include_day_tag else ""
    if sport == "football":
        fixtures = api_get("football", "fixtures", {"date": date_str})
        featured = [f for f in fixtures if f.get("league", {}).get("id") in FOOTBALL_FEATURED]
        others = [f for f in fixtures if f.get("league", {}).get("id") not in FOOTBALL_FEATURED]
        for fix in featured + others:
            label = f"{prefix}{fix['teams']['home']['name']} vs {fix['teams']['away']['name']}"[:58]
            items.append((label, int(fix["fixture"]["id"])))
    elif sport == "basketball":
        games = api_get("basketball", "games", {"date": date_str})
        featured = [g for g in games if g.get("league", {}).get("id") in BASKETBALL_FEATURED]
        others = [g for g in games if g.get("league", {}).get("id") not in BASKETBALL_FEATURED]
        for g in featured + others:
            label = f"{prefix}{g['teams']['home']['name']} vs {g['teams']['away']['name']}"[:58]
            items.append((label, int(g["id"])))
    elif sport in ("volleyball", "rugby", "hockey"):
        games = api_get(sport, "games", {"date": date_str})
        for g in games:
            h_name = g.get("teams", {}).get("home", {}).get("name", "Home")
            a_name = g.get("teams", {}).get("away", {}).get("name", "Away")
            label = f"{prefix}{h_name} vs {a_name}"[:58]
            items.append((label, int(g["id"])))
    return items


def get_upcoming_items(sport: str, days_ahead: int = UPCOMING_DAYS_AHEAD) -> list[tuple[str, int]]:
    now_utc = datetime.now(timezone.utc)
    combined: list[tuple[str, int]] = []
    seen_ids: set[int] = set()
    for offset in range(1, days_ahead + 1):
        d_str = (now_utc + timedelta(days=offset)).strftime("%Y-%m-%d")
        for label, match_id in get_items_for_date(sport, d_str, include_day_tag=True):
            if match_id not in seen_ids:
                seen_ids.add(match_id)
                combined.append((label, match_id))
    return combined


def get_saved_pairs(context: ContextTypes.DEFAULT_TYPE) -> list[dict]:
    pairs = context.user_data.get("saved_pairs")
    if not isinstance(pairs, list):
        pairs = []
        context.user_data["saved_pairs"] = pairs
    return pairs


async def run_pair_analysis(
    message,
    sport: str,
    pair_text: str,
    reply_markup: InlineKeyboardMarkup,
):
    cleaned = pair_text.strip()
    if " vs " in cleaned.lower():
        t1, t2 = [x.strip() for x in cleaned.lower().split(" vs ", 1)]
        sport_label, _ = SPORTS_META[sport]
        msg = await message.reply_text(f"Analyzing {sport_label} pair: {t1.title()} vs {t2.title()}...")
        if sport == "football":
            fix = find_football_match(t1, t2)
            report = (
                analyze_football_fixture(fix)
                if fix
                else f"No upcoming Football fixture found for {t1.title()} vs {t2.title()}."
            )
        elif sport == "basketball":
            game = find_basketball_match(t1, t2)
            report = (
                analyze_basketball_game(game)
                if game
                else f"No upcoming Basketball game found for {t1.title()} vs {t2.title()}."
            )
        elif sport == "volleyball":
            game = find_volleyball_match(t1, t2)
            report = (
                analyze_volleyball_game(game)
                if game
                else f"No upcoming Volleyball game found for {t1.title()} vs {t2.title()}."
            )
        elif sport == "rugby":
            game = find_rugby_match(t1, t2)
            report = (
                analyze_rugby_game(game)
                if game
                else f"No upcoming Rugby game found for {t1.title()} vs {t2.title()}."
            )
        else:
            game = find_hockey_match(t1, t2)
            report = (
                analyze_hockey_game(game)
                if game
                else f"No upcoming Hockey game found for {t1.title()} vs {t2.title()}."
            )
        await msg.edit_text(report, reply_markup=reply_markup)
    else:
        msg = await message.reply_text(f"Analyzing market pair/asset: {cleaned.upper()}...")
        report = analyze_market_asset(cleaned)
        await msg.edit_text(report, reply_markup=reply_markup)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    saved_pairs = get_saved_pairs(context)
    context.user_data.clear()
    context.user_data["sport"] = "football"
    context.user_data["saved_pairs"] = saved_pairs
    await update.message.reply_text(
        WELCOME_TEXT,
        reply_markup=main_sport_keyboard(),
    )


async def about_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        ABOUT_TEXT,
        reply_markup=back_to_menu_keyboard(),
    )


async def commands_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        COMMANDS_TEXT,
        reply_markup=back_to_menu_keyboard(),
    )


async def addpair_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    sport = context.user_data.get("sport", "football")
    raw = " ".join(context.args).strip()
    if not raw:
        context.user_data["awaiting_addpair"] = True
        await update.message.reply_text(
            "Send the matchup or market pair you want to add.\n\n"
            "Examples:\n"
            "- Arsenal vs Chelsea\n"
            "- Gold (or XAU/USD)\n"
            "- EUR/USD\n"
            "- BTC/USD\n"
            "- AAPL",
            reply_markup=back_to_menu_keyboard(),
        )
        return

    pairs = get_saved_pairs(context)
    entry_type = "sport" if " vs " in raw.lower() else "market"
    if not any(p.get("value", "").lower() == raw.lower() for p in pairs):
        pairs.append({"value": raw, "type": entry_type, "sport": sport})

    await update.message.reply_text(f"Added '{raw}' to your saved pairs.")
    await run_pair_analysis(update.message, sport, raw, sport_action_keyboard(sport))


async def pairs_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pairs = get_saved_pairs(context)
    if not pairs:
        await update.message.reply_text(
            "You have no saved pairs yet.\nUse /addpair Arsenal vs Chelsea, /addpair Gold, or /addpair EUR/USD.",
            reply_markup=main_sport_keyboard(),
        )
        return

    keyboard = [
        [InlineKeyboardButton(f"Analyze: {p['value']}"[:58], callback_data=f"pairrun:{idx}")]
        for idx, p in enumerate(pairs[:15])
    ]
    keyboard.append([
        InlineKeyboardButton("Add Pair", callback_data="pairs:ask"),
        InlineKeyboardButton("Clear All", callback_data="pairs:clear"),
    ])
    keyboard.append([InlineKeyboardButton("Back to Menu", callback_data="menu:main")])
    await update.message.reply_text(
        "Your Saved Pairs (tap one to analyze):",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def predict_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    sport = context.user_data.get("sport", "football")
    text = " ".join(context.args)
    if " vs " not in text.lower():
        await update.message.reply_text(
            f"Current sport: {SPORTS_META[sport][0]}\n"
            f"Send: /predict Team A vs Team B\n"
            f"Or tap /start to switch sports.",
            reply_markup=sport_action_keyboard(sport),
        )
        return
    await run_manual_prediction(update, sport, text)


async def text_matchup_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = (update.message.text or "").strip()
    sport = context.user_data.get("sport", "football")

    if context.user_data.get("awaiting_addpair"):
        context.user_data["awaiting_addpair"] = False
        if not text:
            await update.message.reply_text("Please send a valid matchup, ticker, or pair.")
            return
        pairs = get_saved_pairs(context)
        entry_type = "sport" if " vs " in text.lower() else "market"
        if not any(p.get("value", "").lower() == text.lower() for p in pairs):
            pairs.append({"value": text, "type": entry_type, "sport": sport})
        await update.message.reply_text(f"Added '{text}' to your saved pairs.")
        await run_pair_analysis(update.message, sport, text, sport_action_keyboard(sport))
        return

    if not context.user_data.get("awaiting_predict"):
        return
    if " vs " not in text.lower():
        await update.message.reply_text("Please use the format: Team A vs Team B")
        return
    context.user_data["awaiting_predict"] = False
    await run_manual_prediction(update, sport, text)


async def run_manual_prediction(update: Update, sport: str, query_text: str):
    t1, t2 = [x.strip() for x in query_text.lower().split(" vs ", 1)]
    sport_label, _ = SPORTS_META[sport]
    msg = await update.message.reply_text(f"Analyzing {sport_label}: {t1.title()} vs {t2.title()}...")

    if sport == "football":
        fix = find_football_match(t1, t2)
        report = (
            analyze_football_fixture(fix)
            if fix
            else f"No upcoming Football fixture found for {t1.title()} vs {t2.title()}."
        )
    elif sport == "basketball":
        game = find_basketball_match(t1, t2)
        report = (
            analyze_basketball_game(game)
            if game
            else f"No upcoming Basketball game found for {t1.title()} vs {t2.title()}."
        )
    elif sport == "volleyball":
        game = find_volleyball_match(t1, t2)
        report = (
            analyze_volleyball_game(game)
            if game
            else f"No upcoming Volleyball game found for {t1.title()} vs {t2.title()}."
        )
    elif sport == "rugby":
        game = find_rugby_match(t1, t2)
        report = (
            analyze_rugby_game(game)
            if game
            else f"No upcoming Rugby game found for {t1.title()} vs {t2.title()}."
        )
    else:
        game = find_hockey_match(t1, t2)
        report = (
            analyze_hockey_game(game)
            if game
            else f"No upcoming Hockey game found for {t1.title()} vs {t2.title()}."
        )

    await msg.edit_text(report, reply_markup=sport_action_keyboard(sport))


async def button_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data or ""

    if data == "menu:main":
        saved_pairs = get_saved_pairs(context)
        context.user_data.clear()
        context.user_data["sport"] = "football"
        context.user_data["saved_pairs"] = saved_pairs
        await query.edit_message_text(
            WELCOME_TEXT,
            reply_markup=main_sport_keyboard(),
        )
        return

    if data == "info:about":
        await query.edit_message_text(
            ABOUT_TEXT,
            reply_markup=back_to_menu_keyboard(),
        )
        return

    if data == "info:commands":
        await query.edit_message_text(
            COMMANDS_TEXT,
            reply_markup=back_to_menu_keyboard(),
        )
        return

    if data == "pairs:ask":
        context.user_data["awaiting_addpair"] = True
        context.user_data["awaiting_predict"] = False
        await query.edit_message_text(
            "Add a Sports Matchup or Market Pair\n\n"
            "Type one of these and send:\n"
            "- Arsenal vs Chelsea\n"
            "- Gold (or XAU/USD)\n"
            "- EUR/USD\n"
            "- BTC/USD\n"
            "- AAPL",
            reply_markup=back_to_menu_keyboard(),
        )
        return

    if data == "pairs:clear":
        context.user_data["saved_pairs"] = []
        await query.edit_message_text(
            "Cleared all saved pairs.",
            reply_markup=main_sport_keyboard(),
        )
        return

    if data == "pairs:list":
        pairs = get_saved_pairs(context)
        if not pairs:
            await query.edit_message_text(
                "No saved pairs yet. Tap 'Add Pair (Sports/Markets)' to add one.",
                reply_markup=main_sport_keyboard(),
            )
            return
        keyboard = [
            [InlineKeyboardButton(f"Analyze: {p['value']}"[:58], callback_data=f"pairrun:{idx}")]
            for idx, p in enumerate(pairs[:15])
        ]
        keyboard.append([
            InlineKeyboardButton("Add Pair", callback_data="pairs:ask"),
            InlineKeyboardButton("Clear All", callback_data="pairs:clear"),
        ])
        keyboard.append([InlineKeyboardButton("Back to Menu", callback_data="menu:main")])
        await query.edit_message_text(
            "Saved Pairs (tap one to analyze):",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return

    if data.startswith("pairrun:"):
        idx = int(data.split(":", 1)[1])
        pairs = get_saved_pairs(context)
        if idx < 0 or idx >= len(pairs):
            await query.edit_message_text("Saved pair not found.", reply_markup=main_sport_keyboard())
            return
        item = pairs[idx]
        sport = item.get("sport") or context.user_data.get("sport", "football")
        val = item["value"]
        if " vs " in val.lower():
            t1, t2 = [x.strip() for x in val.lower().split(" vs ", 1)]
            sport_label, _ = SPORTS_META[sport]
            await query.edit_message_text(f"Analyzing {sport_label}: {t1.title()} vs {t2.title()}...")
            if sport == "football":
                fix = find_football_match(t1, t2)
                report = analyze_football_fixture(fix) if fix else f"No upcoming Football fixture found for {t1.title()} vs {t2.title()}."
            elif sport == "basketball":
                game = find_basketball_match(t1, t2)
                report = analyze_basketball_game(game) if game else f"No upcoming Basketball game found for {t1.title()} vs {t2.title()}."
            elif sport == "volleyball":
                game = find_volleyball_match(t1, t2)
                report = analyze_volleyball_game(game) if game else f"No upcoming Volleyball game found for {t1.title()} vs {t2.title()}."
            elif sport == "rugby":
                game = find_rugby_match(t1, t2)
                report = analyze_rugby_game(game) if game else f"No upcoming Rugby game found for {t1.title()} vs {t2.title()}."
            else:
                game = find_hockey_match(t1, t2)
                report = analyze_hockey_game(game) if game else f"No upcoming Hockey game found for {t1.title()} vs {t2.title()}."
        else:
            await query.edit_message_text(f"Analyzing market pair/asset: {val.upper()}...")
            report = analyze_market_asset(val)

        nav = InlineKeyboardMarkup([
            [InlineKeyboardButton("Back to My Pairs", callback_data="pairs:list")],
            [InlineKeyboardButton("Back to Menu", callback_data="menu:main")],
        ])
        await query.edit_message_text(report, reply_markup=nav)
        return

    if data.startswith("sport:"):
        sport = data.split(":", 1)[1]
        if sport not in SPORTS_META:
            sport = "football"
        context.user_data["sport"] = sport
        context.user_data["awaiting_predict"] = False
        context.user_data["awaiting_addpair"] = False
        sport_label, _ = SPORTS_META[sport]
        await query.edit_message_text(
            f"{sport_label} Selected\n\nChoose an option below:",
            reply_markup=sport_action_keyboard(sport),
        )
        return

    if data.startswith("askpred:"):
        sport = data.split(":", 1)[1]
        if sport not in SPORTS_META:
            sport = "football"
        context.user_data["sport"] = sport
        context.user_data["awaiting_predict"] = True
        context.user_data["awaiting_addpair"] = False
        sport_label, example = SPORTS_META[sport]
        await query.edit_message_text(
            f"Predict {sport_label} Matchup\n\n"
            f"Type {example} or send:\n/predict {example}",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("Back", callback_data=f"sport:{sport}")],
            ]),
        )
        return

    if data.startswith("today:"):
        parts = data.split(":")
        sport = parts[1] if len(parts) > 1 and parts[1] in SPORTS_META else "football"
        page = int(parts[2]) if len(parts) > 2 else 0
        context.user_data["sport"] = sport
        date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        sport_label, _ = SPORTS_META[sport]

        if page == 0:
            await query.edit_message_text(f"Loading today's {sport_label} fixtures ({date_str})...")

        items = get_items_for_date(sport, date_str, include_day_tag=False)
        if not items:
            await query.edit_message_text(
                f"No {sport_label} fixtures scheduled for {date_str}.",
                reply_markup=sport_action_keyboard(sport),
            )
            return

        total_pages = max(1, math.ceil(len(items) / FIXTURES_PER_PAGE))
        page = max(0, min(page, total_pages - 1))
        start_idx = page * FIXTURES_PER_PAGE
        end_idx = start_idx + FIXTURES_PER_PAGE
        page_items = items[start_idx:end_idx]

        keyboard = [
            [InlineKeyboardButton(label, callback_data=f"fix:{sport}:{match_id}")]
            for label, match_id in page_items
        ]

        nav_row = []
        if page > 0:
            nav_row.append(InlineKeyboardButton("Prev", callback_data=f"today:{sport}:{page - 1}"))
        if end_idx < len(items):
            nav_row.append(InlineKeyboardButton("More", callback_data=f"today:{sport}:{page + 1}"))
        if nav_row:
            keyboard.append(nav_row)

        keyboard.append([InlineKeyboardButton("Back", callback_data=f"sport:{sport}")])

        header = f"Today's {sport_label} Fixtures ({date_str})"
        if total_pages > 1:
            header += f" - Page {page + 1}/{total_pages}"

        await query.edit_message_text(
            f"{header}\nTap a match:",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return

    if data.startswith("upcoming:"):
        parts = data.split(":")
        sport = parts[1] if len(parts) > 1 and parts[1] in SPORTS_META else "football"
        page = int(parts[2]) if len(parts) > 2 else 0
        context.user_data["sport"] = sport
        now_utc = datetime.now(timezone.utc)
        start_after_today = (now_utc + timedelta(days=1)).strftime("%Y-%m-%d")
        end_window = (now_utc + timedelta(days=UPCOMING_DAYS_AHEAD)).strftime("%Y-%m-%d")
        sport_label, _ = SPORTS_META[sport]

        if page == 0:
            await query.edit_message_text(
                f"Loading upcoming {sport_label} matches (after today: {start_after_today} to {end_window})..."
            )

        items = get_upcoming_items(sport, days_ahead=UPCOMING_DAYS_AHEAD)
        if not items:
            await query.edit_message_text(
                f"No upcoming {sport_label} matches found after today ({start_after_today} to {end_window}).",
                reply_markup=sport_action_keyboard(sport),
            )
            return

        total_pages = max(1, math.ceil(len(items) / FIXTURES_PER_PAGE))
        page = max(0, min(page, total_pages - 1))
        start_idx = page * FIXTURES_PER_PAGE
        end_idx = start_idx + FIXTURES_PER_PAGE
        page_items = items[start_idx:end_idx]

        keyboard = [
            [InlineKeyboardButton(label, callback_data=f"fix:{sport}:{match_id}")]
            for label, match_id in page_items
        ]

        nav_row = []
        if page > 0:
            nav_row.append(InlineKeyboardButton("Prev", callback_data=f"upcoming:{sport}:{page - 1}"))
        if end_idx < len(items):
            nav_row.append(InlineKeyboardButton("More", callback_data=f"upcoming:{sport}:{page + 1}"))
        if nav_row:
            keyboard.append(nav_row)

        keyboard.append([InlineKeyboardButton("Back", callback_data=f"sport:{sport}")])

        header = f"Upcoming {sport_label} Matches ({start_after_today} to {end_window} UTC)"
        if total_pages > 1:
            header += f" - Page {page + 1}/{total_pages}"

        await query.edit_message_text(
            f"{header}\nTap a match:",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return

    if data.startswith("fix:"):
        _, sport, match_id_str = data.split(":", 2)
        if sport not in SPORTS_META:
            sport = "football"
        match_id = int(match_id_str)
        sport_label, _ = SPORTS_META[sport]
        await query.edit_message_text(f"Analyzing {sport_label} match...")

        if sport == "football":
            res = api_get("football", "fixtures", {"id": match_id})
            report = analyze_football_fixture(res[0]) if res else "Fixture not found."
        elif sport == "basketball":
            res = api_get("basketball", "games", {"id": match_id})
            report = analyze_basketball_game(res[0]) if res else "Game not found."
        elif sport == "volleyball":
            res = api_get("volleyball", "games", {"id": match_id})
            report = analyze_volleyball_game(res[0]) if res else "Game not found."
        elif sport == "rugby":
            res = api_get("rugby", "games", {"id": match_id})
            report = analyze_rugby_game(res[0]) if res else "Game not found."
        else:
            res = api_get("hockey", "games", {"id": match_id})
            report = analyze_hockey_game(res[0]) if res else "Game not found."

        nav = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("Today's Fixtures", callback_data=f"today:{sport}:0"),
                InlineKeyboardButton("Upcoming Matches", callback_data=f"upcoming:{sport}:0"),
            ],
            [InlineKeyboardButton("Change Sport", callback_data="menu:main")],
        ])
        await query.edit_message_text(report, reply_markup=nav)


async def post_init(application: Application):
    await application.bot.set_my_commands([
        BotCommand("start", "Welcome screen and sport menu"),
        BotCommand("predict", "Predict a specific matchup"),
        BotCommand("addpair", "Add & analyze a matchup or market pair"),
        BotCommand("pairs", "View or manage saved pairs"),
        BotCommand("about", "About this bot and how it works"),
        BotCommand("commands", "List all available commands"),
    ])


if __name__ == "__main__":
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    app = Application.builder().token(TELEGRAM_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("about", about_command))
    app.add_handler(CommandHandler("commands", commands_command))
    app.add_handler(CommandHandler("predict", predict_command))
    app.add_handler(CommandHandler("addpair", addpair_command))
    app.add_handler(CommandHandler("pairs", pairs_command))
    app.add_handler(CallbackQueryHandler(button_router))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_matchup_handler))
    print("Multi-Sport Bot is running! Press Ctrl+C to stop.")
    app.run_polling()
 
