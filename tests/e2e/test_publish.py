"""pipeline.publish against two throwaway databases on the local PostgreSQL server.

"local" stands in for the working database, "hosted" for Neon. The hosted one
starts as an older copy with other contract ids, a contract the local one no
longer has, and a reviewer's review: publishing must add and update data
without touching the review.

Run with: python -m pytest tests/e2e/test_publish.py
"""

import json
import os

import psycopg
import pytest
from psycopg import sql

from pipeline.db import connect
from pipeline.migrate import migrate
from pipeline.publish import preview, publish

LOCAL, HOSTED = "procureguard_pub_local", "procureguard_pub_hosted"


def _unavailable(reason: str):
    if os.environ.get("E2E_REQUIRED"):
        pytest.fail(reason)
    pytest.skip(reason)


def _contract(db, ref: str, amount: float, contract_id: int | None = None, source="file.csv"):
    columns = (
        "source_series, award_reference_no, bid_reference_no, title, procuring_entity,"
        " procuring_entity_raw, awardee, awardee_raw, contract_amount, source_file, loaded_at"
    )
    values = ["legacy", ref, f"B{ref}", f"Road {ref}", "ENTITY", "Entity", "BUILDER", "Builder"]
    if contract_id is None:
        return db.execute(
            f"INSERT INTO contracts ({columns}) VALUES ({', '.join(['%s'] * 11)}) RETURNING id",
            [*values, amount, source, "2026-10-13T00:00:00Z"],
        ).fetchone()[0]
    return db.execute(
        f"INSERT INTO contracts (id, {columns}) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)"
        " RETURNING id",
        [contract_id, *values, amount, source, "2026-10-13T00:00:00Z"],
    ).fetchone()[0]


def _run(db, ids_scores: dict[int, float], created: str) -> int:
    run = db.execute(
        "INSERT INTO scoring_runs (model_name, parameters, flag_threshold, base_value, created_at)"
        " VALUES ('Isolation Forest', %s::jsonb, 0.5, 0.1, %s) RETURNING id",
        [json.dumps({"settings": {"flag_share": 0.05}}), created],
    ).fetchone()[0]
    ranked = sorted(ids_scores.items(), key=lambda item: -item[1])
    for rank, (contract_id, score) in enumerate(ranked, start=1):
        db.execute(
            "INSERT INTO contract_scores VALUES (%s, %s, %s, %s, %s)",
            [run, contract_id, score, rank, score >= 0.5],
        )
        db.execute(
            "INSERT INTO contract_indicators (run_id, contract_id, indicator, value, contribution,"
            " context) VALUES (%s, %s, 'price_deviation', %s, %s, %s::jsonb)",
            [run, contract_id, score, score - 0.1, json.dumps({"ref": contract_id})],
        )
    return run


@pytest.fixture
def databases():
    try:
        admin = connect(autocommit=True)
    except (psycopg.OperationalError, KeyError) as error:
        _unavailable(f"PostgreSQL is not available: {error}")
    previous = os.environ.get("POSTGRES_DB")
    opened = []
    try:
        for name in (LOCAL, HOSTED):
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
            os.environ["POSTGRES_DB"] = name
            connection = connect()
            migrate(connection)
            connection.commit()
            opened.append(connection)
        yield opened
    finally:
        for connection in opened:
            connection.close()
        if previous is None:
            os.environ.pop("POSTGRES_DB", None)
        else:
            os.environ["POSTGRES_DB"] = previous
        for name in (LOCAL, HOSTED):
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )
        admin.close()


