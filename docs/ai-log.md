# AI usage log

What the AI did at each step, and what I decided or checked.
AI tools: Claude chat for planning; Claude Code (Claude Opus 5.5) in VS Code for building.

## Planning, before Step 1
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
- Me: planned the five checks.

## 2026-12-24: Step 3, database
- AI: installed psycopg and python-dotenv (pinned in `requirements.txt`), wrote `app/db.py`, which never prints the database URL, and tested the connection to Neon.
- AI: wrote `app/schema.sql` (7 tables) and `scripts/seed_db.py`. The first seed failed because 430 dishes have spice level 0 while the brief says 1 to 5, so the rule was changed to 0 to 5.
- Result: 120 restaurants and 3000 dishes in the database; a second run added 0; dish D0914 kept its allergens (gluten, peanut).
- Me: planned the 7 tables and set up the Neon database.

## 2026-12-24: Step 4, safety rules and ETA
- AI: wrote `app/rules.py` (allergens, diet, open restaurant, budget, second confirmation above Rs 2,000, ETA) as plain functions with no database calls.
- AI: wrote 50 pytest tests on real dishes, including all 372 peanut dishes. All pass, and breaking two rules on purpose made the matching tests fail.
- Found that D1511 is safe for a peanut allergy but has gluten and dairy, and that the dataset has no "fish" allergen, so unknown allergens block every dish.
- Me: asked for these rules, the city-centre fallback for the ETA, and tests on D0914, D1511 and all 372 peanut dishes.

## 2026-12-25: Step 5, cart, preview and orders
- AI: wrote `app/commerce.py` (search, menu, cart, preview with a 10-minute confirmation id, place_order, time-based tracking, cancel), using `app/rules.py` for every check and never loading restaurant descriptions. Added the `asked_again_at` column with ALTER TABLE.
- AI: wrote 45 database tests with temporary users that are deleted afterwards, covering every way place_order must refuse. All 95 tests pass, and breaking three place_order checks on purpose made the matching tests fail.
- Me: specified the Step 5 functions, one restaurant per cart, the second "yes" with confirm_again for big or over-budget orders, and that descriptions are never returned.

## 2026-12-25: Step 5 follow-up, other-city warning and connection pool
- AI: changed `add_to_cart` and `preview_order` to allow a dish from another city with a "delivery will take very long" warning instead of blocking it, and added 2 tests.
- AI: added `psycopg-pool` so database connections are reused. One call went from about 0.7 s to 0.3 s, and the full test run from 3 min 23 s to 1 min 52 s. All 97 tests pass.
- Me: decided not to block other-city dishes, because the judges' tests may use any dish for any user, and approved the new library.

## 2026-12-25: Step 6, FastAPI, login and tokens
- AI: wrote `app/auth.py` (scrypt password hashes, random tokens stored only as SHA-256 hashes in a new `tokens` table, eval tokens valid until 1 March 2027) and `app/main.py` (FastAPI with sign up, log in, profile, `/api/eval/token`, `/health`, and token-protected URLs for every commerce function).
- AI: installed fastapi, uvicorn and httpx2 (pinned), and wrote 28 API tests: wrong password, missing, fake and expired tokens, one user trying another user's cart and orders, and the eval token with all 4 diets. All 125 tests pass, and breaking two login checks on purpose made the matching tests fail.
- Me: specified the URLs, scrypt for passwords, hashed tokens, the same error for a wrong email or password, and eval tokens that stay valid after 31 January 2027.

## 2026-12-26: Step 7, MCP server
- AI: read the docs and source of the official MCP Python SDK 2.4.1 (pinned) and wrote `app/mcp_server.py`: 9 tools with typed input and output schemas that only call `app/commerce.py`, a bearer-token check through `user_from_token` (401 without a valid token), and refusals returned as readable tool errors. It is served at exactly `/mcp` inside the FastAPI app, in stateless mode, with the SDK's localhost-only host check turned off so the Render address works.
- AI: wrote 9 tests with a real MCP client over HTTP (tool list, D0914 blocked for a peanut allergy, a full order, a fake confirmation id refused, two users kept separate) and moved the shared test cleanup into `tests/conftest.py`. All 134 tests pass, and breaking two MCP behaviours on purpose made the matching tests fail.
- Me: specified the 9 tools, `/mcp` with no redirect, the bearer token through `user_from_token`, stateless mode for Render, and testing with a real MCP client.

