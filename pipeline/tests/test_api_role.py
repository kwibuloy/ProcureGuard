from urllib.parse import unquote, urlsplit

from pipeline.api_role import ROLE, SQL_FILE, pooled_url

DIRECT = (
    "postgresql://neondb_owner:owner-secret@ep-quiet-sky-123456.c-2.ap-southeast-1.aws.neon.tech"
    "/neondb?sslmode=require&channel_binding=require"
)


def test_pooled_url_uses_the_api_role_and_neons_pooler():
    url = urlsplit(pooled_url(DIRECT, "a/b+c="))

    assert url.username == ROLE
    assert unquote(url.password) == "a/b+c="
    assert url.hostname == "ep-quiet-sky-123456-pooler.c-2.ap-southeast-1.aws.neon.tech"
    assert url.path == "/neondb"
    assert url.query == "sslmode=require&channel_binding=require"
    assert "owner-secret" not in pooled_url(DIRECT, "x")


def test_pooled_url_does_not_add_pooler_twice():
    pooled = DIRECT.replace("-123456.", "-123456-pooler.")

    assert urlsplit(pooled_url(pooled, "x")).hostname.count("-pooler") == 1


def test_the_role_gets_no_rights_to_change_scores_or_create_accounts():
    grants = SQL_FILE.read_text(encoding="utf-8")

    assert "CREATE ROLE procureguard_api LOGIN;" in grants
    assert "SUPERUSER" not in grants and "CREATEROLE" not in grants
    for line in grants.splitlines():
        if line.startswith("GRANT") and "INSERT" in line:
            assert "reviewers " not in line.split(" ON ")[1]
            assert "contracts" not in line and "contract_scores" not in line
