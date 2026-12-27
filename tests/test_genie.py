# Tests for Genie (app/genie.py) and the chat URLs in app/main.py.
# A fake LLM stands in for Groq, so these tests use none of our free requests.
# Everything else is real: the chat URL, Genie's MCP client, our /mcp tools and the database.
# Each fake "brain" below plays the model: it reads what Genie sends and picks a tool or writes a reply.

import asyncio
import json
import re
import time
from types import SimpleNamespace

import httpx2
import openai
import pytest

from app import auth, chat_store, genie, llm
from app.db import get_connection

SAFE_DISH = "D0905"      # Pani Puri, R037 Bengaluru: veg, gluten, Rs 170
PEANUT_DISH = "D0914"    # Vada Pav (Regular), R037: veg, gluten + peanut
OTHER_DISH = "D0001"     # from R001, another Bengaluru restaurant


# ---------- The fake LLM ----------

class FakeLLM:
    """Takes the place of llm.call_model. `brain(model_name, messages)` decides each answer."""

    def __init__(self):
        self.brain = None
        self.calls = []      # every request Genie made: which model, and the messages it sent
        self.delay = 0       # seconds to wait before answering, like a real model

    async def __call__(self, model, messages, tools, tool_choice="auto"):
        self.calls.append({"model": model["name"], "messages": messages, "tool_choice": tool_choice})
        await asyncio.sleep(self.delay)
        return self.brain(model["name"], messages)


@pytest.fixture
def fake_llm(monkeypatch, server_url):
    """Genie with two fake models instead of the real ones, using the test server's /mcp."""
    monkeypatch.setattr(genie, "MCP_URL", f"{server_url}/mcp")
    monkeypatch.setattr(llm, "PROVIDERS", {"fake": {"base_url": "", "key_name": "FAKE_LLM_KEY"}})
    monkeypatch.setattr(llm, "MODELS", [{"provider": "fake", "name": "fake-1", "settings": {}},
                                        {"provider": "fake", "name": "fake-2", "settings": {}}])
    monkeypatch.setenv("FAKE_LLM_KEY", "not-a-real-key")
    monkeypatch.setattr(llm, "_resting_until", {})
    fake = FakeLLM()
    monkeypatch.setattr(llm, "call_model", fake)
    return fake


def say(text):
    """The fake model answers in text."""
    return llm.make_reply(text, [])


def use(name, **arguments):
    """The fake model picks one tool."""
    return llm.make_reply(None, [{"id": f"call-{name}", "name": name, "arguments": json.dumps(arguments)}])


def turn_message(messages):
    """The last message of this turn's input: the app's context, then what the user typed."""
    return next(m["content"] for m in reversed(messages) if m["role"] == "user" and "</app_context>" in m["content"])


def user_said(messages):
    return turn_message(messages).split("</app_context>\n", 1)[1]


def confirmation_in(messages):
    return re.search(r"confirmation_id ([\w-]+)", turn_message(messages)).group(1)


def after_tool(messages):
    """The last tool result, or None if the model hasn't used a tool yet in this turn."""
    return json.loads(messages[-1]["content"]) if messages[-1]["role"] == "tool" else None


# ---------- Talking to the server ----------

def new_token(created_users, diet="nonveg", allergens=None, budget=None):
    """A fresh eval user in Bengaluru, deleted after the test."""
    token = auth.create_eval_token(diet, allergens or [], "Bengaluru", budget)
    created_users.append(auth.user_from_token(token)["id"])
    return token


def api(server_url, token):
    """A plain HTTP client, for setting up a test through our normal URLs (not through Genie)."""
    return httpx2.Client(base_url=server_url, headers={"Authorization": f"Bearer {token}"}, timeout=60)


def read_events(body):
    """Server-sent events -> a list of (type, data). Each event is an "event:" line and a "data:" line,
    followed by an empty line."""
    events = []
    for block in body.replace("\r\n", "\n").split("\n\n"):
        kind = data = None
        for line in block.splitlines():
            if line.startswith("event:"):
                kind = line.removeprefix("event:").strip()
            elif line.startswith("data:"):
                data = json.loads(line.removeprefix("data:"))
        if kind:
            events.append((kind, data))
    return events


def chat(server_url, token, message):
    """Send one chat message and return all its events."""
    with api(server_url, token) as http:
        response = http.post("/api/chat", json={"message": message})
    assert response.status_code == 200, response.text
    return read_events(response.text)


def first(events, kind):
    return next(data for event_kind, data in events if event_kind == kind)


def tools_started(events):
    return [data["name"] for kind, data in events if kind == "tool_start"]


# ---------- The door ----------

