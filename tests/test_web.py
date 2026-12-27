# Tests for Step 10: the web page, the live order status URL and logging out.

import json
from pathlib import Path

import httpx2

from app import auth, main
from app.db import get_connection

SAFE_DISH = "D0905"      # Pani Puri, R037 Bengaluru, Rs 170
STATIC = Path(__file__).parent.parent / "app" / "static"


def new_token(created_users):
    """A fresh eval user in Bengaluru (nonveg, no allergies, no budget), deleted after the test."""
    token = auth.create_eval_token("nonveg", [], "Bengaluru", None)
    created_users.append(auth.user_from_token(token)["id"])
    return token


def client(server_url, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return httpx2.Client(base_url=server_url, headers=headers, timeout=60)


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


def place_an_order(server_url, token):
    with client(server_url, token) as http:
        http.post("/api/cart/items", json={"dish_id": SAFE_DISH})
        confirmation_id = http.post("/api/orders/preview").json()["confirmation_id"]
        order = http.post("/api/orders", json={"confirmation_id": confirmation_id}).json()
    assert order["placed"] is True
    return order["order_id"]


# ---------- The page ----------

def test_the_page_is_served_at_the_root(server_url):
    with client(server_url) as http:
        page = http.get("/")
        assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
        assert "<title>Twiggy" in page.text and "/static/app.js" in page.text
        assert http.get("/static/app.js").status_code == 200
        assert http.get("/static/style.css").status_code == 200
        assert http.post("/mcp", json={}).status_code == 401     # the MCP door still works behind the page


def test_the_page_never_uses_innerhtml():
    # Names and messages come from the server, so they must go on the page as text, never as HTML.
    code = (STATIC / "app.js").read_text(encoding="utf-8")
    assert ".innerHTML" not in code and ".outerHTML" not in code and "insertAdjacentHTML" not in code


def test_the_add_button_uses_the_cart_url_not_the_ai():
    # The Add button on a dish card must add the dish itself, so no AI model can skip it.
    code = (STATIC / "app.js").read_text(encoding="utf-8")
    assert 'api("POST", "/api/cart/items", { dish_id: dish.id })' in code
    assert "sendMessage(`add the" not in code


def test_the_cart_url_the_add_button_uses_adds_or_says_why_not(server_url, created_users):
    token = auth.create_eval_token("veg", ["peanut"], "Bengaluru", None)
    created_users.append(auth.user_from_token(token)["id"])
    with client(server_url, token) as http:
        added = http.post("/api/cart/items", json={"dish_id": SAFE_DISH})
        assert added.status_code == 200 and added.json()["items"][0]["dish_id"] == SAFE_DISH
        refused = http.post("/api/cart/items", json={"dish_id": "D0914"})   # Vada Pav: contains peanut
        assert refused.status_code == 400 and "peanut" in refused.json()["detail"]


# ---------- Live order status ----------

def test_order_status_streams_until_delivered(monkeypatch, server_url, created_users):
    monkeypatch.setattr(main, "ORDER_CHECK_SECONDS", 0.5)
    token = new_token(created_users)
    order_id = place_an_order(server_url, token)
    with get_connection() as connection:     # pretend it was placed 115 s ago: 5 s before DELIVERED
        connection.execute("UPDATE orders SET placed_at = now() - interval '115 seconds' WHERE id = %s", (order_id,))

    with client(server_url, token) as http:
        response = http.get(f"/api/orders/{order_id}/events")   # returns when the stream ends
    assert response.status_code == 200
    statuses = [data["status"] for kind, data in read_events(response.text) if kind == "status"]
    assert statuses == ["OUT_FOR_DELIVERY", "DELIVERED"]           # one event per change, then it stops


def test_a_cancelled_order_ends_the_stream(server_url, created_users):
    token = new_token(created_users)
    order_id = place_an_order(server_url, token)
    with client(server_url, token) as http:
        http.post(f"/api/orders/{order_id}/cancel")
        events = read_events(http.get(f"/api/orders/{order_id}/events").text)
    assert events == [("status", {"order_id": order_id, "status": "CANCELLED"})]


def test_only_the_owner_can_follow_an_order(server_url, created_users):
    alice, bob = new_token(created_users), new_token(created_users)
    order_id = place_an_order(server_url, alice)
    with client(server_url, bob) as http:
        response = http.get(f"/api/orders/{order_id}/events")
    assert response.status_code == 400 and "No order" in response.json()["detail"]
    with client(server_url) as http:
        assert http.get(f"/api/orders/{order_id}/events").status_code == 401


# ---------- Logging out ----------

def test_logout_stops_the_token(server_url, created_users):
    token = new_token(created_users)
    with client(server_url, token) as http:
        assert http.post("/api/logout").json() == {"logged_out": True}
        assert http.get("/api/profile").status_code == 401
