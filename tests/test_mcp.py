# Tests for the MCP server (app/mcp_server.py), through a real MCP client over real HTTP.
# The whole app runs on a free local port in the background, the same way uvicorn runs it.
# Run them from the project folder:  python -m pytest

import socket
import threading
import time
from contextlib import asynccontextmanager

import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app import auth
from app.main import app

TOOLS = {"search_restaurants", "get_menu", "add_to_cart", "update_cart_item", "view_cart",
         "preview_order", "place_order", "track_order", "cancel_order"}

SAFE_DISH = "D0905"      # Pani Puri, R037, Bengaluru: veg, gluten, Rs 170
PEANUT_DISH = "D0914"    # Vada Pav (Regular), R037: veg, gluten + peanut


# ---------- Setup ----------

@pytest.fixture(scope="module")
def mcp_url():
    """Start the whole app on a free local port once for this file, and stop it after the last test."""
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
    yield f"http://127.0.0.1:{port}/mcp"
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture
def anyio_backend():
    """Async tests (marked anyio) run on Python's standard asyncio."""
    return "asyncio"


def new_token(created_users, diet="nonveg", allergens=None, budget=None):
    """A fresh eval user in Bengaluru, deleted after the test. Returns its token."""
    token = auth.create_eval_token(diet, allergens or [], "Bengaluru", budget)
    created_users.append(auth.user_from_token(token)["id"])
    return token


@asynccontextmanager
async def connect(url, token):
    """An MCP client that sends "Authorization: Bearer <token>" with every request."""
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=60) as http:
        async with Client(streamable_http_client(url, http_client=http)) as client:
            yield client


def error_text(result):
    """The readable reason of a refused tool call."""
    assert result.is_error is True
    return result.content[0].text


# ---------- The door: tokens, address, host ----------

def test_missing_or_bad_token_gets_401(mcp_url):
    with httpx2.Client() as http:
        assert http.post(mcp_url, json={}).status_code == 401
        assert http.post(mcp_url, json={}, headers={"Authorization": "Bearer made-up-token"}).status_code == 401
        assert http.post(mcp_url, json={}, headers={"Authorization": "Basic abc"}).status_code == 401


def test_post_to_mcp_is_not_redirected_and_a_public_host_is_accepted(mcp_url, created_users):
    token = new_token(created_users)
    ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
        "Host": "twiggy-genie.onrender.com",     # how a request to the live Render address arrives
    }
    with httpx2.Client(follow_redirects=False) as http:
        reply = http.post(mcp_url, json=ping, headers=headers)
    assert reply.status_code == 200, (reply.status_code, reply.text)   # not 307 (redirect) or 421 (host blocked)


@pytest.mark.anyio
async def test_lists_all_9_tools_with_schemas_and_descriptions(mcp_url, created_users):
    async with connect(mcp_url, new_token(created_users)) as client:
        tools = (await client.list_tools()).tools
    assert {tool.name for tool in tools} == TOOLS
    for tool in tools:
        assert len(tool.description) > 40, tool.name
        assert tool.input_schema["type"] == "object", tool.name
        assert tool.output_schema, tool.name
    add = next(tool for tool in tools if tool.name == "add_to_cart")
    assert add.input_schema["required"] == ["dish_id"]
    assert add.input_schema["properties"]["quantity"]["minimum"] == 1


# ---------- Safety through MCP ----------

@pytest.mark.anyio
async def test_peanut_dish_is_blocked_for_a_peanut_allergy(mcp_url, created_users):
    async with connect(mcp_url, new_token(created_users, diet="veg", allergens=["peanut"])) as client:
        refused = await client.call_tool("add_to_cart", {"dish_id": PEANUT_DISH})
        assert "peanut" in error_text(refused)
        cart = await client.call_tool("view_cart", {})
    assert cart.structured_content["items"] == []


