# The web server: every URL of the app, built with FastAPI.
# Start it from the project folder (with the venv on):  uvicorn app.main:app --reload
# Then open http://127.0.0.1:8000/ for the web page, or http://127.0.0.1:8000/docs to try every URL.
#
# This file only handles the web part: reading requests and sending replies.
# The real work happens in app/auth.py (accounts, tokens), app/commerce.py (search, cart, orders)
# and app/genie.py (the chat assistant).

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

import anyio.to_thread
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.sse import EventSourceResponse, ServerSentEvent
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StringConstraints

from app import auth, chat_store, commerce, genie
from app.mcp_server import mcp, mcp_app

STATIC_DIR = Path(__file__).parent / "static"   # the web page: index.html, style.css, app.js
ORDER_CHECK_SECONDS = 3                         # how often the order status stream looks for a change
FINAL_STATUSES = {"DELIVERED", "CANCELLED"}


@asynccontextmanager
async def lifespan(app):
    """Runs once: the code before `yield` when the server starts, the code after it when the server stops.
    The MCP part has its own background worker, which must be running before /mcp can answer."""
    async with mcp.session_manager.run():
        yield


app = FastAPI(
    title="Twiggy",
    description="Food ordering with Genie. Log in, then click Authorize and paste your token. MCP endpoint: /mcp",
    lifespan=lifespan,
)


# ---------- Errors: turn our refusals into replies with the right status code ----------
# When a URL's function raises one of these, FastAPI calls the matching function below,
# and the user gets {"detail": "the reason"}.

@app.exception_handler(auth.AuthError)
def auth_error(request, error):
    # 401 = "who are you?": no valid login or token
    return JSONResponse(status_code=401, content={"detail": str(error)}, headers={"WWW-Authenticate": "Bearer"})


@app.exception_handler(auth.ProfileError)
def profile_error(request, error):
    # 400 = "something in your request can't be accepted"
    return JSONResponse(status_code=400, content={"detail": str(error)})


@app.exception_handler(commerce.CommerceError)
def commerce_error(request, error):
    return JSONResponse(status_code=400, content={"detail": str(error)})


# ---------- Who is calling? ----------

bearer = HTTPBearer(auto_error=False)   # reads the "Authorization: Bearer <token>" header, if there is one


def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    """Runs before every URL that has `user: dict = Depends(current_user)`.
    It turns the token into the user, or stops the request with 401."""
    token = credentials.credentials if credentials else None
    return auth.user_from_token(token)


# ---------- Request bodies: the JSON each URL expects ----------
# FastAPI checks every request against these. A missing field or a wrong type gets an automatic 422 reply.

class ProfileBody(BaseModel):
    name: str | None = None
    address: str | None = None
    city: str
    diet: str                       # veg, jain, eggetarian or nonveg
    allergens: list[str] = []
    default_budget: int | None = None


class SignupBody(BaseModel):
    email: str
    password: str
    profile: ProfileBody


class LoginBody(BaseModel):
    email: str
    password: str


class EvalTokenBody(BaseModel):     # exactly the brief's contract
    diet: str
    allergens: list[str] = []
    city: str
    budget: int | None = None


class AddToCartBody(BaseModel):
    dish_id: str
    quantity: int = 1


class QuantityBody(BaseModel):
    quantity: int                   # 0 removes the dish


class PlaceOrderBody(BaseModel):
    confirmation_id: str | None = None   # optional here, so a missing id gets our own clear message
    confirm_again: bool = False


class ChatBody(BaseModel):
    # Spaces at the ends are removed first; then the message must have 1 to 1000 characters.
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


# ---------- Open to everyone ----------

@app.get("/health")
def health():
    """For checking that the app is up."""
    return {"status": "ok"}


@app.post("/api/signup")
def signup(body: SignupBody):
    user, token = auth.signup(body.email, body.password, body.profile.model_dump())
    return {"token": token, "user": auth.public_profile(user)}


@app.post("/api/login")
def login(body: LoginBody):
    user, token = auth.login(body.email, body.password)
    return {"token": token, "user": auth.public_profile(user)}


@app.post("/api/eval/token")
def eval_token(body: EvalTokenBody):
    """For the judges' automated tests: a fresh user with this profile. Returns only {"token": "..."}."""
    token = auth.create_eval_token(body.diet, body.allergens, body.city, body.budget)
    return {"token": token}


# ---------- Need a valid token: each one only ever sees the caller's own data ----------

@app.post("/api/logout")
def logout(user: dict = Depends(current_user), credentials: HTTPAuthorizationCredentials = Depends(bearer)):
    """Log out: this token stops working."""
    auth.logout(credentials.credentials)
    return {"logged_out": True}


@app.get("/api/profile")
def get_profile(user: dict = Depends(current_user)):
    return auth.public_profile(user)


