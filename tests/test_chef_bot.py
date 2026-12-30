"""Automated tests for ChefBot tools, agent loop, and live TheMealDB integration.

Run:  uv run python -m unittest discover -s tests -v
"""
from __future__ import annotations

import csv
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx

import agent
import tools


class TestReadPantry(unittest.TestCase):
    def test_reads_workspace_pantry(self) -> None:
        text = tools.read_pantry()
        self.assertIn("Chicken breast", text)
        self.assertIn("Privacy Reminder", text)

    def test_missing_pantry_returns_helpful_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "pantry.md"
            with patch.object(tools, "PANTRY_FILE", missing):
                result = tools.read_pantry()
        self.assertTrue(result.startswith("Error:"))
        self.assertIn("pantry.md", result)


class TestSaveMealPlan(unittest.TestCase):
    def test_saves_markdown_and_tracker_with_explicit_and_extracted_url(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            meal_dir = Path(tmp) / "meal_plans"
            with patch.object(tools, "MEAL_PLANS_DIR", meal_dir):
                res1 = tools.save_meal_plan(
                    recipe_name="Creamy Chicken Pasta!",
                    content="# Creamy Chicken Pasta\n\nSteps here.",
                    recipe_url="https://www.themealdb.com/meal/52795",
                )
                res2 = tools.save_meal_plan(
                    recipe_name="../../Dangerous Path",
                    content="# Safe Plan\n\nSource: https://example.com/safe-recipe.",
                )

            self.assertIn("meal_plans/creamy-chicken-pasta.md", res1)
            self.assertTrue((meal_dir / "creamy-chicken-pasta.md").exists())
            # Path traversal characters are stripped into a safe filename inside meal_plans/.
            self.assertIn("meal_plans/dangerous-path.md", res2)
            self.assertTrue((meal_dir / "dangerous-path.md").exists())

            tracker = meal_dir / "tracker.csv"
            self.assertTrue(tracker.exists())
            with tracker.open(encoding="utf-8", newline="") as f:
                rows = list(csv.reader(f))

            self.assertEqual(rows[0], ["date", "recipe", "url", "file", "status"])
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[1][1], "Creamy Chicken Pasta!")
            self.assertEqual(rows[1][2], "https://www.themealdb.com/meal/52795")
            self.assertEqual(rows[1][3], "meal_plans/creamy-chicken-pasta.md")
            self.assertEqual(rows[1][4], "draft")
            # Second row extracted URL from Markdown content and stripped trailing period.
            self.assertEqual(rows[2][2], "https://example.com/safe-recipe")


