"""One small dataset through every layer: clean, load, score, API (Objective 6).

Checks that each layer reads what the previous one wrote. It uses its own
database on the local PostgreSQL server and removes it afterwards, so the
working database is never touched. Skipped when PostgreSQL or Node is not
available, unless E2E_REQUIRED is set (CI sets it), in which case it fails.

Run with: python -m pytest tests/e2e
"""

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

import psycopg
import pytest
from psycopg import sql

from ml.data import load_contracts
from ml.indicators import compute, model_features
from ml.models import MODELS
from ml.score import score_contracts, store
from ml.settings import Settings
from pipeline import config
from pipeline.api_role import ROLE, apply_grants, set_password
from pipeline.db import connect
from pipeline.load import clean_files
from pipeline.load import store as store_contracts
from pipeline.migrate import migrate

DATABASE = "procureguard_e2e"
API_PORT = 3987
API = f"http://127.0.0.1:{API_PORT}/api"
HEADER = (
    "Procuring Entity (PE),Region,PE Organization Type (Grouped),Bid Reference No.,Notice Title,"
    "Classification,Procurement Mode,Approved Budget of the Contract,Published Date,Closing Date,"
    "Award Reference No.,Award Title,Award Date,Contract Amount,Award Notice Status,"
    "Awardee Organization Name"
)
# The one contract built to be unusual on every indicator.
PLANTED_AWARD = "9000"


def _unavailable(reason: str):
    """Skip locally; fail in CI, where a skipped end-to-end run would hide a broken setup."""
    if os.environ.get("E2E_REQUIRED"):
        pytest.fail(reason)
    pytest.skip(reason)


def _rows() -> list[str]:
    """Sixty ordinary contracts across four entities, one planted outlier, and noise."""
    rows = []
    for number in range(60):
        entity = f"Entity {number % 4}"
        budget = 2_000_000 + number * 10_000
        rows.append(
            f"{entity},Region {number % 2},LGU,{1000 + number},Road {number},Civil Works,"
            f"Public Bidding,{budget}.00,05/02/2024,26/02/2024,{5000 + number},Road {number},"
            f"10/03/2024,{budget * (0.96 + (number % 5) * 0.005):.2f},Posted,Builder {number % 9}"
        )
    # Entity 9 gives all six of its contracts to one awardee; the last is the outlier.
    for number in range(5):
        rows.append(
            f"Entity 9,Region 0,LGU,{2000 + number},Bridge {number},Civil Works,Public Bidding,"
            f"3000000.00,05/02/2024,26/02/2024,{6000 + number},Bridge {number},10/03/2024,"
            f"2910000.00,Posted,Sole Builder Corp."
        )
    rows.append(
        f"Entity 9,Region 0,LGU,2999,Bridge 9,Civil Works,Public Bidding,3000000.00,05/02/2024,"
        f"26/02/2024,{PLANTED_AWARD},Bridge 9,10/03/2024,1500000.00,Posted,SOLE BUILDER CORPORATION"
    )
    # Rows the pipeline must leave out.
    rows.append(
        "Entity 0,Region 0,LGU,3000,Paper,Goods,Public Bidding,1000.00,05/02/2024,26/02/2024,"
        "7000,Paper,10/03/2024,900.00,Posted,Supplier"
    )
    rows.append(
        "Entity 0,Region 0,LGU,3001,Unawarded road,Civil Works,Public Bidding,1000000.00,"
        "05/02/2024,26/02/2024,NULL,NULL,NULL,NULL,NULL,NULL"
    )
    return rows


def _get(path: str):
    with urllib.request.urlopen(f"{API}{path}", timeout=10) as response:
        return json.loads(response.read())


def _post(path: str, body: dict, cookie: str = "") -> tuple[int, dict, str]:
    """POST JSON as the dashboard does; returns status, body and any session cookie set."""
    request = urllib.request.Request(
        f"{API}{path}",
        data=json.dumps(body).encode(),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-ProcureGuard-Request": "1",
            **({"Cookie": cookie} if cookie else {}),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            status, raw, headers = response.status, response.read(), response.headers
    except urllib.error.HTTPError as error:
        status, raw, headers = error.code, error.read(), error.headers
    set_cookie = (headers.get("Set-Cookie") or "").split(";")[0]
    return status, json.loads(raw or b"{}"), set_cookie


REVIEWER_PASSWORD = "e2e test password, not a real one"


def _scrypt_hash(password: str) -> str:
    """A hash in the API's stored format (api/src/reviews/passwords.ts)."""
    salt = os.urandom(16)
    key = hashlib.scrypt(
        password.encode(), salt=salt, n=32_768, r=8, p=3, maxmem=64 * 1024 * 1024, dklen=64
    )
    encode = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b"=").decode()  # noqa: E731
    return f"scrypt$32768$8$3${encode(salt)}${encode(key)}"


