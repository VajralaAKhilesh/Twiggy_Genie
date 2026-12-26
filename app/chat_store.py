# Step 9: Genie's chat history, saved in the chat_messages table.
# Genie reads the latest messages at the start of every turn, so "make it two" knows what "it" is.
#
# Each assistant message can also carry `meta`: facts our code must remember exactly, not just in words,
# like the ids of the dishes Genie showed or the confirmation id of the preview it showed.
# psycopg turns a JSONB column into a Python dictionary when reading, and Jsonb(...) does the opposite.

from psycopg.types.json import Jsonb

from app.db import get_connection

MAX_MESSAGES_PER_HOUR = 30   # per user: each message can use several free LLM requests


def save_message(user_id, role, content, meta=None):
    """Store one message. role is "user" or "assistant"."""
    with get_connection() as connection:
        connection.execute(
            "INSERT INTO chat_messages (user_id, role, content, meta) VALUES (%s, %s, %s, %s)",
            (user_id, role, content, Jsonb(meta or {})),
        )


def recent_messages(user_id, count):
    """The user's last `count` messages since their last "new chat", oldest first."""
    with get_connection() as connection:
        rows = connection.execute(
            """SELECT role, content, meta FROM chat_messages
               WHERE user_id = %s AND NOT cleared
               ORDER BY id DESC LIMIT %s""",
            (user_id, count),
        ).fetchall()
    return list(reversed(rows))   # the query gets the newest first; Genie wants them in the order they were said


def messages_in_last_hour(user_id):
    """How many messages this user sent in the last hour. Cleared ones count too, so "new chat" can't skip the limit."""
    with get_connection() as connection:
        row = connection.execute(
            """SELECT COUNT(*) AS total FROM chat_messages
               WHERE user_id = %s AND role = 'user' AND created_at > now() - interval '1 hour'""",
            (user_id,),
        ).fetchone()
    return row["total"]


def clear_chat(user_id):
    """Start a new chat: hide all earlier messages from Genie."""
    with get_connection() as connection:
        connection.execute("UPDATE chat_messages SET cleared = true WHERE user_id = %s AND NOT cleared", (user_id,))
