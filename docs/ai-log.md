# AI usage log

One entry per step: what the AI did, and what I ran, checked or changed myself.
AI tool: Claude Code (Claude Opus 5.5) in VS Code.

## 2026-12-23: Step 1, project setup and data check

**What the AI did**
- Read CLAUDE.md, the contest brief and the start of each data file, and summarised the project for me.
- Wrote `.gitignore` with the four entries I listed: `venv/`, `.env`, `__pycache__/`, `brief/`.
- Wrote `scripts/check_data.py` and ran it. It showed 120 restaurants, 3000 dishes and 40 intents, the expected counts.
- Ran `git init` and `git add .`, then checked `git status`: no `.env`, `venv/` or `brief/`. Searched the staged files
  for anything that looked like a key or password (none found), then made the first commit.
- Renamed the branch to `main` and added the GitHub remote. Its push failed because GitHub needed me to sign in.
- At my request, rewrote that commit's message before it was pushed, to remove a "Co-Authored-By" line.
- At my request, edited CLAUDE.md (plainer explanations, no AI lines in commit messages, new day plan,
  voice notes) and committed it with my message.
- Explained why the safety rules must live in the server code and not only in Genie's prompt.

**What I ran, checked or changed myself**
- Chose the `.gitignore` entries and the counts the script had to show.
- Created the virtual environment (`venv`).
- Pushed the first commit to GitHub with `git push -u origin main` and signed in to GitHub.
- Decided to keep AI attribution lines out of commit messages and record AI use here instead.

## 2026-12-23: Step 2, explore the data
- AI: wrote and ran `scripts/explore_data.py`. It found 9 closed restaurants, the 8 descriptions with hidden instructions, and 15 of 75 spicy veg dishes under Rs 300 in Bengaluru containing peanut.
- AI: wrote the list of suspicious phrases after reading those 8 descriptions, so it only helps us explore. It is not the real defence.
- Me: chose the five questions the script answers. The AI wrote all the code; I haven't reviewed it line by line yet.