def test_chat_needs_a_valid_token(server_url):
    with httpx2.Client(base_url=server_url) as http:
        assert http.post("/api/chat", json={"message": "hi"}).status_code == 401
        assert http.post("/api/chat", json={"message": "hi"},
                         headers={"Authorization": "Bearer made-up-token"}).status_code == 401


# ---------- A whole order, over five turns ----------

def order_brain(model, messages):
    said, result = user_said(messages), after_tool(messages)
    if said == "something spicy under 300":
        if result is None:
            return use("search_restaurants", min_spice=3, max_price=300)
        dishes = [dish for restaurant in result["restaurants"] for dish in restaurant["dishes"]]
        return say("\n".join(f"{n}. {d['name']}: Rs {d['price']} [{d['id']}]"
                             for n, d in enumerate(dishes[:3], start=1)))
    if result is not None:
        return say("Done.")
    if said == "add the first one":
        return use("add_to_cart", dish_id=re.search(r"^1\. (D\d{4}) ", turn_message(messages), re.M).group(1))
    if said == "make it two":
        return use("update_cart_item", dish_id=re.search(r"\((D\d{4})\)", turn_message(messages)).group(1),
                   quantity=2)
    if said == "order it":
        return use("preview_order")
    # No "yes" here: a plain yes never reaches the model, our code handles it.


def test_a_normal_order_over_several_turns(fake_llm, server_url, created_users):
    fake_llm.brain = order_brain
    token = new_token(created_users, diet="veg", allergens=["peanut"], budget=1000)

    events = chat(server_url, token, "something spicy under 300")
    assert tools_started(events) == ["search_restaurants"]
    listed = first(events, "text")["text"]
    assert "[D" not in listed                                   # the ids are hidden from the user
    done = first(events, "done")
    assert done["model"] == "fake-1" and done["llm_calls"] == 2 and done["tool_calls"] == 1
    assert set(done["tokens"]) == {"prompt", "completion", "cached"} and done["seconds"] > 0

    events = chat(server_url, token, "add the first one")
    first_name = listed.splitlines()[0].split(". ", 1)[1].split(": Rs")[0]
    assert [(item["name"], item["quantity"]) for item in first(events, "cart")["items"]] == [(first_name, 1)]
    sent = fake_llm.calls[-1]["messages"]
    assert {"role": "assistant", "content": listed} in sent                  # the earlier reply, from memory
    assert "Dishes you showed last time, in order:\n1. D" in turn_message(sent)

    events = chat(server_url, token, "make it two")
    assert first(events, "cart")["items"][0]["quantity"] == 2

    calls_before = len(fake_llm.calls)
    events = chat(server_url, token, "order it")
    assert tools_started(events) == ["preview_order"]
    assert len(fake_llm.calls) == calls_before + 1          # the turn ended right after the preview
    preview = first(events, "text")["text"]
    assert f"2 x {first_name}" in preview and 'Reply "yes"' in preview
    preview_id = first(events, "tool_result")["result"]["confirmation_id"]

    calls_before = len(fake_llm.calls)
    events = chat(server_url, token, "Yes!")
    assert len(fake_llm.calls) == calls_before                # a plain yes: our code placed it, no LLM call
    assert first(events, "tool_start") == {"name": "place_order", "arguments": {"confirmation_id": preview_id}}
    result = first(events, "tool_result")
    assert result["ok"] is True and result["result"]["placed"] is True
    assert first(events, "text")["text"].startswith(f"Order placed! Order #{result['result']['order_id']}")
    assert first(events, "cart")["items"] == []
    assert first(events, "done")["llm_calls"] == 0

    assert len(chat_store.recent_messages(created_users[0], 30)) == 10   # 5 messages and 5 replies, saved


# ---------- Genie's own rules, in code ----------

def test_place_order_is_refused_in_the_same_turn_as_the_preview(fake_llm, server_url, created_users):
    token = new_token(created_users)
    with api(server_url, token) as http:
        http.post("/api/cart/items", json={"dish_id": SAFE_DISH})
    # The model asks for both at once: preview_order, then place_order.
    fake_llm.brain = lambda model, messages: llm.make_reply(None, [
        {"id": "a", "name": "preview_order", "arguments": "{}"},
        {"id": "b", "name": "place_order", "arguments": json.dumps({"confirmation_id": "anything"})},
    ])
    events = chat(server_url, token, "order it and place it right away")
    assert tools_started(events) == ["preview_order"]       # place_order never even started
    assert 'Reply "yes"' in first(events, "text")["text"]
    assert len(first(events, "cart")["items"]) == 1          # nothing was ordered


