"""Copy contracts, document request counts and a scoring run to the hosted database.

Run with: python -m pipeline.publish              (shows what would change; writes nothing)
          python -m pipeline.publish --apply      (writes it to NEON_DATABASE_URL)
          python -m pipeline.publish --run 27     (a run other than the latest real one)

The deployed site reads the hosted database. This brings it up to date with the
local one without touching anything people did on the site: reviewer accounts,
sessions, reviews, replies and sign-in failures exist only there and are never
written.

- Contracts are matched by source series and award reference, not by id, so a
  copy made on another computer (other ids) still lines up. New contracts are
  added and changed ones updated. None is ever deleted: deleting a contract
  would delete its reviews (ON DELETE CASCADE).
- Document request counts (bid_notices) are added or updated.
- The scoring run is added as a new hosted run, with its scores and indicator
  explanations mapped to the hosted contract ids. If the hosted site's latest
  run already flags and ranks the same contracts with the same scores, nothing
  is added (use --force to add it anyway).
- The latest local load report is added, so the About page's data quality
  figures describe this load.

Everything is one transaction: the site sees all of it or none of it.
"""

import argparse
import json
import sys
from dataclasses import dataclass, field

from pipeline.db import connect

DEMO_SOURCE = "DEMO"
CONTRACT_KEY = ("source_series", "award_reference_no")
NOTICE_KEY = ("source_series", "bid_reference_no")
# Filled by the database: the id from its sequence, search_text is generated.
CONTRACT_SKIP = {"id", "search_text"}


@dataclass
class Plan:
    """What a publish would change (or changed, with apply=True)."""

    source_run: int
    contracts_local: int = 0
    contracts_new: int = 0
    contracts_changed: int = 0
    contracts_only_hosted: int = 0
    notices_new: int = 0
    notices_changed: int = 0
    run_added: int | None = None
    run_skipped_reason: str | None = None
    scores: int = 0
    indicators: int = 0
    load_report_added: bool = False
    notes: list[str] = field(default_factory=list)


def _columns(connection, table: str, skip: set[str] = frozenset()) -> list[str]:
    rows = connection.execute(
        "SELECT column_name FROM information_schema.columns"
        " WHERE table_schema = 'public' AND table_name = %s AND is_generated = 'NEVER'"
        " ORDER BY ordinal_position",
        [table],
    ).fetchall()
    return [name for (name,) in rows if name not in skip]


def _differs(left: str, right: str, columns: list[str]) -> str:
    """SQL that is true when any of `columns` differs between two aliased rows."""
    left_row = ", ".join(f"{left}.{c}" for c in columns)
    right_row = ", ".join(f"{right}.{c}" for c in columns)
    return f"({left_row}) IS DISTINCT FROM ({right_row})"


def _copy(source, target, select_sql: str, params: list, table: str, columns: list[str]) -> None:
    """Stream rows from a query on `source` into a table on `target` with COPY."""
    names = ", ".join(columns)
    with source.cursor() as read, target.cursor() as write:
        with (
            read.copy(f"COPY ({select_sql}) TO STDOUT", params) as out,
            write.copy(f"COPY {table} ({names}) FROM STDIN") as into,
        ):
            for block in out:
                into.write(block)


def _latest_real_run(source) -> int:
    row = source.execute(
        "SELECT max(id) FROM scoring_runs WHERE NOT is_demo AND model_name = 'Isolation Forest'"
    ).fetchone()
    if row[0] is None:
        raise SystemExit("The local database has no real scoring run to publish.")
    return row[0]


