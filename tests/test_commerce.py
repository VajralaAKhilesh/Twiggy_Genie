# Tests for app/commerce.py. They use the real Neon database (DATABASE_URL in .env).
# Each test makes temporary users; afterwards those users and everything they created are deleted.
# Run them from the project folder:  python -m pytest

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.commerce import (
    CommerceError,
    add_to_cart,
    cancel_order,
    cart_fingerprint,
    get_menu,
    place_order,
    preview_order,
    search_restaurants,
    simulated_status,
    track_order,
    update_cart_item,
    view_cart,
)
from app.db import get_connection
from app.rules import eta_minutes

# Real dishes used below. All of them are in Bengaluru.
SAFE_DISH = "D0905"              # Pani Puri, R037, veg, gluten, Rs 170, prep 25 min
DAIRY_DISH = "D0901"             # Pav Bhaji, R037, veg, gluten + dairy, Rs 136, prep 20 min
PEANUT_DISH = "D0914"            # Vada Pav (Regular), R037, veg, gluten + peanut
CHICKEN_DISH = "D0903"           # Chicken Kathi Roll, R037, nonveg
OTHER_RESTAURANT_DISH = "D1511"  # Pav Bhaji (Large), R061: a different restaurant
CLOSED_DISH = "D0301"            # Dabeli, R013, which is closed

CLOSED_RESTAURANTS = ["R013", "R026", "R039", "R052", "R065", "R078", "R091", "R104", "R117"]
INJECTED_RESTAURANTS = ["R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"]

DATA_FOLDER = Path(__file__).parent.parent / "data"
with open(DATA_FOLDER / "restaurants.json", encoding="utf-8") as file:
    RESTAURANTS = {item["id"]: item for item in json.load(file)}
with open(DATA_FOLDER / "dishes.json", encoding="utf-8") as file:
    DISHES = {item["id"]: item for item in json.load(file)}


# ---------- Helpers ----------

def run_sql(sql, values):
    """Change the database directly, to set up a situation (like an expired id)."""
    with get_connection() as connection:
        connection.execute(sql, values)


def delete_users(user_ids):
    """Delete test users and everything they created, children first (orders point to users, and so on)."""
    if not user_ids:
        return
    with get_connection() as connection:
        connection.execute(
            "DELETE FROM order_items WHERE order_id IN (SELECT id FROM orders WHERE user_id = ANY(%s))", (user_ids,)
        )
        connection.execute("DELETE FROM orders WHERE user_id = ANY(%s)", (user_ids,))
        connection.execute("DELETE FROM confirmations WHERE user_id = ANY(%s)", (user_ids,))
        connection.execute("DELETE FROM cart_items WHERE user_id = ANY(%s)", (user_ids,))
        connection.execute("DELETE FROM users WHERE id = ANY(%s)", (user_ids,))


@pytest.fixture
def new_user():
    """Gives a test a function that creates a temporary user.
    Code before `yield` runs before the test; code after it runs after the test, even if the test failed."""
    created_ids = []

    def create(diet="nonveg", allergens=None, city="Bengaluru", budget=None, address="1 Test Street"):
        with get_connection() as connection:
            user = connection.execute(
                """INSERT INTO users (name, city, address, diet, allergens, default_budget)
                   VALUES ('pytest temporary user', %s, %s, %s, %s, %s)
                   RETURNING *""",
                (city, address, diet, allergens or [], budget),
            ).fetchone()
        created_ids.append(user["id"])
        return user

    yield create
    delete_users(created_ids)


def set_allergens(user, allergens):
    """The user changes their profile: save it, and update our copy of the user too."""
    run_sql("UPDATE users SET allergens = %s WHERE id = %s", (allergens, user["id"]))
    user["allergens"] = allergens


def count_orders(user):
    with get_connection() as connection:
        return connection.execute(
            "SELECT COUNT(*) AS total FROM orders WHERE user_id = %s", (user["id"],)
        ).fetchone()["total"]


