# ChefBot

An AI agent that **reads your pantry, searches real recipes, and drafts a meal plan**.
It is a model, three tools, and a loop.

It never orders groceries for you. You read the draft, compare it with the real recipe, and decide.

## Files

| File | What it is |
|---|---|
| `agent.py` | The loop. **Read this first.** |
| `tools.py` | The three tools: read your pantry, search recipes (TheMealDB), save a meal plan and log it. |
| `pantry.md` | Your ingredients, favorite cuisines, and dietary notes. **Edit this one.** |
| `.env.example` | Template for your secret API key and model name. |

## Run It (Windows 11 PowerShell)

1. Click **Use this template → Create a new repository** on GitHub to get your own copy. Make it **Public**.
2. Install **Git** ([git-scm.com/downloads](https://git-scm.com/downloads)) and **uv** ([docs.astral.sh/uv/getting-started/installation/](https://docs.astral.sh/uv/getting-started/installation/)) if you haven't already.
3. Get a free API key at [openrouter.ai/keys](https://openrouter.ai/keys) (or an optional fallback key at [console.groq.com/keys](https://console.groq.com/keys)).
4. Open a terminal (`Terminal → New Terminal`) and run:
   ```powershell
   git clone https://github.com/YOUR-USERNAME/chef-bot.git
   cd chef-bot
   copy .env.example .env
   # Open .env and paste your OPENROUTER_API_KEY (and keep or swap OPENROUTER_MODEL)
   uv sync
   uv run agent.py
   ```
   Need a different free model? Browse [openrouter.ai/models?max_price=0](https://openrouter.ai/models?max_price=0) and update `OPENROUTER_MODEL` in `.env`.

Never put your API key in `agent.py` and never commit `.env`. The `.gitignore` file already protects you.

## Save & Sync Your Changes with GitHub

```powershell
git status                               # see what changed
git add .                                # stage your changes (or: git add pantry.md)
git commit -m "Update my pantry profile" # save a snapshot
git push                                 # upload to GitHub
git pull                                 # download the latest changes from GitHub
```

## Understand It (No Coding Needed)

Paste `agent.py` into any AI assistant and ask:
1. "Explain this line by line for a beginner."
2. "What happens if a tool returns an error?"
3. "Why does ChefBot stop after `MAX_STEPS = 6`?"

## Good to Know & Safety Notes

- **Real recipes only:** Recipes come from [TheMealDB](https://www.themealdb.com/) (free public API, no extra key needed). Always open the real recipe link ChefBot chose and compare it with your saved draft.
- **Local drafts & tracker:** Meal plans are saved in `meal_plans/` alongside `meal_plans/tracker.csv`. That folder stays on your computer and is ignored by Git.
- **Keep personal info private:** Because your repository is public, never put your phone number, email address, school name, or home address in `pantry.md`.
- **Protect `.env`:** Never upload `.env` or share your API key.
- **Free daily limits:** OpenRouter free keys have daily request limits (roughly 50 requests/day, and one run uses around 4–6 steps), so avoid running `uv run agent.py` over and over.