@pytest.fixture
def seeded(databases):
    local, hosted = databases
    # Local: three contracts; 2 has a new amount; 3 is new. Run scored on them.
    ids = {ref: _contract(local, ref, amount) for ref, amount in [("1", 100), ("2", 250), ("3", 9)]}
    local.execute(
        "INSERT INTO bid_notices (source_series, bid_reference_no, fetch_status,"
        " document_request_count) VALUES ('legacy', 'B1', 'ok', 3), ('legacy', 'B3', 'ok', 1)"
    )
    local.execute(
        "INSERT INTO load_reports (created_at, source_files, intake)"
        " VALUES ('2026-12-01T00:00:00Z', '[\"file.csv\"]', '{\"contracts\": 3}')"
    )
    local_run = _run(local, {ids["1"]: 0.2, ids["2"]: 0.4, ids["3"]: 0.9}, "2026-12-01T01:00:00Z")
    local.commit()

    # Hosted: an older copy with other ids, one contract local no longer has, a review on it
    # and one on contract 1, and an older run.
    old = {
        ref: _contract(hosted, ref, amount, 500 + n)
        for n, (ref, amount) in enumerate([("1", 100), ("2", 200), ("gone", 50)])
    }
    hosted.execute(
        "INSERT INTO bid_notices (source_series, bid_reference_no, fetch_status,"
        " document_request_count) VALUES ('legacy', 'B1', 'ok', 2)"
    )
    hosted_run = _run(hosted, {old["1"]: 0.3, old["2"]: 0.6, old["gone"]: 0.1}, "2026-11-01")
    reviewer = hosted.execute(
        "INSERT INTO reviewers (username, display_name, password_hash)"
        " VALUES ('ana', 'Ana', 'x') RETURNING id"
    ).fetchone()[0]
    for contract in (old["1"], old["gone"]):
        hosted.execute(
            "INSERT INTO contract_reviews (contract_id, status, note, reviewer_id, run_id)"
            " VALUES (%s, 'explained', 'Checked the notice.', %s, %s)",
            [contract, reviewer, hosted_run],
        )
    hosted.commit()
    return {"local": local, "hosted": hosted, "local_run": local_run, "old": old}


def _counts(db):
    return {
        table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        for table in [
            "contracts",
            "bid_notices",
            "scoring_runs",
            "contract_scores",
            "contract_indicators",
            "contract_reviews",
            "reviewers",
            "load_reports",
        ]
    }


def test_preview_reports_the_changes_and_writes_nothing(seeded):
    hosted = seeded["hosted"]
    before = _counts(hosted)

    plan = preview(seeded["local"], hosted)

    assert (plan.contracts_new, plan.contracts_changed, plan.contracts_only_hosted) == (1, 1, 1)
    assert (plan.notices_new, plan.notices_changed) == (1, 1)
    assert plan.scores == 3 and plan.indicators == 3
    assert plan.load_report_added
    assert _counts(hosted) == before


def test_publish_adds_and_updates_and_keeps_every_review(seeded):
    local, hosted, old = seeded["local"], seeded["hosted"], seeded["old"]

    plan = publish(local, hosted, apply=True)
    hosted.commit()

    # Contract 1 and 2 keep their hosted ids; 2 is updated; 3 is added; "gone" stays.
    rows = dict(hosted.execute("SELECT award_reference_no, id FROM contracts").fetchall())
    assert rows["1"] == old["1"] and rows["2"] == old["2"] and rows["gone"] == old["gone"]
    amount = hosted.execute(
        "SELECT contract_amount FROM contracts WHERE award_reference_no = '2'"
    ).fetchone()[0]
    assert amount == 250
    # The reviews, including the one on the contract local no longer has, are untouched.
    reviews = hosted.execute("SELECT contract_id, note FROM contract_reviews ORDER BY 1").fetchall()
    assert reviews == [(old["1"], "Checked the notice."), (old["gone"], "Checked the notice.")]
    # The new run carries the local scores on the hosted ids.
    scores = dict(
        hosted.execute(
            "SELECT c.award_reference_no, s.risk_score FROM contract_scores s"
            " JOIN contracts c ON c.id = s.contract_id WHERE s.run_id = %s",
            [plan.run_added],
        ).fetchall()
    )
    assert scores == {"1": 0.2, "2": 0.4, "3": 0.9}
    explained = hosted.execute(
        "SELECT count(*) FROM contract_indicators WHERE run_id = %s", [plan.run_added]
    ).fetchone()[0]
    assert explained == 3
    published = hosted.execute(
        "SELECT parameters -> 'published_from' ->> 'run' FROM scoring_runs WHERE id = %s",
        [plan.run_added],
    ).fetchone()[0]
    assert published == str(seeded["local_run"])
    counts = hosted.execute(
        "SELECT document_request_count FROM bid_notices ORDER BY bid_reference_no"
    ).fetchall()
    assert counts == [(3,), (1,)]


def test_publishing_the_same_run_again_adds_nothing(seeded):
    local, hosted = seeded["local"], seeded["hosted"]
    publish(local, hosted, apply=True)
    hosted.commit()
    before = _counts(hosted)

    again = publish(local, hosted, apply=True)
    hosted.commit()

    assert again.run_added is None and "already has the same scores" in again.run_skipped_reason
    assert (again.contracts_new, again.contracts_changed, again.notices_changed) == (0, 0, 0)
    assert _counts(hosted) == before


def test_demonstration_data_is_never_published(seeded):
    local = seeded["local"]
    _contract(local, "demo-1", 1, source="DEMO")
    local.commit()

    with pytest.raises(SystemExit, match="demonstration contracts"):
        preview(local, seeded["hosted"])