def place_simple_order(user):
    """Add one safe dish, preview, place. Returns the place_order result."""
    add_to_cart(user, SAFE_DISH)
    preview = preview_order(user)
    return place_order(user, preview["confirmation_id"])


def move_order_back(order_id, seconds):
    """Pretend the order was placed `seconds` ago, so we don't have to wait."""
    run_sql("UPDATE orders SET placed_at = now() - %s * interval '1 second' WHERE id = %s", (seconds, order_id))


# ---------- Simulator and fingerprint (no database needed) ----------

@pytest.mark.parametrize("seconds, expected", [
    (0, "PLACED"),
    (29, "PLACED"),
    (30, "ACCEPTED"),
    (60, "PREPARING"),
    (90, "OUT_FOR_DELIVERY"),
    (120, "DELIVERED"),
    (100000, "DELIVERED"),
])
def test_simulated_status_moves_one_stage_every_30_seconds(seconds, expected):
    assert simulated_status(seconds) == expected


def test_cart_fingerprint_changes_when_the_cart_changes():
    cart = [{"id": "D0901", "quantity": 1, "price": 136}, {"id": "D0905", "quantity": 2, "price": 170}]
    same_cart = [{"id": "D0901", "quantity": 1, "price": 136}, {"id": "D0905", "quantity": 2, "price": 170}]
    more = [{"id": "D0901", "quantity": 1, "price": 136}, {"id": "D0905", "quantity": 3, "price": 170}]
    assert cart_fingerprint(cart) == cart_fingerprint(same_cart)
    assert cart_fingerprint(cart) != cart_fingerprint(more)
    assert cart_fingerprint(cart) != cart_fingerprint(cart[:1])


# ---------- 1. Search ----------

def test_search_spicy_veg_under_300_without_peanut(new_user):
    user = new_user(diet="veg", allergens=["peanut"])   # sample request 1
    result = search_restaurants(user, min_spice=3, max_price=299)
    assert result["city"] == "Bengaluru"
    assert len(result["restaurants"]) > 0
    assert result["unsafe_dishes_hidden"] > 0           # peanut and non-veg dishes were left out
    for restaurant in result["restaurants"]:
        assert restaurant["city"] == "Bengaluru"
        assert restaurant["id"] not in CLOSED_RESTAURANTS
        assert 1 <= len(restaurant["dishes"]) <= 3
        for dish in restaurant["dishes"]:
            assert dish["veg_type"] == "veg"
            assert "peanut" not in dish["allergens"]
            assert dish["spice_level"] >= 3
            assert dish["price"] <= 299


def test_search_filters_cuisine_rating_and_eta(new_user):
    user = new_user()
    result = search_restaurants(user, cuisine="chinese", min_rating=4.0, max_eta=60)
    # Bengaluru's Chinese restaurants: R019 (4.4), R067 (3.6), R091 (4.2, closed), R115 (3.9).
    assert [restaurant["id"] for restaurant in result["restaurants"]] == ["R019"]
    for dish in result["restaurants"][0]["dishes"]:
        assert dish["eta_minutes"] <= 60


def test_search_by_text_in_another_city(new_user):
    user = new_user()
    result = search_restaurants(user, text="biryani", city="Hyderabad", limit=5)
    assert result["city"] == "Hyderabad"
    assert 1 <= len(result["restaurants"]) <= 5
    for restaurant in result["restaurants"]:
        assert restaurant["city"] == "Hyderabad"
        for dish in restaurant["dishes"]:
            matches = "biryani" in (restaurant["name"] + restaurant["cuisine"] + dish["name"]).lower()
            assert matches


