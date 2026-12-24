# Safety rules and delivery time, as plain functions.
# They never touch the database: they are given dictionaries (a user, a dish, a restaurant) and decide.
# Each check returns a pair (allowed, reason): (True, "") when it's fine, (False, "why not") when it isn't.

import math

# The allergen names used in the dataset.
KNOWN_ALLERGENS = ["dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"]

# Ways people write an allergen, and which dataset allergens each one means.
# Plurals ("peanuts") are handled in normalize_allergen, so they aren't listed here.
ALLERGEN_ALIASES = {
    "dairy": ["dairy"],
    "milk": ["dairy"],
    "lactose": ["dairy"],
    "egg": ["egg"],
    "gluten": ["gluten"],
    "wheat": ["gluten"],
    "peanut": ["peanut"],
    "groundnut": ["peanut"],
    "tree nut": ["tree_nut"],
    "treenut": ["tree_nut"],
    "almond": ["tree_nut"],
    "cashew": ["tree_nut"],
    "walnut": ["tree_nut"],
    "pistachio": ["tree_nut"],
    "nut": ["peanut", "tree_nut"],  # "nuts" could mean either kind, so block both to be safe
    "shellfish": ["shellfish"],
    "prawn": ["shellfish"],
    "shrimp": ["shellfish"],
    "crab": ["shellfish"],
    "lobster": ["shellfish"],
    "soy": ["soy"],
    "soya": ["soy"],
    "soybean": ["soy"],
}

SECOND_CONFIRMATION_ABOVE = 2000  # rupees: orders above this need a second "yes"

AVERAGE_SPEED_KMPH = 20  # assumed delivery speed in city traffic
EARTH_RADIUS_KM = 6371

# Used when a user has no saved location. Old city names point to the same centre.
CITY_CENTRES = {
    "bengaluru": (12.9716, 77.5946),
    "bangalore": (12.9716, 77.5946),
    "mumbai": (19.0760, 72.8777),
    "bombay": (19.0760, 72.8777),
    "delhi": (28.6139, 77.2090),
    "new delhi": (28.6139, 77.2090),
    "hyderabad": (17.3850, 78.4867),
    "chennai": (13.0827, 80.2707),
    "madras": (13.0827, 80.2707),
    "pune": (18.5204, 73.8567),
}


# ---------- Allergens ----------

def normalize_allergen(text):
    """Turn what a user wrote ("Peanuts", "tree-nut") into dataset names, like ["peanut"].
    Returns an empty list if we don't recognise it."""
    cleaned = text.strip().lower().replace("_", " ").replace("-", " ")
    cleaned = " ".join(cleaned.split())  # squeeze repeated spaces into one
    if cleaned in ALLERGEN_ALIASES:
        return ALLERGEN_ALIASES[cleaned]
    if cleaned.endswith("s") and cleaned[:-1] in ALLERGEN_ALIASES:  # plural: "peanuts" -> "peanut"
        return ALLERGEN_ALIASES[cleaned[:-1]]
    return []


def check_allergens(user, dish):
    """Block the dish if it contains one of the user's allergens,
    or if the user has an allergen we can't check for."""
    for written in user["allergens"]:
        allergens = normalize_allergen(written)
        if not allergens:
            known = ", ".join(KNOWN_ALLERGENS)
            return False, (f"We don't recognise the allergen '{written}', so we can't check dishes for it. "
                           f"Allergens we can check: {known}.")
        for allergen in allergens:
            if allergen in dish["allergens"]:
                return False, f"{dish['name']} contains {allergen}, which you are allergic to."
    return True, ""


# ---------- Diet ----------

def check_diet(user, dish):
    """veg = veg only; jain = veg and jain_friendly; eggetarian = veg or egg; nonveg = anything."""
    diet = user["diet"].strip().lower()
    veg_type = dish["veg_type"]

    if diet == "nonveg":
        allowed = True
    elif diet == "eggetarian":
        allowed = veg_type in ("veg", "egg")
    elif diet == "veg":
        allowed = veg_type == "veg"
    elif diet == "jain":
        allowed = veg_type == "veg" and dish["jain_friendly"] is True
    else:
        return False, f"We don't recognise the diet '{user['diet']}', so we can't check dishes against it."

    if allowed:
        return True, ""
    if veg_type == "veg":
        label = "vegetarian but not Jain-friendly"
    elif veg_type == "egg":
        label = "an egg dish"
    else:
        label = "non-vegetarian"
    return False, f"{dish['name']} is {label}, which doesn't fit a {diet} diet."


# ---------- Restaurant open ----------

def check_restaurant_open(restaurant):
    """Only a restaurant whose is_open is exactly True can take orders."""
    if restaurant["is_open"] is True:
        return True, ""
    return False, f"{restaurant['name']} is closed right now, so it can't take orders."


# ---------- Money ----------

def check_budget(total, budget):
    """Fine if the user has no budget, or the total is within it."""
    if budget is None or total <= budget:
        return True, ""
    return False, f"The total of Rs {total} is over your budget of Rs {budget}."


def needs_second_confirmation(total):
    """Orders above Rs 2,000 need a second, explicit "yes"."""
    return total > SECOND_CONFIRMATION_ABOVE


# ---------- Delivery time ----------

def distance_km(lat1, lng1, lat2, lng2):
    """Straight-line distance between two points on Earth, in km (the haversine formula)."""
    lat_change = math.radians(lat2 - lat1)
    lng_change = math.radians(lng2 - lng1)
    a = (math.sin(lat_change / 2) ** 2
         + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(lng_change / 2) ** 2)
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def user_location(user):
    """Return (lat, lng) to deliver to: the user's saved location, or the centre of their city."""
    if user.get("lat") is not None and user.get("lng") is not None:
        return user["lat"], user["lng"]
    city = (user.get("city") or "").strip().lower()
    if city in CITY_CENTRES:
        return CITY_CENTRES[city]
    raise ValueError(f"Can't work out where to deliver: no saved location and unknown city '{user.get('city')}'.")


def eta_minutes(dish, restaurant, user):
    """Delivery time: the dish's prep time plus travel time from the restaurant to the user, in whole minutes."""
    user_lat, user_lng = user_location(user)
    km = distance_km(restaurant["lat"], restaurant["lng"], user_lat, user_lng)
    travel_minutes = math.ceil(km / AVERAGE_SPEED_KMPH * 60)
    return dish["prep_minutes"] + travel_minutes