@pytest.fixture(scope="module")
def database():
    """A fresh, migrated database that exists only for this test run."""
    try:
        admin = connect()
    except (psycopg.OperationalError, KeyError) as error:
        _unavailable(f"PostgreSQL is not available: {error}")
    admin.autocommit = True
    name = sql.Identifier(DATABASE)
    admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
    admin.execute(sql.SQL("CREATE DATABASE {}").format(name))

    previous = os.environ.get("POSTGRES_DB")
    os.environ["POSTGRES_DB"] = DATABASE
    connection = connect()
    migrate(connection)
    connection.commit()
    try:
        yield connection
    finally:
        connection.close()
        if previous is None:
            os.environ.pop("POSTGRES_DB", None)
        else:
            os.environ["POSTGRES_DB"] = previous
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
        admin.close()


@pytest.fixture(scope="module")
def scored(database, tmp_path_factory):
    """Clean and load the fixture file, add document request counts, score the contracts."""
    path = tmp_path_factory.mktemp("raw") / "legacy_2024_Q1.csv"
    path.write_text("\n".join([HEADER, *_rows()]) + "\n", encoding="utf-8-sig")

    contracts, stats = clean_files([path])
    store_contracts(database, contracts, stats, [path.name])
    for contract in contracts:
        requests = 1 if contract.award_reference_no == PLANTED_AWARD else 4
        database.execute(
            "INSERT INTO bid_notices (source_series, bid_reference_no, fetch_status,"
            " document_request_count) VALUES ('legacy', %s, 'ok', %s)",
            [contract.bid_reference_no, requests],
        )

    settings = Settings(isolation_forest_trees=50, min_comparable_contracts=10)
    frame = load_contracts(database)
    indicators = compute(frame, settings)
    features = model_features(indicators)
    runs = {}
    for key in MODELS:
        result = score_contracts(features, key, settings)
        runs[key] = store(database, frame, indicators, result, settings)
    database.commit()
    assert list(runs) == ["isolation-forest"]
    return {"stats": stats, "runs": runs, "contracts": len(contracts)}


@pytest.fixture(scope="module")
def api_password(database, scored):
    """The API's own role (db/roles/api_role.sql) with a fresh test password, and a reviewer."""
    apply_grants(database)
    password = set_password(database)
    database.execute(
        "INSERT INTO reviewers (username, display_name, password_hash) VALUES (%s, %s, %s)",
        ["e2e", "E2E Reviewer", _scrypt_hash(REVIEWER_PASSWORD)],
    )
    database.commit()
    return password


@pytest.fixture(scope="module")
def api(scored, api_password):
    """The real Express API, connected as its own least-privilege role, as deployed."""
    if shutil.which("npx") is None or not (config.ROOT / "api" / "node_modules").exists():
        _unavailable("Node dependencies for api/ are not installed")
    environment = {
        **os.environ,
        "POSTGRES_DB": DATABASE,
        "POSTGRES_USER": ROLE,
        "POSTGRES_PASSWORD": api_password,
        "API_PORT": str(API_PORT),
    }
    process = subprocess.Popen(
        "npx tsx src/server.ts",
        cwd=config.ROOT / "api",
        env=environment,
        shell=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(60):
            try:
                _get("/health")
                break
            except OSError:
                time.sleep(0.5)
        else:
            pytest.fail("The API did not start within 30 seconds")
        yield
    finally:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=False
            )
        else:
            process.terminate()
        process.wait(timeout=10)


def test_pipeline_keeps_only_awarded_civil_works_contracts(scored):
    stats = scored["stats"]

    assert scored["contracts"] == 66
    assert stats["not_civil_works"] == 1
    assert stats["not_awarded"] == 1


def test_names_written_two_ways_are_one_awardee(database, scored):
    awardees = database.execute(
        "SELECT count(DISTINCT awardee), count(DISTINCT awardee_raw) FROM contracts"
        " WHERE procuring_entity = 'ENTITY 9'"
    ).fetchone()

    assert awardees == (1, 2)


def test_api_serves_what_the_engine_stored(database, scored, api):
    for run_id in scored["runs"].values():
        overview = _get(f"/overview?run={run_id}")
        stored = database.execute(
            "SELECT count(*), count(*) FILTER (WHERE is_flagged) FROM contract_scores"
            " WHERE run_id = %s",
            [run_id],
        ).fetchone()

        assert overview["totals"]["contracts"] == stored[0] == 66
        assert overview["totals"]["flagged"] == stored[1]
        assert sum(band["count"] for band in overview["histogram"]) == 66


