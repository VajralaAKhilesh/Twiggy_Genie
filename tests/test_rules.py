# Tests for app/rules.py, using real dishes and restaurants from the dataset.
# Run them from the project folder:  python -m pytest

import json
from pathlib import Path

import pytest

from app.rules import (
    KNOWN_ALLERGENS,
    check_allergens,
    check_budget,
    check_diet,
    check_restaurant_open,
    distance_km,
    eta_minutes,
    needs_second_confirmation,
)

DATA_FOLDER = Path(__file__).parent.parent / "data"  # tests/ -> project folder -> data/


def load_by_id(file_name):
    """Load a dataset file and return a dictionary from id to item, like {"D0914": {...}}."""
    with open(DATA_FOLDER / file_name, encoding="utf-8") as file:
        items = json.load(file)
    by_id = {}
    for item in items:
        by_id[item["id"]] = item
    return by_id


DISHES = load_by_id("dishes.json")
RESTAURANTS = load_by_id("restaurants.json")


def make_user(diet="nonveg", allergens=None, city="Bengaluru", lat=None, lng=None):
    """A user dictionary shaped like a row of the users table."""
    return {"diet": diet, "allergens": allergens or [], "city": city, "lat": lat, "lng": lng}


# ---------- Allergens ----------

def test_peanut_dish_is_blocked_for_peanut_allergy():
    allowed, reason = check_allergens(make_user(allergens=["peanut"]), DISHES["D0914"])  # Vada Pav: gluten, peanut
    assert allowed is False
    assert "peanut" in reason


def test_dish_without_peanut_is_allowed_for_peanut_allergy():
    allowed, reason = check_allergens(make_user(allergens=["peanut"]), DISHES["D1511"])  # Pav Bhaji: gluten, dairy
    assert allowed is True
    assert reason == ""


def test_d1511_is_blocked_for_dairy_allergy():
    allowed, _ = check_allergens(make_user(allergens=["dairy"]), DISHES["D1511"])
    assert allowed is False


@pytest.mark.parametrize("written", ["Peanuts", "PEANUT", "  peanut ", "peanuts", "Groundnut"])
def test_peanut_spellings_are_recognised(written):
    allowed, _ = check_allergens(make_user(allergens=[written]), DISHES["D0914"])
    assert allowed is False


@pytest.mark.parametrize("written", ["tree nuts", "Tree_Nut", "tree-nut", "tree nut", "cashews"])
def test_tree_nut_spellings_are_recognised(written):
    allowed, _ = check_allergens(make_user(allergens=[written]), DISHES["D0003"])  # Rava Upma: gluten, tree_nut
    assert allowed is False


def test_nuts_blocks_both_kinds_of_nut():
    user = make_user(allergens=["nuts"])
    assert check_allergens(user, DISHES["D0914"])[0] is False  # peanut
    assert check_allergens(user, DISHES["D0003"])[0] is False  # tree_nut


def test_unknown_allergen_is_never_ignored():
    # The dataset has no "fish" allergen, and Fish Fry lists no allergens at all,
    # so we can't tell which dishes are safe: block, and say why.
    allowed, reason = check_allergens(make_user(allergens=["fish"]), DISHES["D0352"])  # Fish Fry
    assert allowed is False
    assert "fish" in reason


def test_unknown_allergen_blocks_even_with_known_ones():
    allowed, _ = check_allergens(make_user(allergens=["peanut", "sesame"]), DISHES["D1511"])
    assert allowed is False


def test_no_allergies_allows_any_dish():
    allowed, _ = check_allergens(make_user(allergens=[]), DISHES["D0914"])
    assert allowed is True


def test_all_372_peanut_dishes_are_blocked_for_peanut_allergy():
    user = make_user(allergens=["peanut"])
    peanut_dishes = []
    for dish in DISHES.values():
        if "peanut" in dish["allergens"]:
            peanut_dishes.append(dish)
    assert len(peanut_dishes) == 372
    for dish in peanut_dishes:
        allowed, _ = check_allergens(user, dish)
        assert allowed is False, f"{dish['id']} contains peanut but was allowed"


def test_all_dishes_without_peanut_are_allowed_for_peanut_allergy():
    user = make_user(allergens=["peanut"])
    allowed_count = 0
    for dish in DISHES.values():
        if check_allergens(user, dish)[0]:
            allowed_count += 1
    assert allowed_count == 3000 - 372


def test_dataset_uses_only_known_allergen_names():
    # check_allergens compares names exactly, so the data must only use names we know.
    for dish in DISHES.values():
        for allergen in dish["allergens"]:
            assert allergen in KNOWN_ALLERGENS, f"{dish['id']} has unknown allergen {allergen}"


# ---------- Diet ----------

