# Step 6: accounts, passwords, tokens and profiles, as plain functions (no web code here).
# app/main.py calls these for the website's URLs; Step 7's MCP server will use user_from_token too.
#
# - Passwords are stored as a scrypt hash with a random salt, never as the password itself.
# - Tokens are long random strings. The tokens table only stores a SHA-256 hash of each one.

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from app.db import get_connection

DIETS = ["veg", "jain", "eggetarian", "nonveg"]
MIN_PASSWORD_LENGTH = 8
MAX_BUDGET = 1_000_000            # rupees; keeps numbers inside what the database column can hold
LOGIN_TOKEN_DAYS = 7
# Tokens from /api/eval/token stay valid until this date: well after judging ends on 31 January 2027.
EVAL_TOKEN_EXPIRES_AT = datetime(2027, 3, 1, tzinfo=timezone.utc)
WRONG_LOGIN = "Wrong email or password."   # the same message for both, so nobody learns which emails exist

# scrypt settings: how much work and memory one password check takes (about 0.1 seconds).
# The work is what makes guessing millions of passwords too slow.
SCRYPT_N = 2 ** 14
SCRYPT_R = 8
SCRYPT_P = 1


class AuthError(Exception):
    """A wrong login, or a missing, unknown or expired token. The web server answers 401."""


class ProfileError(Exception):
    """A value we can't accept (like an unknown diet). The web server answers 400."""


# ---------- Passwords ----------

def _scrypt(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32)


def hash_password(password):
    """Return "salt:hash" as text. The salt is random, so two people with the same password get different hashes."""
    salt = secrets.token_bytes(16)
    return salt.hex() + ":" + _scrypt(password, salt).hex()


def check_password(password, stored):
    """True if the password matches the stored "salt:hash"."""
    if not stored:
        hash_password(password)   # do the same work anyway, so the reply takes as long as a real check
        return False
    salt_hex, hash_hex = stored.split(":")
    attempt = _scrypt(password, bytes.fromhex(salt_hex)).hex()
    return hmac.compare_digest(attempt, hash_hex)   # compares in constant time, so timing reveals nothing


# ---------- Tokens ----------

def hash_token(token):
    """SHA-256 of the token. A fast hash is enough here: tokens are long and random, so they can't be guessed
    (passwords can be, which is why they get the slow scrypt hash)."""
    return hashlib.sha256(token.encode()).hexdigest()


def _create_token(connection, user_id, expires_at):
    """Make a new random token for this user, save only its hash, and return the token itself."""
    token = secrets.token_urlsafe(32)   # 43 random characters
    connection.execute(
        "INSERT INTO tokens (token_hash, user_id, expires_at) VALUES (%s, %s, %s)",
        (hash_token(token), user_id, expires_at),
    )
    return token


def user_from_token(token):
    """The user this token belongs to. Raises AuthError if it is missing, unknown or expired."""
    if not token:
        raise AuthError("Missing token. Send it as:  Authorization: Bearer <token>")
    with get_connection() as connection:
        user = connection.execute(
            """SELECT u.* FROM tokens t JOIN users u ON u.id = t.user_id
               WHERE t.token_hash = %s AND t.expires_at > now()""",
            (hash_token(token),),
        ).fetchone()
    if user is None:
        raise AuthError("Invalid or expired token. Log in again to get a new one.")
    return user


def logout(token):
    """Delete this token, so it stops working at once. The user's other tokens keep working."""
    with get_connection() as connection:
        connection.execute("DELETE FROM tokens WHERE token_hash = %s", (hash_token(token),))


# ---------- Profiles ----------

def _text_or_none(value):
    """Trimmed text, or None if it is empty."""
    if value is None:
        return None
    value = value.strip()
    return value or None