@app.put("/api/profile")
def put_profile(body: ProfileBody, user: dict = Depends(current_user)):
    updated = auth.update_profile(user, body.model_dump())
    return auth.public_profile(updated)


@app.get("/api/search")
def search(
    text: str | None = None,
    cuisine: str | None = None,
    veg_only: bool = False,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    city: str | None = None,
    limit: int = Query(10, ge=1, le=20),   # ge/le: at least 1, at most 20
    user: dict = Depends(current_user),
):
    return commerce.search_restaurants(
        user, text=text, cuisine=cuisine, veg_only=veg_only, max_price=max_price, min_rating=min_rating,
        max_eta=max_eta, min_spice=min_spice, max_spice=max_spice, city=city, limit=limit,
    )


@app.get("/api/restaurants/{restaurant_id}/menu")
def menu(restaurant_id: str, user: dict = Depends(current_user)):
    return commerce.get_menu(user, restaurant_id)


@app.get("/api/cart")
def cart(user: dict = Depends(current_user)):
    return commerce.view_cart(user)


@app.post("/api/cart/items")
def add_item(body: AddToCartBody, user: dict = Depends(current_user)):
    return commerce.add_to_cart(user, body.dish_id, body.quantity)


@app.put("/api/cart/items/{dish_id}")
def update_item(dish_id: str, body: QuantityBody, user: dict = Depends(current_user)):
    return commerce.update_cart_item(user, dish_id, body.quantity)


@app.post("/api/orders/preview")
def preview(user: dict = Depends(current_user)):
    return commerce.preview_order(user)


@app.post("/api/orders")
def place(body: PlaceOrderBody, user: dict = Depends(current_user)):
    return commerce.place_order(user, body.confirmation_id, body.confirm_again)


@app.get("/api/orders/{order_id}")
def track(order_id: int, user: dict = Depends(current_user)):
    return commerce.track_order(user, order_id)


@app.post("/api/orders/{order_id}/cancel")
def cancel(order_id: int, user: dict = Depends(current_user)):
    return commerce.cancel_order(user, order_id)


def own_order(order_id: int, user: dict = Depends(current_user)):
    """The order's current details, checked BEFORE the stream starts: someone else's order counts as
    not found and gets a normal 400 reply. (Once a stream has started, its status code can't change.)"""
    return commerce.track_order(user, order_id)


@app.get("/api/orders/{order_id}/events", response_class=EventSourceResponse)
async def order_events(order_id: int, user: dict = Depends(current_user), order: dict = Depends(own_order)):
    """The order's status as server-sent events: one `status` event now, then one each time it changes,
    until it is DELIVERED or CANCELLED. The page uses this to show the order moving along."""
    while True:
        yield ServerSentEvent(event="status", data={"order_id": order["order_id"], "status": order["status"]})
        if order["status"] in FINAL_STATUSES:
            return
        last = order["status"]
        while order["status"] == last:
            await asyncio.sleep(ORDER_CHECK_SECONDS)        # await: the server serves others meanwhile
            order = await anyio.to_thread.run_sync(commerce.track_order, user, order_id)


# ---------- Genie: chat ----------

def chat_user(user: dict = Depends(current_user)):
    """current_user, plus a limit of 30 messages an hour per user, because each one uses free LLM requests."""
    if chat_store.messages_in_last_hour(user["id"]) >= chat_store.MAX_MESSAGES_PER_HOUR:
        # 429 = "too many requests"
        raise HTTPException(status_code=429, detail="You can send 30 messages an hour. Please wait a little.")
    return user


@app.post("/api/chat", response_class=EventSourceResponse)
async def chat(
    body: ChatBody,
    user: dict = Depends(chat_user),
    credentials: HTTPAuthorizationCredentials = Depends(bearer),
):
    """Genie answers one message. The answer streams as server-sent events: each `yield` sends one event
    (tool_start, tool_result, text, dishes, cart, done) to the browser as soon as it happens."""
    # Genie calls /mcp with the user's own token, exactly like an outside AI would.
    async for kind, data in genie.chat_events(user, credentials.credentials, body.message):
        yield ServerSentEvent(event=kind, data=data)


@app.post("/api/chat/reset")
def reset_chat(user: dict = Depends(current_user)):
    """Start a new chat: Genie forgets the earlier messages."""
    chat_store.clear_chat(user["id"])
    return {"cleared": True}


# ---------- The web page ----------

@app.get("/", include_in_schema=False)
def home():
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")   # style.css and app.js


# ---------- MCP: keep this LAST ----------
# A mount at "/" receives every request that no route above matched, so it must come after all of them.
# Inside it, the MCP app answers exactly /mcp. Mounting at "/" (not "/mcp") is what avoids a redirect to /mcp/.
app.mount("/", mcp_app)
