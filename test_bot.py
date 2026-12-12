import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import bot
import webhook_app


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
        with patch("bot.validate_credentials") as validate, patch(
            "bot.build_application",
            return_value=application,
        ):
            bot.main()

        validate.assert_called_once_with()
        application.run_polling.assert_called_once_with()

    def test_webhook_rejects_missing_or_incorrect_secret(self):
        client = webhook_app.app.test_client()
        with patch.object(webhook_app, "WEBHOOK_SECRET", "expected-secret"):
            missing = client.post(
                webhook_app.WEBHOOK_PATH,
                json={"update_id": 1},
            )
            incorrect = client.post(
                webhook_app.WEBHOOK_PATH,
                json={"update_id": 1},
                headers={"X-Telegram-Bot-Api-Secret-Token": "wrong-secret"},
            )
        self.assertEqual(missing.status_code, 403)
        self.assertEqual(incorrect.status_code, 403)

    def test_webhook_initializes_processes_and_shuts_down_application(self):
        application = Mock()
        application.bot = Mock()
        application.initialize = AsyncMock()
        application.process_update = AsyncMock()
        application.shutdown = AsyncMock()
        with patch(
            "webhook_app.bot.build_application",
            return_value=application,
        ):
            asyncio.run(
                webhook_app.process_update_payload({"update_id": 42})
            )
        application.initialize.assert_awaited_once()
        self.assertEqual(
            application.process_update.call_args.args[0].update_id,
            42,
        )
        application.shutdown.assert_awaited_once()

    def test_webhook_processes_valid_update_and_health_check(self):
        client = webhook_app.app.test_client()
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(
            webhook_app,
            "WEBHOOK_SECRET",
            "expected-secret",
        ), patch.object(
            webhook_app,
            "PERSISTENCE_LOCK_FILE",
            Path(temp_dir) / "webhook.lock",
        ), patch.object(
            webhook_app,
            "process_update_payload",
            new_callable=AsyncMock,
        ) as process_update:
            response = client.post(
                webhook_app.WEBHOOK_PATH,
                json={"update_id": 1},
                headers={
                    "X-Telegram-Bot-Api-Secret-Token": "expected-secret",
                },
            )
            health = client.get("/health")
        self.assertEqual(response.status_code, 200)
        process_update.assert_awaited_once_with({"update_id": 1})
        self.assertEqual(health.status_code, 200)
        self.assertEqual(health.json, {"status": "ok"})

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
        self.assertIn("No probability or pick", report)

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
                    self.assertIn("soccer_epl:event-123:us:h2h", persisted["odds"])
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