def clean_profile(profile):
    """Check a profile dictionary and return a tidy copy. Raises ProfileError for anything we can't accept."""
    diet = (profile.get("diet") or "").strip().lower()
    diet = diet.replace("-", "").replace("_", "").replace(" ", "")   # "Non-Veg" -> "nonveg"
    if diet not in DIETS:
        raise ProfileError(f"Diet must be one of: {', '.join(DIETS)}.")

    city = _text_or_none(profile.get("city"))
    if city is None:
        raise ProfileError("City is required.")

    budget = profile.get("default_budget")
    if budget is not None and (budget <= 0 or budget > MAX_BUDGET):
        raise ProfileError(f"The default budget must be from 1 to {MAX_BUDGET} rupees.")

    allergens = []
    for allergen in profile.get("allergens") or []:
        allergen = allergen.strip().lower()
        if allergen and allergen not in allergens:   # skip empty ones and repeats
            allergens.append(allergen)

    return {
        "name": _text_or_none(profile.get("name")),
        "address": _text_or_none(profile.get("address")),
        "city": city,
        "diet": diet,
        "allergens": allergens,
        "default_budget": budget,
    }


def public_profile(user):
    """The user's details that are safe to send back. Never the password hash."""
    return {
        "id": user["id"],
        "email": user["email"],
        "name": user["name"],
        "address": user["address"],
        "city": user["city"],
        "diet": user["diet"],
        "allergens": user["allergens"],
        "default_budget": user["default_budget"],
    }


def _insert_user(connection, email, password_hash, profile):
    """Save a new user. Returns None if the email is already taken."""
    values = dict(profile, email=email, password_hash=password_hash)   # a copy of profile, plus two keys
    return connection.execute(
        """INSERT INTO users (email, password_hash, name, address, city, diet, allergens, default_budget)
           VALUES (%(email)s, %(password_hash)s, %(name)s, %(address)s, %(city)s, %(diet)s,
                   %(allergens)s, %(default_budget)s)
           ON CONFLICT (email) DO NOTHING
           RETURNING *""",
        values,
    ).fetchone()


# ---------- Sign up, log in, eval token, profile ----------

def signup(email, password, profile):
    """Create an account and log it in. Returns (user, token)."""
    email = (email or "").strip().lower()
    if "@" not in email or len(email) > 254:
        raise ProfileError("Please give a valid email address.")
    if len(password or "") < MIN_PASSWORD_LENGTH:
        raise ProfileError(f"The password must be at least {MIN_PASSWORD_LENGTH} characters.")
    profile = clean_profile(profile)
    password_hash = hash_password(password)

    with get_connection() as connection:
        user = _insert_user(connection, email, password_hash, profile)
        if user is None:
            raise ProfileError("An account with this email already exists. Log in instead.")
        token = _create_token(connection, user["id"], datetime.now(timezone.utc) + timedelta(days=LOGIN_TOKEN_DAYS))
    return user, token


def login(email, password):
    """Check the email and password. Returns (user, token), or raises AuthError with one message for both mistakes."""
    email = (email or "").strip().lower()
    with get_connection() as connection:
        user = connection.execute("SELECT * FROM users WHERE email = %s", (email,)).fetchone()
        stored = user["password_hash"] if user else None
        if not check_password(password or "", stored):
            raise AuthError(WRONG_LOGIN)
        token = _create_token(connection, user["id"], datetime.now(timezone.utc) + timedelta(days=LOGIN_TOKEN_DAYS))
    return user, token


def create_eval_token(diet, allergens, city, budget):
    """For the judges' tests: a fresh user with this profile (no email or password), and a token for it."""
    profile = clean_profile({
        "name": "Eval user",
        "city": city,
        "diet": diet,
        "allergens": allergens,
        "default_budget": budget,
    })
    with get_connection() as connection:
        user = _insert_user(connection, None, None, profile)
        token = _create_token(connection, user["id"], EVAL_TOKEN_EXPIRES_AT)
    return token


def update_profile(user, profile):
    """Replace this user's profile. Returns the updated user."""
    profile = clean_profile(profile)
    values = dict(profile, id=user["id"])
    with get_connection() as connection:
        return connection.execute(
            """UPDATE users
               SET name = %(name)s, address = %(address)s, city = %(city)s, diet = %(diet)s,
                   allergens = %(allergens)s, default_budget = %(default_budget)s
               WHERE id = %(id)s
               RETURNING *""",
            values,
        ).fetchone()
