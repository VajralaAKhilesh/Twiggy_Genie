# Creates the tables (if they don't exist yet) and loads restaurants.json and dishes.json into the database.
# Safe to run twice: a row whose id is already in the table is skipped.
# Run it from the project folder:  python -m scripts.seed_db

import json

from app.db import get_connection

# %(name)s marks where a value goes. psycopg fills each one in safely,
# so text in the data can never change the SQL command itself.
RESTAURANT_SQL = """
    INSERT INTO restaurants (id, name, city, cuisine, description, lat, lng,
                             rating, open_hours, is_open, price_band)
    VALUES (%(id)s, %(name)s, %(city)s, %(cuisine)s, %(description)s, %(lat)s, %(lng)s,
            %(rating)s, %(open_hours)s, %(is_open)s, %(price_band)s)
    ON CONFLICT (id) DO NOTHING
"""

DISH_SQL = """
    INSERT INTO dishes (id, restaurant_id, name, veg_type, jain_friendly, spice_level,
                        allergens, price, prep_minutes, rating)
    VALUES (%(id)s, %(restaurant_id)s, %(name)s, %(veg_type)s, %(jain_friendly)s, %(spice_level)s,
            %(allergens)s, %(price)s, %(prep_minutes)s, %(rating)s)
    ON CONFLICT (id) DO NOTHING
"""


def load_json(path):
    """Open a JSON file and return what is inside it (here: a list of dictionaries)."""
    with open(path, encoding="utf-8") as file:
        return json.load(file)


def create_tables(connection):
    """Run every CREATE TABLE command in app/schema.sql."""
    with open("app/schema.sql", encoding="utf-8") as file:
        connection.execute(file.read())


def count_rows(connection):
    """Return how many restaurants and dishes are in the database right now."""
    restaurants = connection.execute("SELECT COUNT(*) AS total FROM restaurants").fetchone()["total"]
    dishes = connection.execute("SELECT COUNT(*) AS total FROM dishes").fetchone()["total"]
    return restaurants, dishes


def main():
    restaurants = load_json("data/restaurants.json")
    dishes = load_json("data/dishes.json")

    # Everything inside this "with" block is one transaction: if any line fails,
    # nothing is saved; if all lines work, everything is saved together at the end.
    with get_connection() as connection:
        create_tables(connection)
        restaurants_before, dishes_before = count_rows(connection)

        with connection.cursor() as cursor:
            cursor.executemany(RESTAURANT_SQL, restaurants)  # restaurants first: dishes point to them
            cursor.executemany(DISH_SQL, dishes)

        restaurants_after, dishes_after = count_rows(connection)

    print(f"restaurants in database: {restaurants_after} (added this run: {restaurants_after - restaurants_before})")
    print(f"dishes in database: {dishes_after} (added this run: {dishes_after - dishes_before})")


main()
