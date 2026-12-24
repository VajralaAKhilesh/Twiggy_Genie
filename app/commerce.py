# Step 5: search, menus, cart, preview, orders and the order-status simulator.
#
# Every public function gets `user`: one row of the users table, as a dictionary
# (id, diet, allergens, city, address, lat, lng, default_budget). Step 6 will load it from the login token.
#
# - Every safety decision comes from app/rules.py. This file loads data, calls those rules and saves results.
# - Rule 7: every query on carts, confirmations and orders includes "user_id = this user",
#   so nobody can see or change another user's data.
# - Restaurant descriptions are never loaded from the database, so they can never reach an AI.
#   (Some contain hidden instructions.)
# - A request we refuse raises CommerceError, with a reason we can show the user.

import hashlib
import secrets

from app.db import get_connection
from app.rules import (
    CITY_CENTRES,
    SECOND_CONFIRMATION_ABOVE,
    check_allergens,
    check_budget,
    check_diet,
    check_restaurant_open,
    eta_minutes,
    needs_second_confirmation,
)

CONFIRMATION_MINUTES = 10        # a preview's confirmation id works for this long
MAX_QUANTITY = 50                # the most of one dish a cart can hold
DISHES_PER_RESTAURANT = 3        # search shows up to this many matching dishes per restaurant
SECONDS_PER_STAGE = 30           # the simulator moves an order one stage forward every 30 seconds
STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
CANCELLABLE = ["PLACED", "ACCEPTED"]   # an order can be cancelled only before PREPARING

# Every restaurant column except description. Restaurants are always loaded with this list, never with "*".
RESTAURANT_COLUMNS = "id, name, city, cuisine, lat, lng, rating, open_hours, is_open, price_band"


class CommerceError(Exception):
    """A request we refuse. The message says why, in words we can show the user."""


# ---------- Small helpers (the "_" at the start means: only used inside this file) ----------

def _clean_id(value):
    """Ids look like "D0914" or "R037". Trim spaces and use capitals, so "d0914 " still works."""
    return str(value).strip().upper()


def _check_quantity(quantity, lowest):
    """Refuse a quantity that isn't a whole number from `lowest` to MAX_QUANTITY."""
    if not isinstance(quantity, int) or quantity < lowest or quantity > MAX_QUANTITY:
        raise CommerceError(f"Quantity must be a whole number from {lowest} to {MAX_QUANTITY}.")


def _load_dish(connection, dish_id):
    dish = connection.execute("SELECT * FROM dishes WHERE id = %s", (dish_id,)).fetchone()
    if dish is None:
        raise CommerceError(f"There is no dish with id {dish_id}.")
    return dish


def _load_restaurant(connection, restaurant_id):
    # RESTAURANT_COLUMNS is our own fixed text, so putting it into the SQL with an f-string is safe.
    restaurant = connection.execute(
        f"SELECT {RESTAURANT_COLUMNS} FROM restaurants WHERE id = %s", (restaurant_id,)
    ).fetchone()
    if restaurant is None:
        raise CommerceError(f"There is no restaurant with id {restaurant_id}.")
    return restaurant


def _food_problem(user, dish):
    """Why this user can't have this dish (allergens first, then diet), or "" if they can."""
    allowed, reason = check_allergens(user, dish)
    if not allowed:
        return reason
    allowed, reason = check_diet(user, dish)
    if not allowed:
        return reason
    return ""


def _eta_or_none(dish, restaurant, user):
    """Delivery time in minutes, or None if we can't tell where the user is."""
    try:
        return eta_minutes(dish, restaurant, user)
    except ValueError:
        return None


def _dish_view(dish, eta):
    """The dish details we show: everything a person needs to choose."""
    return {
        "id": dish["id"],
        "name": dish["name"],
        "price": dish["price"],
        "veg_type": dish["veg_type"],
        "jain_friendly": dish["jain_friendly"],
        "spice_level": dish["spice_level"],
        "allergens": dish["allergens"],
        "rating": dish["rating"],
        "eta_minutes": eta,
    }


def _delivery_address(user):
    return user.get("address") or f"Centre of {user.get('city')} (no address saved)"


