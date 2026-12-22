# Loads the three dataset files and prints how many items each one has.
# Run it from the project folder:  python scripts/check_data.py
# Expected: 120 restaurants, 3000 dishes, 40 intents.

import json

DATA_FILES = ["restaurants.json", "dishes.json", "intents.json"]


def count_items(path):
    """Open a JSON file that holds a list and return how many items are in it."""
    with open(path, encoding="utf-8") as file:
        items = json.load(file)
    return len(items)


for name in DATA_FILES:
    count = count_items("data/" + name)
    print(f"{name}: {count} items")
