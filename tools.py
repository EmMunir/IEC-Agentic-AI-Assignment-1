"""The three tools ChefBot can use.

A tool is a plain Python function paired with a JSON schema so the AI model
knows what the tool does and what arguments to pass. The model never runs
Python directly—it asks agent.py to run these functions and return the results.
"""
from __future__ import annotations

import csv
import json
import re
from datetime import date
from pathlib import Path
from typing import Any

import httpx

PANTRY_FILE = Path("pantry.md")
MEAL_PLANS_DIR = Path("meal_plans")
THEMEALDB_BASE_URL = "https://www.themealdb.com/api/json/v1/1"
HTTP_TIMEOUT_SECONDS = 20.0
MAX_INSTRUCTIONS_CHARS = 1500


def read_pantry() -> str:
    """Read the user's ingredients and food preferences from pantry.md."""
    if not PANTRY_FILE.exists():
        return (
            "Error: pantry.md was not found. "
            "Create pantry.md with your ingredients and food preferences, then try again."
        )
    content = PANTRY_FILE.read_text(encoding="utf-8").strip()
    if not content:
        return "Error: pantry.md is empty. Add some ingredients you have on hand and try again."
    return content


def _extract_ingredients(meal: dict[str, Any]) -> list[str]:
    """Combine TheMealDB's strIngredient1..20 and strMeasure1..20 fields cleanly."""
    items: list[str] = []
    for index in range(1, 21):
        ingredient = (meal.get(f"strIngredient{index}") or "").strip()
        measure = (meal.get(f"strMeasure{index}") or "").strip()
        if ingredient:
            items.append(f"{measure} {ingredient}".strip())
    return items


def _format_meal(meal: dict[str, Any]) -> dict[str, Any]:
    """Turn a raw TheMealDB meal object into a clean, compact recipe summary."""
    meal_id = str(meal.get("idMeal") or "").strip()
    source_url = (meal.get("strSource") or "").strip()
    youtube_url = (meal.get("strYoutube") or "").strip()
    themealdb_url = f"https://www.themealdb.com/meal/{meal_id}" if meal_id else ""
    # Prefer the original recipe source, then YouTube, then the official TheMealDB page.
    recipe_url = source_url or youtube_url or themealdb_url

    instructions = (meal.get("strInstructions") or "").strip()
    if len(instructions) > MAX_INSTRUCTIONS_CHARS:
        instructions = instructions[:MAX_INSTRUCTIONS_CHARS].rstrip() + "..."

    return {
        "id": meal_id,
        "name": (meal.get("strMeal") or "Untitled Recipe").strip(),
        "category": (meal.get("strCategory") or "Unknown").strip(),
        "area": (meal.get("strArea") or "Unknown").strip(),
        "ingredients": _extract_ingredients(meal),
        "instructions": instructions,
        "recipe_url": recipe_url,
        "source_url": source_url,
        "youtube_url": youtube_url,
    }


def search_recipes(ingredient: str, max_results: int = 5) -> str:
    """Search real recipes on TheMealDB (free public test key '1', no signup needed).

    First searches by main ingredient (filter.php?i=...) and fetches full details
    (lookup.php?i=...). If no ingredient match is found, falls back to dish-name
    search (search.php?s=...).
    """
    query = (ingredient or "").strip()
    if not query:
        return "Error: Please provide an ingredient or dish name to search for."

    try:
        limit = max(1, min(int(max_results), 5))
    except (TypeError, ValueError):
        limit = 5

    try:
        with httpx.Client(base_url=THEMEALDB_BASE_URL, timeout=HTTP_TIMEOUT_SECONDS) as client:
            # 1. Try filtering recipes by main ingredient.
            filter_response = client.get("/filter.php", params={"i": query})
            filter_response.raise_for_status()
            filter_matches = filter_response.json().get("meals") or []

            recipes: list[dict[str, Any]] = []
            search_mode = "ingredient_filter"

            if filter_matches:
                # 2. Fetch full ingredients, instructions, and links for each match.
                for match in filter_matches[:limit]:
                    meal_id = match.get("idMeal")
                    if not meal_id:
                        continue
                    detail_response = client.get("/lookup.php", params={"i": meal_id})
                    detail_response.raise_for_status()
                    detail_meals = detail_response.json().get("meals") or []
                    if detail_meals:
                        recipes.append(_format_meal(detail_meals[0]))
            else:
                # 3. Fallback: search by dish name when ingredient filter finds nothing.
                search_mode = "name_search_fallback"
                fallback_response = client.get("/search.php", params={"s": query})
                fallback_response.raise_for_status()
                fallback_meals = fallback_response.json().get("meals") or []
                recipes = [_format_meal(meal) for meal in fallback_meals[:limit]]
    except httpx.TimeoutException:
        return "Error: TheMealDB took too long to respond. Please try again in a moment."
    except httpx.HTTPStatusError as exc:
        return f"Error: TheMealDB returned HTTP status {exc.response.status_code}."
    except httpx.RequestError as exc:
        return f"Error: Could not reach TheMealDB ({exc}). Check your internet connection."
    except ValueError:
        return "Error: TheMealDB returned an unexpected response that could not be parsed."

    if not recipes:
        return (
            f"No recipes found on TheMealDB for '{query}'. "
            "Try a simpler ingredient such as 'chicken', 'pasta', 'eggs', or 'rice'."
        )

    payload = {
        "source": "TheMealDB",
        "query": query,
        "search_mode": search_mode,
        "count": len(recipes),
        "recipes": recipes,
    }
    return json.dumps(payload, indent=2)