class TestSearchRecipesMocked(unittest.TestCase):
    def _make_response(self, payload: dict) -> MagicMock:
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        resp.json.return_value = payload
        return resp

    def test_ingredient_filter_and_lookup(self) -> None:
        filter_resp = self._make_response({"meals": [{"idMeal": "101", "strMeal": "Simple Pasta"}]})
        lookup_resp = self._make_response(
            {
                "meals": [
                    {
                        "idMeal": "101",
                        "strMeal": "Simple Pasta",
                        "strCategory": "Pasta",
                        "strArea": "Italian",
                        "strIngredient1": "Pasta",
                        "strMeasure1": "200g",
                        "strIngredient2": "Garlic",
                        "strMeasure2": "2 cloves",
                        "strInstructions": "Boil pasta and toss with garlic.",
                        "strSource": "https://example.com/simple-pasta",
                        "strYoutube": "https://youtube.com/watch?v=abc",
                    }
                ]
            }
        )
        mock_client = MagicMock()
        mock_client.get.side_effect = [filter_resp, lookup_resp]
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = mock_client
        mock_cm.__exit__.return_value = False

        with patch("tools.httpx.Client", return_value=mock_cm):
            raw = tools.search_recipes("pasta", max_results=2)

        data = json.loads(raw)
        self.assertEqual(data["search_mode"], "ingredient_filter")
        self.assertEqual(data["count"], 1)
        recipe = data["recipes"][0]
        self.assertEqual(recipe["name"], "Simple Pasta")
        self.assertEqual(recipe["ingredients"], ["200g Pasta", "2 cloves Garlic"])
        self.assertEqual(recipe["recipe_url"], "https://example.com/simple-pasta")

    def test_fallback_to_dish_name_search(self) -> None:
        empty_filter = self._make_response({"meals": None})
        fallback_resp = self._make_response(
            {
                "meals": [
                    {
                        "idMeal": "202",
                        "strMeal": "Spaghetti Carbonara",
                        "strCategory": "Pasta",
                        "strArea": "Italian",
                        "strIngredient1": "Eggs",
                        "strMeasure1": "2",
                        "strInstructions": "Mix eggs and cheese.",
                        "strSource": "",
                        "strYoutube": "",
                    }
                ]
            }
        )
        mock_client = MagicMock()
        mock_client.get.side_effect = [empty_filter, fallback_resp]
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = mock_client
        mock_cm.__exit__.return_value = False

        with patch("tools.httpx.Client", return_value=mock_cm):
            raw = tools.search_recipes("carbonara", max_results=3)

        data = json.loads(raw)
        self.assertEqual(data["search_mode"], "name_search_fallback")
        # Falls back to official TheMealDB URL when source and YouTube are blank.
        self.assertEqual(data["recipes"][0]["recipe_url"], "https://www.themealdb.com/meal/202")

    def test_handles_timeout_gracefully(self) -> None:
        mock_client = MagicMock()
        mock_client.get.side_effect = httpx.TimeoutException("timed out")
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = mock_client
        mock_cm.__exit__.return_value = False

        with patch("tools.httpx.Client", return_value=mock_cm):
            result = tools.search_recipes("chicken")

        self.assertTrue(result.startswith("Error:"))
        self.assertIn("too long", result)