def _other_city_warning(user, restaurant, eta):
    """A warning when the restaurant is in a different city from the user, or "" when it's the same city.
    We don't block it, because any user may order any dish, but delivery will take very long."""
    user_city = (user.get("city") or "").strip().lower()
    restaurant_city = restaurant["city"].strip().lower()
    if not user_city or user_city == restaurant_city:
        return ""
    if user_city in CITY_CENTRES and CITY_CENTRES[user_city] == CITY_CENTRES.get(restaurant_city):
        return ""   # two names for the same city, like Bangalore and Bengaluru
    warning = (f"{restaurant['name']} is in {restaurant['city']}, but you are in {user['city']}, "
               "so delivery will take very long")
    if eta is not None:
        warning += f" (about {eta} minutes)"
    return warning + "."


# ---------- Cart helpers ----------

def _load_cart(connection, user_id):
    """The user's cart: one row per dish, with every dish column plus quantity, sorted by dish id."""
    return connection.execute(
        """SELECT d.*, c.quantity
           FROM cart_items c JOIN dishes d ON d.id = c.dish_id
           WHERE c.user_id = %s
           ORDER BY d.id""",
        (user_id,),
    ).fetchall()


def _load_cart_and_restaurant(connection, user_id):
    """The cart and its restaurant (None when the cart is empty). A cart only holds one restaurant."""
    cart = _load_cart(connection, user_id)
    if not cart:
        return cart, None
    return cart, _load_restaurant(connection, cart[0]["restaurant_id"])


def _cart_total(cart):
    total = 0
    for row in cart:
        total += row["price"] * row["quantity"]
    return total


def _cart_summary(cart, restaurant):
    """What a cart looks like to the user: its restaurant, each line, and the total."""
    items = []
    for row in cart:
        items.append({
            "dish_id": row["id"],
            "name": row["name"],
            "price": row["price"],
            "quantity": row["quantity"],
            "line_total": row["price"] * row["quantity"],
        })
    if restaurant is None:
        restaurant_view = None
    else:
        restaurant_view = {"id": restaurant["id"], "name": restaurant["name"]}
    return {"restaurant": restaurant_view, "items": items, "total": _cart_total(cart)}


def cart_fingerprint(cart):
    """A short code made from every dish id, quantity and price in the cart (already sorted by dish id).
    The same cart always gives the same code; any change gives a different one."""
    parts = []
    for row in cart:
        parts.append(f"{row['id']}:{row['quantity']}:{row['price']}")
    return hashlib.sha256(",".join(parts).encode()).hexdigest()


def _refuse_unsafe_cart(user, cart, restaurant):
    """Run every rule on the whole cart again. Raise CommerceError if anything fails."""
    if not cart:
        raise CommerceError("Your cart is empty. Add dishes with add_to_cart first.")
    restaurant_ids = {row["restaurant_id"] for row in cart}
    if len(restaurant_ids) > 1:
        raise CommerceError("Your cart has dishes from more than one restaurant. Keep dishes from one only.")
    allowed, reason = check_restaurant_open(restaurant)
    if not allowed:
        raise CommerceError(reason)
    problems = []
    for dish in cart:
        problem = _food_problem(user, dish)
        if problem:
            problems.append(f"{dish['id']}: {problem}")
    if problems:
        raise CommerceError("This cart can't be ordered. " + " ".join(problems)
                            + " Remove these dishes with update_cart_item and quantity 0.")


def _cart_eta(cart, restaurant, user):
    """Delivery time for the whole cart: the slowest dish's prep time plus travel."""
    # max(..., key=...) picks the row with the biggest prep_minutes.
    slowest = max(cart, key=lambda row: row["prep_minutes"])
    eta = _eta_or_none(slowest, restaurant, user)
    if eta is None:
        raise CommerceError("We can't tell where to deliver: no saved location and an unknown city.")
    return eta


def _reasons_to_ask_again(user, total):
    """Why this total needs a second, explicit yes: above Rs 2,000, or over the user's budget."""
    reasons = []
    if needs_second_confirmation(total):
        reasons.append(f"The total of Rs {total} is above Rs {SECOND_CONFIRMATION_ABOVE}.")
    within_budget, reason = check_budget(total, user.get("default_budget"))
    if not within_budget:
        reasons.append(reason)
    return reasons


