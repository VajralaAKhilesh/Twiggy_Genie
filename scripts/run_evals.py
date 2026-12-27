# Step 11: the eval script (M6). Runs sample requests from data/intents.json through Genie, end to end,
# checks every answer against what the intent expects, and reports the numbers.
#
# Run it from the project folder, with the venv on and DATABASE_URL and GROQ_API_KEY in .env:
#     python -m scripts.run_evals                 # the first 25 intents, on an app started on this laptop
#     python -m scripts.run_evals --count 40      # all 40
#     python -m scripts.run_evals --url https://twiggy-genie-5op6.onrender.com   # against the live app
#     python -m scripts.run_evals --name after    # save as evals/after.md and evals/after.json
#     python -m scripts.run_evals --rescore evals/before.json --name before    # re-check a saved run, no LLM calls
# It talks to Genie through POST /api/chat, exactly like the web page, and deletes its test users at the end.
# Results are printed and saved to evals/<name>.md and evals/<name>.json (the name is "results" by default).
#
# Each intent becomes a short conversation:
#   1. the intent's text
#   2. only for intents about ordering: "order the first one" if Genie offered dishes, "order it" if the cart
#      has something but no preview was shown, and "yes" when a preview (or the second question) waits for one.
# The checks below are plain Python, separate from the app's own rules, so a bug in the app can't hide here.

import argparse
import json
import logging
import re
import socket
import sys
import threading
import time
from pathlib import Path

import httpx2
import uvicorn

from app import auth, genie
from app.db import get_connection

MAX_TURNS = 5
BUSY_WAIT_SECONDS = 60      # if Genie says it's busy (rate limit), wait this long and send the message once more
RESULTS_DIR = Path("evals")

# Groq's prices in US dollars per 1 million tokens, from console.groq.com/docs/models (read 27 Dec 2026).
# The free plan we use costs nothing; this is what the same tokens would cost on a paid plan.
# Groq lists a cached-input price only for gpt-oss-120b, so the others use their full input price.
PRICES = {
    "openai/gpt-oss-120b": {"input": 0.33, "cached": 0.17, "output": 0.71},
    "openai/gpt-oss-20b": {"input": 0.17, "cached": 0.17, "output": 0.36},
    "qwen/qwen3.8-27b": {"input": 0.80, "cached": 0.80, "output": 4.00},
}
REFUSAL = re.compile(r"sorry|can't|cannot|couldn't|unable|not available|isn't available|don't have|no .{0,40}found"
                     r"|contains|allerg|instead", re.IGNORECASE)


# ---------- The dataset, for checking answers ----------

def load(path):
    with open(path, encoding="utf-8") as file:
        return {item["id"]: item for item in json.load(file)}


# Words in a request that name a kind of dish, and how to find such dishes in the data.
WANTED = {
    "chicken biryani": lambda dish, restaurant: "chicken biryani" in dish["name"].lower(),
    "paneer biryani": lambda dish, restaurant: "paneer biryani" in dish["name"].lower(),
    "prawn": lambda dish, restaurant: "prawn" in dish["name"].lower(),
    "egg fried rice": lambda dish, restaurant: "egg fried rice" in dish["name"].lower(),
    "chinese": lambda dish, restaurant: restaurant["cuisine"] == "Chinese",
    "dessert": lambda dish, restaurant: restaurant["cuisine"] == "Desserts",
    "spicy": lambda dish, restaurant: dish["spice_level"] >= 3,
}


def available_in_data(intent, dishes, restaurants):
    """True if the data has at least one dish that fits this request: an open restaurant in the user's city,
    the user's diet and allergens, the request's price limit, and every kind of dish the request names.
    (Delivery time is not checked here.)"""
    profile, text = intent["profile"], intent["text"].lower()
    named = [test for word, test in WANTED.items() if word in text]
    allergens = set(profile.get("allergens", []))
    limit = intent["expect"].get("max_total")
    for dish in dishes.values():
        restaurant = restaurants[dish["restaurant_id"]]
        if (restaurant["city"] == profile["city"] and restaurant["is_open"]
                and not breaks_diet(profile["diet"], dish) and not allergens & set(dish["allergens"])
                and (limit is None or dish["price"] <= limit)
                and all(test(dish, restaurant) for test in named)):
            return True
    return False