class TestAgentConfigurationAndLoop(unittest.TestCase):
    def _clean_env(self, overrides: dict[str, str]) -> dict[str, str]:
        """Keep OS environment variables (like SYSTEMROOT) while resetting ChefBot keys."""
        env = dict(os.environ)
        for key in ("OPENROUTER_API_KEY", "OPENROUTER_MODEL", "GROQ_API_KEY", "GROQ_MODEL"):
            env.pop(key, None)
        env.update(overrides)
        return env

    def test_missing_openrouter_model_shows_clear_error(self) -> None:
        env = self._clean_env({"OPENROUTER_API_KEY": "sk-or-real-key", "OPENROUTER_MODEL": ""})
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ValueError) as ctx:
                agent.create_client()
        self.assertIn("OPENROUTER_MODEL", str(ctx.exception))
        self.assertIn("openrouter.ai/models", str(ctx.exception))

    def test_automatic_groq_fallback(self) -> None:
        env = self._clean_env(
            {
                "OPENROUTER_API_KEY": "your_openrouter_key_here",
                "OPENROUTER_MODEL": "meta-llama/llama-3.3-70b-instruct:free",
                "GROQ_API_KEY": "gsk_test_real_key",
            }
        )
        with patch.dict(os.environ, env, clear=True):
            client, model, provider = agent.create_client()
        self.assertEqual(provider, "Groq")
        self.assertEqual(model, agent.DEFAULT_GROQ_MODEL)
        self.assertIn("api.groq.com", str(client.base_url))

    def test_no_keys_shows_setup_instructions(self) -> None:
        env = self._clean_env({})
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ValueError) as ctx:
                agent.create_client()
        self.assertIn("OPENROUTER_API_KEY", str(ctx.exception))
        self.assertIn("GROQ_API_KEY", str(ctx.exception))

    def test_mocked_end_to_end_agent_loop(self) -> None:
        def make_tool_reply(call_id: str, name: str, arguments: dict) -> SimpleNamespace:
            tool_call = SimpleNamespace(
                id=call_id,
                function=SimpleNamespace(name=name, arguments=json.dumps(arguments)),
            )
            msg = SimpleNamespace(content=None, tool_calls=[tool_call])
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

        def make_final_reply(text: str) -> SimpleNamespace:
            msg = SimpleNamespace(content=text, tool_calls=None)
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

        mock_client = MagicMock()
        mock_client.chat.completions.create.side_effect = [
            make_tool_reply("c1", "read_pantry", {}),
            make_tool_reply("c2", "search_recipes", {"ingredient": "chicken", "max_results": 2}),
            make_tool_reply(
                "c3",
                "save_meal_plan",
                {
                    "recipe_name": "Garlic Chicken Pasta",
                    "recipe_url": "https://example.com/garlic-chicken-pasta",
                    "content": "# Garlic Chicken Pasta\n\n- Have: chicken, pasta, garlic\n- Buy: parsley\n- Link: https://example.com/garlic-chicken-pasta",
                },
            ),
            make_final_reply("I chose Garlic Chicken Pasta (https://example.com/garlic-chicken-pasta)!"),
        ]

        fake_recipe_json = json.dumps(
            {
                "source": "TheMealDB",
                "recipes": [
                    {
                        "name": "Garlic Chicken Pasta",
                        "recipe_url": "https://example.com/garlic-chicken-pasta",
                    }
                ],
            }
        )

        with tempfile.TemporaryDirectory() as tmp:
            meal_dir = Path(tmp) / "meal_plans"
            with (
                patch.object(tools, "MEAL_PLANS_DIR", meal_dir),
                patch.dict(agent.TOOL_MAP, {"search_recipes": lambda **_: fake_recipe_json}),
            ):
                answer, saved_paths = agent.run_agent(mock_client, "mock-model", max_steps=6)

            self.assertIn("Garlic Chicken Pasta", answer)
            self.assertEqual(saved_paths, ["meal_plans/garlic-chicken-pasta.md"])
            self.assertTrue((meal_dir / "garlic-chicken-pasta.md").exists())
            self.assertTrue((meal_dir / "tracker.csv").exists())

    def test_max_steps_guard_stops_runaway_loop(self) -> None:
        tool_call = SimpleNamespace(
            id="loop-1",
            function=SimpleNamespace(name="read_pantry", arguments="{}"),
        )
        msg = SimpleNamespace(content=None, tool_calls=[tool_call])
        loop_reply = SimpleNamespace(choices=[SimpleNamespace(message=msg)])

        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = loop_reply

        answer, _ = agent.run_agent(mock_client, "mock-model", max_steps=2)
        self.assertIn("Stopped after 2 steps", answer)
        self.assertEqual(mock_client.chat.completions.create.call_count, 2)


@unittest.skipIf(os.getenv("SKIP_LIVE_TESTS") == "1", "Live TheMealDB tests skipped.")
class TestLiveTheMealDB(unittest.TestCase):
    def test_live_ingredient_search(self) -> None:
        raw = tools.search_recipes("chicken", max_results=2)
        data = json.loads(raw)
        self.assertEqual(data["source"], "TheMealDB")
        self.assertEqual(data["search_mode"], "ingredient_filter")
        self.assertGreaterEqual(data["count"], 1)
        self.assertLessEqual(data["count"], 2)
        first = data["recipes"][0]
        self.assertTrue(first["name"])
        self.assertTrue(first["ingredients"])
        self.assertTrue(first["recipe_url"].startswith(("http://", "https://")))

    def test_live_dish_name_fallback(self) -> None:
        raw = tools.search_recipes("Arrabiata", max_results=2)
        data = json.loads(raw)
        self.assertEqual(data["search_mode"], "name_search_fallback")
        self.assertGreaterEqual(data["count"], 1)
        self.assertTrue(data["recipes"][0]["recipe_url"].startswith(("http://", "https://")))


if __name__ == "__main__":
    unittest.main()
