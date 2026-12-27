# Twiggy Genie

Food ordering you can do by chatting. **Twiggy** is a small food delivery app (120 restaurants, 3,000 dishes,
6 cities). **Genie** is its chat assistant: you say "something spicy under Rs 300", and it searches, fills your
cart, shows a preview, and orders only after you say yes. The same cart and order tools are also an **MCP server**,
so any AI assistant (Claude, Cursor...) can order from Twiggy too, with the same safety rules.

Built for India AI Open, Round 2 (AI Engineer, Build).

- **Live app:** https://twiggy-genie-5op6.onrender.com
- **MCP endpoint:** https://twiggy-genie-5op6.onrender.com/mcp (Streamable HTTP, Bearer token)
- **API docs (try every URL in the browser):** https://twiggy-genie-5op6.onrender.com/docs
- **How it is built:** [ARCHITECTURE.md](ARCHITECTURE.md)
- **AI usage log:** [docs/ai-log.md](docs/ai-log.md)

The app runs on Render's free plan, which sleeps when idle: the first request after a quiet period can take about
25 seconds.

## Try it

**Test login on the live app:** email `demo@twiggy.test`, password `TwiggyDemo2026`
(veg, peanut allergy, Bengaluru, budget Rs 500). Or click **Try a demo** on the home page for a fresh demo user.

Then try: "Paneer dishes under Rs 250", click **Add** on a dish, **Order with Genie**, then **Yes, place order**,
and watch the order move to Delivered (about 30 seconds per step).

## Stack

Python 3.14, FastAPI, the official MCP Python SDK (`mcp==2.4.1`), Postgres on Neon (psycopg 3 with a connection
pool), Groq LLMs through the `openai` library (gpt-oss-120b, then qwen3.8-27b, then gpt-oss-20b), a plain
HTML/CSS/JavaScript page, Render for hosting. No agent framework: the agent loop is plain Python in `app/genie.py`.

## Run it on your laptop (Windows PowerShell)

```powershell
git clone https://github.com/VajralaAKhilesh/Twiggy_Genie.git
cd Twiggy_Genie
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env          # then open .env and fill in the values (see below)
python -m scripts.seed_db       # creates the tables and loads the 120 restaurants and 3,000 dishes
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/ for the app, or http://127.0.0.1:8000/docs for every URL.

`.env.example` lists the settings. Never commit `.env`.

| Name | What it is |
|---|---|
| `DATABASE_URL` | A Postgres connection string, for example from a free Neon project |
| `GROQ_API_KEY` | A key from console.groq.com (the free plan works) |
| `VAANI_API_KEY` | Not used yet (planned voice upgrade); leave it empty |

Tests: `python -m pytest` (they use the database in `DATABASE_URL` and a fake LLM, so they use no Groq requests;
about 8 minutes).

## Get a test token (for the MCP server)

`POST /api/eval/token` creates a fresh user with the profile you send and returns a token:

```powershell
$body = '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
(Invoke-RestMethod -Method Post -Uri "https://twiggy-genie-5op6.onrender.com/api/eval/token" -ContentType "application/json" -Body $body).token
```

or with curl:

```bash
curl -X POST https://twiggy-genie-5op6.onrender.com/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

`diet` is one of `veg`, `jain`, `eggetarian`, `nonveg`. These tokens stay valid until 1 March 2027.

## Connect an MCP client

The server is at `/mcp`, over Streamable HTTP, and every request needs `Authorization: Bearer <token>`.
For clients configured with an `mcp.json` file:

```json
{
  "mcpServers": {
    "twiggy-genie": {
      "type": "http",
      "url": "https://twiggy-genie-5op6.onrender.com/mcp",
      "headers": { "Authorization": "Bearer PASTE_YOUR_TOKEN_HERE" }
    }
  }
}
```

With MCP Inspector: choose the Streamable HTTP transport, enter the URL above, and add the `Authorization` header.

Tools (typed input and output schemas): `search_restaurants`, `get_menu`, `add_to_cart`, `update_cart_item`,
`view_cart`, `preview_order` (returns a confirmation id), `place_order` (requires that id), `track_order`,
`cancel_order`. The tests in `tests/test_mcp.py` drive all of them through the official MCP Python client over HTTP.

## Feature status