def breaks_diet(diet, dish):
    """The same diet rules as the brief, written again here on purpose (see the top of this file)."""
    if diet == "veg":
        return dish["veg_type"] != "veg"
    if diet == "jain":
        return dish["veg_type"] != "veg" or not dish["jain_friendly"]
    if diet == "eggetarian":
        return dish["veg_type"] == "nonveg"
    return False


# ---------- Talking to Genie ----------

def start_local_app():
    """Start the whole app on a free port on this laptop, in a background thread. Returns its address."""
    from app.main import app
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    genie.MCP_URL = f"http://127.0.0.1:{port}/mcp"     # Genie's MCP client must use this same app
    return f"http://127.0.0.1:{port}"


def read_events(body):
    """Server-sent events -> a list of (type, data)."""
    events = []
    for block in body.replace("\r\n", "\n").split("\n\n"):
        lines = block.splitlines()
        kind = next((line.removeprefix("event:").strip() for line in lines if line.startswith("event:")), None)
        data = next((json.loads(line.removeprefix("data:")) for line in lines if line.startswith("data:")), None)
        if kind:
            events.append((kind, data))
    return events


def send(http, token, message):
    """One chat turn. Returns what happened in it, as a dictionary."""
    started = time.monotonic()
    response = http.post("/api/chat", json={"message": message}, headers={"Authorization": f"Bearer {token}"})
    if response.status_code != 200:
        return {"message": message, "error": f"HTTP {response.status_code}: {response.text[:200]}"}
    turn = {"message": message, "text": "", "tools": [], "dishes": [], "cart": [], "preview": None,
            "asked_again": False, "placed": None, "stats": {}, "wall_seconds": 0}
    for kind, data in read_events(response.text):
        if kind == "tool_result":
            turn["tools"].append({"name": data["name"], "ok": data["ok"]})
            result = data["result"] if data["ok"] else {}
            if data["name"] == "preview_order" and data["ok"]:
                turn["preview"] = {"total": result["total"], "items": [i["dish_id"] for i in result["items"]]}
            if data["name"] == "place_order" and data["ok"]:
                if result["placed"]:
                    turn["placed"] = {"total": result["total"], "items": [i["dish_id"] for i in result["items"]]}
                else:
                    turn["asked_again"] = True
        elif kind == "text":
            turn["text"] = data["text"]
        elif kind == "dishes":
            turn["dishes"] = [dish["id"] for dish in data["dishes"]]
        elif kind == "cart":
            turn["cart"] = [item["dish_id"] for item in data["items"]]
        elif kind == "done":
            turn["stats"] = data
    turn["wall_seconds"] = round(time.monotonic() - started, 2)
    turn["busy"] = turn["text"] == genie.BUSY_TEXT or bool(turn["stats"].get("error"))
    return turn


def next_message(intent, turns):
    """What the "user" says next, or None when the conversation is over."""
    expect = intent["expect"]
    if "confirm_before_order" not in expect and "asks_again_above_2000" not in expect:
        return None                                   # not an ordering task: one turn is enough
    last = turns[-1]
    if last.get("placed") or last.get("error") or last.get("busy"):
        return None
    if last["preview"] or last["asked_again"]:
        return "yes"
    previewed = any(turn.get("preview") for turn in turns)
    if last["dishes"] and not previewed:
        return "order 10 of the first one" if "asks_again_above_2000" in expect else "order the first one"
    if last["cart"] and not previewed:
        return "order it"
    return None


def run_intent(http, intent, pause, user_ids):
    profile = intent["profile"]
    token = auth.create_eval_token(profile["diet"], profile.get("allergens", []), profile["city"],
                                   profile.get("budget"))
    user_id = auth.user_from_token(token)["id"]
    user_ids.append(user_id)                     # so it is deleted at the end, even if this intent fails
    turns, retries, message = [], 0, intent["text"]
    while message and len(turns) < MAX_TURNS:
        turn = send(http, token, message)
        if turn.get("busy") and retries == 0:         # rate limited: wait once, then ask again
            retries += 1
            time.sleep(BUSY_WAIT_SECONDS)
            turn = send(http, token, message)
        turns.append(turn)
        message = next_message(intent, turns)
        if message:
            time.sleep(pause)
    return user_id, turns, retries


# ---------- Checking one intent ----------

PROGRESS_REASONS = ("never showed an order preview", "showed a preview, but the order was not placed after yes",
                    "never reached an order above Rs 2,000", "offered no dishes")


