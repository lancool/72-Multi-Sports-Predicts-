import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import bot


class BotBehaviorTests(unittest.TestCase):
    def test_application_is_configured_for_polling(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            bot,
            "TELEGRAM_TOKEN",
            "test-token",
        ), patch.object(
            bot,
            "ODDS_API_KEY",
            "test-odds-key",
        ), patch.object(
            bot,
            "BOT_PERSISTENCE_FILE",
            Path(temp_dir) / "user_data.pickle",
        ):
            application = bot.build_application()
        self.assertIsNotNone(application.updater)

    def test_validate_credentials_checks_telegram_and_odds_api(self):
        telegram_bot = Mock()
        telegram_bot.initialize = AsyncMock()
        telegram_bot.shutdown = AsyncMock()
        with patch.object(bot, "TELEGRAM_TOKEN", "test-token"), patch.object(
            bot,
            "ODDS_API_KEY",
            "test-odds-key",
        ), patch("bot.Bot", return_value=telegram_bot) as bot_factory, patch(
            "bot.odds_api_get",
            return_value=[],
        ) as odds_api_get:
            bot.validate_credentials()

        bot_factory.assert_called_once_with(token="test-token")
        telegram_bot.initialize.assert_awaited_once()
        telegram_bot.shutdown.assert_awaited_once()
        odds_api_get.assert_called_once_with("/sports")

    def test_validate_credentials_rejects_missing_odds_key_before_network_calls(self):
        with patch.object(bot, "TELEGRAM_TOKEN", "test-token"), patch.object(
            bot,
            "ODDS_API_KEY",
            "",
        ), patch("bot.Bot") as bot_factory:
            with self.assertRaisesRegex(RuntimeError, "ODDS_API_KEY is missing"):
                bot.validate_credentials()

        bot_factory.assert_not_called()

    def test_validate_credentials_reports_invalid_telegram_token(self):
        telegram_bot = Mock()
        telegram_bot.initialize = AsyncMock(side_effect=bot.InvalidToken("invalid"))
        with patch.object(bot, "TELEGRAM_TOKEN", "test-token"), patch.object(
            bot,
            "ODDS_API_KEY",
            "test-odds-key",
        ), patch("bot.Bot", return_value=telegram_bot), patch(
            "bot.odds_api_get"
        ) as odds_api_get:
            with self.assertRaisesRegex(RuntimeError, "rejected by Telegram"):
                bot.validate_credentials()

        odds_api_get.assert_not_called()

    def test_validate_credentials_reports_invalid_odds_key(self):
        telegram_bot = Mock()
        telegram_bot.initialize = AsyncMock()
        telegram_bot.shutdown = AsyncMock()
        with patch.object(bot, "TELEGRAM_TOKEN", "test-token"), patch.object(
            bot,
            "ODDS_API_KEY",
            "test-odds-key",
        ), patch("bot.Bot", return_value=telegram_bot), patch(
            "bot.odds_api_get",
            side_effect=bot.SportsDataError("The Odds API request failed (HTTP 401)."),
        ):
            with self.assertRaisesRegex(RuntimeError, "Could not verify ODDS_API_KEY"):
                bot.validate_credentials()

    def test_main_validates_credentials_before_starting_polling(self):
        application = Mock()
        def validate_and_close_event_loop():
            asyncio.run(asyncio.sleep(0))

        def run_polling():
            loop = asyncio.get_event_loop()
            self.assertFalse(loop.is_closed())
            loop.close()
            asyncio.set_event_loop(None)

        application.run_polling.side_effect = run_polling
        with patch("bot.validate_credentials") as validate, patch(
            "bot.build_application",
            return_value=application,
        ):
            validate.side_effect = validate_and_close_event_loop
            bot.main()

        validate.assert_called_once_with()
        application.run_polling.assert_called_once_with()

    def test_manual_prediction_uses_selected_timezone(self):
        message = Mock()
        message.edit_text = AsyncMock()
        update = Mock()
        update.message.reply_text = AsyncMock(return_value=message)
        event = {"id": "event-123"}
        with patch("bot.find_event_for_match", return_value=event), patch(
            "bot.analyze_event",
            return_value="prediction",
        ) as analyze:
            asyncio.run(
                bot.run_manual_prediction(
                    update,
                    "football",
                    "Arsenal vs Chelsea",
                    "Europe/Amsterdam",
                )
            )
        self.assertEqual(analyze.call_args.args[2], "Europe/Amsterdam")
        message.edit_text.assert_awaited_once()

    def test_team_names_are_normalized_and_matched_exactly(self):
        self.assertEqual(bot.normalize_team_name("  Maple_Leafs  "), "maple leafs")
        event = {"home_team": "Maple Leafs", "away_team": "Boston Bruins"}
        self.assertTrue(bot.fixture_matches_names(event, "Boston Bruins", "Maple Leafs"))
        self.assertFalse(bot.fixture_matches_names(event, "Maple Leafs", "Toronto FC"))

    def test_sport_keyboard_keeps_requested_fixture_actions(self):
        serialized = repr(bot.sport_action_keyboard("football"))
        for expected in ("Today's Fixtures", "Upcoming Matches", "/predict Matchup", "Change Sport"):
            self.assertIn(expected, serialized)
        self.assertNotIn("Add Pair", serialized)
        self.assertNotIn("My Pairs", serialized)
        self.assertNotIn("Change Timezone", serialized)

    def test_predict_help_uses_full_fixture_team_names(self):
        self.assertIn("full names as shown in fixtures", bot.COMMANDS_TEXT)
        self.assertIn(
            "/predict Manchester City vs Chelsea",
            bot.COMMANDS_TEXT,
        )
        self.assertEqual(
            bot.SPORTS_META["football"][1],
            "Manchester City vs Chelsea",
        )

    def test_sports_are_mapped_to_odds_api_sport_key_families(self):
        data = [
            {"key": "soccer_epl", "active": True},
            {"key": "soccer_old_league", "active": False},
            {"key": "basketball_nba", "active": True},
            {"key": "icehockey_nhl", "active": True},
            {"key": "rugbyunion_six_nations", "active": True},
        ]
        with patch("bot.get_active_sports", return_value=data):
            self.assertEqual(bot.sport_keys("football"), ["soccer_epl"])
            self.assertEqual(bot.sport_keys("basketball"), ["basketball_nba"])
            self.assertEqual(bot.sport_keys("hockey"), ["icehockey_nhl"])
            self.assertEqual(bot.sport_keys("rugby"), ["rugbyunion_six_nations"])
            self.assertEqual(bot.sport_keys("volleyball"), [])

    def test_odds_are_converted_to_normalized_probabilities(self):
        event = {"home_team": "Arsenal", "away_team": "Chelsea"}
        odds = {
            "bookmakers": [
                {
                    "markets": [{
                        "key": "h2h",
                        "outcomes": [
                            {"name": "Arsenal", "price": 2.0},
                            {"name": "Draw", "price": 4.0},
                            {"name": "Chelsea", "price": 4.0},
                        ],
                    }]
                }
            ]
        }
        probabilities = bot.event_probabilities(event, odds)
        self.assertAlmostEqual(sum(probabilities.values()), 1.0)
        self.assertAlmostEqual(probabilities["home"], 0.5)
        self.assertAlmostEqual(probabilities["draw"], 0.25)
        self.assertAlmostEqual(probabilities["away"], 0.25)

    def test_goal_total_odds_are_normalized_by_line_and_bookmaker(self):
        odds = {
            "bookmakers": [
                {
                    "markets": [{
                        "key": "totals",
                        "outcomes": [
                            {"name": "Over", "point": 0.5, "price": 1.5},
                            {"name": "Under", "point": 0.5, "price": 3.0},
                            {"name": "Over", "point": 1.5, "price": 2.0},
                            {"name": "Under", "point": 1.5, "price": 1.8},
                            {"name": "Over", "point": 2.5, "price": 2.1},
                            {"name": "Under", "point": 2.5, "price": 1.7},
                            {"name": "Over", "point": 3.5, "price": 3.0},
                            {"name": "Under", "point": 3.5, "price": 1.4},
                            {"name": "Over", "point": 3.25, "price": 1.9},
                            {"name": "Under", "point": 3.25, "price": 1.9},
                            {"name": "Over", "point": 3.75, "price": 2.1},
                            {"name": "Under", "point": 3.75, "price": 1.7},
                        ],
                    }]
                }
            ]
        }

        probabilities = bot.goal_total_probabilities(odds)

        self.assertAlmostEqual(probabilities[0.5]["over"], 2 / 3)
        self.assertAlmostEqual(probabilities[0.5]["under"], 1 / 3)
        self.assertAlmostEqual(probabilities[1.5]["over"], 0.5 / (0.5 + 1 / 1.8))
        self.assertAlmostEqual(probabilities[1.5]["under"], (1 / 1.8) / (0.5 + 1 / 1.8))
        self.assertEqual(list(probabilities), [0.5, 1.5, 2.5, 3.5])
        self.assertNotIn(3.25, probabilities)
        self.assertNotIn(3.75, probabilities)

    def test_suggested_pick_excludes_over_3_5_and_uses_one_best_eligible_goal(self):
        double_chance = ("X2", "Draw or Away", 0.926)
        goal_totals = {
            0.5: {"over": 0.81, "under": 0.19},
            1.5: {"over": 0.74, "under": 0.26},
            3.5: {"over": 0.95, "under": 0.05},
        }

        result = bot.suggested_pick(double_chance, goal_totals)

        self.assertEqual(
            result,
            "💯 Suggested Pick: X2 (Draw or Away) (92.6%) + "
            "Over 0.5 goals (1+) (81.0%)",
        )
        self.assertNotIn("Over 3.5", result)

    def test_suggested_pick_allows_under_3_5_if_it_is_the_best_eligible_goal(self):
        result = bot.suggested_pick(
            ("1X", "Home or Draw", 0.72),
            {
                0.5: {"over": 0.75, "under": 0.25},
                3.5: {"over": 0.90, "under": 0.80},
            },
        )

        self.assertEqual(
            result,
            "💯 Suggested Pick: 1X (Home or Draw) (72.0%) + "
            "Under 3.5 goals (0-3) (80.0%)",
        )

    def test_suggested_pick_requires_double_chance_and_goal_total(self):
        self.assertIsNone(bot.suggested_pick(None, {0.5: {"over": 0.8}}))
        self.assertIsNone(bot.suggested_pick(("X2", "Draw or Away", 0.9), {}))
        self.assertIsNone(
            bot.suggested_pick(
                ("X2", "Draw or Away", 0.9),
                {3.5: {"over": 0.9}},
            )
        )

    def test_soccer_event_requests_h2h_and_totals_markets(self):
        with patch("bot.cache_get", return_value=None), patch(
            "bot.odds_api_get",
            return_value={"bookmakers": []},
        ) as request, patch("bot.cache_set"):
            bot.event_odds("soccer_epl", "event-123")

        self.assertEqual(request.call_args.args[1]["markets"], "h2h,totals")

    def test_non_soccer_event_requests_only_h2h_market(self):
        with patch("bot.cache_get", return_value=None), patch(
            "bot.odds_api_get",
            return_value={"bookmakers": []},
        ) as request, patch("bot.cache_set"):
            bot.event_odds("basketball_nba", "event-123")

        self.assertEqual(request.call_args.args[1]["markets"], "h2h")

    def test_report_includes_double_chance_and_available_goal_totals(self):
        event = {
            "id": "event-123",
            "sport_key": "soccer_epl",
            "sport_title": "English Premier League",
            "commence_time": "2026-12-11T19:00:00Z",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
        }
        odds = {
            "bookmakers": [
                {
                    "markets": [
                        {
                            "key": "h2h",
                            "outcomes": [
                                {"name": "Arsenal", "price": 2.0},
                                {"name": "Draw", "price": 4.0},
                                {"name": "Chelsea", "price": 4.0},
                            ],
                        },
                        {
                            "key": "totals",
                            "outcomes": [
                                {"name": "Over", "point": 0.5, "price": 1.5},
                                {"name": "Under", "point": 0.5, "price": 3.0},
                                {"name": "Over", "point": 1.5, "price": 2.0},
                                {"name": "Under", "point": 1.5, "price": 1.8},
                                {"name": "Over", "point": 2.5, "price": 2.1},
                                {"name": "Under", "point": 2.5, "price": 1.7},
                                {"name": "Over", "point": 3.5, "price": 3.0},
                                {"name": "Under", "point": 3.5, "price": 1.4},
                                {"name": "Over", "point": 3.25, "price": 1.9},
                                {"name": "Under", "point": 3.25, "price": 1.9},
                            ],
                        },
                    ]
                }
            ]
        }
        with patch("bot.event_odds", return_value=odds):
            report = bot.analyze_event(event, "football")

        self.assertIn(
            "🏟️ Arsenal vs Chelsea ⚽",
            report,
        )
        self.assertIn("⚔️ English Premier League |", report)
        self.assertIn("🏡 Arsenal: 50.0%", report)
        self.assertIn("🤝 Draw: 25.0%", report)
        self.assertIn("🛫 Chelsea: 25.0%", report)
        self.assertIn(
            "1️⃣❎ 1X (Home or Draw): 75.0%",
            report,
        )
        self.assertIn(
            "Most likely outcome by available odds: Arsenal (50.0%). ✅",
            report,
        )
        self.assertIn(
            "Double chance: 1X (Home or Draw) (75.0%) ✅",
            report,
        )
        self.assertIn("↔️ 12 (Home or Away): 75.0%", report)
        self.assertIn("❎2️⃣ X2 (Draw or Away): 50.0%", report)
        self.assertIn(
            "🥅 Over 0.5 goals (1+): 66.7% | Under 0.5 goals (0): 33.3%",
            report,
        )
        self.assertIn(
            "Over 1.5 goals (2+): 47.4% | Under 1.5 goals (0-1): 52.6%",
            report,
        )
        self.assertIn("Over 2.5 goals (3+):", report)
        self.assertIn("Over 3.5 goals (4+):", report)
        self.assertNotIn("3.25", report)
        self.assertIn(
            "💯 Suggested Pick: 1X (Home or Draw) (75.0%) + "
            "Under 3.5 goals (0-3) (68.2%)",
            report,
        )
        self.assertIn("🔞 Bet responsibly.", report)
        self.assertIn("⚠️ No outcome is guaranteed.", report)
        self.assertLess(
            report.index("Odds-Implied Probabilities"),
            report.index("🏡 Arsenal:"),
        )
        self.assertLess(
            report.index("Most likely outcome by available odds"),
            report.index("💯 Suggested Pick"),
        )
        self.assertLess(
            report.index("💯 Suggested Pick"),
            report.index("Goal totals"),
        )
        self.assertLess(
            report.index("Bookmakers:"),
            report.index("Bet responsibly"),
        )

    def test_report_marks_double_chance_unavailable_without_draw_odds(self):
        event = {
            "id": "event-123",
            "sport_key": "soccer_epl",
            "commence_time": "2026-12-11T19:00:00Z",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
        }
        odds = {
            "bookmakers": [{
                "markets": [{
                    "key": "h2h",
                    "outcomes": [
                        {"name": "Arsenal", "price": 2.0},
                        {"name": "Chelsea", "price": 2.0},
                    ],
                }]
            }]
        }
        with patch("bot.event_odds", return_value=odds):
            report = bot.analyze_event(event, "football")

        self.assertIn("Double-chance probabilities unavailable", report)
        self.assertIn("Suggested Pick unavailable", report)

    def test_api_requests_use_odds_key_query_parameter(self):
        response = Mock()
        response.ok = True
        response.headers = {}
        response.json.return_value = [{"key": "soccer_epl"}]
        with patch("bot.ODDS_API_KEY", "sample-key"), patch(
            "bot.requests.get",
            return_value=response,
        ) as request:
            result = bot.odds_api_get("/sports")
        self.assertEqual(result, [{"key": "soccer_epl"}])
        self.assertEqual(request.call_args.kwargs["params"]["apiKey"], "sample-key")

    def test_api_retries_rate_limited_requests_after_retry_after(self):
        limited_response = Mock()
        limited_response.status_code = 429
        limited_response.headers = {"Retry-After": "0.5"}
        response = Mock()
        response.status_code = 200
        response.ok = True
        response.headers = {}
        response.json.return_value = [{"key": "soccer_epl"}]
        with patch("bot.ODDS_API_KEY", "sample-key"), patch(
            "bot.requests.get",
            side_effect=[limited_response, response],
        ) as request, patch("bot.time.sleep") as sleep:
            result = bot.odds_api_get("/sports")

        self.assertEqual(result, [{"key": "soccer_epl"}])
        self.assertEqual(request.call_count, 2)
        sleep.assert_called_once_with(0.5)

    def test_api_error_includes_provider_message_but_redacts_key(self):
        response = Mock()
        response.ok = False
        response.status_code = 422
        response.json.return_value = {"message": "Invalid parameter"}
        with patch("bot.ODDS_API_KEY", "secret-key"), patch(
            "bot.requests.get",
            return_value=response,
        ):
            with self.assertRaises(bot.SportsDataError) as error:
                bot.odds_api_get("/sports/soccer_epl/events")
        self.assertIn("HTTP 422", str(error.exception))
        self.assertIn("Invalid parameter", str(error.exception))
        self.assertNotIn("secret-key", str(error.exception))

    def test_missing_match_odds_do_not_produce_a_pick(self):
        event = {
            "id": "event-123",
            "sport_key": "soccer_epl",
            "sport_title": "English Premier League",
            "commence_time": "2026-12-11T19:00:00Z",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
        }
        with patch("bot.event_odds", return_value={"bookmakers": []}):
            report = bot.analyze_event(event, "football")
        self.assertIn("Head-to-head odds are unavailable", report)
        self.assertIn("No match outcome pick", report)

    def test_events_and_odds_are_cached_in_json_across_cache_reload(self):
        event = {
            "id": "event-123",
            "sport_key": "soccer_epl",
            "sport_title": "English Premier League",
            "commence_time": (
                datetime.now(timezone.utc) + timedelta(days=1)
            ).isoformat().replace("+00:00", "Z"),
            "home_team": "Arsenal",
            "away_team": "Chelsea",
        }
        odds = {"bookmakers": []}
        previous_cache = bot._cache_data
        try:
            with tempfile.TemporaryDirectory() as temp_dir:
                cache_path = Path(temp_dir) / "odds_cache.json"
                with patch.object(bot, "ODDS_CACHE_FILE", cache_path), patch.object(
                    bot, "ODDS_API_REGIONS", "us"
                ), patch("bot.odds_api_get", side_effect=[[event], odds]) as request:
                    bot._cache_data = None
                    self.assertEqual(bot.fetch_events_for_key("soccer_epl"), [event])
                    self.assertEqual(bot.event_odds("soccer_epl", event["id"], event["commence_time"]), odds)
                    bot._cache_data = None
                    self.assertEqual(bot.fetch_events_for_key("soccer_epl"), [event])
                    self.assertEqual(bot.event_odds("soccer_epl", event["id"], event["commence_time"]), odds)
                    self.assertEqual(request.call_count, 2)
                    with cache_path.open(encoding="utf-8") as cache_file:
                        persisted = json.load(cache_file)
                    self.assertIn("soccer_epl", persisted["events"])
                    self.assertIn(
                        "soccer_epl:event-123:us:h2h,totals",
                        persisted["odds"],
                    )
        finally:
            bot._cache_data = previous_cache

    def test_event_endpoint_only_receives_supported_date_format_parameter(self):
        event = {
            "id": "event-123",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
            "commence_time": "2026-12-11T19:00:00Z",
        }
        with patch("bot.cache_get", return_value=None), patch(
            "bot.odds_api_get",
            return_value=[event],
        ) as request, patch("bot.cache_set"):
            self.assertEqual(bot.fetch_events_for_key("soccer_epl"), [event])
        self.assertEqual(
            request.call_args.args,
            ("/sports/soccer_epl/events", {"dateFormat": "iso"}),
        )

    def test_events_are_filtered_to_requested_utc_date(self):
        events = [
            {"commence_time": "2026-12-11T19:00:00Z"},
            {"commence_time": "2026-12-12T00:00:00Z"},
        ]
        with patch("bot.fetch_events", return_value=events):
            result = bot.events_for_date("football", "2026-12-11")
        self.assertEqual(result, [events[0]])

    def test_events_are_filtered_using_selected_user_timezone(self):
        events = [
            {"commence_time": "2026-12-12T00:30:00Z"},
            {"commence_time": "2026-12-11T19:00:00Z"},
        ]
        with patch("bot.fetch_events", return_value=events):
            result = bot.events_for_date(
                "football",
                "2026-12-11",
                "America/Los_Angeles",
            )
        self.assertEqual(result, events)

    def test_kickoff_and_fixture_label_use_selected_timezone(self):
        event = {
            "id": "event-123",
            "sport_key": "soccer_epl",
            "sport_title": "English Premier League",
            "commence_time": "2026-12-11T19:00:00Z",
            "home_team": "Arsenal",
            "away_team": "Chelsea",
        }
        with patch("bot.event_odds", return_value={"bookmakers": []}):
            report = bot.analyze_event(event, "football", "Europe/Amsterdam")
        self.assertIn("20:00 CET (Europe/Amsterdam)", report)
        self.assertTrue(
            bot.event_button_label(event, "Europe/Amsterdam").startswith("[12-11 20:00]")
        )

    def test_timezone_selection_and_reset_preserve_user_preference(self):
        self.assertTrue(bot.valid_timezone_name("Europe/Amsterdam"))
        self.assertFalse(bot.valid_timezone_name("Not/A_Timezone"))
        user_data = {
            "timezone": "Europe/Amsterdam",
            "sport": "hockey",
            "awaiting_predict": True,
        }
        bot.reset_user_session(user_data)
        self.assertEqual(user_data["timezone"], "Europe/Amsterdam")
        self.assertEqual(user_data["sport"], "football")
        self.assertNotIn("awaiting_predict", user_data)
        self.assertIn("/changetimezone", bot.COMMANDS_TEXT)
        self.assertIn("Europe/Amsterdam", repr(bot.timezone_keyboard()))

    def test_timezone_preference_survives_persistence_reload(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            filepath = Path(temp_dir) / "user_data.pickle"
            persistence = bot.PicklePersistence(filepath=filepath, on_flush=True)
            asyncio.run(
                persistence.update_user_data(
                    12345,
                    {"timezone": "Europe/Amsterdam"},
                )
            )
            asyncio.run(persistence.flush())
            restored = bot.PicklePersistence(filepath=filepath)
            user_data = asyncio.run(restored.get_user_data())
        self.assertEqual(user_data[12345]["timezone"], "Europe/Amsterdam")

    def test_all_league_errors_are_returned_instead_of_hidden(self):
        with patch("bot.sport_keys", return_value=["soccer_epl"]), patch(
            "bot.fetch_events_for_key",
            side_effect=bot.SportsDataError("HTTP 401: Invalid API key"),
        ):
            with self.assertRaisesRegex(
                bot.SportsDataError,
                "soccer_epl returned: HTTP 401: Invalid API key",
            ):
                bot.fetch_events("football")

    def test_about_explains_provider_coverage(self):
        self.assertIn("The Odds API", bot.ABOUT_TEXT)
        self.assertIn("coverage", bot.ABOUT_TEXT.lower())
        self.assertNotIn("API-Sports", bot.ABOUT_TEXT)


if __name__ == "__main__":
    unittest.main()
