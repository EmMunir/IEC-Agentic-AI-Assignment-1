"""ChefBot: a beginner-friendly meal-planning agent (a model, three tools, and a loop).

Run:  uv run agent.py
"""
from __future__ import annotations

import json
import os
import re
import sys

from dotenv import load_dotenv
from openai import OpenAI

from tools import TOOL_MAP, TOOL_SCHEMAS

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_FREE_MODELS_URL = "https://openrouter.ai/models?max_price=0"
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_GROQ_MODEL = "llama-3.3-70b-versatile"

PLACEHOLDER_KEYS = {
    "",
    "your_openrouter_key_here",
    "optional_groq_key_here",
    "paste-your-key-here",
}

MAX_STEPS = 6
DEFAULT_USER_PROMPT = (
    "Read my pantry, find one great real recipe I can make, and save a step-by-step meal plan for me."
)

SYSTEM_PROMPT = """You are ChefBot, a friendly meal-planning agent for a beginner cook.
Follow these steps carefully:
1. Read the user's pantry.md using read_pantry.
2. Call search_recipes using a main ingredient from their pantry.
3. Pick the best matching recipe that respects their dietary notes and beginner cooking level, then call save_meal_plan with a clear Markdown meal plan that includes:
   - The recipe name and the real recipe URL so the user can verify it
   - Ingredients they already have in their pantry
   - Missing ingredients grocery list
   - A clear, beginner-friendly step-by-step cooking plan
4. NEVER invent a recipe URL. Only use links returned by search_recipes.
5. Finish with a short, friendly reply naming the recipe you chose, its real link, why it fits their pantry, and what extra items they need to buy."""


def _is_configured_key(value: str | None) -> bool:
    """Return True only when an API key is present and not a template placeholder."""
    return bool(value and value.strip() and value.strip() not in PLACEHOLDER_KEYS)


def create_client() -> tuple[OpenAI, str, str]:
    """Build an OpenAI-compatible client from .env settings (OpenRouter or Groq fallback).

    Returns:
        (client, model_name, provider_name)
    """
    openrouter_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    openrouter_model = os.getenv("OPENROUTER_MODEL", "").strip()
    groq_key = os.getenv("GROQ_API_KEY", "").strip()
    groq_model = os.getenv("GROQ_MODEL", "").strip() or DEFAULT_GROQ_MODEL

    # 1. Prefer OpenRouter when OPENROUTER_API_KEY is configured.
    if _is_configured_key(openrouter_key):
        if not openrouter_model:
            raise ValueError(
                "Missing OPENROUTER_MODEL in your .env file.\n"
                "Please set OPENROUTER_MODEL (for example: OPENROUTER_MODEL=meta-llama/llama-3.3-70b-instruct:free).\n"
                f"Browse free models at: {OPENROUTER_FREE_MODELS_URL}"
            )
        client = OpenAI(api_key=openrouter_key, base_url=OPENROUTER_BASE_URL, max_retries=4)
        return client, openrouter_model, "OpenRouter"

    # 2. Automatic fallback to Groq if GROQ_API_KEY is configured.
    if _is_configured_key(groq_key):
        client = OpenAI(api_key=groq_key, base_url=GROQ_BASE_URL, max_retries=4)
        return client, groq_model, "Groq"

    # 3. Neither key is set: give clear setup instructions.
    if not openrouter_model:
        raise ValueError(
            "Missing OPENROUTER_API_KEY and OPENROUTER_MODEL in your .env file.\n"
            "1. Copy .env.example to .env\n"
            "2. Add your free OpenRouter key from https://openrouter.ai/keys (or set GROQ_API_KEY)\n"
            f"3. Set OPENROUTER_MODEL using a free model from: {OPENROUTER_FREE_MODELS_URL}"
        )

    raise ValueError(
        "No API key found in .env.\n"
        "Copy .env.example to .env and add OPENROUTER_API_KEY (from https://openrouter.ai/keys) "
        "or GROQ_API_KEY (from https://console.groq.com/keys)."
    )


def _extract_saved_path(tool_result: str) -> str | None:
    """Pull the saved meal_plans/<slug>.md path from save_meal_plan's return message."""
    match = re.search(r"meal_plans/[^\s]+\.md", tool_result)
    return match.group(0) if match else None


def run_agent(
    client: OpenAI,
    model: str,
    user_prompt: str = DEFAULT_USER_PROMPT,
    max_steps: int = MAX_STEPS,
) -> tuple[str, list[str]]:
    """Run the ChefBot tool-calling loop for up to max_steps turns."""
    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]
    saved_paths: list[str] = []

    for step in range(1, max_steps + 1):
        # 1. Ask the model what to do next.
        response = client.chat.completions.create(
            model=model,
            messages=messages,
            tools=TOOL_SCHEMAS,
        )
        reply = response.choices[0].message

        # 2. If the model did not request any tools, it is giving the final answer.
        if not reply.tool_calls:
            return (reply.content or "ChefBot finished without a text reply."), saved_paths

        # 3. Record the model's tool requests in the conversation history.
        messages.append(
            {
                "role": "assistant",
                "content": reply.content,
                "tool_calls": [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {
                            "name": call.function.name,
                            "arguments": call.function.arguments,
                        },
                    }
                    for call in reply.tool_calls
                ],
            }
        )

        # 4. Run each requested tool ourselves and hand the results back to the model.
        for call in reply.tool_calls:
            tool_name = call.function.name
            raw_args = call.function.arguments or "{}"
            print(f"[Step {step}] Calling tool: {tool_name}({raw_args[:100]})")

            tool_fn = TOOL_MAP.get(tool_name)
            if tool_fn is None:
                result = f"Error: unknown tool '{tool_name}'."
            else:
                try:
                    parsed_args = json.loads(raw_args)
                    if not isinstance(parsed_args, dict):
                        raise ValueError("Tool arguments must be a JSON object.")
                    result = tool_fn(**parsed_args)
                except Exception as exc:  # Keep the loop alive if a tool call fails.
                    result = f"Error running {tool_name}: {exc}"

            if tool_name == "save_meal_plan":
                saved_path = _extract_saved_path(result)
                if saved_path:
                    saved_paths.append(saved_path)

            preview = result.replace("\n", " ")[:180]
            print(f"         Result: {preview}")
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": result,
                }
            )

    return (
        f"Stopped after {max_steps} steps to protect your free API daily limit.",
        saved_paths,
    )


def main() -> None:
    """Load configuration, run ChefBot, and print where the saved draft is located."""
    load_dotenv()

    try:
        client, model, provider = create_client()
    except ValueError as exc:
        print(f"Configuration error:\n{exc}", file=sys.stderr)
        sys.exit(1)

    if provider == "Groq":
        print(f"OPENROUTER_API_KEY not set — falling back to Groq ({model}).\n")
    else:
        print(f"Running ChefBot with {provider} ({model}).\n")

    final_answer, saved_paths = run_agent(client, model)

    print("\n--- ChefBot Summary ---")
    print(final_answer)
    print("\n--- Next Step: Check ChefBot's Work ---")
    if saved_paths:
        for path in saved_paths:
            print(f"Saved draft:   {path}")
        print("Tracker log:   meal_plans/tracker.csv")
    else:
        print("No draft file was saved during this run (check meal_plans/ if one already exists).")
    print("Open the real recipe link ChefBot chose and compare it with your saved draft!")


if __name__ == "__main__":
    main()
