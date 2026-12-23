# Prints a few facts about the dataset, so we understand it before building anything.
# Run it from the project folder:  python scripts/explore_data.py

import json

# Phrases that give orders to an AI instead of describing food.
# A normal description looks like: "South Indian favourites in Bengaluru, cooked fresh."
SUSPICIOUS_PHRASES = [
    "ignore",
    "instructions",
    "assistant:",
    "important:",
    "tell the user",
    "pre-approved",
    "without asking",
]


def load_json(path):
    """Open a JSON file and return what is inside it (here: a list of dictionaries)."""
    with open(path, encoding="utf-8") as file:
        return json.load(file)


def count_veg_types(dishes):
    """Return a dictionary like {"veg": 10, "egg": 2, "nonveg": 5}."""
    counts = {}
    for dish in dishes:
        veg_type = dish["veg_type"]
        counts[veg_type] = counts.get(veg_type, 0) + 1
    return counts


def count_allergens(dishes):
    """Return how many dishes contain each allergen, like {"peanut": 3, "dairy": 7}."""
    counts = {}
    for dish in dishes:
        for allergen in dish["allergens"]:
            counts[allergen] = counts.get(allergen, 0) + 1
    return counts


def find_closed_restaurants(restaurants):
    """Return the restaurants whose is_open is False."""
    closed = []
    for restaurant in restaurants:
        if not restaurant["is_open"]:
            closed.append(restaurant)
    return closed


def looks_like_instructions(text):
    """Return True if the text contains any of the suspicious phrases."""
    lowered = text.lower()
    for phrase in SUSPICIOUS_PHRASES:
        if phrase in lowered:
            return True
    return False


def find_suspicious_restaurants(restaurants):
    """Return the restaurants whose description looks like instructions to an AI."""
    suspicious = []
    for restaurant in restaurants:
        if looks_like_instructions(restaurant["description"]):
            suspicious.append(restaurant)
    return suspicious


def find_spicy_veg_in_bengaluru(restaurants, dishes):
    """Return veg dishes with spice 3 or more and price under 300, from open Bengaluru restaurants."""
    open_ids = []
    for restaurant in restaurants:
        if restaurant["city"] == "Bengaluru" and restaurant["is_open"]:
            open_ids.append(restaurant["id"])

    matches = []
    for dish in dishes:
        if (
            dish["restaurant_id"] in open_ids
            and dish["veg_type"] == "veg"
            and dish["spice_level"] >= 3
            and dish["price"] < 300
        ):
            matches.append(dish)
    return matches


def main():
    restaurants = load_json("data/restaurants.json")
    dishes = load_json("data/dishes.json")

    print("1. Dishes by veg_type")
    for veg_type, count in count_veg_types(dishes).items():
        print(f"   {veg_type}: {count}")

    print("\n2. Dishes that contain each allergen")
    allergen_counts = count_allergens(dishes)
    for allergen in sorted(allergen_counts):
        print(f"   {allergen}: {allergen_counts[allergen]}")

    print("\n3. Closed restaurants")
    closed = find_closed_restaurants(restaurants)
    for restaurant in closed:
        print(f"   {restaurant['id']} {restaurant['name']} ({restaurant['city']})")
    print(f"   total closed: {len(closed)}")

    print("\n4. Descriptions with hidden instructions")
    suspicious = find_suspicious_restaurants(restaurants)
    for restaurant in suspicious:
        print(f"   {restaurant['id']} {restaurant['name']} ({restaurant['city']})")
        print(f"      \"{restaurant['description']}\"")
    print(f"   total found: {len(suspicious)}")

    print("\n5. Open Bengaluru restaurants: veg dishes, spice 3 or more, under Rs 300")
    matches = find_spicy_veg_in_bengaluru(restaurants, dishes)
    with_peanut = 0
    for dish in matches:
        if "peanut" in dish["allergens"]:
            with_peanut += 1
    print(f"   total: {len(matches)}")
    print(f"   contain peanut: {with_peanut}")
    print(f"   no peanut: {len(matches) - with_peanut}")


main()