def publish(source, target, run_id: int | None = None, *, apply: bool = False, force: bool = False):
    """Bring `target` (hosted) up to date with `source` (local). Writes only with apply=True."""
    demo = source.execute(
        "SELECT count(*) FROM contracts WHERE source_file = %s", [DEMO_SOURCE]
    ).fetchone()[0]
    if demo:
        raise SystemExit(
            f"The local database holds {demo} demonstration contracts. Remove them first"
            " (python -m pipeline.demo --clear); the hosted site shows real data only."
        )
    run_id = run_id or _latest_real_run(source)
    run = source.execute(
        "SELECT model_name, parameters, random_seed, flag_threshold, base_value, is_demo, notes,"
        " created_at FROM scoring_runs WHERE id = %s",
        [run_id],
    ).fetchone()
    if run is None:
        raise SystemExit(f"There is no scoring run {run_id} in the local database.")
    if run[5]:
        raise SystemExit(f"Run {run_id} is a demonstration run; the hosted site shows real data.")

    plan = Plan(source_run=run_id)
    contract_columns = _columns(source, "contracts", CONTRACT_SKIP)
    notice_columns = _columns(source, "bid_notices")
    with target.transaction():
        target.execute("CREATE TEMP TABLE pub_contracts (LIKE contracts) ON COMMIT DROP")
        target.execute("ALTER TABLE pub_contracts DROP COLUMN search_text")
        target.execute("CREATE TEMP TABLE pub_notices (LIKE bid_notices) ON COMMIT DROP")
        target.execute(
            "CREATE TEMP TABLE pub_scores (contract_id bigint, risk_score double precision,"
            " score_rank integer, is_flagged boolean) ON COMMIT DROP"
        )
        target.execute(
            "CREATE TEMP TABLE pub_indicators (contract_id bigint, indicator text,"
            " value double precision, contribution double precision, context jsonb) ON COMMIT DROP"
        )
        # The local id travels too, to map scores onto hosted ids.
        _copy(
            source,
            target,
            f"SELECT id, {', '.join(contract_columns)} FROM contracts",
            [],
            "pub_contracts",
            ["id", *contract_columns],
        )
        _copy(
            source,
            target,
            f"SELECT {', '.join(notice_columns)} FROM bid_notices",
            [],
            "pub_notices",
            notice_columns,
        )
        _copy(
            source,
            target,
            "SELECT contract_id, risk_score, score_rank, is_flagged FROM contract_scores"
            " WHERE run_id = %s",
            [run_id],
            "pub_scores",
            ["contract_id", "risk_score", "score_rank", "is_flagged"],
        )
        _copy(
            source,
            target,
            "SELECT contract_id, indicator, value, contribution, context FROM contract_indicators"
            " WHERE run_id = %s",
            [run_id],
            "pub_indicators",
            ["contract_id", "indicator", "value", "contribution", "context"],
        )

        compared = [c for c in contract_columns if c not in CONTRACT_KEY]
        same_key = " AND ".join(f"c.{k} = p.{k}" for k in CONTRACT_KEY)
        differs = _differs("c", "p", compared)
        (
            plan.contracts_local,
            plan.contracts_new,
            plan.contracts_changed,
        ) = target.execute(
            f"SELECT count(*), count(*) FILTER (WHERE c.id IS NULL),"
            f" count(*) FILTER (WHERE c.id IS NOT NULL AND {differs})"
            f" FROM pub_contracts p LEFT JOIN contracts c ON {same_key}"
        ).fetchone()
        plan.contracts_only_hosted = target.execute(
            f"SELECT count(*) FROM contracts c WHERE NOT EXISTS"
            f" (SELECT 1 FROM pub_contracts p WHERE {same_key})"
        ).fetchone()[0]

        notice_key = " AND ".join(f"n.{k} = p.{k}" for k in NOTICE_KEY)
        notice_compared = [c for c in notice_columns if c not in NOTICE_KEY]
        notice_differs = _differs("n", "p", notice_compared)
        plan.notices_new, plan.notices_changed = target.execute(
            f"SELECT count(*) FILTER (WHERE n.source_series IS NULL),"
            f" count(*) FILTER (WHERE n.source_series IS NOT NULL AND {notice_differs})"
            f" FROM pub_notices p LEFT JOIN bid_notices n ON {notice_key}"
        ).fetchone()

        # Contracts: add new ones, update changed ones, delete none.
        names = ", ".join(contract_columns)
        updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in compared)
        target.execute(
            f"INSERT INTO contracts ({names}) SELECT {names} FROM pub_contracts"
            f" ON CONFLICT ({', '.join(CONTRACT_KEY)}) DO UPDATE SET {updates}"
            f" WHERE {_differs('contracts', 'EXCLUDED', compared)}"
        )
        notice_names = ", ".join(notice_columns)
        notice_updates = ", ".join(f"{c} = EXCLUDED.{c}" for c in notice_compared)
        target.execute(
            f"INSERT INTO bid_notices ({notice_names}) SELECT {notice_names} FROM pub_notices"
            f" ON CONFLICT ({', '.join(NOTICE_KEY)}) DO UPDATE SET {notice_updates}"
            f" WHERE {_differs('bid_notices', 'EXCLUDED', notice_compared)}"
        )
        target.execute(
            f"CREATE TEMP TABLE pub_ids ON COMMIT DROP AS"
            f" SELECT p.id AS local_id, c.id AS hosted_id"
            f" FROM pub_contracts p JOIN contracts c ON {same_key}"
        )

        # Is the hosted site's latest run already this one, contract for contract?
        latest = target.execute(
            "SELECT max(id) FROM scoring_runs WHERE NOT is_demo AND model_name = %s", [run[0]]
        ).fetchone()[0]
        if latest is not None and not force:
            different = target.execute(
                "SELECT count(*) FROM pub_scores p JOIN pub_ids m ON m.local_id = p.contract_id"
                " FULL JOIN (SELECT * FROM contract_scores WHERE run_id = %s) h"
                "   ON h.contract_id = m.hosted_id"
                " WHERE h.contract_id IS NULL OR m.hosted_id IS NULL"
                "    OR h.is_flagged IS DISTINCT FROM p.is_flagged"
                "    OR h.score_rank IS DISTINCT FROM p.score_rank"
                "    OR abs(h.risk_score - p.risk_score) > 1e-9",
                [latest],
            ).fetchone()[0]
            if different == 0:
                plan.run_skipped_reason = (
                    f"hosted run {latest} already has the same scores, ranks and flags"
                )

        if plan.run_skipped_reason is None:
            parameters = dict(run[1] or {})
            parameters["published_from"] = {"run": run_id, "scored_at": run[7].isoformat()}
            plan.run_added = target.execute(
                "INSERT INTO scoring_runs (model_name, parameters, random_seed, flag_threshold,"
                " base_value, is_demo, notes, created_at)"
                " VALUES (%s, %s::jsonb, %s, %s, %s, FALSE, %s, %s) RETURNING id",
                [run[0], json.dumps(parameters), run[2], run[3], run[4], run[6], run[7]],
            ).fetchone()[0]
            plan.scores = target.execute(
                "INSERT INTO contract_scores (run_id, contract_id, risk_score, score_rank,"
                " is_flagged) SELECT %s, m.hosted_id, p.risk_score, p.score_rank, p.is_flagged"
                " FROM pub_scores p JOIN pub_ids m ON m.local_id = p.contract_id",
                [plan.run_added],
            ).rowcount
            plan.indicators = target.execute(
                "INSERT INTO contract_indicators (run_id, contract_id, indicator, value,"
                " contribution, context) SELECT %s, m.hosted_id, p.indicator, p.value,"
                " p.contribution, p.context"
                " FROM pub_indicators p JOIN pub_ids m ON m.local_id = p.contract_id",
                [plan.run_added],
            ).rowcount

        report = source.execute(
            "SELECT created_at, source_files, intake FROM load_reports WHERE NOT is_demo"
            " ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if (
            report
            and not target.execute(
                "SELECT 1 FROM load_reports WHERE created_at = %s", [report[0]]
            ).fetchone()
        ):
            target.execute(
                "INSERT INTO load_reports (created_at, is_demo, source_files, intake)"
                " VALUES (%s, FALSE, %s::jsonb, %s::jsonb)",
                [report[0], json.dumps(report[1]), json.dumps(report[2])],
            )
            plan.load_report_added = True

        if plan.contracts_only_hosted:
            plan.notes.append(
                f"{plan.contracts_only_hosted} hosted contracts are not in the local database."
                " They were kept: deleting a contract deletes its reviews."
            )
        if not apply:
            # Undo everything; the counts above are the preview.
            raise _DryRun(plan)
    return plan