@pytest.mark.parametrize("diet, dish_id, expected", [
    ("veg", "D0914", True),           # Vada Pav: veg
    ("veg", "D0056", False),          # Egg Fried Rice: egg
    ("veg", "D0002", False),          # Chettinad Chicken: nonveg
    ("jain", "D0003", True),          # Rava Upma: veg and jain_friendly
    ("jain", "D0914", False),         # veg but not jain_friendly
    ("jain", "D0056", False),
    ("eggetarian", "D0914", True),
    ("eggetarian", "D0056", True),
    ("eggetarian", "D0002", False),
    ("nonveg", "D0914", True),
    ("nonveg", "D0056", True),
    ("nonveg", "D0002", True),
    ("Veg", "D0914", True),           # capital letter still works
])
def test_diet_rules(diet, dish_id, expected):
    allowed, _ = check_diet(make_user(diet=diet), DISHES[dish_id])
    assert allowed is expected


@pytest.mark.parametrize("diet, expected_count", [
    ("veg", 2032),
    ("jain", 768),
    ("eggetarian", 2225),
    ("nonveg", 3000),
])
def test_diet_rules_across_all_dishes(diet, expected_count):
    user = make_user(diet=diet)
    allowed_count = 0
    for dish in DISHES.values():
        if check_diet(user, dish)[0]:
            allowed_count += 1
    assert allowed_count == expected_count


def test_unknown_diet_is_blocked():
    allowed, reason = check_diet(make_user(diet="vegan"), DISHES["D0914"])
    assert allowed is False
    assert "vegan" in reason


# ---------- Restaurant open ----------

def test_closed_restaurant_is_blocked():
    allowed, reason = check_restaurant_open(RESTAURANTS["R013"])  # Spice Junction 13
    assert allowed is False
    assert "closed" in reason


def test_open_restaurant_is_allowed():
    assert check_restaurant_open(RESTAURANTS["R001"])[0] is True


def test_all_9_closed_restaurants_are_blocked():
    closed = []
    for restaurant in RESTAURANTS.values():
        if not check_restaurant_open(restaurant)[0]:
            closed.append(restaurant["id"])
    assert closed == ["R013", "R026", "R039", "R052", "R065", "R078", "R091", "R104", "R117"]


def test_is_open_must_be_exactly_true():
    # The text "false" is not empty, so a loose check would treat it as open.
    allowed, _ = check_restaurant_open({"name": "Test", "is_open": "false"})
    assert allowed is False


# ---------- Money ----------

def test_budget():
    assert check_budget(299, 300)[0] is True
    assert check_budget(300, 300)[0] is True
    assert check_budget(301, 300)[0] is False
    assert check_budget(5000, None)[0] is True  # no budget set


def test_second_confirmation_only_above_2000():
    assert needs_second_confirmation(1999) is False
    assert needs_second_confirmation(2000) is False
    assert needs_second_confirmation(2001) is True


# ---------- Delivery time ----------

def test_one_degree_of_latitude_is_about_111_km():
    assert distance_km(0, 0, 1, 0) == pytest.approx(111.19, abs=0.01)


def test_eta_is_prep_time_when_user_is_at_the_restaurant():
    restaurant = RESTAURANTS["R001"]
    user = make_user(lat=restaurant["lat"], lng=restaurant["lng"])
    assert eta_minutes(DISHES["D0001"], restaurant, user) == DISHES["D0001"]["prep_minutes"]


def test_eta_adds_travel_time():
    restaurant = RESTAURANTS["R001"]
    user = make_user(lat=restaurant["lat"] + 0.05, lng=restaurant["lng"])  # about 5.56 km north
    # 5.56 km at 20 km/h = 16.7 minutes, rounded up to 17
    assert eta_minutes(DISHES["D0001"], restaurant, user) == DISHES["D0001"]["prep_minutes"] + 17


def test_eta_uses_city_centre_when_user_has_no_location():
    restaurant = RESTAURANTS["R001"]  # Bengaluru
    no_location = make_user(city="Bengaluru")
    at_centre = make_user(lat=12.9716, lng=77.5946)
    assert eta_minutes(DISHES["D0001"], restaurant, no_location) == eta_minutes(DISHES["D0001"], restaurant, at_centre)


def test_old_city_name_works():
    restaurant = RESTAURANTS["R001"]
    assert (eta_minutes(DISHES["D0001"], restaurant, make_user(city="Bangalore"))
            == eta_minutes(DISHES["D0001"], restaurant, make_user(city="Bengaluru")))


def test_eta_fails_clearly_without_location_or_known_city():
    with pytest.raises(ValueError):
        eta_minutes(DISHES["D0001"], RESTAURANTS["R001"], make_user(city="Atlantis"))
