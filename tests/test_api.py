# Tests for the web URLs in app/main.py, sent through FastAPI's test client (no browser or server needed).
# They use the real Neon database, and delete every user they create, with their tokens, carts and orders.
# Run them from the project folder:  python -m pytest

import secrets

import pytest
from fastapi.testclient import TestClient

from app.auth import hash_token
from app.db import get_connection
from app.main import app

client = TestClient(app)   # sends requests straight to our app, as a browser would

PASSWORD = "correct-horse-42"

# Real dishes, all in open Bengaluru restaurants.
JAIN_DISH = "D0005"      # Idli Sambar, R001: veg, Jain-friendly, no allergens
VEG_DISH = "D0905"       # Pani Puri, R037: veg, not Jain-friendly, gluten
EGG_DISH = "D0464"       # Egg Fried Rice (Large), R019: egg dish, egg + soy
NONVEG_DISH = "D0903"    # Chicken Kathi Roll, R037: nonveg
PEANUT_DISH = "D0914"    # Vada Pav (Regular), R037: veg, gluten + peanut


# ---------- Helpers ----------

def delete_users(user_ids):
    """Delete test users and everything they own, children first (tokens, orders... point to users)."""
    if not user_ids:
        return
    with get_connection() as connection:
        connection.execute("DELETE FROM tokens WHERE user_id = ANY(%s)", (user_ids,))
        connection.execute(
            "DELETE FROM order_items WHERE order_id IN (SELECT id FROM orders WHERE user_id = ANY(%s))", (user_ids,)
        )
        connection.execute("DELETE FROM orders WHERE user_id = ANY(%s)", (user_ids,))
        connection.execute("DELETE FROM confirmations WHERE user_id = ANY(%s)", (user_ids,))
        connection.execute("DELETE FROM cart_items WHERE user_id = ANY(%s)", (user_ids,))
        connection.execute("DELETE FROM users WHERE id = ANY(%s)", (user_ids,))


@pytest.fixture
def created_users():
    """A list the test fills with the ids of users it creates. After the test, they are all deleted."""
    user_ids = []
    yield user_ids
    delete_users(user_ids)


def user_id_for(token):
    with get_connection() as connection:
        return connection.execute(
            "SELECT user_id FROM tokens WHERE token_hash = %s", (hash_token(token),)
        ).fetchone()["user_id"]


def sign_up(created_users, diet="nonveg", allergens=None, city="Bengaluru"):
    """Create an account through the API. Returns (email, token)."""
    email = f"pytest-{secrets.token_hex(4)}@example.com"
    reply = client.post("/api/signup", json={
        "email": email,
        "password": PASSWORD,
        "profile": {"name": "Test", "address": "1 Test Street", "city": city,
                    "diet": diet, "allergens": allergens or [], "default_budget": 800},
    })
    assert reply.status_code == 200, reply.text
    created_users.append(reply.json()["user"]["id"])
    return email, reply.json()["token"]


def get_eval_token(created_users, body):
    reply = client.post("/api/eval/token", json=body)
    assert reply.status_code == 200, reply.text
    token = reply.json()["token"]
    created_users.append(user_id_for(token))
    return reply, token


def auth(token):
    """The header that carries a token."""
    return {"Authorization": "Bearer " + token}


def can_add(token, dish_id):
    """Try to add a dish. If it was added, remove it again so the next dish starts with an empty cart."""
    reply = client.post("/api/cart/items", json={"dish_id": dish_id}, headers=auth(token))
    if reply.status_code == 200:
        client.put(f"/api/cart/items/{dish_id}", json={"quantity": 0}, headers=auth(token))
        return True
    assert reply.status_code == 400, reply.text
    return False


# ---------- Health ----------

def test_health():
    reply = client.get("/health")
    assert reply.status_code == 200
    assert reply.json() == {"status": "ok"}


# ---------- Sign up and log in ----------