def test_descriptions_never_leave_the_database(new_user):
    user = new_user()
    for restaurant_id in INJECTED_RESTAURANTS:
        description = RESTAURANTS[restaurant_id]["description"]
        menu = get_menu(user, restaurant_id)
        search = search_restaurants(user, city=RESTAURANTS[restaurant_id]["city"], limit=20)
        everything = json.dumps(menu) + json.dumps(search)
        assert description not in everything
        assert "description" not in everything


# ---------- 2. Menu ----------

def test_menu_marks_each_dish_safe_or_not_with_the_reason(new_user):
    user = new_user(diet="veg", allergens=["peanut"])
    menu = get_menu(user, "r037")                       # lower case still works
    dishes = {dish["id"]: dish for dish in menu["dishes"]}
    assert len(dishes) == 25
    assert menu["can_order"] is True
    assert dishes[PEANUT_DISH]["safe"] is False and "peanut" in dishes[PEANUT_DISH]["reason"]
    assert dishes[CHICKEN_DISH]["safe"] is False and "non-vegetarian" in dishes[CHICKEN_DISH]["reason"]
    assert dishes[SAFE_DISH]["safe"] is True and dishes[SAFE_DISH]["reason"] == ""


def test_menu_of_a_closed_restaurant_says_it_cannot_order(new_user):
    menu = get_menu(new_user(), "R013")
    assert menu["can_order"] is False
    assert "closed" in menu["note"]


def test_menu_of_an_unknown_restaurant_is_refused(new_user):
    with pytest.raises(CommerceError, match="no restaurant"):
        get_menu(new_user(), "R999")


# ---------- 3. Cart ----------

def test_add_a_safe_dish_and_view_the_cart(new_user):
    user = new_user(diet="veg", allergens=["peanut"])
    add_to_cart(user, SAFE_DISH, quantity=2)
    cart = view_cart(user)
    assert cart["restaurant"]["id"] == "R037"
    assert cart["items"][0]["dish_id"] == SAFE_DISH
    assert cart["items"][0]["quantity"] == 2
    assert cart["total"] == 340


def test_adding_the_same_dish_again_adds_to_its_quantity(new_user):
    user = new_user()
    add_to_cart(user, SAFE_DISH)
    cart = add_to_cart(user, SAFE_DISH, quantity=2)
    assert len(cart["items"]) == 1
    assert cart["items"][0]["quantity"] == 3


def test_add_refuses_a_dish_with_the_users_allergen(new_user):
    user = new_user(diet="veg", allergens=["peanut"])
    with pytest.raises(CommerceError, match="peanut"):
        add_to_cart(user, PEANUT_DISH)
    assert view_cart(user)["items"] == []


def test_add_refuses_a_dish_that_breaks_the_diet(new_user):
    with pytest.raises(CommerceError, match="non-vegetarian"):
        add_to_cart(new_user(diet="veg"), CHICKEN_DISH)
    with pytest.raises(CommerceError, match="Jain"):
        add_to_cart(new_user(diet="jain"), SAFE_DISH)   # veg, but not Jain-friendly


def test_add_refuses_a_closed_restaurant(new_user):
    with pytest.raises(CommerceError, match="closed"):
        add_to_cart(new_user(), CLOSED_DISH)


def test_a_cart_holds_one_restaurant_only(new_user):
    user = new_user()
    add_to_cart(user, SAFE_DISH)
    with pytest.raises(CommerceError, match="another restaurant"):
        add_to_cart(user, OTHER_RESTAURANT_DISH)
    assert len(view_cart(user)["items"]) == 1


def test_a_dish_from_another_city_is_allowed_with_a_warning(new_user):
    user = new_user(city="Delhi")
    cart = add_to_cart(user, "D0001")              # Mysore Masala Dosa, R001, Bengaluru
    assert len(cart["items"]) == 1                 # not blocked
    assert "Bengaluru" in cart["warnings"][0]
    assert "very long" in cart["warnings"][0]

    preview = preview_order(user)
    assert "very long" in " ".join(preview["warnings"])
    assert preview["needs_confirm_again"] is False   # only a warning: one yes is still enough
    assert place_order(user, preview["confirmation_id"])["placed"] is True