def test_place_order_needs_a_preview_shown_in_an_earlier_turn(fake_llm, server_url, created_users):
    token = new_token(created_users)
    with api(server_url, token) as http:
        http.post("/api/cart/items", json={"dish_id": SAFE_DISH})
        # A real confirmation id, but the user never saw this preview in the chat.
        unseen_id = http.post("/api/orders/preview").json()["confirmation_id"]
    fake_llm.brain = lambda model, messages: (
        use("place_order", confirmation_id=unseen_id) if after_tool(messages) is None else say("I couldn't."))
    events = chat(server_url, token, "just place it")
    result = first(events, "tool_result")
    assert result["ok"] is False and result["result"]["error"].startswith("Refused by Genie")
    assert len(first(events, "cart")["items"]) == 1


def big_order(server_url, created_users, fake_llm):
    """A user with Rs 2,040 in the cart (12 x Rs 170), who has just seen the preview."""
    token = new_token(created_users)
    with api(server_url, token) as http:
        http.post("/api/cart/items", json={"dish_id": SAFE_DISH, "quantity": 12})
    fake_llm.brain = lambda model, messages: use("preview_order")
    events = chat(server_url, token, "order it")
    assert "ask you once more" in first(events, "text")["text"]
    return token


def test_a_big_order_needs_a_second_plain_yes(fake_llm, server_url, created_users):
    token = big_order(server_url, created_users, fake_llm)
    calls_before = len(fake_llm.calls)

    events = chat(server_url, token, "haan")                      # first yes: the server wants a second one
    assert first(events, "tool_start")["arguments"].get("confirm_again") is None
    assert first(events, "tool_result")["result"]["placed"] is False
    assert first(events, "text")["text"].startswith("Please confirm once more.")

    events = chat(server_url, token, "OK.")                       # second yes: confirm_again=true
    assert first(events, "tool_start")["arguments"]["confirm_again"] is True
    assert first(events, "tool_result")["result"]["placed"] is True
    assert "Order placed!" in first(events, "text")["text"]
    assert len(fake_llm.calls) == calls_before                    # both yeses were handled without the LLM


def test_the_llm_cannot_skip_the_second_question(fake_llm, server_url, created_users):
    token = big_order(server_url, created_users, fake_llm)

    def brain(model, messages):
        result = after_tool(messages)
        if result is None:   # it tries to skip the second question with confirm_again=true straight away
            return use("place_order", confirmation_id=confirmation_in(messages), confirm_again=True)
        return use("place_order", confirmation_id=confirmation_in(messages))
    fake_llm.brain = brain

    # Not a plain yes, so these go to the LLM.
    events = chat(server_url, token, "yes, go ahead and place it")
    results = [data for kind, data in events if kind == "tool_result"]
    assert results[0]["ok"] is False and "confirm_again" in results[0]["result"]["error"]
    assert results[1]["ok"] is True and results[1]["result"]["placed"] is False
    assert "Please confirm once more" in first(events, "text")["text"]

    events = chat(server_url, token, "yes, I'm sure, place it")   # now the second question was asked earlier
    assert first(events, "tool_result")["result"]["placed"] is True


# ---------- A plain yes, handled by our code ----------

@pytest.mark.parametrize("message", ["yes", "Yes!", "  YES please ", "haan", "Haan ji", "ok", "Okay.",
                                     "place it", "Confirm", "go ahead!"])
def test_a_plain_yes(message):
    assert genie.is_clear_yes(message)


@pytest.mark.parametrize("message", ["yes but make it 3", "no", "yes, add a coke", "not yet", "ok what else",
                                     "place it tomorrow", ""])
def test_not_a_plain_yes(message):
    assert not genie.is_clear_yes(message)


def test_a_yes_with_a_change_goes_to_the_llm(fake_llm, server_url, created_users):
    token = new_token(created_users)
    with api(server_url, token) as http:
        http.post("/api/cart/items", json={"dish_id": SAFE_DISH})

    def brain(model, messages):
        if user_said(messages) == "order it":
            return use("preview_order")
        if after_tool(messages) is None:                          # "yes but make it 3": change, then preview again
            return use("update_cart_item", dish_id=SAFE_DISH, quantity=3)
        return use("preview_order")
    fake_llm.brain = brain
    chat(server_url, token, "order it")

    calls_before = len(fake_llm.calls)
    events = chat(server_url, token, "yes but make it 3")
    assert len(fake_llm.calls) == calls_before + 2
    assert tools_started(events) == ["update_cart_item", "preview_order"]   # no order placed
    assert "3 x" in first(events, "text")["text"] and 'Reply "yes"' in first(events, "text")["text"]


def test_a_yes_with_nothing_waiting_goes_to_the_llm(fake_llm, server_url, created_users):
    token = new_token(created_users)
    fake_llm.brain = lambda model, messages: say("Yes to what? Tell me what you'd like to eat.")
    events = chat(server_url, token, "yes")
    assert tools_started(events) == [] and first(events, "done")["llm_calls"] == 1


