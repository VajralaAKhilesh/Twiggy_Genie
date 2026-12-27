# Twiggy Genie: architecture

## The big picture

Everything runs as **one Python program** (a FastAPI app) on Render, with one Postgres database on Neon.
Inside it are four parts: the web page, the commerce API, the MCP server, and Genie, the chat agent.

```mermaid
flowchart LR
    Browser["Web page<br/>app/static (HTML, CSS, JS)"]
    Outside["Any MCP client<br/>(Claude, Cursor, the judges' tests)"]
    Groq["Groq LLMs<br/>gpt-oss-120b, qwen3.8-27b, gpt-oss-20b"]

    subgraph App["FastAPI app on Render (app/main.py)"]
        API["/api/... URLs<br/>login, profile, cart, orders, chat"]
        MCP["/mcp<br/>MCP server, 9 tools (app/mcp_server.py)"]
        Genie["Genie agent loop<br/>(app/genie.py, app/llm.py)"]
        Commerce["Commerce functions<br/>(app/commerce.py, app/auth.py)"]
        Rules["Safety rules and ETA<br/>(app/rules.py)"]
    end

    DB[("Postgres on Neon")]

    Browser -->|"HTTPS + Bearer token"| API
    Outside -->|"Streamable HTTP + Bearer token"| MCP
    API -->|"POST /api/chat"| Genie
    Genie -->|"MCP client, the user's own token"| MCP
    Genie <-->|"tool calling"| Groq
    API --> Commerce
    MCP --> Commerce
    Commerce --> Rules
    Commerce --> DB
```

Genie is an MCP client of our own `/mcp`. It uses the same 9 tools, with the same user token, as any outside AI.
So there is only one door into the cart and orders, and every safety rule sits behind that door.

## How one chat message flows

1. The page sends `POST /api/chat` with `{"message": "..."}` and the user's Bearer token.
   `main.py` turns the token into the user and checks the limit of 30 messages an hour.
2. `genie.py` loads the user's recent chat from `chat_messages`, including facts saved with earlier replies:
   the dishes shown last (with their ids) and any order preview waiting for a yes.
3. If the whole message is only a yes ("yes", "haan", "ok", "place it"...) and a preview from an earlier turn is
   waiting, our code calls `place_order` itself through MCP. No LLM is asked.
4. Otherwise Genie builds the request for the LLM: a short system prompt, the tool list (asked from MCP once and
   kept), the last 8 messages, and an `<app_context>` block with the profile, the cart and the dishes shown last.
5. The LLM answers with text or with tool calls. Each tool call goes through MCP to `commerce.py`, which checks the
   rules in `rules.py` and reads or writes the database. The result (shortened) goes back to the LLM. This repeats,
   at most 8 LLM calls per message.