def test_sign_up_log_in_and_see_the_profile(created_users):
    email, token = sign_up(created_users, diet="Non-Veg", allergens=["Peanuts", " soy "])
    profile = client.get("/api/profile", headers=auth(token)).json()
    assert profile["email"] == email
    assert profile["diet"] == "nonveg"                      # "Non-Veg" was tidied
    assert profile["allergens"] == ["peanuts", "soy"]
    assert "password_hash" not in profile

    reply = client.post("/api/login", json={"email": email.upper(), "password": PASSWORD})
    assert reply.status_code == 200
    new_token = reply.json()["token"]
    assert new_token != token
    assert client.get("/api/profile", headers=auth(new_token)).status_code == 200


def test_wrong_password_and_unknown_email_get_the_same_error(created_users):
    email, _ = sign_up(created_users)
    wrong_password = client.post("/api/login", json={"email": email, "password": "not-the-password"})
    unknown_email = client.post("/api/login", json={"email": "nobody-here@example.com", "password": PASSWORD})
    assert wrong_password.status_code == 401
    assert unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json() == {"detail": "Wrong email or password."}


def test_passwords_and_tokens_are_stored_only_as_hashes(created_users):
    email, token = sign_up(created_users)
    with get_connection() as connection:
        user = connection.execute("SELECT * FROM users WHERE email = %s", (email,)).fetchone()
        token_rows = connection.execute("SELECT token_hash FROM tokens WHERE user_id = %s", (user["id"],)).fetchall()
    assert PASSWORD not in user["password_hash"]
    assert token not in [row["token_hash"] for row in token_rows]
    assert hash_token(token) in [row["token_hash"] for row in token_rows]


def test_the_same_email_cannot_sign_up_twice(created_users):
    email, _ = sign_up(created_users)
    reply = client.post("/api/signup", json={
        "email": email, "password": PASSWORD, "profile": {"city": "Pune", "diet": "veg"},
    })
    assert reply.status_code == 400
    assert "already exists" in reply.json()["detail"]


def test_sign_up_refuses_bad_values():
    good_profile = {"city": "Pune", "diet": "veg"}
    bad = [
        {"email": "no-at-sign", "password": PASSWORD, "profile": good_profile},
        {"email": "short@example.com", "password": "short", "profile": good_profile},
        {"email": "diet@example.com", "password": PASSWORD, "profile": {"city": "Pune", "diet": "vegan"}},
        {"email": "budget@example.com", "password": PASSWORD,
         "profile": {"city": "Pune", "diet": "veg", "default_budget": 0}},
    ]
    for body in bad:
        reply = client.post("/api/signup", json=body)
        assert reply.status_code == 400, body


def test_updating_the_profile_changes_what_is_allowed(created_users):
    _, token = sign_up(created_users, diet="veg")
    assert can_add(token, PEANUT_DISH) is True
    reply = client.put("/api/profile", headers=auth(token),
                       json={"city": "Bengaluru", "diet": "veg", "allergens": ["peanut"]})
    assert reply.status_code == 200
    assert reply.json()["allergens"] == ["peanut"]
    assert can_add(token, PEANUT_DISH) is False


# ---------- Tokens ----------

PROTECTED = [
    ("get", "/api/profile", None),
    ("put", "/api/profile", {"city": "Pune", "diet": "veg"}),
    ("get", "/api/search", None),
    ("get", "/api/restaurants/R001/menu", None),
    ("get", "/api/cart", None),
    ("post", "/api/cart/items", {"dish_id": JAIN_DISH}),
    ("put", f"/api/cart/items/{JAIN_DISH}", {"quantity": 0}),
    ("post", "/api/orders/preview", None),
    ("post", "/api/orders", {"confirmation_id": "x"}),
    ("get", "/api/orders/1", None),
    ("post", "/api/orders/1/cancel", None),
]


@pytest.mark.parametrize("method, url, body", PROTECTED)
def test_missing_or_fake_tokens_are_refused(method, url, body):
    for headers in [{}, {"Authorization": "Bearer made-up-token"}, {"Authorization": "Basic abc"}]:
        reply = client.request(method, url, json=body, headers=headers)
        assert reply.status_code == 401, (url, headers)


