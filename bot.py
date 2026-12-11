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

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
API_KEY = os.environ.get("API_SPORTS_KEY", "").strip()
HEADERS = {"x-apisports-key": API_KEY}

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

FOOTBALL_FEATURED = {39, 140, 135, 78, 61, 2, 3, 45, 48, 137, 81, 143}
BASKETBALL_FEATURED = {12, 120, 117, 104, 194, 202}
FIXTURES_PER_PAGE = 10
UPCOMING_DAYS_AHEAD = 3

WELCOME_TEXT = (
    "Welcome to Multi-Sport Match Predictor\n"
    "--------------------\n"
    "Default Sport: Football\n\n"
    "What to do:\n"
    "1. Pick a sport below (Football, Basketball, Volleyball, Rugby, or Hockey).\n"
    "2. Tap Today's Fixtures, Upcoming Matches (after today), or use /predict Team A vs Team B.\n\n"
    "Select an option below to get started:"
)

ABOUT_TEXT = (
    "About Multi-Sport Match Predictor\n"
    "--------------------\n"
    "Description:\n"
    "Covers Football, Basketball, Volleyball, Rugby, and Hockey using API-Sports feeds with Poisson/Normal models.\n\n"
    "Note:\n"
    "All probabilities, ranges, and suggested picks are statistical estimates for informational use only."
)

COMMANDS_TEXT = (
    "Available Commands\n"
    "--------------------\n"
    "/start - Open the welcome screen and sport menu\n"
    "/predict Team A vs Team B - Analyze a sports matchup\n"
    "/about - View bot description and how predictions work\n"
    "/commands - Show this command list\n\n"
    "Examples:\n"
    "- /predict Arsenal vs Chelsea\n"
    "- /predict Lakers vs Celtics\n"
    "- /predict Leinster vs Toulouse"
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


def normalize_team_name(name: str) -> str:
    return " ".join(str(name).lower().replace("-", " ").replace("_", " ").split())


def fixture_matches_names(fixture: dict, team1: str, team2: str) -> bool:
    teams = fixture.get("teams", fixture)
    if "teams" not in fixture:
        home = teams.get("home", {})
        away = teams.get("away", {})
    else:
        home = teams.get("home", {})
        away = teams.get("away", {})
    names = {
        normalize_team_name(home.get("name", "")),
        normalize_team_name(away.get("name", "")),
    }
    return names == {
        normalize_team_name(team1),
        normalize_team_name(team2),
    }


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
        max_g = 12
        hp = [poisson.pmf(i, home_xg) for i in range(max_g)]
        ap = [poisson.pmf(i, away_xg) for i in range(max_g)]
        matrix = np.outer(hp, ap)
        matrix = matrix / matrix.sum()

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
            for g_tot in range(max_g)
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
            "Half Lean:",
            f"- Best Half Lean: {half_pick}",
        ])
    elif not pred_data:
        lines.append("Detailed stats are not yet available for this fixture.")

    return "\n".join(lines)


def find_football_match(t1: str, t2: str):
    r1 = api_get("football", "teams", {"search": t1})
    r2 = api_get("football", "teams", {"search": t2})
    if not r1 or not r2:
        return None
    n1, n2 = normalize_team_name(t1), normalize_team_name(t2)
    team1 = next(
        (item["team"] for item in r1 if normalize_team_name(item["team"].get("name", "")) == n1),
        r1[0]["team"],
    )
    team2 = next(
        (item["team"] for item in r2 if normalize_team_name(item["team"].get("name", "")) == n2),
        r2[0]["team"],
    )
    id1, id2 = team1["id"], team2["id"]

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
    n1, n2 = normalize_team_name(t1), normalize_team_name(t2)
    team1 = next(
        (item for item in r1 if normalize_team_name(item.get("name", "")) == n1),
        r1[0],
    )
    team2 = next(
        (item for item in r2 if normalize_team_name(item.get("name", "")) == n2),
        r2[0],
    )
    id1, id2 = team1["id"], team2["id"]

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
        return "\n".join([
            f"{home['name']} vs {away['name']}",
            f"{league} | {g_date}",
            "--------------------",
            "Live odds are not available for this match.",
            "No win probability or suggested pick is reported.",
        ])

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
            if fixture_matches_names(g, t1, t2):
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
        return "\n".join([
            f"{home['name']} vs {away['name']}",
            f"{league} | {g_date}",
            "--------------------",
            "Live odds are not available for this match.",
            "No win probability or suggested pick is reported.",
        ])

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
            if fixture_matches_names(g, t1, t2):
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
        return "\n".join([
            f"{home['name']} vs {away['name']}",
            f"{league} | {g_date}",
            "--------------------",
            "Live odds are not available for this match.",
            "No win probability or suggested pick is reported.",
        ])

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
            if fixture_matches_names(g, t1, t2):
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


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    context.user_data["sport"] = "football"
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
        fix = await asyncio.to_thread(find_football_match, t1, t2)
        report = (
            await asyncio.to_thread(analyze_football_fixture, fix)
            if fix
            else f"No upcoming Football fixture found for {t1.title()} vs {t2.title()}."
        )
    elif sport == "basketball":
        game = await asyncio.to_thread(find_basketball_match, t1, t2)
        report = (
            await asyncio.to_thread(analyze_basketball_game, game)
            if game
            else f"No upcoming Basketball game found for {t1.title()} vs {t2.title()}."
        )
    elif sport == "volleyball":
        game = await asyncio.to_thread(find_volleyball_match, t1, t2)
        report = (
            await asyncio.to_thread(analyze_volleyball_game, game)
            if game
            else f"No upcoming Volleyball game found for {t1.title()} vs {t2.title()}."
        )
    elif sport == "rugby":
        game = await asyncio.to_thread(find_rugby_match, t1, t2)
        report = (
            await asyncio.to_thread(analyze_rugby_game, game)
            if game
            else f"No upcoming Rugby game found for {t1.title()} vs {t2.title()}."
        )
    else:
        game = await asyncio.to_thread(find_hockey_match, t1, t2)
        report = (
            await asyncio.to_thread(analyze_hockey_game, game)
            if game
            else f"No upcoming Hockey game found for {t1.title()} vs {t2.title()}."
        )

    await msg.edit_text(report, reply_markup=sport_action_keyboard(sport))


