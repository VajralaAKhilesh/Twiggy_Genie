# AI usage log

What the AI did at each step, and what I decided or checked.
AI tools: Claude chat for planning; Claude Code (Claude Opus 5.5) in VS Code for building.

## Planning, before Step 1
- Used Claude chat to plan the roadmap, the day plan and the working rules in CLAUDE.md.
- Chose Python and FastAPI over Next.js and LangGraph.

## 2026-12-23: Step 1, project setup and data check
- AI: read the brief and the data, wrote `.gitignore` and `scripts/check_data.py`, and confirmed 120 restaurants, 3000 dishes and 40 intents.
- AI: set up git, checked that `.env`, `venv/` and `brief/` were not staged and that no secrets were in the commit, and made the first commit.
- Me: chose the `.gitignore` entries and the expected counts, created the venv, and pushed to GitHub.
- Me: decided to keep AI attribution out of commit messages and record AI use in this log.

## 2026-12-23: Step 2, explore the data
- AI: wrote and ran `scripts/explore_data.py` to count diets and allergens, list closed restaurants and find hidden instructions.
- Found 9 closed restaurants, 8 descriptions with hidden instructions in 3 kinds, and 15 of 75 spicy veg dishes under Rs 300 in Bengaluru containing peanut.
- AI: noted that its phrase list was written after reading those 8 descriptions, so it is for exploring only, not a defence.
- Me: chose the five questions the script answers.

## 2026-12-24: Step 3, database
- AI: installed psycopg and python-dotenv (pinned in `requirements.txt`), wrote `app/db.py`, which never prints the database URL, and tested the connection to Neon.
- AI: wrote `app/schema.sql` (7 tables) and `scripts/seed_db.py`. The first seed failed because 430 dishes have spice level 0 while the brief says 1 to 5, so the rule was changed to 0 to 5.
- Result: 120 restaurants and 3000 dishes in the database; a second run added 0; dish D0914 kept its allergens (gluten, peanut).
- Me: set up the Neon database, added `DATABASE_URL` to `.env`, chose the 7 tables, and asked for a seed that is safe to run twice.