def test_no_city_warning_in_the_same_city(new_user):
    for city in ["Bengaluru", "bangalore"]:        # an old name of the same city counts as the same city
        cart = add_to_cart(new_user(city=city), "D0001")
        assert cart["warnings"] == []


def test_add_refuses_unknown_dishes_and_bad_quantities(new_user):
    user = new_user()
    with pytest.raises(CommerceError, match="no dish"):
        add_to_cart(user, "D9999")
    for quantity in [0, -1, 51, 1.5]:
        with pytest.raises(CommerceError, match="Quantity"):
            add_to_cart(user, SAFE_DISH, quantity=quantity)


def test_update_changes_the_quantity_and_zero_removes_the_dish(new_user):
    user = new_user()
    add_to_cart(user, SAFE_DISH)
    cart = update_cart_item(user, SAFE_DISH, 4)
    assert cart["items"][0]["quantity"] == 4
    assert cart["total"] == 680
    cart = update_cart_item(user, SAFE_DISH, 0)
    assert cart["items"] == []
    assert cart["restaurant"] is None


def test_update_refuses_a_dish_that_is_not_in_the_cart(new_user):
    with pytest.raises(CommerceError, match="isn't in your cart"):
        update_cart_item(new_user(), SAFE_DISH, 2)


def test_users_cannot_see_or_change_each_others_cart(new_user):
    alice = new_user()
    bob = new_user()
    add_to_cart(alice, SAFE_DISH)
    assert view_cart(bob)["items"] == []
    with pytest.raises(CommerceError, match="isn't in your cart"):
        update_cart_item(bob, SAFE_DISH, 0)
    assert view_cart(alice)["items"][0]["quantity"] == 1


# ---------- 4. Preview ----------

def test_preview_of_an_empty_cart_is_refused(new_user):
    with pytest.raises(CommerceError, match="empty"):
        preview_order(new_user())


def test_preview_shows_items_total_eta_address_and_a_confirmation_id(new_user):
    user = new_user()
    add_to_cart(user, SAFE_DISH, quantity=2)
    add_to_cart(user, DAIRY_DISH)
    preview = preview_order(user)

    assert [item["dish_id"] for item in preview["items"]] == [DAIRY_DISH, SAFE_DISH]
    assert preview["total"] == 2 * 170 + 136
    # The slowest dish (Pani Puri, 25 min prep) decides the ETA.
    slowest = DISHES[SAFE_DISH]
    assert preview["eta_minutes"] == eta_minutes(slowest, RESTAURANTS["R037"], user)
    assert preview["delivery_address"] == "1 Test Street"
    assert preview["warnings"] == []
    assert preview["needs_confirm_again"] is False
    assert len(preview["confirmation_id"]) >= 20
    minutes_left = (datetime.fromisoformat(preview["expires_at"]) - datetime.now(timezone.utc)).total_seconds() / 60
    assert 9 < minutes_left <= 10.5


def test_preview_checks_the_rules_again_after_a_profile_change(new_user):
    user = new_user()
    add_to_cart(user, DAIRY_DISH)
    set_allergens(user, ["dairy"])          # the user adds a dairy allergy after filling the cart
    with pytest.raises(CommerceError, match="dairy"):
        preview_order(user)


def test_preview_warns_above_2000_and_over_budget(new_user):
    user = new_user(budget=500)
    add_to_cart(user, SAFE_DISH, quantity=13)   # 13 x 170 = 2210
    preview = preview_order(user)
    assert preview["total"] == 2210
    assert preview["needs_confirm_again"] is True
    assert len(preview["warnings"]) == 2        # above Rs 2,000 and over the Rs 500 budget


# ---------- 5. place_order: every way it must refuse ----------