# ---------- 1. Search ----------

def search_restaurants(user, text=None, cuisine=None, veg_only=False, max_price=None, min_rating=None,
                       max_eta=None, min_spice=None, max_spice=None, city=None, limit=10):
    """Open restaurants in the user's city (or in `city`), each with up to 3 matching dishes
    that are safe for this user. Dishes this user can't have are never shown, only counted."""
    city = (city or user.get("city") or "").strip()
    if not city:
        raise CommerceError("Which city should we search in?")

    # Each filter adds a condition we wrote ourselves. The user's values only go in through %(name)s,
    # so whatever they type is treated as plain text, never as part of the SQL command.
    conditions = ["r.is_open", "lower(r.city) = lower(%(city)s)"]
    values = {"city": city}
    if text:
        conditions.append("(r.name ILIKE %(text)s OR r.cuisine ILIKE %(text)s OR d.name ILIKE %(text)s)")
        values["text"] = "%" + text.strip() + "%"   # ILIKE with % around it: "contains", ignoring case
    if cuisine:
        conditions.append("lower(r.cuisine) = lower(%(cuisine)s)")
        values["cuisine"] = cuisine.strip()
    if veg_only:
        conditions.append("d.veg_type = 'veg'")
    if max_price is not None:
        conditions.append("d.price <= %(max_price)s")
        values["max_price"] = max_price
    if min_rating is not None:
        conditions.append("r.rating >= %(min_rating)s")
        values["min_rating"] = min_rating
    if min_spice is not None:
        conditions.append("d.spice_level >= %(min_spice)s")
        values["min_spice"] = min_spice
    if max_spice is not None:
        conditions.append("d.spice_level <= %(max_spice)s")
        values["max_spice"] = max_spice

    select = """SELECT d.*, r.name AS restaurant_name, r.city, r.cuisine, r.rating AS restaurant_rating,
                       r.price_band, r.lat, r.lng
                FROM dishes d JOIN restaurants r ON r.id = d.restaurant_id"""
    where = " WHERE " + " AND ".join(conditions)
    order = " ORDER BY r.rating DESC, r.id, d.rating DESC, d.id"   # best restaurants and dishes first
    sql = select + where + order
    with get_connection() as connection:
        rows = connection.execute(sql, values).fetchall()

    found = {}         # restaurant id -> its result; a dictionary keeps the order we add things in
    unsafe_hidden = 0
    for row in rows:
        if _food_problem(user, row):
            unsafe_hidden += 1
            continue
        eta = _eta_or_none(row, {"lat": row["lat"], "lng": row["lng"]}, user)
        if max_eta is not None and (eta is None or eta > max_eta):
            continue
        restaurant_id = row["restaurant_id"]
        if restaurant_id not in found:
            if len(found) >= limit:
                continue
            found[restaurant_id] = {
                "id": restaurant_id,
                "name": row["restaurant_name"],
                "city": row["city"],
                "cuisine": row["cuisine"],
                "rating": row["restaurant_rating"],
                "price_band": row["price_band"],
                "dishes": [],
            }
        if len(found[restaurant_id]["dishes"]) < DISHES_PER_RESTAURANT:
            found[restaurant_id]["dishes"].append(_dish_view(row, eta))

    return {"city": city, "restaurants": list(found.values()), "unsafe_dishes_hidden": unsafe_hidden}


# ---------- 2. Menu ----------

def get_menu(user, restaurant_id):
    """All dishes of one restaurant, each marked safe or not for this user, with the reason."""
    restaurant_id = _clean_id(restaurant_id)
    with get_connection() as connection:
        restaurant = _load_restaurant(connection, restaurant_id)
        dishes = connection.execute(
            "SELECT * FROM dishes WHERE restaurant_id = %s ORDER BY id", (restaurant_id,)
        ).fetchall()

    menu = []
    for dish in dishes:
        problem = _food_problem(user, dish)
        entry = _dish_view(dish, _eta_or_none(dish, restaurant, user))
        entry["safe"] = problem == ""
        entry["reason"] = problem
        menu.append(entry)

    can_order, closed_reason = check_restaurant_open(restaurant)
    return {
        "restaurant": {
            "id": restaurant["id"],
            "name": restaurant["name"],
            "city": restaurant["city"],
            "cuisine": restaurant["cuisine"],
            "rating": restaurant["rating"],
            "price_band": restaurant["price_band"],
            "open_hours": restaurant["open_hours"],
            "is_open": restaurant["is_open"],
        },
        "can_order": can_order,
        "note": closed_reason,
        "dishes": menu,
    }