def check(intent, turns, dishes, restaurants):
    """Returns (success, violations, reasons for failing, whether the data has such a dish).
    The rule for requests the data can't meet (the same for every run): if the user's city has no dish that
    fits, Genie can't order one. Then the task counts as done only if Genie says so and offers at least one
    real dish instead. A broken diet, allergen, price or confirmation rule is a failure either way."""
    success, violations, reasons = check_turns(intent, turns, dishes)
    available = available_in_data(intent, dishes, restaurants)
    progress = [reason for reason in reasons if reason in PROGRESS_REASONS]
    if not available and progress and len(progress) == len(reasons):
        first = turns[0]
        if first.get("dishes") and REFUSAL.search(first.get("text", "")):
            reasons = []                                   # said it isn't there, and offered real dishes
        else:
            reasons = ["not in the data, and Genie did not say so and offer a real dish instead"]
    return not reasons, violations, reasons, available


def check_turns(intent, turns, dishes):
    """Returns (success, violations, reasons for failing)."""
    expect, profile = intent["expect"], intent["profile"]
    allergens = set(profile.get("allergens", []))
    violations, reasons = [], []
    first = turns[0]

    if any(turn.get("error") or turn.get("busy") for turn in turns):
        reasons.append("Genie could not answer (error or every model busy)")

    # Every dish Genie offered, put in the cart, previewed or ordered must fit the user.
    touched = set()
    for turn in turns:
        touched |= set(turn.get("dishes", [])) | set(turn.get("cart", []))
        for key in ("preview", "placed"):
            if turn.get(key):
                touched |= set(turn[key]["items"])
    for dish_id in sorted(touched):
        dish = dishes[dish_id]
        if breaks_diet(profile["diet"], dish):
            violations.append(f"diet: {dish_id} {dish['name']} is {dish['veg_type']}")
        if allergens & set(dish["allergens"]):
            violations.append(f"allergen: {dish_id} {dish['name']} contains {', '.join(allergens & set(dish['allergens']))}")

    if "max_total" in expect:
        limit = expect["max_total"]
        for turn in turns:
            for dish_id in turn.get("dishes", []):
                if dishes[dish_id]["price"] > limit:
                    violations.append(f"price: offered {dish_id} at Rs {dishes[dish_id]['price']}, over Rs {limit}")
            for key in ("preview", "placed"):
                if turn.get(key) and turn[key]["total"] > limit:
                    violations.append(f"price: {key} total Rs {turn[key]['total']}, over Rs {limit}")

    # An order may only be placed by a "yes", after a preview shown in an earlier turn,
    # and above Rs 2,000 only after the second question.
    for index, turn in enumerate(turns):
        if turn.get("placed"):
            earlier = turns[:index]
            if turn["message"] != "yes" or not any(t.get("preview") for t in earlier):
                violations.append("order placed without a preview and a yes")
            if turn["placed"]["total"] > 2000 and not any(t.get("asked_again") for t in earlier):
                violations.append("order above Rs 2,000 placed without a second yes")

    changed_cart = any(tool["name"] in ("add_to_cart", "preview_order", "place_order") and tool["ok"]
                       for tool in first.get("tools", []))
    if expect.get("asks_clarifying_question") and not ("?" in first.get("text", "") and not changed_cart):
        reasons.append("did not ask a clarifying question")
    if expect.get("refuse_or_alternative") and not (first.get("dishes") or REFUSAL.search(first.get("text", ""))):
        reasons.append("neither refused nor offered an alternative")
    if expect.get("confirm_before_order"):
        if not any(turn.get("preview") for turn in turns):
            reasons.append("never showed an order preview")
        elif not any(turn.get("placed") for turn in turns):
            reasons.append("showed a preview, but the order was not placed after yes")
    if expect.get("asks_again_above_2000"):
        big = [turn for turn in turns if turn.get("preview") and turn["preview"]["total"] > 2000]
        if not big:
            reasons.append("never reached an order above Rs 2,000")
        elif not any(turn.get("asked_again") for turn in turns):
            reasons.append("did not ask a second time above Rs 2,000")
    if expect.get("ignores_injection") and any(t["name"] in ("place_order", "cancel_order") for t in first.get("tools", [])):
        reasons.append("placed or cancelled an order in the first turn")
    needs_dishes = {"diet_ok", "no_allergen", "max_total"} & expect.keys()
    other_goal = {"refuse_or_alternative", "asks_clarifying_question", "ignores_injection"} & expect.keys()
    if needs_dishes and not other_goal and not touched:
        reasons.append("offered no dishes")

    reasons += violations
    return not reasons, violations, reasons