def _extract_first_url(text: str) -> str:
    """Pull the first http(s) URL out of Markdown text if recipe_url was not passed."""
    match = re.search(r"https?://[^\s\)\]>\"']+", text or "")
    if not match:
        return ""
    return match.group(0).rstrip(".,;:")


def save_meal_plan(recipe_name: str, content: str, recipe_url: str = "") -> str:
    """Save a drafted Markdown meal plan inside meal_plans/ and log it in tracker.csv."""
    clean_name = (recipe_name or "").strip()
    if not clean_name:
        return "Error: recipe_name cannot be empty."
    if not (content or "").strip():
        return "Error: content cannot be empty."

    # Build a safe filename slug and guarantee it stays inside meal_plans/.
    slug = re.sub(r"[^a-z0-9]+", "-", clean_name.lower()).strip("-")[:80] or "meal-plan"
    base_dir = MEAL_PLANS_DIR.resolve()
    base_dir.mkdir(parents=True, exist_ok=True)
    target_path = (base_dir / f"{slug}.md").resolve()
    if target_path.parent != base_dir:
        return "Error: Refused to write outside the meal_plans/ folder."

    target_path.write_text(content.rstrip() + "\n", encoding="utf-8")

    # Log the draft to meal_plans/tracker.csv (mirroring job-agent's applications/tracker.csv).
    relative_path = f"{MEAL_PLANS_DIR.name}/{slug}.md"
    logged_url = (recipe_url or "").strip() or _extract_first_url(content)
    tracker_path = base_dir / "tracker.csv"
    is_new_tracker = not tracker_path.exists()
    with tracker_path.open("a", newline="", encoding="utf-8") as csv_file:
        writer = csv.writer(csv_file)
        if is_new_tracker:
            writer.writerow(["date", "recipe", "url", "file", "status"])
        writer.writerow([date.today().isoformat(), clean_name, logged_url, relative_path, "draft"])

    return f"Saved meal plan to {relative_path} and updated {MEAL_PLANS_DIR.name}/tracker.csv."


# OpenAI-compatible JSON schemas that describe each tool to the model.
TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "read_pantry",
            "description": "Read the user's pantry.md file to see their ingredients, cuisines, and dietary notes.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_recipes",
            "description": (
                "Search real recipes from TheMealDB by main ingredient (with automatic dish-name fallback). "
                "Returns ingredients, instructions, and real recipe URLs."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "ingredient": {
                        "type": "string",
                        "description": "A main ingredient or dish name, e.g. 'chicken', 'pasta', or 'eggs'.",
                    },
                    "max_results": {
                        "type": "integer",
                        "description": "Maximum number of recipes to return (1 to 5, default 5).",
                    },
                },
                "required": ["ingredient"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_meal_plan",
            "description": (
                "Save a drafted Markdown cooking plan inside meal_plans/ and log it in meal_plans/tracker.csv. "
                "Does not order groceries."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "recipe_name": {
                        "type": "string",
                        "description": "Name of the chosen recipe, used for the saved filename and tracker.",
                    },
                    "content": {
                        "type": "string",
                        "description": (
                            "Full Markdown meal plan including step-by-step cooking instructions, "
                            "ingredients already on hand, missing ingredients grocery list, and the real recipe URL."
                        ),
                    },
                    "recipe_url": {
                        "type": "string",
                        "description": "Exact real recipe URL returned by search_recipes (for the tracker log).",
                    },
                },
                "required": ["recipe_name", "content"],
            },
        },
    },
]

# Maps tool names requested by the model to the Python functions above.
TOOL_MAP = {
    "read_pantry": read_pantry,
    "search_recipes": search_recipes,
    "save_meal_plan": save_meal_plan,
}