# ---------- 3. Cart ----------

def view_cart(user):
    """The user's own cart."""
    with get_connection() as connection:
        cart, restaurant = _load_cart_and_restaurant(connection, user["id"])
    return _cart_summary(cart, restaurant)


def add_to_cart(user, dish_id, quantity=1):
    """Add a dish, after checking allergens, diet and that the restaurant is open.
    Adding a dish that is already in the cart adds to its quantity.
    A dish from another city is allowed, with a warning that delivery will take very long."""
    _check_quantity(quantity, lowest=1)
    dish_id = _clean_id(dish_id)
    with get_connection() as connection:
        dish = _load_dish(connection, dish_id)
        restaurant = _load_restaurant(connection, dish["restaurant_id"])

        problem = _food_problem(user, dish)
        if problem:
            raise CommerceError(problem)
        allowed, reason = check_restaurant_open(restaurant)
        if not allowed:
            raise CommerceError(reason)

        cart = _load_cart(connection, user["id"])
        if cart and cart[0]["restaurant_id"] != dish["restaurant_id"]:
            raise CommerceError(
                f"Your cart already has dishes from another restaurant ({cart[0]['restaurant_id']}). "
                "One order comes from one restaurant: remove those dishes first."
            )

        already = 0
        for row in cart:
            if row["id"] == dish_id:
                already = row["quantity"]
        _check_quantity(already + quantity, lowest=1)

        # ON CONFLICT: if this user already has this dish in the cart, change its quantity instead of adding a row.
        connection.execute(
            """INSERT INTO cart_items (user_id, dish_id, quantity) VALUES (%s, %s, %s)
               ON CONFLICT (user_id, dish_id) DO UPDATE SET quantity = EXCLUDED.quantity""",
            (user["id"], dish_id, already + quantity),
        )
        cart = _load_cart(connection, user["id"])

    result = _cart_summary(cart, restaurant)
    result["warnings"] = []
    city_warning = _other_city_warning(user, restaurant, _eta_or_none(dish, restaurant, user))
    if city_warning:
        result["warnings"].append(city_warning)
    return result


def update_cart_item(user, dish_id, quantity):
    """Set a dish's quantity in the user's own cart. Quantity 0 removes it."""
    _check_quantity(quantity, lowest=0)
    dish_id = _clean_id(dish_id)
    with get_connection() as connection:
        cart, restaurant = _load_cart_and_restaurant(connection, user["id"])
        dish = None
        for row in cart:
            if row["id"] == dish_id:
                dish = row
        if dish is None:
            raise CommerceError(f"{dish_id} isn't in your cart. Use add_to_cart to add it.")

        if quantity == 0:
            connection.execute(
                "DELETE FROM cart_items WHERE user_id = %s AND dish_id = %s", (user["id"], dish_id)
            )
        else:
            problem = _food_problem(user, dish)   # the profile may have changed since it was added
            if problem:
                raise CommerceError(problem + " You can only remove it (quantity 0).")
            connection.execute(
                "UPDATE cart_items SET quantity = %s WHERE user_id = %s AND dish_id = %s",
                (quantity, user["id"], dish_id),
            )
        cart, restaurant = _load_cart_and_restaurant(connection, user["id"])
    return _cart_summary(cart, restaurant)


# ---------- 4. Preview ----------

