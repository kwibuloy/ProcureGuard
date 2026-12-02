"""Create or update the API's own database role, with only the rights it needs.

Run with: python -m pipeline.api_role                      (local Docker database)
          python -m pipeline.api_role --hosted             (Neon, via NEON_DATABASE_URL)
          python -m pipeline.api_role --hosted --set-password

The grants are in db/roles/api_role.sql. --set-password generates a new random
password, sets it, and prints the address to put in the Vercel project's
API_DATABASE_URL. It is printed once, in your terminal only; nothing stores it.
"""

import argparse
import os
import secrets
import sys
from urllib.parse import quote, urlsplit, urlunsplit

from pipeline import config
from pipeline.db import connect

ROLE = "procureguard_api"
SQL_FILE = config.ROOT / "db" / "roles" / "api_role.sql"


def role_exists(connection) -> bool:
    return (
        connection.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [ROLE]).fetchone()
        is not None
    )


def apply_grants(connection) -> None:
    """Create the role if needed and set its rights, in one transaction."""
    with connection.transaction():
        connection.execute(SQL_FILE.read_text(encoding="utf-8"))


def set_password(connection) -> str:
    password = secrets.token_urlsafe(32)
    # ALTER ROLE takes no bind parameters; the password is URL-safe base64, so
    # it holds no quote. quote_literal is applied by the server all the same.
    with connection.transaction():
        literal = connection.execute("SELECT quote_literal(%s)", [password]).fetchone()[0]
        connection.execute(f"ALTER ROLE {ROLE} WITH PASSWORD {literal}")
    return password


def pooled_url(direct_url: str, password: str) -> str:
    """The pooled (PgBouncer) address for the API role, from Neon's direct address.

    Neon's pooled host is the endpoint name with "-pooler" added:
    ep-name-123.c-2.region.aws.neon.tech -> ep-name-123-pooler.c-2.region.aws.neon.tech
    """
    parts = urlsplit(direct_url)
    host = parts.hostname or ""
    endpoint, _, rest = host.partition(".")
    if not endpoint.endswith("-pooler"):
        endpoint += "-pooler"
    port = f":{parts.port}" if parts.port else ""
    netloc = f"{ROLE}:{quote(password, safe='')}@{endpoint}.{rest}{port}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--hosted", action="store_true", help="use NEON_DATABASE_URL")
    parser.add_argument(
        "--set-password",
        action="store_true",
        help="generate a new password and print the API_DATABASE_URL for Vercel",
    )
    args = parser.parse_args(argv)
    target = "the hosted database" if args.hosted else "the local database"
    with connect(hosted=args.hosted) as connection:
        apply_grants(connection)
        print(f"Role {ROLE} and its rights are up to date in {target}.")
        if not args.set_password:
            return 0
        password = set_password(connection)
    if not args.hosted:
        print(f"New password for {ROLE} (local): {password}")
        return 0
    print(
        "\nAdd this in the Vercel project as API_DATABASE_URL (Production, Sensitive),"
        " then redeploy. Leave DATABASE_URL as it is."
    )
    print("It is shown only now; running --set-password again replaces it.\n")
    print(pooled_url(os.environ["NEON_DATABASE_URL"], password))
    return 0


if __name__ == "__main__":
    sys.exit(main())
