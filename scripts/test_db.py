# Checks that Python can reach the database in .env. Prints the Postgres version, never the URL.
# Run it from the project folder:  python -m scripts.test_db

from app.db import get_connection


def main():
    try:
        with get_connection() as connection:
            row = connection.execute("SELECT version() AS version").fetchone()
        print("Connected. Server:", row["version"])
    except RuntimeError as error:
        print(error)


main()