def preview_order(user):
    """Check every rule on the cart again, then return what the order would be,
    with a random confirmation id that place_order needs. Nothing is ordered here."""
    with get_connection() as connection:
        cart, restaurant = _load_cart_and_restaurant(connection, user["id"])
        _refuse_unsafe_cart(user, cart, restaurant)
        total = _cart_total(cart)
        eta = _cart_eta(cart, restaurant, user)
        ask_again_reasons = _reasons_to_ask_again(user, total)
        warnings = list(ask_again_reasons)          # a copy, so adding to it doesn't change ask_again_reasons
        city_warning = _other_city_warning(user, restaurant, eta)
        if city_warning:
            warnings.append(city_warning)           # shown to the user, but doesn't need a second yes

        confirmation_id = secrets.token_urlsafe(16)   # random and hard to guess, like "kX3v9Q..."
        saved = connection.execute(
            """INSERT INTO confirmations (id, user_id, cart_hash, total, expires_at)
               VALUES (%s, %s, %s, %s, now() + %s * interval '1 minute')
               RETURNING expires_at""",
            (confirmation_id, user["id"], cart_fingerprint(cart), total, CONFIRMATION_MINUTES),
        ).fetchone()

    next_step = "Show this preview to the user and wait for a clear yes. Then call place_order with this confirmation_id."
    if ask_again_reasons:
        next_step += " Because of the total or the budget, place_order will then ask for a second yes."
    summary = _cart_summary(cart, restaurant)
    return {
        "confirmation_id": confirmation_id,
        "expires_at": saved["expires_at"].isoformat(),
        "restaurant": summary["restaurant"],
        "items": summary["items"],
        "total": total,
        "eta_minutes": eta,
        "delivery_address": _delivery_address(user),
        "warnings": warnings,
        "needs_confirm_again": len(ask_again_reasons) > 0,
        "next_step": next_step,
    }


# ---------- 5. Place the order ----------

def place_order(user, confirmation_id, confirm_again=False):
    """Place the order shown by preview_order. Refuses unless the confirmation id is this user's,
    unused, unexpired, and the cart hasn't changed. Big or over-budget orders need a second call
    with confirm_again=true, after the first call has asked."""
    if confirmation_id is None or str(confirmation_id).strip() == "":
        raise CommerceError("place_order needs the confirmation_id from preview_order. Call preview_order first.")
    confirmation_id = str(confirmation_id).strip()

    # Everything inside this "with" block is one transaction: either all of it is saved, or none of it.
    with get_connection() as connection:
        confirmation = connection.execute(
            """SELECT *, expires_at <= now() AS expired
               FROM confirmations
               WHERE id = %s AND user_id = %s""",
            (confirmation_id, user["id"]),
        ).fetchone()
        # Wrong id and someone else's id get the same answer, so nobody learns which ids exist.
        if confirmation is None:
            raise CommerceError("That confirmation id doesn't exist for you. Call preview_order to get one.")
        if confirmation["used_at"] is not None:
            raise CommerceError("That confirmation id was already used. Call preview_order again for a new order.")
        if confirmation["expired"]:
            raise CommerceError(f"That confirmation id has expired (they last {CONFIRMATION_MINUTES} minutes). "
                                "Call preview_order again.")

        cart, restaurant = _load_cart_and_restaurant(connection, user["id"])
        if cart_fingerprint(cart) != confirmation["cart_hash"]:
            raise CommerceError("The cart changed after the preview. Call preview_order again and confirm the new cart.")
        _refuse_unsafe_cart(user, cart, restaurant)   # the profile or the restaurant may have changed
        total = _cart_total(cart)

        reasons = _reasons_to_ask_again(user, total)
        already_asked = confirmation["asked_again_at"] is not None
        if reasons and not (confirm_again and already_asked):
            # Remember that we asked, so the next call with confirm_again=true can go through.
            # This is a normal return, not an error, so this update is saved.
            connection.execute(
                "UPDATE confirmations SET asked_again_at = now() WHERE id = %s AND asked_again_at IS NULL",
                (confirmation_id,),
            )
            return {
                "placed": False,
                "needs_confirm_again": True,
                "reasons": reasons,
                "next_step": ("Ask the user to confirm this order a second time. If they clearly say yes, "
                              "call place_order again with the same confirmation_id and confirm_again=true."),
            }

        eta = _cart_eta(cart, restaurant, user)
        # Mark the id as used. "AND used_at IS NULL" means only one call can ever do this.
        marked = connection.execute(
            "UPDATE confirmations SET used_at = now() WHERE id = %s AND used_at IS NULL", (confirmation_id,)
        )
        if marked.rowcount != 1:
            raise CommerceError("That confirmation id was already used. Call preview_order again for a new order.")

        order = connection.execute(
            """INSERT INTO orders (user_id, restaurant_id, confirmation_id, total, delivery_address, eta_minutes)
               VALUES (%s, %s, %s, %s, %s, %s)
               RETURNING id, status, placed_at""",
            (user["id"], restaurant["id"], confirmation_id, total, _delivery_address(user), eta),
        ).fetchone()
        for row in cart:
            connection.execute(
                "INSERT INTO order_items (order_id, dish_id, quantity, price) VALUES (%s, %s, %s, %s)",
                (order["id"], row["id"], row["quantity"], row["price"]),
            )
        connection.execute("DELETE FROM cart_items WHERE user_id = %s", (user["id"],))

    summary = _cart_summary(cart, restaurant)
    return {
        "placed": True,
        "order_id": order["id"],
        "status": order["status"],
        "restaurant": summary["restaurant"],
        "items": summary["items"],
        "total": total,
        "eta_minutes": eta,
        "delivery_address": _delivery_address(user),
        "placed_at": order["placed_at"].isoformat(),
    }


