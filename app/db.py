# Opens connections to the Postgres database named by DATABASE_URL in .env.
# Every part of the app that needs the database calls get_connection() from here.

import os
from urllib.parse import urlsplit

import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row

load_dotenv()  # copies the values from .env into os.environ


def hide_secrets(text):
    """Return text with the database URL and its password replaced, so it is safe to print."""
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        return text
    password = urlsplit(url).password
    text = text.replace(url, "<DATABASE_URL>")
    if password:
        text = text.replace(password, "<password>")
    return text


def get_connection():
    """Open a new database connection. Each row it returns is a dictionary, like {"id": "R001", ...}."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is missing. Add it to the .env file.")
    try:
        return psycopg.connect(url, connect_timeout=10, row_factory=dict_row)
    except psycopg.Error as error:
        # The error text can contain parts of the URL, so hide them. "from None" stops Python
        # from also printing the original error, which still has them in it.
        raise RuntimeError("Could not connect to the database: " + hide_secrets(str(error))) from None