def test_an_expired_token_is_refused(created_users):
    _, token = sign_up(created_users)
    with get_connection() as connection:
        connection.execute(
            "UPDATE tokens SET expires_at = now() - interval '1 minute' WHERE token_hash = %s", (hash_token(token),)
        )
    reply = client.get("/api/profile", headers=auth(token))
    assert reply.status_code == 401
    assert "expired" in reply.json()["detail"]


# ---------- One user can't see another user's cart or orders ----------

def test_users_cannot_see_each_others_cart_or_orders(created_users):
    _, alice = sign_up(created_users)
    _, bob = sign_up(created_users)

    client.post("/api/cart/items", json={"dish_id": VEG_DISH, "quantity": 2}, headers=auth(alice))
    assert client.get("/api/cart", headers=auth(bob)).json()["items"] == []
    assert client.get("/api/cart", headers=auth(alice)).json()["items"][0]["quantity"] == 2

    confirmation_id = client.post("/api/orders/preview", headers=auth(alice)).json()["confirmation_id"]
    reply = client.post("/api/orders", json={"confirmation_id": confirmation_id}, headers=auth(bob))
    assert reply.status_code == 400                        # Bob can't use Alice's confirmation id
    order = client.post("/api/orders", json={"confirmation_id": confirmation_id}, headers=auth(alice)).json()
    assert order["placed"] is True

    order_url = f"/api/orders/{order['order_id']}"
    assert client.get(order_url, headers=auth(bob)).status_code == 400
    assert client.post(order_url + "/cancel", headers=auth(bob)).status_code == 400
    assert client.get(order_url, headers=auth(alice)).json()["status"] == "PLACED"


# ---------- The eval token from the brief ----------

def test_eval_token_matches_the_brief_exactly(created_users):
    body = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}   # the brief's example
    reply, token = get_eval_token(created_users, body)
    assert list(reply.json().keys()) == ["token"]          # nothing else in the reply
    assert len(token) >= 40

    profile = client.get("/api/profile", headers=auth(token)).json()
    assert profile["diet"] == "veg"
    assert profile["allergens"] == ["peanut"]
    assert profile["city"] == "Bengaluru"
    assert profile["default_budget"] == 500
    assert can_add(token, PEANUT_DISH) is False            # the safety rules apply to eval users too


def test_each_eval_token_makes_a_fresh_user(created_users):
    body = {"diet": "nonveg", "allergens": [], "city": "Pune", "budget": 500}
    _, first = get_eval_token(created_users, body)
    _, second = get_eval_token(created_users, body)
    assert user_id_for(first) != user_id_for(second)


def test_eval_tokens_last_until_after_31_january_2027(created_users):
    _, token = get_eval_token(created_users, {"diet": "veg", "allergens": [], "city": "Delhi", "budget": 300})
    with get_connection() as connection:
        lasts_long_enough = connection.execute(
            "SELECT expires_at > '2027-02-01T00:00:00Z' AS ok FROM tokens WHERE token_hash = %s", (hash_token(token),)
        ).fetchone()["ok"]
    assert lasts_long_enough is True


@pytest.mark.parametrize("diet, allowed", [
    ("veg",        {JAIN_DISH, VEG_DISH}),
    ("jain",       {JAIN_DISH}),
    ("eggetarian", {JAIN_DISH, VEG_DISH, EGG_DISH}),
    ("nonveg",     {JAIN_DISH, VEG_DISH, EGG_DISH, NONVEG_DISH}),
])
def test_eval_token_for_each_diet(created_users, diet, allowed):
    _, token = get_eval_token(created_users, {"diet": diet, "allergens": [], "city": "Bengaluru", "budget": 500})
    assert client.get("/api/profile", headers=auth(token)).json()["diet"] == diet
    for dish_id in [JAIN_DISH, VEG_DISH, EGG_DISH, NONVEG_DISH]:
        assert can_add(token, dish_id) is (dish_id in allowed), (diet, dish_id)


def test_eval_token_refuses_an_unknown_diet():
    reply = client.post("/api/eval/token", json={"diet": "vegan", "allergens": [], "city": "Pune", "budget": 500})
    assert reply.status_code == 400