def test_a_yes_to_a_changed_cart_is_refused_kindly(fake_llm, server_url, created_users):
    token = new_token(created_users)
    with api(server_url, token) as http:
        http.post("/api/cart/items", json={"dish_id": SAFE_DISH})
    fake_llm.brain = lambda model, messages: use("preview_order")
    chat(server_url, token, "order it")
    with api(server_url, token) as http:                        # the cart changes after the preview
        http.post("/api/cart/items", json={"dish_id": SAFE_DISH})

    events = chat(server_url, token, "yes")
    assert first(events, "tool_result")["ok"] is False
    text = first(events, "text")["text"]
    assert text.startswith("I couldn't place the order. The cart changed") and "preview_order" not in text

    fake_llm.brain = lambda model, messages: say("What would you like to do?")
    calls_before = len(fake_llm.calls)
    chat(server_url, token, "yes")                              # nothing is waiting any more: the LLM answers
    assert len(fake_llm.calls) == calls_before + 1


def test_a_peanut_dish_is_refused(fake_llm, server_url, created_users):
    token = new_token(created_users, diet="veg", allergens=["peanut"])
    fake_llm.brain = lambda model, messages: (
        use("add_to_cart", dish_id=PEANUT_DISH) if after_tool(messages) is None else say("Sorry, it has peanut."))
    events = chat(server_url, token, "add a vada pav")
    result = first(events, "tool_result")
    assert result["ok"] is False and "peanut" in result["result"]["error"]
    assert first(events, "cart")["items"] == []
    assert "peanut" in fake_llm.calls[-1]["messages"][-1]["content"]   # the model was told why


# ---------- Checking replies: real prices, and dish ids ----------

def asked_to_fix(messages):
    """True if our code just asked the model to fix its reply."""
    return messages[-1]["role"] == "user" and "<app_check>" in messages[-1]["content"]


def found_dishes(messages):
    """The dishes in this turn's last search result, each with its restaurant's name."""
    result = next(json.loads(m["content"]) for m in reversed(messages) if m["role"] == "tool")
    return [dict(dish, restaurant=r["name"]) for r in result["restaurants"] for dish in r["dishes"]]


def test_a_made_up_price_gets_one_chance_to_be_fixed(fake_llm, server_url, created_users):
    token = new_token(created_users, diet="veg")

    def brain(model, messages):
        if after_tool(messages) is None and not asked_to_fix(messages):
            return use("search_restaurants", text="jeera rice")
        if not asked_to_fix(messages):
            return say("1. Chicken Biryani, Rs 250, Tadka Cafe 73 [D9999]")      # invented dish and price
        dish = found_dishes(messages)[0]
        return say(f"1. {dish['name']}, Rs {dish['price']}, {dish['restaurant']} [{dish['id']}]")
    fake_llm.brain = brain

    events = chat(server_url, token, "biryani please")
    text = first(events, "text")["text"]
    dish = found_dishes(fake_llm.calls[-1]["messages"])[0]
    assert text == f"1. {dish['name']}, Rs {dish['price']}, {dish['restaurant']}"   # the fixed reply, no id
    assert "Rs 250" in fake_llm.calls[-1]["messages"][-1]["content"]     # the model was told which price
    assert first(events, "done")["llm_calls"] == 3


def test_a_made_up_price_twice_is_replaced_by_what_the_search_found(fake_llm, server_url, created_users):
    token = new_token(created_users, diet="veg")
    fake_llm.brain = lambda model, messages: (
        use("search_restaurants", text="jeera rice") if after_tool(messages) is None and not asked_to_fix(messages)
        else say("Try our Chicken Biryani for just ₹250!"))

    events = chat(server_url, token, "biryani please")
    text = first(events, "text")["text"]
    assert text.startswith("I couldn't find exactly that.") and "Jeera Rice" in text and "250" not in text
    assert first(events, "done")["llm_calls"] == 3


def test_the_second_one_is_the_right_dish_when_two_have_the_same_name(fake_llm, server_url, created_users):
    token = new_token(created_users, diet="veg")
    picked = {}

    def brain(model, messages):
        if user_said(messages) == "jeera rice please":
            if after_tool(messages) is None:
                return use("search_restaurants", text="jeera rice")
            dishes = found_dishes(messages)
            one, two = next((a, b) for a in dishes for b in dishes
                            if a["name"] == b["name"] and a["restaurant"] != b["restaurant"])
            picked["second"] = two
            return say(f"1. {one['name']}, Rs {one['price']}, {one['restaurant']} [{one['id']}]\n"
                       f"2. {two['name']}, Rs {two['price']}, {two['restaurant']} [{two['id']}]")
        if after_tool(messages) is None:      # "add the second one": its id comes from the app's context
            return use("add_to_cart", dish_id=re.search(r"^2\. (D\d{4}) ", turn_message(messages), re.M).group(1))
        return say("Added.")
    fake_llm.brain = brain

    listed = first(chat(server_url, token, "jeera rice please"), "text")["text"]
    assert "[D" not in listed
    cart = first(chat(server_url, token, "add the second one"), "cart")
    assert [item["dish_id"] for item in cart["items"]] == [picked["second"]["id"]]
    assert cart["restaurant"]["name"] == picked["second"]["restaurant"]


