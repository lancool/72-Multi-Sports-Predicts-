import unittest
from unittest.mock import Mock, patch

import bot


class BotBehaviorTests(unittest.TestCase):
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
        response.json.return_value = [{"key": "soccer_epl"}]
        with patch("bot.ODDS_API_KEY", "sample-key"), patch(
            "bot.requests.get",
            return_value=response,
        ) as request:
            result = bot.odds_api_get("/sports")
        self.assertEqual(result, [{"key": "soccer_epl"}])
        self.assertEqual(request.call_args.kwargs["params"]["apiKey"], "sample-key")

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

    def test_events_are_filtered_to_requested_utc_date(self):
        events = [
            {"commence_time": "2026-12-11T19:00:00Z"},
            {"commence_time": "2026-12-12T00:00:00Z"},
        ]
        with patch("bot.fetch_events", return_value=events):
            result = bot.events_for_date("football", "2026-12-11")
        self.assertEqual(result, [events[0]])

    def test_about_explains_provider_coverage(self):
        self.assertIn("The Odds API", bot.ABOUT_TEXT)
        self.assertIn("coverage", bot.ABOUT_TEXT.lower())
        self.assertNotIn("API-Sports", bot.ABOUT_TEXT)


if __name__ == "__main__":
    unittest.main()