## 2026-12-27: Step 9, Genie agent loop
- AI: read the current Groq, Gemini and `openai` 3.76.1 docs, then wrote `app/llm.py` (one model list: Groq gpt-oss-120b, Gemini 3.5 Flash-Lite, Groq gpt-oss-20b; a model without a key is skipped, and a failed one is skipped for a minute), `app/genie.py` (an MCP client of our own `/mcp` with the user's token, at most 8 LLM calls per turn, shortened tool results, and tool results handed over as plain text when the model changes mid-turn), `app/chat_store.py` with a new `chat_messages` table, and `POST /api/chat` (server-sent events) and `/api/chat/reset`, limited to 30 messages an hour.
- AI: put Genie's order rules in code: a working preview ends the turn with a preview our code writes, and `place_order` or `confirm_again` is refused unless that preview or second question was shown in an earlier turn. Wrote 12 tests with a fake LLM. All 146 tests pass, and breaking two Genie rules on purpose made the matching tests fail.
- AI: ran 3 real chats (16 real LLM calls, including 2 to diagnose Gemini). Failures found: Gemini refused every call (403: its free tier isn't available for this Google project); Groq hit its per-minute limit by the third message; gpt-oss-20b answered "yes" with a second preview instead of `place_order`, so no order was placed; and for "Spice House 7" the model invented restaurant names instead of searching.
- Me: specified the models and their order, the fallback rules, the memory contents, Genie's code rules, the chat events and the tests, and approved the `openai` library.

## 2026-12-27: Step 8, first deploy
- AI (26 Dec): prepared for Render: added `.python-version` (3.14) and pinned `pydantic` and `anyio`, then checked in a fresh venv that everything installs, the app starts and all 134 tests pass.
- Me: created the Render web service from the GitHub repo, set `DATABASE_URL` in Render's environment settings and deployed it. Live at https://twiggy-genie-5op6.onrender.com.
- AI: checked the live link: `/health` answers, `/mcp` refuses a missing or fake token with 401 and doesn't redirect, and a token from `/api/eval/token` works over MCP (9 tools listed, D0914 refused for a peanut allergy). The test user was deleted afterwards. The first request after a quiet spell took 23 s while the server woke up; the next took 0.2 s.

## 2026-12-27: Step 9 fixes, Groq only, rate limits and a plain yes
- AI: removed Gemini; Genie now uses Groq's gpt-oss-120b, qwen3.8-27b and gpt-oss-20b, in that order. If Groq asks to wait 10 seconds or less, Genie waits and asks the same model once more; a longer wait moves to the next model, and if every model is busy the user is asked kindly to try again in a minute. A real call showed that Groq's free plan lets Qwen write only 1,000 tokens a minute, so Qwen asks for at most 500.
- AI: a plain yes ("yes", "haan", "ok", "place it", "confirm") to an order waiting from an earlier turn now calls `place_order` in code, without the LLM, and our code writes the reply. Shortened the tool descriptions and system prompt the LLM gets (about 1,650 to 1,300 tokens by a rough count), added prompt rules for vague requests and unknown restaurants, and hid the connection-pool warnings that named the database host. The Genie tests went from 12 to 39; all 173 tests pass, and breaking the plain yes and the short wait on purpose made 5 tests fail.
- AI: ran the 3 real chats again (18 real LLM calls, 3 of them to check Qwen). The "yes" in Chat 1 used no LLM call and got the second question for the over-budget order, and "I'm hungry" got one question and no search. Still failing: for "Spice House 7" the model searched four times, then listed three biryanis that no tool had returned.
- Me: chose Groq only and the model order, the wait-and-retry rule, the plain yes in code and the new prompt rules.

## 2026-12-27: Step 9 finished, price check and dish ids

- AI: added a price check in code. Every price in Genie's reply must come from a tool result, the cart, the user's message, the budget or the dishes shown earlier. If not, the model is asked once to fix it; if it fails again, our code lists the dishes the search really found, or says nothing was found.
- AI: Genie now writes the dish id after each dish it offers, like [D1815]. Our code saves those ids in order for "the first one" and removes them before the user sees the text, replacing the old match by dish name. An empty answer from a model is now asked once more before moving to the next model. 5 new tests (44 Genie tests).
- AI: ran Chat 3 ("order a biryani from Spice House 7") again with the real models: 3 LLM calls, no invented dishes. It said nothing was found and offered a wider search, although it had already searched for biryani at any restaurant.
- Me: asked for the price check, the dish ids and the retry after an empty answer, and which prices count as real.

## 2026-12-27: Step 10, the web page

- AI: built the page in plain HTML, CSS and JavaScript (`app/static`), served at `/`: sign up, log in, profile, log out (the token is deleted on the server), a "Try a demo" button, the chat with live tool lines, dish cards with Add buttons, a live cart with + and -, a "Yes, place order" button after a preview, live order status, and browser voice input and read-aloud. Everything from the server goes on the page with `textContent`, never as HTML.
- AI: added a `dishes` event to the chat stream and `GET /api/orders/{id}/events`, which streams one order's status until DELIVERED or CANCELLED, only for its owner. 7 new tests.
- AI: one real chat with the demo profile (5 LLM calls) placed a real order. Two weak answers: "something spicy under 300" got a question about cuisine instead of a search, and "add the second one" (with no list shown before) made the model search and add a dish the user had never seen.
- Me: chose the page's features, the demo profile, and voice with the browser's built-in speech.

## 2026-12-27: Dark mode, Groq key fix, and Step 11 evals
- AI: added a light and dark theme to the page. On Render every Groq call failed with a connection error; the code now cleans the key (spaces, line breaks, quotes and a `GROQ_API_KEY=` prefix) and logs only the class name of the error's cause. After that, the live Genie answered.
- AI: wrote `scripts/run_evals.py`, which runs the first 25 sample intents through `POST /api/chat` with the real models and checks diet, allergens, price, the preview and yes, and the second yes, separately from the app's own rules. If the city has no dish that fits, a task counts as done only if Genie says so and offers a real dish. First run: 11 of 25, 0 violations; 12 failures were questions asked when the request was already clear.
- AI: fixed it with prompt examples and a rule in code: a message that names food must start with a tool call. Also read ids written as `[ D0756 ]`, and let the example buttons wrap. Second run: 19 of 25, 0 violations, but slower (8.3 s per turn) because gpt-oss-120b had used up its daily tokens and the other two models answered. The 6 failures are listed in the README.
- Me: chose dark mode, found the live "busy" problem and named its likely cause, and set the eval rule for dishes that aren't in the data.

## 2026-12-27: Fix "Done" without a tool
- Me: tested a full order on the live link and found that after clicking Add, Genie said "Done" but called no tool, so the cart stayed empty; "make it two" then failed. I asked for the fix in code.
- AI: the Add button now calls `POST /api/cart/items` directly, without the LLM, and shows "Added ..." or the server's reason. A clear cart change ("add ..." after a list, or "make it two", "remove", "swap", "order it", "checkout" with a full cart) must start with a tool; with an empty cart, "make it two" may still get a question.
- AI: a reply that says something was done ("Added", "Done ✅", "placed") when no cart tool worked is not shown: the LLM is asked once to do it with a tool, then our code says nothing was changed. 27 new tests; the Genie and web tests (100) pass, and the full suite passed (207) just before this change. One real full order (search, add, make it two, order it, yes) worked in 8 LLM calls with qwen3.8-27b.

## 2026-12-27: Hinglish cart requests and at most 5 dishes
- Me: found that "last wala order krdena" didn't make Genie use a tool, and asked for Hinglish support in the cart rules, with the exact examples that must and must not count.
- AI: the prompt now says to use Hinglish only if the user's latest message is in Hinglish, and to show at most 5 dishes. `changes_cart` also understands Hinglish ("wala", "pehla", "daal do", "kar do", "hata do", "ek aur"), and never counts a message with "don't", "not", "mat" or "nahi". `claims_a_change` also catches "diya", "kar diya" and "ho gaya", but not questions or "nahi" sentences. Tests added for every example.

## 2026-12-27: Sweets search the Desserts cuisine
- Me: asked that "sweet", "mithai", "meetha" and "dessert" search the Desserts cuisine instead of the text "sweet".
- AI: added that prompt rule (and never to call a dish a sweet unless it came from that search), added "mithai" and "meetha" to the food words so they count as a clear request, and a test for both words.