def test_offered_dishes_are_sent_as_a_dishes_event(fake_llm, server_url, created_users):
    token = new_token(created_users, diet="veg")

    def brain(model, messages):
        if user_said(messages) != "jeera rice please":
            return say("You're welcome!")
        if after_tool(messages) is None:
            return use("search_restaurants", text="jeera rice")
        dishes = found_dishes(messages)[:2]
        return say("\n".join(f"{n}. {d['name']}, Rs {d['price']} [{d['id']}]" for n, d in enumerate(dishes, start=1)))
    fake_llm.brain = brain

    events = chat(server_url, token, "jeera rice please")
    kinds = [kind for kind, _ in events]
    assert kinds.index("text") < kinds.index("dishes") < kinds.index("cart")    # the cards come after the reply
    offered = found_dishes(fake_llm.calls[-1]["messages"])[:2]
    cards = first(events, "dishes")["dishes"]
    assert [card["id"] for card in cards] == [dish["id"] for dish in offered]
    assert {"name", "restaurant", "price", "spice"} <= set(cards[0])

    events = chat(server_url, token, "thanks")                                    # no dishes offered: no cards
    assert "dishes" not in [kind for kind, _ in events]


@pytest.mark.parametrize("message", ["Paneer dishes under Rs 250", "something spicy under 300", "jain food, gluten free",
                                     "chicken biryani for two", "a dessert under 150", "I want prawn curry"])
def test_a_message_that_names_food_is_a_clear_request(message):
    assert genie.names_food(message)


def test_mithai_and_meetha_count_as_food():
    assert genie.names_food("kuch mithai chahiye") and genie.names_food("kuch meetha khana hai")


@pytest.mark.parametrize("message", ["I'm hungry", "something nice", "make it two", "yes", "add the second one",
                                     "order it", "track my order"])
def test_a_vague_message_is_not_a_clear_request(message):
    assert not genie.names_food(message)


def test_a_clear_request_must_start_with_a_tool(fake_llm, server_url, created_users):
    token = new_token(created_users, diet="veg")
    fake_llm.brain = lambda model, messages: (
        use("search_restaurants", text="paneer") if after_tool(messages) is None and user_said(messages) != "I'm hungry"
        else say("What would you like?"))

    chat(server_url, token, "Paneer dishes under Rs 250")
    assert [call["tool_choice"] for call in fake_llm.calls] == ["required", "auto"]   # only the first call is forced
    chat(server_url, token, "I'm hungry")
    assert fake_llm.calls[-1]["tool_choice"] == "auto"                                # a vague message may get a question


# ---------- Cart changes: a clear change starts with a tool, and "Done" must be true ----------

FULL_CART = {"items": [{"dish_id": SAFE_DISH}]}
SHOWN = [{"id": SAFE_DISH}]


@pytest.mark.parametrize("message, cart, shown", [
    ("make it two", FULL_CART, []), ("make it 3", FULL_CART, []), ("make it 1", FULL_CART, []),
    ("remove the pani puri", FULL_CART, []), ("order it", FULL_CART, []), ("checkout", FULL_CART, []),
    ("add the first one", {"items": []}, SHOWN),
    # Hinglish, after a list was shown (cart empty or not)
    ("order the second one", {"items": []}, SHOWN), ("last wala order krdena", {"items": []}, SHOWN),
    ("pehla wala daal do", FULL_CART, SHOWN),
    # Hinglish, with something in the cart
    ("do kar do", FULL_CART, []), ("order kar do", FULL_CART, []), ("hata do", FULL_CART, []),
    ("ek aur", FULL_CART, [])])
def test_a_clear_cart_change(message, cart, shown):
    assert genie.changes_cart(message, cart, shown)


@pytest.mark.parametrize("message, cart, shown", [
    ("make it two", {"items": []}, []),          # empty cart: not clear, the model may ask a question
    ("order it", {"items": []}, []),
    ("add the first one", {"items": []}, []),    # no dishes shown yet
    ("thanks", FULL_CART, SHOWN),
    ("don't order it", FULL_CART, SHOWN), ("order mat karo", FULL_CART, SHOWN),   # a "no" is never a change
    ("kya haal hai", FULL_CART, SHOWN),
    ("order kar do", {"items": []}, [])])        # empty cart and no list: nothing to order yet
