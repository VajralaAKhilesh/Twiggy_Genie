# Connections to the Postgres database named by DATABASE_URL in .env.
# Every part of the app that needs the database uses:  with get_connection() as connection:
#
# A connection pool keeps a few connections open and lends them out. Opening a new connection
# to Neon takes about 0.7 seconds; borrowing an open one from the pool is almost instant.

import atexit
import logging
import os

from dotenv import load_dotenv
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout

load_dotenv()  # copies the values from .env into os.environ

# The pool's own warnings can name the database's host (like "error connecting in 'pool-1': failed to
# resolve host ..."), and on Render they would land in the logs. Show only its errors; it logs none of
# its own, and our RuntimeError below still explains a failed connection without naming the host.
logging.getLogger("psycopg.pool").setLevel(logging.ERROR)

CONNECT_SECONDS = 10   # give up if the database doesn't answer within this time
_pool = None           # created the first time get_connection() is called


def _open_pool():
    """Create the pool and wait until it has one working connection."""
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is missing. Add it to the .env file.")
    pool = ConnectionPool(
        url,
        min_size=1,                              # always keep at least one connection ready
        max_size=10,                             # never open more than 10 at the same time
        kwargs={"row_factory": dict_row, "connect_timeout": CONNECT_SECONDS},  # each row is a dictionary
        check=ConnectionPool.check_connection,   # test a connection before lending it, in case Neon closed it
        open=False,
    )
    try:
        pool.open(wait=True, timeout=CONNECT_SECONDS)
    except PoolTimeout:
        # The error text never contains the URL. The pool may also print the database's own
        # reason (like "password authentication failed"), which doesn't contain the password.
        pool.close()
        raise RuntimeError(f"Could not connect to the database within {CONNECT_SECONDS} seconds. "
                           "Check DATABASE_URL in .env and your internet connection.") from None
    atexit.register(pool.close)   # close the connections cleanly when the program ends
    return pool


def get_connection():
    """Borrow a connection from the pool. At the end of the `with` block, the work is saved
    (or undone if there was an error) and the connection goes back to the pool."""
    global _pool   # "global" lets this function change the _pool variable defined above
    if _pool is None:
        _pool = _open_pool()
    return _pool.connection(timeout=CONNECT_SECONDS)
