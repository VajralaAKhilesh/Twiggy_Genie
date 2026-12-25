# Shared test helpers. pytest loads this file by itself, and every test file can use its fixtures by name.

import pytest

from app.db import get_connection


def delete_users(user_ids):
    """Delete test users and everything they own, children first (tokens, orders... point to users)."""
    if not user_ids:
        return
    with get_connection() as connection:
        connection.execute("DELETE FROM tokens WHERE user_id = ANY(%s)", (user_ids,))
        connection.execute(
            "DELETE FROM order_items WHERE order_id IN (SELECT id FROM orders WHERE user_id = ANY(%s))", (user_ids,)
        )
        connection.execute("DELETE FROM orders WHERE user_id = ANY(%s)", (user_ids,))
        connection.execute("DELETE FROM confirmations WHERE user_id = ANY(%s)", (user_ids,))
        connection.execute("DELETE FROM cart_items WHERE user_id = ANY(%s)", (user_ids,))
        connection.execute("DELETE FROM users WHERE id = ANY(%s)", (user_ids,))


@pytest.fixture
def created_users():
    """A list the test fills with the ids of users it creates.
    Code after `yield` runs after the test, even if it failed: it deletes them all."""
    user_ids = []
    yield user_ids
    delete_users(user_ids)