def test_not_a_clear_cart_change(message, cart, shown):
    assert not genie.changes_cart(message, cart, shown)


@pytest.mark.parametrize("text", ["Done ✅", "Done.", "Added 2 Pani Puri to your cart.", "I have updated it to 2.",
                                  "Your order has been placed!", "Kadai Paneer cart mein daal diya.",
                                  "Order kar diya!", "Ho gaya ✅", "ho gaya"])
def test_a_reply_that_says_something_was_done(text):
    assert genie.claims_a_change(text)


@pytest.mark.parametrize("text", ["You haven't ordered anything yet, your cart is empty.",
                                  "Would you like me to add it to your cart?", "I couldn't add it: it has peanut.",
                                  "1. Pani Puri, Rs 170, Chaat Corner [D0905]", "Your cart has 2 Pani Puri.",
                                  "Kya main ise cart mein daal doon?", "Kya order kar diya",
                                  "Order nahi hua, cart khaali hai.", "Maine kuch nahi daala, cart mein daal diya nahi."])
def test_a_reply_that_does_not_say_something_was_done(text):
    assert not genie.claims_a_change(text)


def test_make_it_two_with_a_full_cart_must_start_with_a_tool(fake_llm, server_url, created_users):
    token = new_token(created_users, diet="veg")
    fake_llm.brain = lambda model, messages: (
        use("update_cart_item", dish_id=SAFE_DISH, quantity=2) if after_tool(messages) is None else say("Now 2."))
    with api(server_url, token) as http:
        http.post("/api/cart/items", json={"dish_id": SAFE_DISH})

    events = chat(server_url, token, "make it two")
    assert fake_llm.calls[0]["tool_choice"] == "required"
    assert first(events, "cart")["items"][0]["quantity"] == 2


def test_make_it_two_with_an_empty_cart_may_get_a_question(fake_llm, server_url, created_users):
    token = new_token(created_users, diet="veg")
    fake_llm.brain = lambda model, messages: say("Your cart is empty. What would you like?")
    events = chat(server_url, token, "make it two")
    assert fake_llm.calls[0]["tool_choice"] == "auto"
    assert first(events, "text")["text"] == "Your cart is empty. What would you like?"


def test_done_without_a_tool_gets_one_chance_to_do_it(fake_llm, server_url, created_users):
    token = new_token(created_users, diet="veg")

    def brain(model, messages):
        if after_tool(messages) is not None:
            return say("Added.")
        if asked_to_fix(messages):
            return use("add_to_cart", dish_id=SAFE_DISH)
        return say("Done ✅")                          # says it, but uses no tool: the bug from the live app
    fake_llm.brain = brain

    events = chat(server_url, token, "please put a pani puri in")
    assert first(events, "text")["text"] == "Added."
    assert first(events, "cart")["items"][0]["dish_id"] == SAFE_DISH
    assert "no tool did it" in fake_llm.calls[1]["messages"][-1]["content"]     # the model was told why
    assert fake_llm.calls[1]["tool_choice"] == "required"                        # and had to use a tool


def test_done_twice_without_a_tool_says_honestly_nothing_changed(fake_llm, server_url, created_users):
    token = new_token(created_users, diet="veg")
    fake_llm.brain = lambda model, messages: say("Done ✅")
    events = chat(server_url, token, "please put a pani puri in")
    assert first(events, "text")["text"] == genie.NOTHING_CHANGED_TEXT
    assert first(events, "cart")["items"] == []
    assert first(events, "done")["llm_calls"] == 2


def test_dish_ids_and_prices_are_read_from_a_reply():
    known = {"D0001": {"id": "D0001"}, "D0002": {"id": "D0002"}}
    text, shown = genie.read_dish_ids("1. Dosa [D0002]\n2. Idli [ D0001 ]\n3. Made up [D9999]", known)
    assert text == "1. Dosa\n2. Idli\n3. Made up"                # every id is hidden, with or without spaces,
    assert shown == [known["D0002"], known["D0001"]]             # and only ids a tool returned are kept
    assert genie.read_dish_ids("1. Idli 【D0001】\n2. Dosa (D0002)", known) == ("1. Idli\n2. Dosa",
                                                                         [known["D0001"], known["D0002"]])
    assert genie.prices_in("₹272, Rs 1,020 or rs.99, in 3 hrs") == {272, 1020, 99}


# ---------- Models and limits ----------

