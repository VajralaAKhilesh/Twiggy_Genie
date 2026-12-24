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

## Step 3: database
**Q:** Why is `seed_db.py` safe to run twice, and what happened the first time it failed?

**A:** `CREATE TABLE IF NOT EXISTS` skips tables that already exist, and `ON CONFLICT (id) DO NOTHING` skips any row whose
id is already saved, so a second run adds 0 rows. The whole seed is one transaction: the first run failed because 430
dishes have spice level 0 but my rule said 1 to 5, and the database saved nothing at all. I fixed the rule to 0 to 5 and
ran it again.

## Step 4: safety rules and ETA
**Q:** A user says they're allergic to "fish". What does `check_allergens` do, and why?

**A:** It blocks every dish and says it can't check for "fish". The dataset only tracks 7 allergens and has no "fish",
and even "Fish Fry" lists no allergens, so we have no way to know which dishes are safe. Ignoring the allergen would
be the dangerous choice; blocking with a clear reason is the safe one.