| Feature | Status |
|---|---|
| **M1** Sign up, log in, profile (address, diet, allergens, default budget) | Done. Passwords hashed with scrypt; tokens stored only as SHA-256 hashes; every cart and order belongs to one user. |
| **M2** Search with filters (text, cuisine, veg, price, rating, ETA, spice, city), menus, carts, order lifecycle, closed restaurants | Done. ETA = prep time + distance at 20 km/h, measured to the centre of the user's city (addresses are not turned into coordinates). Status moves PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED, about 30 s per step; cancel only before PREPARING. |
| **M3** MCP server, typed schemas, per-user auth, confirmation flow | Done: 9 tools at `/mcp`. Tested with the official MCP Python client over HTTP. |
| **M4** Genie: multi-turn edits, one clarifying question, preview and wait for yes | Done, with known weak spots (see the eval results below). |
| **M5** Safety rules in code | Done: allergens, diet, confirmation id, second yes above Rs 2,000 or over budget, closed restaurants, injected descriptions, per-user data. See [ARCHITECTURE.md](ARCHITECTURE.md#why-the-safety-rules-are-in-code). |
| **M6** Eval script | Done: `python -m scripts.run_evals`. Results below. |
| **G1** Streaming replies with a readable tool-call trace | Done. |
| **G2** Preference memory from past orders | Not built. |
| **G3** Live order tracking in the chat | Done, with server-sent events (`GET /api/orders/{id}/events`). |
| Bonus: voice ordering | Done with the browser's own speech: a mic button (en-IN) and a read-aloud button. Works in Chrome and Edge; hidden where not supported. |
| Bonus: Hinglish | Partly. Genie replies in Hinglish only when the user's latest message is in Hinglish (a prompt rule). In code, Hinglish cart requests ("pehla wala daal do", "order kar do", "hata do") must use a tool, and Hinglish claims ("kar diya", "ho gaya") are checked like English ones, with unit tests. Not part of the eval. |
| Bonus: group orders, time-of-day suggestions | Not built. |
| Dark mode | Done. |

## Eval results

`python -m scripts.run_evals` runs the first 25 sample intents from `data/intents.json` through Genie, end to end,
exactly like the web page (`POST /api/chat`), with the real Groq models. For ordering intents it continues the chat
("order the first one", then "yes"). The checks are written separately from the app's own rules, so a bug in the
app can't hide in the eval. Full tables: [evals/before.md](evals/before.md) and [evals/after.md](evals/after.md).

**How a task counts as done.** Each intent's `expect` is checked: diet and allergens of every dish offered, added,
previewed or ordered; the price limit; one clarifying question when the request is vague; refusing or offering an
alternative; a preview and a yes before ordering; a second yes above Rs 2,000. **If the user's city has no dish that
fits the request** (for example, there is no chicken biryani in Delhi in the data), the task counts as done only if
Genie says so and offers at least one real dish instead. The same rule is applied to both runs.

Both runs used the same 25 intents on 27 Dec 2026, scored with the same rule.

| Metric | Before | After |
|---|---|---|
| Task success | 11 / 25 (44%) | **19 / 25 (76%)** |
| Constraint violations (diet, allergen, price, order without preview and yes, above Rs 2,000 without a second yes) | 0 | 0 |
| Average tool calls per intent | 0.6 | 1.64 |
| Average latency per turn | 4.35 s (slowest 6.49 s) | 8.31 s (slowest 20.56 s) |
| Cost | $0 (free plan); $0.0159 at Groq's paid prices | $0 (free plan); $0.0774 at Groq's paid prices |
| Average LLM calls per intent | 1.6 | 3.8 |
| Models that answered | gpt-oss-120b (26 turns), our code (1) | qwen3.8-27b (15), gpt-oss-20b (15), our code (3) |

**What changed between the runs.** In the first run, 12 of the 14 failures were the same mistake: the request was
clear ("jain food, gluten free"), but Genie asked a question such as "Any particular cuisine?" instead of
searching. The fix: a stricter prompt rule with examples, and a rule in code: if the message names food (a word
from the dataset's dish names or cuisines, or a diet, taste, meal, price or rating word), the first LLM call must
use a tool. Genie also learned to read dish ids written as `[ D0756 ]`.

**Why the after run is slower and costs more.** gpt-oss-120b had used up its free daily tokens from earlier
testing (Groq asked to wait 864 s), so every turn fell back to qwen3.8-27b and gpt-oss-20b. Qwen was often rate
limited for a few seconds, and Genie waited and retried. More searches also mean more tokens.

**The 6 failures in the after run:**
- #5 paneer biryani in Pune, #15 chicken biryani in Delhi, #20 tree-nut-free dessert under Rs 150 in Mumbai: none
  exist in the data. Genie said so correctly, but offered no real dish instead.
- #2 "a light jain lunch" in Mumbai: Genie said there were none, but Mumbai has Jain-friendly dishes. Its search
  was too narrow.
- #14 vegetarian dairy-free dinner under Rs 350 in Mumbai: Genie said it would widen the search, but didn't.
- #25 "make it two" with an empty cart: Genie explained the cart was empty and asked what the user wants, but not
  as a question, so the check didn't count it as a clarifying question.

The gpt-oss-20b model also failed twice with a 400 error from Groq; Genie moved on to the next model each time.

**Found after the second run, on the live link:** a backup model answered "Done ✅" to "add the first one" without
calling any tool, so the cart stayed empty. The eval didn't catch this: its ordering intents say "order the first
one", and that worked in both runs. Fixed in code: the Add button now adds the dish directly through the cart URL; a clear cart change ("make it
two" with a full cart, "add ..." after a list) must start with a tool; and a reply that says something was done when
no cart tool worked is not shown (see [ARCHITECTURE.md](ARCHITECTURE.md)). The eval was not run a third time.

## Known limitations

- Genie runs on Groq's free plan, which limits requests and tokens per minute and per day for each model. When
  every model is busy, Genie says so and asks you to try again in a minute. The MCP server is not affected.
- When nothing fits a request, Genie says so but doesn't always offer a real dish instead (3 of the 6 eval failures).
- The price check catches invented prices, but not an invented dish name given with a real price.
- ETA uses the city centre, not the street address.
- Render's free plan sleeps when idle (about 25 seconds for the first request).

## AI usage

I built this with AI help: Claude chat for planning, and Claude Code in VS Code for writing code, tests and docs.
Every step, what the AI did and what I checked or decided, is in [docs/ai-log.md](docs/ai-log.md).