async def button_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data or ""

    if data == "menu:main":
        context.user_data.clear()
        context.user_data["sport"] = "football"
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

    if data.startswith("sport:"):
        sport = data.split(":", 1)[1]
        if sport not in SPORTS_META:
            sport = "football"
        context.user_data["sport"] = sport
        context.user_data["awaiting_predict"] = False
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
        try:
            page = int(parts[2]) if len(parts) > 2 else 0
        except (TypeError, ValueError):
            page = 0
        context.user_data["sport"] = sport
        date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        sport_label, _ = SPORTS_META[sport]

        if page == 0:
            await query.edit_message_text(f"Loading today's {sport_label} fixtures ({date_str})...")

        items = await asyncio.to_thread(
            get_items_for_date,
            sport,
            date_str,
            False,
        )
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
        try:
            page = int(parts[2]) if len(parts) > 2 else 0
        except (TypeError, ValueError):
            page = 0
        context.user_data["sport"] = sport
        now_utc = datetime.now(timezone.utc)
        start_after_today = (now_utc + timedelta(days=1)).strftime("%Y-%m-%d")
        end_window = (now_utc + timedelta(days=UPCOMING_DAYS_AHEAD)).strftime("%Y-%m-%d")
        sport_label, _ = SPORTS_META[sport]

        if page == 0:
            await query.edit_message_text(
                f"Loading upcoming {sport_label} matches (after today: {start_after_today} to {end_window})..."
            )

        items = await asyncio.to_thread(
            get_upcoming_items,
            sport,
            UPCOMING_DAYS_AHEAD,
        )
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
        parts = data.split(":")
        if len(parts) != 3:
            await query.edit_message_text(
                "Invalid match selection.",
                reply_markup=main_sport_keyboard(),
            )
            return
        _, sport, match_id_str = parts
        if sport not in SPORTS_META or not match_id_str.isdigit():
            await query.edit_message_text(
                "Invalid match selection.",
                reply_markup=main_sport_keyboard(),
            )
            return
        match_id = int(match_id_str)
        sport_label, _ = SPORTS_META[sport]
        await query.edit_message_text(f"Analyzing {sport_label} match...")

        if sport == "football":
            res = await asyncio.to_thread(api_get, "football", "fixtures", {"id": match_id})
            report = await asyncio.to_thread(analyze_football_fixture, res[0]) if res else "Fixture not found."
        elif sport == "basketball":
            res = await asyncio.to_thread(api_get, "basketball", "games", {"id": match_id})
            report = await asyncio.to_thread(analyze_basketball_game, res[0]) if res else "Game not found."
        elif sport == "volleyball":
            res = await asyncio.to_thread(api_get, "volleyball", "games", {"id": match_id})
            report = await asyncio.to_thread(analyze_volleyball_game, res[0]) if res else "Game not found."
        elif sport == "rugby":
            res = await asyncio.to_thread(api_get, "rugby", "games", {"id": match_id})
            report = await asyncio.to_thread(analyze_rugby_game, res[0]) if res else "Game not found."
        else:
            res = await asyncio.to_thread(api_get, "hockey", "games", {"id": match_id})
            report = await asyncio.to_thread(analyze_hockey_game, res[0]) if res else "Game not found."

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
        BotCommand("about", "About this bot and how it works"),
        BotCommand("commands", "List all available commands"),
    ])


if __name__ == "__main__":
    missing = [name for name, value in (
        ("TELEGRAM_TOKEN", TELEGRAM_TOKEN),
        ("API_SPORTS_KEY", API_KEY),
    ) if not value]
    if missing:
        raise SystemExit(
            "Missing required environment variable(s): " + ", ".join(missing)
        )

    asyncio.set_event_loop(asyncio.new_event_loop())
    app = Application.builder().token(TELEGRAM_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("about", about_command))
    app.add_handler(CommandHandler("commands", commands_command))
    app.add_handler(CommandHandler("predict", predict_command))
    app.add_handler(CallbackQueryHandler(button_router))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_matchup_handler))
    print("Multi-Sport Bot is running! Press Ctrl+C to stop.")
    app.run_polling()
 
