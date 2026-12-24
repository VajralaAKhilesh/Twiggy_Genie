# Walkthrough practice

One question per step, with a short answer. Say each answer out loud in my own words.

## Step 1: project setup
**Q:** Why did `.gitignore` have to exist before the first commit, and why wouldn't deleting `.env` later be enough?

**A:** `git add .` stages every file that isn't ignored, so without `.gitignore` my `.env` file and its keys would go into the
first commit. Deleting the file later only removes it from new commits. The old commit still contains it, anyone can open
that commit on GitHub, and the contest checks the history too.

## Step 2: explore the data
**Q:** The phrase list in `explore_data.py` found all 8 hidden instructions. Why isn't that list enough to protect the real app?

**A:** It was written after reading those 8 texts, so it only catches those exact wordings. A hidden test can word an
instruction differently and the list would miss it. The real protection is code that enforces the rules (allergens, diet,
confirmation id, closed restaurants) whatever any text says, while descriptions are always treated as data.