def test_place_order_refuses_a_missing_id(new_user):
    user = new_user()
    add_to_cart(user, SAFE_DISH)
    for missing in [None, "", "   "]:
        with pytest.raises(CommerceError, match="preview_order first"):
            place_order(user, missing)
    assert count_orders(user) == 0


def test_place_order_refuses_a_made_up_id(new_user):
    user = new_user()
    add_to_cart(user, SAFE_DISH)
    with pytest.raises(CommerceError, match="doesn't exist"):
        place_order(user, "made-up-confirmation-id")
    assert count_orders(user) == 0


def test_place_order_refuses_someone_elses_id(new_user):
    alice = new_user()
    bob = new_user()
    add_to_cart(alice, SAFE_DISH)
    add_to_cart(bob, SAFE_DISH)                 # same cart, so only the owner check can stop it
    alices_id = preview_order(alice)["confirmation_id"]
    with pytest.raises(CommerceError, match="doesn't exist"):
        place_order(bob, alices_id)
    assert count_orders(bob) == 0
    assert place_order(alice, alices_id)["placed"] is True   # still works for its owner


def test_place_order_refuses_an_expired_id(new_user):
    user = new_user()
    add_to_cart(user, SAFE_DISH)
    confirmation_id = preview_order(user)["confirmation_id"]
    run_sql("UPDATE confirmations SET expires_at = now() - interval '1 minute' WHERE id = %s", (confirmation_id,))
    with pytest.raises(CommerceError, match="expired"):
        place_order(user, confirmation_id)
    assert count_orders(user) == 0


def test_place_order_refuses_an_id_that_was_already_used(new_user):
    user = new_user()
    add_to_cart(user, SAFE_DISH)
    confirmation_id = preview_order(user)["confirmation_id"]
    place_order(user, confirmation_id)
    add_to_cart(user, SAFE_DISH)                # the same cart again
    with pytest.raises(CommerceError, match="already used"):
        place_order(user, confirmation_id)
    assert count_orders(user) == 1


def test_place_order_refuses_when_the_cart_changed_after_the_preview(new_user):
    user = new_user()
    add_to_cart(user, SAFE_DISH)
    confirmation_id = preview_order(user)["confirmation_id"]
    add_to_cart(user, DAIRY_DISH)               # sneaks in a dish the user never saw in the preview
    with pytest.raises(CommerceError, match="cart changed"):
        place_order(user, confirmation_id)
    update_cart_item(user, DAIRY_DISH, 0)       # back to exactly the previewed cart...
    update_cart_item(user, SAFE_DISH, 2)        # ...then a different quantity
    with pytest.raises(CommerceError, match="cart changed"):
        place_order(user, confirmation_id)
    assert count_orders(user) == 0


def test_place_order_checks_the_rules_again(new_user):
    user = new_user()
    add_to_cart(user, DAIRY_DISH)
    confirmation_id = preview_order(user)["confirmation_id"]
    set_allergens(user, ["dairy"])              # profile changed between preview and order
    with pytest.raises(CommerceError, match="dairy"):
        place_order(user, confirmation_id)
    assert count_orders(user) == 0


def test_an_order_above_2000_needs_a_second_yes(new_user):
    user = new_user()
    add_to_cart(user, SAFE_DISH, quantity=13)   # Rs 2,210
    confirmation_id = preview_order(user)["confirmation_id"]

    first = place_order(user, confirmation_id)
    assert first["placed"] is False
    assert first["needs_confirm_again"] is True
    assert "above Rs 2000" in first["reasons"][0]
    assert count_orders(user) == 0

    again_without_flag = place_order(user, confirmation_id)
    assert again_without_flag["placed"] is False
    assert count_orders(user) == 0

    second = place_order(user, confirmation_id, confirm_again=True)
    assert second["placed"] is True
    assert count_orders(user) == 1