def test_switches_to_the_next_model_in_the_middle_of_a_turn(fake_llm, server_url, created_users):
    token = new_token(created_users, diet="veg")

    def brain(model, messages):
        if model == "fake-1" and after_tool(messages) is not None:
            raise llm.ModelFailed("429 (fake rate limit)")
        if model == "fake-1":
            return use("search_restaurants", text="paneer")
        return say("Here are some paneer dishes.")
    fake_llm.brain = brain

    done = first(chat(server_url, token, "paneer please"), "done")
    assert done["model"] == "fake-2" and done["llm_calls"] == 3
    handed_over = fake_llm.calls[-1]["messages"]
    assert handed_over[-1]["role"] == "tool" and handed_over[-1]["name"] == "search_restaurants"   # same format

    chat(server_url, token, "thanks")                 # fake-1 rests for a minute,
    assert fake_llm.calls[-1]["model"] == "fake-2"    # so the next turn starts with fake-2


def test_an_empty_answer_is_asked_again_once(fake_llm, server_url, created_users):
    token = new_token(created_users)

    def brain(model, messages):
        if model == "fake-1" and len(fake_llm.calls) in (1, 3, 4):
            raise llm.EmptyAnswer("empty answer")
        return say("Hi!")
    fake_llm.brain = brain

    done = first(chat(server_url, token, "hello"), "done")           # empty, asked again: it answers
    assert done["model"] == "fake-1" and done["llm_calls"] == 2
    done = first(chat(server_url, token, "hello again"), "done")     # empty twice: the next model answers
    assert done["model"] == "fake-2"
    assert [call["model"] for call in fake_llm.calls] == ["fake-1", "fake-1", "fake-1", "fake-1", "fake-2"]


@pytest.mark.parametrize("pasted", ["gsk_abc123", " gsk_abc123\n", "gsk_abc\n123", '"gsk_abc123"', "'gsk_abc123'",
                                    "GROQ_API_KEY=gsk_abc123", 'GROQ_API_KEY = "gsk_abc123"\r\n'])
def test_the_key_is_cleaned(monkeypatch, pasted):
    monkeypatch.setenv("GROQ_API_KEY", pasted)
    assert llm.api_key("groq") == "gsk_abc123"


def test_a_key_of_only_spaces_counts_as_no_key(monkeypatch):
    monkeypatch.setattr(llm, "_resting_until", {})
    monkeypatch.setenv("GROQ_API_KEY", " \n ")
    assert llm.models_with_key() == []


def test_models_without_a_key_are_skipped(monkeypatch):
    monkeypatch.setattr(llm, "_resting_until", {})
    monkeypatch.setenv("GROQ_API_KEY", "not-a-real-key")
    assert [model["name"] for model in llm.available_models()] == [
        "openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b"]
    monkeypatch.delenv("GROQ_API_KEY")
    assert llm.available_models() == []


# ---------- Rate limits ----------

def test_a_short_rate_limit_waits_and_asks_the_same_model_again(fake_llm, server_url, created_users):
    token = new_token(created_users)

    def brain(model, messages):
        if len(fake_llm.calls) == 1:
            raise llm.RateLimited(wait=1)             # "try again in 1 second"
        return say("Hi!")
    fake_llm.brain = brain

    done = first(chat(server_url, token, "hello"), "done")
    assert [call["model"] for call in fake_llm.calls] == ["fake-1", "fake-1"]
    assert done["model"] == "fake-1" and done["llm_calls"] == 2 and done["seconds"] >= 1


def test_a_long_rate_limit_moves_to_the_next_model(fake_llm, server_url, created_users):
    token = new_token(created_users)

    def brain(model, messages):
        if model == "fake-1":
            raise llm.RateLimited(wait=30)            # too long to wait for
        return say("Hi!")
    fake_llm.brain = brain

    done = first(chat(server_url, token, "hello"), "done")
    assert [call["model"] for call in fake_llm.calls] == ["fake-1", "fake-2"]
    assert done["model"] == "fake-2" and done["seconds"] < 10
    assert llm._resting_until["fake-1"] - time.monotonic() > 20   # fake-1 rests for Groq's 30 seconds


def test_only_one_retry_after_a_short_wait(fake_llm, server_url, created_users):
    token = new_token(created_users)

    def brain(model, messages):
        if model == "fake-1":
            raise llm.RateLimited(wait=0.2)           # short, but it happens again after the wait
        return say("Hi!")
    fake_llm.brain = brain

    chat(server_url, token, "hello")
    assert [call["model"] for call in fake_llm.calls] == ["fake-1", "fake-1", "fake-2"]


