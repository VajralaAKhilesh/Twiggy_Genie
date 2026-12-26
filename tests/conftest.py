# Shared test helpers. pytest loads this file by itself, and every test file can use its fixtures by name.

import socket
import threading
import time

import pytest
import uvicorn

from app.db import get_connection


def delete_users(user_ids):
    """Delete test users and everything they own, children first (tokens, orders... point to users)."""
    if not user_ids:
        return
    with get_connection() as connection:
        connection.execute("DELETE FROM chat_messages WHERE user_id = ANY(%s)", (user_ids,))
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


@pytest.fixture(scope="session")
def server_url():
    """Start the whole app on a free local port, once for all tests, the same way uvicorn runs it.
    Returns its address, like http://127.0.0.1:52345. It stops after the last test."""
    from app.main import app    # imported here, so tests that don't need the server don't load the whole app

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))           # port 0: the computer picks a free port
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)   # runs the server next to the tests
    thread.start()
    for _ in range(200):                       # wait up to 10 seconds for it to start
        if server.started:
            break
        time.sleep(0.05)
    assert server.started, "the test server didn't start"
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture
def anyio_backend():
    """Async tests (marked anyio) run on Python's standard asyncio."""
    return "asyncio"
