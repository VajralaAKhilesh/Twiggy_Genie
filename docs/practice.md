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

## Step 5: cart, preview and orders
**Q:** Why is the confirmation id checked inside `place_order`'s code, and what does the cart fingerprint add?

**A:** The judges' tests call `place_order` directly, without Genie, so a rule that lives only in the prompt would never
run. The code only places an order for an id that belongs to this user, is unused and is less than 10 minutes old. The
fingerprint is a code made from the cart's dish ids, quantities and prices at preview time. If anything is added or
changed after the preview, the code no longer matches and the order is refused. So the user only ever pays for exactly
what they saw and said yes to.

## Step 6: FastAPI, login and tokens
**Q:** The tokens table stores only a hash of each token. Why, and why do passwords get the slow scrypt hash while
tokens get the fast SHA-256?

**A:** If someone ever reads the database, a hash is useless to them: they can't turn it back into the token, and the
server only accepts the real token. Passwords are often short and guessable, so they need a slow hash with a random
salt, which makes trying millions of guesses too slow. Tokens are 43 random characters, so they can't be guessed at
all, and a fast hash is enough; that also keeps every request quick, because each one checks a token.

## Step 7: MCP server
**Q:** A judge's test skips Genie, connects straight to `/mcp` with a token for a user allergic to peanut, and calls
`add_to_cart` with D0914. What happens, step by step?

**A:** The SDK passes the bearer token to `TokenChecker`, which calls `user_from_token` and attaches that user to the
request (a missing or bad token would get 401 right there). The `add_to_cart` tool calls `commerce.add_to_cart` for
that user, which runs `check_allergens`, finds peanut and raises `CommerceError`. The tool turns it into a `ToolError`,
so the client gets a tool error saying the dish contains peanut, and nothing is saved. No LLM or prompt is involved,
which is why the rule has to live in the code.
