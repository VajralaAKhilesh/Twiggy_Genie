# Shows one dish exactly as it is stored in the database.
# Run it from the project folder:  python -m scripts.show_dish D0914

import sys

from app.db import get_connection


def main():
    # sys.argv is the list of words typed after "python": sys.argv[1] is the dish id, if given.
    dish_id = sys.argv[1] if len(sys.argv) > 1 else "D0914"

    with get_connection() as connection:
        dish = connection.execute("SELECT * FROM dishes WHERE id = %s", (dish_id,)).fetchone()

    if dish is None:
        print(f"No dish with id {dish_id} in the database.")
        return

    for column, value in dish.items():
        print(f"{column}: {value}")


main()