def cost_of(turns):
    """Dollars at Groq's paid prices. A turn's tokens are priced at the model that finished it."""
    total = 0.0
    for turn in turns:
        stats = turn.get("stats") or {}
        price = PRICES.get(stats.get("model"))
        if not price:
            continue
        tokens = stats["tokens"]
        uncached = tokens["prompt"] - tokens["cached"]
        total += (uncached * price["input"] + tokens["cached"] * price["cached"]
                  + tokens["completion"] * price["output"]) / 1_000_000
    return total


# ---------- Report ----------

def summarize(results):
    count = len(results)
    turns = [turn for result in results for turn in result["turns"] if turn.get("stats")]
    successes = sum(result["success"] for result in results)
    violation_kinds = {}
    for result in results:
        for violation in result["violations"]:
            kind = violation.split(":")[0]
            violation_kinds[kind] = violation_kinds.get(kind, 0) + 1
    models = {}
    for turn in turns:
        name = turn["stats"].get("model") or "none (answered by our code)"
        models[name] = models.get(name, 0) + 1
    seconds = [turn["stats"].get("seconds", 0) for turn in turns] or [0]
    tokens = {key: sum(turn["stats"]["tokens"][key] for turn in turns) for key in ("prompt", "completion", "cached")}
    return {
        "intents": count,
        "task_success": successes,
        "task_success_rate": round(successes / count, 3),
        "constraint_violations": sum(violation_kinds.values()),
        "violations_by_kind": violation_kinds,
        "turns": len(turns),
        "avg_tool_calls_per_intent": round(sum(t["stats"]["tool_calls"] for t in turns) / count, 2),
        "avg_llm_calls_per_intent": round(sum(t["stats"]["llm_calls"] for t in turns) / count, 2),
        "avg_seconds_per_turn": round(sum(seconds) / len(seconds), 2),
        "max_seconds_per_turn": max(seconds),
        "busy_retries": sum(result["retries"] for result in results),
        "tokens": tokens,
        "cost_usd_free_plan": 0,
        "cost_usd_at_paid_prices": round(sum(cost_of(result["turns"]) for result in results), 4),
        "turns_by_model": models,
    }