def test_the_planted_contract_ranks_first(scored, api):
    for run_id in scored["runs"].values():
        top = _get(f"/contracts?run={run_id}&flagged=true&pageSize=1")["items"][0]

        assert top["awardReference"] == PLANTED_AWARD
        assert top["rank"] == 1
        assert top["flagged"] is True


def test_the_explanation_adds_up_and_states_the_figures(scored, api):
    run_id = scored["runs"]["isolation-forest"]
    listed = _get(f"/contracts?run={run_id}&flagged=true&pageSize=1")["items"][0]
    detail = _get(f"/contracts/{listed['id']}?run={run_id}")
    base = _get(f"/overview?run={run_id}")["run"]["baseValue"]
    by_name = {item["indicator"]: item for item in detail["indicators"]}

    total = base + sum(item["contribution"] for item in detail["indicators"])
    assert total == pytest.approx(detail["score"], abs=1e-9)
    assert detail["documentRequests"] == 1
    assert by_name["single_requester"]["context"]["document_requests"] == 1
    assert by_name["repeated_winner"]["context"] == {"wins": 6, "entity_awards": 6}
    assert by_name["price_deviation"]["context"]["amount_to_budget_ratio"] == pytest.approx(0.5)
    assert "otherRuns" not in detail


def test_profile_and_quality_endpoints_agree_with_the_data(scored, api):
    forest = scored["runs"]["isolation-forest"]

    profile = _get(f"/profile?kind=entity&name=ENTITY%209&run={forest}")
    assert profile["contracts"] == 6
    assert profile["top"][0]["contracts"] == 6

    quality = _get("/data-quality")
    assert quality["contracts"] == 66
    assert quality["documentRequests"] == {"wanted": 66, "collected": 66}
    assert quality["load"]["intake"]["rows_read"] == 68


def test_reviewer_sign_in_and_writes_work_with_the_api_role(database, scored, api):
    contract_id = database.execute("SELECT min(id) FROM contracts").fetchone()[0]
    run_id = scored["runs"]["isolation-forest"]

    status, _, cookie = _post("/auth/login", {"username": "e2e", "password": "wrong password!"})
    assert status == 401 and not cookie
    failures = database.execute("SELECT count(*) FROM login_failures").fetchone()[0]
    counted = database.execute(
        "SELECT failed_logins FROM reviewers WHERE username = 'e2e'"
    ).fetchone()[0]
    assert (failures, counted) == (1, 1)

    status, body, cookie = _post("/auth/login", {"username": "e2e", "password": REVIEWER_PASSWORD})
    assert status == 200, body
    assert cookie.startswith("pg_review=")

    status, body, _ = _post(
        "/reviews",
        {"contractId": contract_id, "status": "explained", "note": "Checked.", "runId": run_id},
        cookie,
    )
    assert status == 201, body
    status, body, _ = _post(
        "/responses",
        {
            "contractId": contract_id,
            "organization": "Entity 0",
            "summary": "Sent the records.",
            "receivedOn": "2024-04-01",
        },
        cookie,
    )
    assert status == 201, body
    assert _get(f"/reviews/{contract_id}")["reviews"][0]["status"] == "explained"

    status, _, _ = _post("/auth/logout", {}, cookie)
    assert status == 200
    assert database.execute("SELECT count(*) FROM reviewer_sessions").fetchone()[0] == 0


def test_the_api_role_cannot_change_data_or_schema(database, api_password):
    with psycopg.connect(
        host=os.environ.get("POSTGRES_HOST", "127.0.0.1"),
        port=os.environ.get("POSTGRES_PORT", "5432"),
        dbname=DATABASE,
        user=ROLE,
        password=api_password,
        autocommit=True,
    ) as role:
        assert role.execute("SHOW statement_timeout").fetchone()[0] == "15s"
        for statement in [
            "UPDATE contracts SET contract_amount = 0",
            "DELETE FROM contract_scores",
            "UPDATE contract_reviews SET note = 'x'",
            "DELETE FROM contract_reviews",
            "INSERT INTO reviewers (username, display_name, password_hash) VALUES ('x1', 'x', 'x')",
            "UPDATE reviewers SET disabled = FALSE",
            "SELECT * FROM schema_migrations",
            "CREATE TABLE intruder (id int)",
            "DROP TABLE contracts",
        ]:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                role.execute(statement)
