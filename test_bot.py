import unittest
from unittest.mock import patch

import bot


class BotBehaviorTests(unittest.TestCase):
    def test_clamp_probability(self):
        self.assertEqual(bot.clamp_prob(-5), 1.0)
        self.assertEqual(bot.clamp_prob(50), 50.0)
        self.assertEqual(bot.clamp_prob(101), 96.0)

    def test_team_name_normalization(self):
        self.assertEqual(bot.normalize_team_name("  Maple_Leafs  "), "maple leafs")

    def test_fixture_matches_exact_team_names(self):
        fixture = {
            "teams": {
                "home": {"name": "Maple Leafs"},
                "away": {"name": "Boston Bruins"},
            }
        }
        self.assertTrue(bot.fixture_matches_names(fixture, "Maple Leafs", "Boston Bruins"))
        self.assertTrue(bot.fixture_matches_names(fixture, "Boston Bruins", "Maple Leafs"))
        self.assertFalse(bot.fixture_matches_names(fixture, "Maple Leafs", "Toronto FC"))

    def test_sport_keyboards_keep_only_supported_features(self):
        sport_keyboard = bot.sport_action_keyboard("football")
        serialized = repr(sport_keyboard)
        self.assertIn("Today's Fixtures", serialized)
        self.assertIn("Upcoming Matches", serialized)
        self.assertIn("/predict Matchup", serialized)
        self.assertIn("Change Sport", serialized)
        self.assertNotIn("Add Pair", serialized)
        self.assertNotIn("My Pairs", serialized)

    def test_welcome_and_commands_do_not_reference_removed_features(self):
        combined = bot.WELCOME_TEXT + bot.COMMANDS_TEXT + bot.ABOUT_TEXT
        lowered = combined.lower()
        self.assertNotIn("addpair", lowered)
        self.assertNotIn("my pairs", lowered)
        self.assertNotIn("market pair", lowered)

    def test_volleyball_without_odds_reports_no_prediction(self):
        game = {
            "id": 123,
            "date": "2026-12-12T18:00:00Z",
            "league": {"name": "Test League"},
            "teams": {
                "home": {"name": "Team A"},
                "away": {"name": "Team B"},
            },
        }
        with patch("bot.extract_odds_pair", return_value=(None, None)):
            report = bot.analyze_volleyball_game(game)
        self.assertIn("Live odds are not available", report)
        self.assertIn("No win probability", report)


if __name__ == "__main__":
    unittest.main()