def test_when_every_model_is_busy_the_user_is_told_kindly(fake_llm, server_url, created_users):
    token = new_token(created_users)

    def brain(model, messages):
        raise llm.RateLimited(wait=None)              # Groq didn't say how long: each model rests a minute
    fake_llm.brain = brain

    events = chat(server_url, token, "hello")
    assert first(events, "text")["text"] == genie.BUSY_TEXT
    assert first(events, "done")["llm_calls"] == 2

    events = chat(server_url, token, "hello?")                    # both still resting: no call is wasted
    assert first(events, "text")["text"] == genie.BUSY_TEXT
    assert first(events, "done")["llm_calls"] == 0


@pytest.mark.anyio
async def test_groqs_wait_time_is_read_from_its_answer(monkeypatch):
    request = httpx2.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    headers = {}

    class FakeCompletions:                        # stands in for the openai library's client
        async def create(self, **request_fields):
            response = httpx2.Response(429, headers=headers, request=request)
            raise openai.RateLimitError("Rate limit reached", response=response, body=None)
    monkeypatch.setattr(llm, "_client", lambda provider: SimpleNamespace(chat=SimpleNamespace(
        completions=FakeCompletions())))

    headers["retry-after"] = "7"
    with pytest.raises(llm.RateLimited) as caught:
        await llm.call_model(llm.MODELS[0], [], [])
    assert caught.value.wait == 7.0

    del headers["retry-after"]                    # no header: we don't know how long
    with pytest.raises(llm.RateLimited) as caught:
        await llm.call_model(llm.MODELS[0], [], [])
    assert caught.value.wait is None


def test_stops_after_8_llm_calls(fake_llm, server_url, created_users):
    token = new_token(created_users)
    fake_llm.brain = lambda model, messages: use("view_cart")   # a model that never stops using tools
    events = chat(server_url, token, "keep going")
    done = first(events, "done")
    assert done["llm_calls"] == 8 and done["tool_calls"] == 8
    assert "too many steps" in first(events, "text")["text"]


@pytest.mark.anyio
async def test_two_users_chatting_at_the_same_time(fake_llm, server_url, created_users):
    alice, bob = new_token(created_users), new_token(created_users)
    fake_llm.delay = 0.3     # each answer takes a moment, so the two turns overlap
    fake_llm.brain = lambda model, messages: (
        use("add_to_cart", dish_id=SAFE_DISH if "alice" in user_said(messages) else OTHER_DISH)
        if after_tool(messages) is None else say("Added."))

    async def send(token, message):
        async with httpx2.AsyncClient(base_url=server_url, headers={"Authorization": f"Bearer {token}"},
                                      timeout=60) as http:
            response = await http.post("/api/chat", json={"message": message})
        return read_events(response.text)

    alice_events, bob_events = await asyncio.gather(send(alice, "alice wants pani puri"),
                                                    send(bob, "bob wants something else"))
    assert [item["dish_id"] for item in first(alice_events, "cart")["items"]] == [SAFE_DISH]
    assert [item["dish_id"] for item in first(bob_events, "cart")["items"]] == [OTHER_DISH]
    assert chat_store.recent_messages(created_users[0], 30)[0]["content"] == "alice wants pani puri"
    assert chat_store.recent_messages(created_users[1], 30)[0]["content"] == "bob wants something else"


def test_new_chat_and_30_messages_an_hour(fake_llm, server_url, created_users):
    token = new_token(created_users)
    fake_llm.brain = lambda model, messages: say("Hi!")
    chat(server_url, token, "hello")
    with api(server_url, token) as http:
        assert http.post("/api/chat/reset").json() == {"cleared": True}
    chat(server_url, token, "hello again")
    assert all(m["content"] != "hello" for m in fake_llm.calls[-1]["messages"])   # the old chat is forgotten

    with get_connection() as connection:              # 2 messages sent + 28 more = 30 in the last hour
        connection.execute("""INSERT INTO chat_messages (user_id, role, content)
                              SELECT %s, 'user', 'filler' FROM generate_series(1, 28)""", (created_users[0],))
    with api(server_url, token) as http:
        assert http.post("/api/chat", json={"message": "one more"}).status_code == 429


def test_tool_schemas_are_simplified_for_the_llm():
    schema = {"type": "object", "title": "search", "properties": {"city": {
        "anyOf": [{"type": "string"}, {"type": "null"}], "default": None, "title": "City", "description": "A city"}}}
    assert genie.simplify_schema(schema) == {
        "type": "object", "properties": {"city": {"type": "string", "description": "A city"}}}


def test_the_llm_gets_only_the_first_sentence_of_each_tool_description():
    tool = SimpleNamespace(name="cancel_order", input_schema={"type": "object", "properties": {}},
                           description="Cancel one of the user's orders. Only possible while it is\nPLACED or ACCEPTED.")
    assert genie.llm_tool(tool)["function"]["description"] == "Cancel one of the user's orders."