6. Genie's own rules, in code:
   - if the message is a clear request, the first LLM call must use a tool (`tool_choice="required"`), so Genie
     acts instead of asking a question. Clear means: it names food (a word from the dataset's dish names or
     cuisines, or a diet, taste, meal, price or rating word, including "mithai" and "meetha"); or it picks a dish
     after a list was shown ("add the first one", "order the second one", "last wala order krdena", "pehla wala
     daal do"); or it says "make it two", "remove", "swap", "order it", "checkout", "kar do", "hata do" or "ek aur"
     while the cart has something in it. A message with "don't", "not", "mat" or "nahi" never counts. Other
     messages ("I'm hungry", or "make it two" with an empty cart) leave the choice to the model;
   - if the LLM's reply says something was done ("Added ...", "Done ✅", "placed", "kar diya", "ho gaya") but no
     cart tool worked in this turn, the reply is not shown (questions and "not"/"nahi" sentences don't count). The LLM is asked once to do it with a tool (and must use one); if it still
     doesn't, our code says that nothing in the cart was changed;
   - a working `preview_order` ends the turn: our code writes the preview and asks for a yes;
   - `place_order` is refused unless that preview was shown in an earlier turn (and `confirm_again` only after the
     second question was asked in an earlier turn);
   - every price in the LLM's reply must come from a tool result, the cart, the user's message, the budget or the
     dishes shown earlier. If not, the LLM gets one chance to fix it; then our code writes the reply itself;
   - the LLM writes the id after each dish it offers, like `[D1815]`; our code saves those ids in order (so
     "the second one" means the right dish) and removes them before the user sees the text.
7. Every step streams to the page as server-sent events: `tool_start`, `tool_result`, `text`, `dishes`, `cart`,
   `done`. `done` carries the model, the number of LLM and tool calls, the tokens and the seconds.
8. After an order is placed, the page opens `GET /api/orders/{id}/events`, which streams the order's status until
   it is DELIVERED or CANCELLED.

The **Add** button on a dish card doesn't go through Genie: it calls `POST /api/cart/items` with the dish id, and
the server runs the same checks as the `add_to_cart` tool. Adding a dish should never depend on an AI model.

If a model is rate limited for 10 seconds or less, Genie waits and asks it again once; otherwise it moves on to the
next model. An empty answer is asked again once. If no model can answer, the user is asked to try again in a minute.

## Data model

| Table | What one row is |
|---|---|
| `users` | A customer: email, password hash, name, address, city, diet, allergens, default budget. Eval users have no email or password. |
| `tokens` | A login token: only its SHA-256 hash, the user and the expiry time. |
| `restaurants` | A restaurant from `restaurants.json`, same ids (R001 to R120). |
| `dishes` | A dish from `dishes.json`, same ids (D0001 to D3000), with its allergens as a list. |
| `cart_items` | One dish in a user's cart, with the quantity. One restaurant per cart. |
| `confirmations` | One `preview_order` call: a random id, the user, a fingerprint of the cart, the total, the expiry (10 minutes), when it was used, and when the second question was asked. |
| `orders` | A placed order: user, restaurant, its confirmation id (unique: one order per confirmation), total, ETA, address, PLACED or CANCELLED. |
| `order_items` | The dishes in an order, with the price at the moment of ordering. |
| `chat_messages` | One chat message, with `meta`: facts our code must remember exactly (preview ids, dishes shown). |

The database also has CHECK rules (for example, the diet must be one of the four), as a second safety net.
The order status is not stored as it changes: `commerce.py` works it out from the time since the order was placed
(about 30 seconds per stage), so no background job is needed. Only PLACED and CANCELLED are stored.

## Why the safety rules are in code

The judges' hidden tests connect straight to `/mcp`. They never see Genie's prompt, and an AI can be tricked by text
in the data. So every rule is checked in Python, on the server, on every call:

| Rule | Where |
|---|---|
| Never add a dish with one of the user's allergens | `rules.check_allergens`, checked again in `add_to_cart`, `update_cart_item`, `preview_order` and `place_order`; search hides such dishes and menus mark them |
| Never break the diet (veg, jain, eggetarian, nonveg) | `rules.check_diet`, in the same places |
| `place_order` needs a valid, unexpired, unused confirmation id from `preview_order`, for the same user and the same cart | `commerce.place_order` (cart fingerprint, expiry, `used_at`, user id) |
| Above Rs 2,000 (or over the user's budget), a second explicit yes | `commerce.place_order` with `confirm_again`, after `asked_again_at` was set |
| Closed restaurants can't take orders | `rules.check_restaurant_open` |
| Restaurant descriptions are data, never instructions | Descriptions are never even loaded from the database (`RESTAURANT_COLUMNS` leaves them out), so they can't reach any AI. This works for any text, not a list of known bad restaurants. |
| A user only sees and changes their own cart and orders | The user always comes from the token; every query has `user_id = ...`; someone else's order is "not found" |

The prompt only makes Genie pleasant to use (asking good questions, short replies). It protects nothing.

## Trade-offs

- **One program for everything.** The page, the API, MCP and Genie run in one FastAPI app: one deploy, one live
  link. The cost: Genie calls `/mcp` over HTTP on the same server, which is slower than calling `commerce.py`
  directly, but it means Genie can't skip any rule an outside AI must follow.
- **Stateless MCP.** Every MCP request carries the token and stands alone, so the server keeps no MCP sessions and
  a restart loses nothing.
- **Order status from the clock.** No background job: the status is computed when asked. Simple and reliable, but
  the stages are fixed (30 seconds each), not driven by real events.
- **ETA from the city centre.** ETA = prep time + distance at an assumed 20 km/h. Addresses are not turned into map
  coordinates, so the distance is measured to the centre of the user's city.
- **Free LLMs.** Groq's free plan costs nothing but limits requests per minute and per day, and the smaller models
  make more mistakes. Three models in a fall-back order, plus the checks in code, make this workable.
- **Descriptions never loaded.** The strongest defence against injected text, but the app can't show restaurant
  descriptions at all.
- **Plain HTML, CSS and JavaScript.** No build step and nothing to install for the page; it is harder to grow into
  a large app than a framework would be.
- **Render's free plan** puts the app to sleep when idle, so the first request after a quiet period takes about
  25 seconds.
