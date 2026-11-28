"""Database connection for the Python layers, configured from the repo's .env file."""

import os

import psycopg
from dotenv import load_dotenv

from pipeline import config


def connect(*, autocommit: bool = False, hosted: bool = False) -> psycopg.Connection:
    """Open a connection.

    Without autocommit, everything a `with connect()` block writes is one
    transaction, committed only when the block ends. A long run that saves as it
    goes needs autocommit=True, so each `connection.transaction()` commits.

    hosted=True connects to the deployed site's database through
    NEON_DATABASE_URL (its unpooled address) instead of the local one.
    """
    load_dotenv(config.ROOT / ".env")
    if hosted:
        url = os.environ.get("NEON_DATABASE_URL")
        if not url:
            raise RuntimeError("Set NEON_DATABASE_URL in .env to reach the hosted database.")
        return psycopg.connect(url, autocommit=autocommit)
    return psycopg.connect(
        host=os.environ.get("POSTGRES_HOST", "127.0.0.1"),
        port=os.environ.get("POSTGRES_PORT", "5432"),
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        dbname=os.environ["POSTGRES_DB"],
        autocommit=autocommit,
    )