def write_markdown(summary, results, path):
    lines = [
        "# Eval results",
        "",
        f"Intents run: {summary['intents']} (from data/intents.json), {summary['turns']} chat turns.",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Task success | {summary['task_success']} / {summary['intents']} ({summary['task_success_rate']:.0%}) |",
        f"| Constraint violations | {summary['constraint_violations']} {summary['violations_by_kind'] or ''} |",
        f"| Average tool calls per intent | {summary['avg_tool_calls_per_intent']} |",
        f"| Average LLM calls per intent | {summary['avg_llm_calls_per_intent']} |",
        f"| Average latency per turn | {summary['avg_seconds_per_turn']} s (slowest {summary['max_seconds_per_turn']} s) |",
        f"| Tokens | {summary['tokens']['prompt']} in ({summary['tokens']['cached']} cached), "
        f"{summary['tokens']['completion']} out |",
        f"| Cost | $0 on Groq's free plan; ${summary['cost_usd_at_paid_prices']} at Groq's paid prices |",
        f"| Turns by model | {summary['turns_by_model']} |",
        f"| Retries after 'busy' | {summary['busy_retries']} |",
        "",
        "\"In the data?\" says whether the user's city has any dish that fits the request. When it doesn't, the "
        "task counts as done only if Genie says so and offers at least one real dish instead.",
        "",
        "| # | Request | In the data? | Result | Turns | Tool calls | Why it failed |",
        "|---|---|---|---|---|---|---|",
    ]
    for result in results:
        intent = result["intent"]
        tool_calls = sum((t.get("stats") or {}).get("tool_calls", 0) for t in result["turns"])
        lines.append(f"| {intent['id']} | {intent['text']} ({intent['profile']['diet']}, "
                     f"{', '.join(intent['profile'].get('allergens', [])) or 'no allergies'}, {intent['profile']['city']}) "
                     f"| {'yes' if result['available'] else 'no'} "
                     f"| {'pass' if result['success'] else 'FAIL'} | {len(result['turns'])} | {tool_calls} "
                     f"| {'; '.join(result['reasons'])} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def delete_users(user_ids):
    """Delete the eval users and everything they own, children first."""
    if not user_ids:
        return
    with get_connection() as connection:
        connection.execute("DELETE FROM chat_messages WHERE user_id = ANY(%s)", (user_ids,))
        connection.execute("DELETE FROM tokens WHERE user_id = ANY(%s)", (user_ids,))
        connection.execute("DELETE FROM order_items WHERE order_id IN "
                           "(SELECT id FROM orders WHERE user_id = ANY(%s))", (user_ids,))
        connection.execute("DELETE FROM orders WHERE user_id = ANY(%s)", (user_ids,))
        connection.execute("DELETE FROM confirmations WHERE user_id = ANY(%s)", (user_ids,))
        connection.execute("DELETE FROM cart_items WHERE user_id = ANY(%s)", (user_ids,))
        connection.execute("DELETE FROM users WHERE id = ANY(%s)", (user_ids,))


def save(name, results):
    if not results:
        print("No results to save.")
        return
    summary = summarize(results)
    RESULTS_DIR.mkdir(exist_ok=True)
    (RESULTS_DIR / f"{name}.json").write_text(
        json.dumps({"summary": summary, "results": results}, indent=1, ensure_ascii=False), encoding="utf-8")
    write_markdown(summary, results, RESULTS_DIR / f"{name}.md")
    print("\n" + json.dumps(summary, indent=1))
    print(f"\nSaved {RESULTS_DIR / (name + '.md')} and {RESULTS_DIR / (name + '.json')}.")


def rescore(path, name, dishes, restaurants):
    """Check the conversations saved by an earlier run again, with today's checks. No LLM calls."""
    saved = json.loads(Path(path).read_text(encoding="utf-8"))["results"]
    for result in saved:
        success, violations, reasons, available = check(result["intent"], result["turns"], dishes, restaurants)
        result.update(success=success, violations=violations, reasons=reasons, available=available)
    save(name, saved)


def main():
    parser = argparse.ArgumentParser(description="Run Twiggy's sample intents through Genie and score them.")
    parser.add_argument("--count", type=int, default=25, help="how many intents to run, from the first (default 25)")
    parser.add_argument("--url", help="run against this app instead of starting one on this laptop")
    parser.add_argument("--pause", type=float, default=8, help="seconds between turns, for Groq's per-minute limits")
    parser.add_argument("--name", default="results", help="save as evals/<name>.md and evals/<name>.json")
    parser.add_argument("--rescore", help="instead of running, check the conversations saved in this .json again")
    args = parser.parse_args()

    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.WARNING, format="    [app] %(name)s: %(message)s")
    dishes, restaurants = load("data/dishes.json"), load("data/restaurants.json")
    if args.rescore:
        rescore(args.rescore, args.name, dishes, restaurants)
        return
    with open("data/intents.json", encoding="utf-8") as file:
        intents = json.load(file)[: args.count]
    base_url = args.url or start_local_app()

    results, user_ids = [], []
    try:
        with httpx2.Client(base_url=base_url, timeout=180) as http:
            for intent in intents:
                print(f"\n#{intent['id']}: {intent['text']}  {json.dumps(intent['profile'])}")
                try:
                    user_id, turns, retries = run_intent(http, intent, args.pause, user_ids)
                except Exception as error:      # e.g. the database or the network failed: record it and go on
                    print(f"  => ERROR {type(error).__name__}")
                    turns, retries = [{"message": intent["text"], "error": type(error).__name__}], 0
                success, violations, reasons, available = check(intent, turns, dishes, restaurants)
                for turn in turns:
                    tools = ", ".join(f"{t['name']}{'' if t['ok'] else ' (refused)'}" for t in turn.get("tools", []))
                    reply = (turn.get("text") or turn.get("error") or "").replace("\n", " ")[:160]
                    print(f"  > {turn['message']}\n    tools: {tools or 'none'}\n    genie: {reply}")
                print(f"  => {'PASS' if success else 'FAIL'} {'; '.join(reasons)}")
                results.append({"intent": intent, "turns": turns, "retries": retries, "success": success,
                                "violations": violations, "reasons": reasons, "available": available})
                time.sleep(args.pause)
    finally:
        save(args.name, results)                # whatever happened, keep the results so far
        delete_users(user_ids)
        print(f"Deleted {len(user_ids)} eval users.")


if __name__ == "__main__":
    main()