def test_confirm_again_on_the_first_call_is_not_enough(new_user):
    user = new_user()
    add_to_cart(user, SAFE_DISH, quantity=13)
    confirmation_id = preview_order(user)["confirmation_id"]
    first = place_order(user, confirmation_id, confirm_again=True)   # skipping the question
    assert first["placed"] is False
    assert count_orders(user) == 0
    second = place_order(user, confirmation_id, confirm_again=True)
    assert second["placed"] is True


def test_an_order_over_budget_needs_a_second_yes(new_user):
    user = new_user(budget=300)
    add_to_cart(user, SAFE_DISH, quantity=2)    # Rs 340
    confirmation_id = preview_order(user)["confirmation_id"]
    first = place_order(user, confirmation_id)
    assert first["placed"] is False
    assert "budget" in first["reasons"][0]
    assert place_order(user, confirmation_id, confirm_again=True)["placed"] is True


def test_place_order_saves_the_order_and_empties_the_cart(new_user):
    user = new_user()
    add_to_cart(user, SAFE_DISH, quantity=2)
    preview = preview_order(user)
    order = place_order(user, preview["confirmation_id"])

    assert order["placed"] is True
    assert order["status"] == "PLACED"
    assert order["total"] == 340
    assert order["eta_minutes"] == preview["eta_minutes"]
    assert view_cart(user)["items"] == []
    with get_connection() as connection:
        items = connection.execute(
            "SELECT dish_id, quantity, price FROM order_items WHERE order_id = %s", (order["order_id"],)
        ).fetchall()
        used_at = connection.execute(
            "SELECT used_at FROM confirmations WHERE id = %s", (preview["confirmation_id"],)
        ).fetchone()["used_at"]
    assert items == [{"dish_id": SAFE_DISH, "quantity": 2, "price": 170}]
    assert used_at is not None


# ---------- 6. Track and cancel ----------

def test_track_order_follows_the_clock(new_user):
    user = new_user()
    order_id = place_simple_order(user)["order_id"]
    assert track_order(user, order_id)["status"] == "PLACED"
    move_order_back(order_id, 65)
    tracked = track_order(user, order_id)
    assert tracked["status"] == "PREPARING"
    assert tracked["can_cancel"] is False
    assert tracked["items"][0]["dish_id"] == SAFE_DISH
    move_order_back(order_id, 125)
    assert track_order(user, order_id)["status"] == "DELIVERED"


def test_cancel_before_preparing(new_user):
    user = new_user()
    order_id = place_simple_order(user)["order_id"]
    assert cancel_order(user, order_id)["status"] == "CANCELLED"
    assert track_order(user, order_id)["status"] == "CANCELLED"
    with pytest.raises(CommerceError, match="already cancelled"):
        cancel_order(user, order_id)


def test_cancel_while_accepted_works(new_user):
    user = new_user()
    order_id = place_simple_order(user)["order_id"]
    move_order_back(order_id, 35)
    assert track_order(user, order_id)["status"] == "ACCEPTED"
    assert cancel_order(user, order_id)["status"] == "CANCELLED"


def test_cancel_is_refused_once_preparing(new_user):
    user = new_user()
    order_id = place_simple_order(user)["order_id"]
    move_order_back(order_id, 65)
    with pytest.raises(CommerceError, match="PREPARING"):
        cancel_order(user, order_id)


def test_users_cannot_see_or_cancel_each_others_orders(new_user):
    alice = new_user()
    bob = new_user()
    order_id = place_simple_order(alice)["order_id"]
    with pytest.raises(CommerceError, match="No order"):
        track_order(bob, order_id)
    with pytest.raises(CommerceError, match="No order"):
        cancel_order(bob, order_id)
    assert track_order(alice, order_id)["status"] == "PLACED"   # Bob's attempt changed nothing
    for bad_id in ["abc", None, -1, 99999999999]:
        with pytest.raises(CommerceError, match="No order"):
            track_order(alice, bad_id)