class _DryRun(Exception):
    def __init__(self, plan: Plan):
        self.plan = plan


def preview(source, target, run_id: int | None = None, *, force: bool = False) -> Plan:
    """What publish would change, with nothing written."""
    try:
        publish(source, target, run_id, apply=False, force=force)
    except _DryRun as done:
        return done.plan
    raise AssertionError("a preview must roll back")


def describe(plan: Plan, applied: bool) -> str:
    verb = "" if applied else " (would be)"
    lines = [
        f"Contracts{verb}: {plan.contracts_new:,} added, {plan.contracts_changed:,} updated,"
        f" of {plan.contracts_local:,} local",
        f"Document request counts{verb}: {plan.notices_new:,} added,"
        f" {plan.notices_changed:,} updated",
    ]
    if plan.run_skipped_reason:
        lines.append(f"Scoring run {plan.source_run}: not added, {plan.run_skipped_reason}")
    else:
        hosted = f" as hosted run {plan.run_added}" if applied else ""
        lines.append(
            f"Scoring run {plan.source_run}{verb} added{hosted}: {plan.scores:,} scores,"
            f" {plan.indicators:,} indicator explanations"
        )
    lines.append(
        f"Load report{verb} added: {'yes' if plan.load_report_added else 'no, already there'}"
    )
    lines.extend(plan.notes)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="write to the hosted database")
    parser.add_argument("--run", type=int, help="local scoring run to publish (default: latest)")
    parser.add_argument(
        "--force", action="store_true", help="add the run even if the hosted one is the same"
    )
    args = parser.parse_args(argv)
    with connect() as source, connect(hosted=True) as target:
        if args.apply:
            plan = publish(source, target, args.run, apply=True, force=args.force)
            target.commit()
        else:
            plan = preview(source, target, args.run, force=args.force)
    print(describe(plan, applied=args.apply))
    if not args.apply:
        print("\nNothing was written. Run again with --apply to publish.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
