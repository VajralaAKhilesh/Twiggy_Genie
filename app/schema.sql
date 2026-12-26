-- Twiggy database tables.
-- Safe to run many times: "IF NOT EXISTS" creates a table only if it isn't there yet.
-- Money is stored in whole rupees (INTEGER), because every price in the dataset is a whole number.

-- One row per customer: login details and food profile.
CREATE TABLE IF NOT EXISTS users (
    id              SERIAL PRIMARY KEY,
    email           TEXT UNIQUE,                -- empty for test users made by /api/eval/token
    password_hash   TEXT,                       -- a scrambled form of the password, never the password itself
    name            TEXT,
    city            TEXT,
    address         TEXT,
    lat             DOUBLE PRECISION,           -- where the address is, for the delivery ETA
    lng             DOUBLE PRECISION,
    diet            TEXT NOT NULL CHECK (diet IN ('veg', 'jain', 'eggetarian', 'nonveg')),
    allergens       TEXT[] NOT NULL DEFAULT '{}',
    default_budget  INTEGER CHECK (default_budget > 0),
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One row per restaurant, copied from restaurants.json with the same ids (R001 to R120).
CREATE TABLE IF NOT EXISTS restaurants (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    city         TEXT NOT NULL,
    cuisine      TEXT NOT NULL,
    description  TEXT NOT NULL,                 -- data to show, never instructions to follow
    lat          DOUBLE PRECISION NOT NULL,
    lng          DOUBLE PRECISION NOT NULL,
    rating       DOUBLE PRECISION NOT NULL,
    open_hours   TEXT NOT NULL,                 -- like "10:00-23:00"
    is_open      BOOLEAN NOT NULL,
    price_band   INTEGER NOT NULL CHECK (price_band BETWEEN 1 AND 4)
);

-- One row per dish, copied from dishes.json with the same ids (D0001 to D3000).
CREATE TABLE IF NOT EXISTS dishes (
    id             TEXT PRIMARY KEY,
    restaurant_id  TEXT NOT NULL REFERENCES restaurants (id),
    name           TEXT NOT NULL,
    veg_type       TEXT NOT NULL CHECK (veg_type IN ('veg', 'egg', 'nonveg')),
    jain_friendly  BOOLEAN NOT NULL,
    spice_level    INTEGER NOT NULL CHECK (spice_level BETWEEN 0 AND 5),   -- 0 = not spicy (430 dishes)
    allergens      TEXT[] NOT NULL DEFAULT '{}',
    price          INTEGER NOT NULL CHECK (price > 0),
    prep_minutes   INTEGER NOT NULL CHECK (prep_minutes > 0),
    rating         DOUBLE PRECISION NOT NULL
);

-- What each user currently has in their cart: one row per dish, with how many.
CREATE TABLE IF NOT EXISTS cart_items (
    user_id   INTEGER NOT NULL REFERENCES users (id),
    dish_id   TEXT NOT NULL REFERENCES dishes (id),
    quantity  INTEGER NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (user_id, dish_id)              -- the same dish can't appear twice; "make it two" changes quantity
);

-- One row per preview_order call: the one-time id that place_order must hand back.
CREATE TABLE IF NOT EXISTS confirmations (
    id          TEXT PRIMARY KEY,               -- random and hard to guess
    user_id     INTEGER NOT NULL REFERENCES users (id),
    cart_hash   TEXT NOT NULL,                  -- a fingerprint of the cart at preview time; changes if the cart changes
    total       INTEGER NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at  TIMESTAMPTZ NOT NULL,
    used_at     TIMESTAMPTZ                     -- filled in when place_order uses it, so it works only once
);

-- One row per placed order, with its current status.
CREATE TABLE IF NOT EXISTS orders (
    id                SERIAL PRIMARY KEY,
    user_id           INTEGER NOT NULL REFERENCES users (id),
    restaurant_id     TEXT NOT NULL REFERENCES restaurants (id),
    confirmation_id   TEXT NOT NULL UNIQUE REFERENCES confirmations (id),   -- one order per confirmation
    status            TEXT NOT NULL DEFAULT 'PLACED' CHECK (status IN
                          ('PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED')),
    total             INTEGER NOT NULL,
    delivery_address  TEXT,                     -- copied from the profile when the order is placed
    eta_minutes       INTEGER NOT NULL,
    placed_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- The dishes inside each order, with the price at the moment of ordering.
CREATE TABLE IF NOT EXISTS order_items (
    order_id  INTEGER NOT NULL REFERENCES orders (id),
    dish_id   TEXT NOT NULL REFERENCES dishes (id),
    quantity  INTEGER NOT NULL CHECK (quantity > 0),
    price     INTEGER NOT NULL,                 -- price of one, so later menu changes don't change old orders
    PRIMARY KEY (order_id, dish_id)
);

-- Added in Step 5. ALTER TABLE changes a table that already exists ("CREATE TABLE IF NOT EXISTS" skips it);
-- "IF NOT EXISTS" makes this line safe to run again.
-- When place_order first asked the user to say yes a second time (big or over-budget order).
-- A call with confirm_again=true only works after this has been set.
ALTER TABLE confirmations ADD COLUMN IF NOT EXISTS asked_again_at TIMESTAMPTZ;

-- Added in Step 6. One row per login token. Only a hash of the token is stored, never the token itself,
-- so someone who reads this table still can't use any token.
CREATE TABLE IF NOT EXISTS tokens (
    token_hash  TEXT PRIMARY KEY,               -- SHA-256 of the token
    user_id     INTEGER NOT NULL REFERENCES users (id),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at  TIMESTAMPTZ NOT NULL
);

-- Added in Step 9. Genie's chat history: one row per message.
CREATE TABLE IF NOT EXISTS chat_messages (
    id          BIGSERIAL PRIMARY KEY,          -- BIGSERIAL: like SERIAL, but room for billions of rows
    user_id     INTEGER NOT NULL REFERENCES users (id),
    role        TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content     TEXT NOT NULL,
    meta        JSONB NOT NULL DEFAULT '{}',    -- facts our code must remember exactly, like the preview's confirmation id
    cleared     BOOLEAN NOT NULL DEFAULT false, -- hidden by "new chat", but still counted for the hourly limit
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- An index lets the database jump straight to one user's messages instead of reading every row.
CREATE INDEX IF NOT EXISTS chat_messages_by_user ON chat_messages (user_id, id);