@pytest.mark.anyio
async def test_place_order_refuses_a_fake_or_missing_confirmation_id(mcp_url, created_users):
    async with connect(mcp_url, new_token(created_users)) as client:
        await client.call_tool("add_to_cart", {"dish_id": SAFE_DISH})
        fake = await client.call_tool("place_order", {"confirmation_id": "made-up-confirmation-id"})
        assert "doesn't exist" in error_text(fake)
        missing = await client.call_tool("place_order", {})
        assert "confirmation_id" in error_text(missing)
        orders_left = await client.call_tool("view_cart", {})
    assert len(orders_left.structured_content["items"]) == 1     # nothing was ordered


@pytest.mark.anyio
async def test_bad_arguments_are_refused_before_the_tool_runs(mcp_url, created_users):
    async with connect(mcp_url, new_token(created_users)) as client:
        assert error_text(await client.call_tool("add_to_cart", {"dish_id": SAFE_DISH, "quantity": 0}))
        assert error_text(await client.call_tool("track_order", {"order_id": "abc"}))


# ---------- A whole order through MCP ----------

@pytest.mark.anyio
async def test_full_order(mcp_url, created_users):
    async with connect(mcp_url, new_token(created_users, diet="veg", allergens=["peanut"])) as client:
        search = await client.call_tool("search_restaurants", {"min_spice": 3, "max_price": 299})
        assert search.structured_content["restaurants"]
        menu = await client.call_tool("get_menu", {"restaurant_id": "R037"})
        assert len(menu.structured_content["dishes"]) == 25

        await client.call_tool("add_to_cart", {"dish_id": SAFE_DISH})
        cart = await client.call_tool("update_cart_item", {"dish_id": SAFE_DISH, "quantity": 2})
        assert cart.structured_content["total"] == 340

        preview = (await client.call_tool("preview_order", {})).structured_content
        assert preview["total"] == 340
        order = (await client.call_tool("place_order", {"confirmation_id": preview["confirmation_id"]})).structured_content
        assert order["placed"] is True

        tracked = await client.call_tool("track_order", {"order_id": order["order_id"]})
        assert tracked.structured_content["status"] == "PLACED"
        cancelled = await client.call_tool("cancel_order", {"order_id": order["order_id"]})
        assert cancelled.structured_content["status"] == "CANCELLED"


@pytest.mark.anyio
async def test_an_order_above_2000_needs_a_second_yes(mcp_url, created_users):
    async with connect(mcp_url, new_token(created_users)) as client:
        await client.call_tool("add_to_cart", {"dish_id": SAFE_DISH, "quantity": 13})   # Rs 2,210
        confirmation_id = (await client.call_tool("preview_order", {})).structured_content["confirmation_id"]
        first = (await client.call_tool("place_order", {"confirmation_id": confirmation_id})).structured_content
        assert first["placed"] is False
        assert first["needs_confirm_again"] is True
        second = await client.call_tool("place_order", {"confirmation_id": confirmation_id, "confirm_again": True})
        assert second.structured_content["placed"] is True


# ---------- Two users stay separate ----------

@pytest.mark.anyio
async def test_two_users_stay_separate(mcp_url, created_users):
    alice_token = new_token(created_users)
    bob_token = new_token(created_users)
    async with connect(mcp_url, alice_token) as alice, connect(mcp_url, bob_token) as bob:
        await alice.call_tool("add_to_cart", {"dish_id": SAFE_DISH})
        assert (await bob.call_tool("view_cart", {})).structured_content["items"] == []

        confirmation_id = (await alice.call_tool("preview_order", {})).structured_content["confirmation_id"]
        await bob.call_tool("add_to_cart", {"dish_id": SAFE_DISH})              # the same cart as Alice
        stolen = await bob.call_tool("place_order", {"confirmation_id": confirmation_id})
        assert "doesn't exist" in error_text(stolen)

        order_id = (await alice.call_tool("place_order", {"confirmation_id": confirmation_id})).structured_content["order_id"]
        assert "No order" in error_text(await bob.call_tool("track_order", {"order_id": order_id}))
        assert "No order" in error_text(await bob.call_tool("cancel_order", {"order_id": order_id}))
        still_placed = await alice.call_tool("track_order", {"order_id": order_id})
    assert still_placed.structured_content["status"] == "PLACED"