# ---------- 6. Track and cancel ----------

def simulated_status(seconds_since_placed):
    """The simulator: one stage every 30 seconds, then it stays DELIVERED."""
    stage = int(seconds_since_placed // SECONDS_PER_STAGE)
    stage = max(0, min(stage, len(STAGES) - 1))   # keep it inside the list
    return STAGES[stage]


def _load_order(connection, user, order_id):
    """One of the user's own orders, with its live status. Someone else's order counts as not found."""
    try:
        order_id = int(order_id)
    except (TypeError, ValueError):
        raise CommerceError(f"No order {order_id} found in your orders.") from None
    if order_id < 1 or order_id > 2_147_483_647:   # outside what the database's id column can hold
        raise CommerceError(f"No order {order_id} found in your orders.")

    order = connection.execute(
        """SELECT o.*, r.name AS restaurant_name,
                  EXTRACT(EPOCH FROM now() - o.placed_at) AS seconds_since_placed
           FROM orders o JOIN restaurants r ON r.id = o.restaurant_id
           WHERE o.id = %s AND o.user_id = %s""",
        (order_id, user["id"]),
    ).fetchone()
    if order is None:
        raise CommerceError(f"No order {order_id} found in your orders.")

    # The table only stores PLACED or CANCELLED. Every other status is worked out from the time,
    # so no background job is needed.
    if order["status"] == "CANCELLED":
        order["live_status"] = "CANCELLED"
    else:
        order["live_status"] = simulated_status(float(order["seconds_since_placed"]))
    return order


def track_order(user, order_id):
    """Status and details of one of the user's own orders."""
    with get_connection() as connection:
        order = _load_order(connection, user, order_id)
        items = connection.execute(
            """SELECT oi.dish_id, d.name, oi.quantity, oi.price
               FROM order_items oi JOIN dishes d ON d.id = oi.dish_id
               WHERE oi.order_id = %s
               ORDER BY oi.dish_id""",
            (order["id"],),
        ).fetchall()
    return {
        "order_id": order["id"],
        "status": order["live_status"],
        "can_cancel": order["live_status"] in CANCELLABLE,
        "restaurant": {"id": order["restaurant_id"], "name": order["restaurant_name"]},
        "items": items,
        "total": order["total"],
        "eta_minutes": order["eta_minutes"],
        "delivery_address": order["delivery_address"],
        "placed_at": order["placed_at"].isoformat(),
    }


def cancel_order(user, order_id):
    """Cancel one of the user's own orders, only while it is PLACED or ACCEPTED."""
    with get_connection() as connection:
        order = _load_order(connection, user, order_id)
        if order["live_status"] == "CANCELLED":
            raise CommerceError(f"Order {order['id']} is already cancelled.")
        if order["live_status"] not in CANCELLABLE:
            raise CommerceError(f"Order {order['id']} is already {order['live_status']}, so it can't be cancelled. "
                                "Orders can only be cancelled before PREPARING.")
        connection.execute(
            "UPDATE orders SET status = 'CANCELLED', updated_at = now() WHERE id = %s AND user_id = %s",
            (order["id"], user["id"]),
        )
    return {"order_id": order["id"], "status": "CANCELLED"}
