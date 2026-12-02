# ProcureGuard

A capstone prototype: a decision-support system that flags, ranks and explains statistically unusual public infrastructure procurement contracts in the Philippines, using PhilGEPS open data and unsupervised anomaly detection.

This file points to where things are. It is not documentation; keep it under 200 lines. Put detail in the layer READMEs or `docs/`.

## Source of truth

There is no approved manuscript file in the repository. The paper is kept in the team's Word files outside it; ask the user for the current version when you need its exact wording. When code and paper disagree, raise it with the user; do not quietly follow either one.

Where to look in the paper (sections of the Software Engineering paper):

| Need | Section |
|---|---|
| What the system is, the three layers | 1.2 |
| Problems and hypotheses (H1, H2) | 1.3, 1.4 |
| Objectives 1-7 | 1.5.2 |
| Who the users are | 1.6 |
| Scope and limitations | 1.7 |
| PCC red-flag patterns, GPPB procedural rules | Chapter 2, local literature |
| Indicators, model, SHAP, robustness | 3.7 to 3.10 |
| Testing and validation, NFR-01 and NFR-02 | 3.12, 3.13 |

The Algorithms and Complexity paper is for a separate course. It reuses ProcureGuard to discuss Isolation Forest, ECOD and exact Shapley values, and does not need to match the Software Engineering paper section by section.

`docs/data-source.md` records what the PhilGEPS portal actually provides: file locations, which quarters are public, columns, data quirks, and the document request count. Read it before touching `pipeline/`.

Two findings there differ from the original paper, and the adviser has agreed to both: the data has no bidder count (so the document request count is used as a proxy), and the 2023 and 2025 files are not publicly downloadable (so the study uses 2024 only).

## Rules that apply everywhere

1. **Never accuse.** A flag means "statistically unusual, warrants human review". It is not proof of corruption, fraud or bid rigging. This applies to UI copy, API fields, column names, comments, logs, commit messages and anything you tell the user. Suppliers and officials in the data are real.
2. **Unsupervised only.** No labeled cases of wrongdoing exist. No supervised classifiers, and no accuracy, precision or recall claims.
3. **Four indicators only:** single-bidder win, repeated-winner concentration, price deviation from comparable contracts, and grouped small-value awards (contract splitting, added by the team in November 2026). More would change the study's scope; ask first. PhilGEPS publishes no bidder count, so the single-bidder indicator uses a proxy: the notice's document request count (see `docs/data-source.md`). Always label it as a proxy for competition, never as "number of bidders".
4. **Infrastructure and civil works only.** No goods, consulting or common-use supplies.
5. **Structured fields only.** No OCR, text extraction or NLP on attachments.
6. **Raw data is read-only.** `data/raw/` stays exactly as downloaded.
7. **Every score is explainable.** A risk score is always shown with the indicators and SHAP contributions behind it.

## Stack

| Layer | Folder | Tools |
|---|---|---|
| Ingestion and preprocessing | `pipeline/` | Python, pandas |
| Indicators, model, SHAP | `ml/` | Python, scikit-learn, shap |
| API | `api/` | Node.js, Express, TypeScript, `pg` |
| Dashboard | `dashboard/` | React, TypeScript, Vite |
| Schema | `db/migrations/` | Numbered plain `.sql` files |
| Database | `docker-compose.yml` | PostgreSQL in Docker |

Local addresses: database `127.0.0.1:5432`, API `127.0.0.1:3001`, dashboard `localhost:5173`. Schema: `db/migrations/001_initial_schema.sql`.

- Python: one `.venv` and `requirements.txt` at the repo root, shared by `pipeline/` and `ml/`. Ruff formats and lints; pytest tests in `pipeline/tests/` and `ml/tests/`.
- TypeScript: each of `api/` and `dashboard/` has its own `package.json`. ESLint and Prettier; Vitest, with `npm test` set to `vitest run`.
- The layers talk only through PostgreSQL: `pipeline/` writes contracts, `ml/` reads them and writes scores, `api/` reads both. The API never computes scores.

## Layout

```
pipeline/       download, clean, load, notices, quality, demo data, publish to Neon, API role
ml/             indicators, Isolation Forest, SHAP
api/            Express API
dashboard/      React UI
db/migrations/  schema, forward-only
data/raw/       PhilGEPS downloads (gitignored, protected)
data/processed/ derived files (gitignored)
docs/           manuscript and project documents
tests/e2e/      one dataset through every layer
.github/        CI: ruff, pytest, eslint, typecheck, vitest, e2e on PostgreSQL
.claude/        agents, skills, hooks
```

All four layers are built. The database holds the real 2024 contracts (90,204) and document request counts for all 80,422 public bidding notices (`data/notices/bid_notices_2024.csv`), scored with four indicators. The deployed API runs in Vercel's `sin1` region, next to the Neon database. Each layer's `README.md` holds its setup and run commands; the skills read those. `tests/e2e/` runs one small dataset through every layer.

## Open decisions

Not settled. Ask the user; do not pick one.

- **Study defaults in `ml/settings.py`** (comparable contracts, budget bands, share flagged, smallest entity for repeated winner). Claude chose them as defaults and listed the reasons in `ml/README.md`; the team has not confirmed them.

When one is decided, move it out of this list into the relevant README. Decided: Isolation Forest is the only model whose scores are stored and shown; the clustering model was removed in November 2026, and contract splitting was added as a fourth indicator (`ml/README.md`). ECOD (`ml/compare_models.py`) is fitted only as a comparison check of how much the flags depend on the algorithm; its scores are never stored. Decisions already made for the pipeline (2024 only, scrape Public Bidding civil works only) are in `pipeline/README.md`.

## Sub-agents

In `.claude/agents/`. Each owns one part of the repo.

| Agent | Owns |
|---|---|
| `pipeline-engineer` | `pipeline/`, `db/migrations/` |
| `ml-engineer` | `ml/` |
| `dashboard-developer` | `api/`, `dashboard/`, UI design |
| `reviewer` | Review, security checks, wording checks, tests. Edits test files only. |

## Skills

In `.claude/skills/`.

| Command | Does |
|---|---|
| `/ingest` | Download, clean, load, then report data quality. User-invoked only. |
| `/score` | Indicators, model, SHAP, write scores. User-invoked only. |
| `/validate-flags` | Check top flagged contracts against PCC patterns (Objective 7). Read-only. |
| `/run-app` | Start database, API and dashboard, and confirm they respond. |

## Hooks

Configured in `.claude/settings.json`, scripts in `.claude/hooks/`. They need Node.js on the PATH.

| Script | When | Effect |
|---|---|---|
| `protect-files.mjs` | Before an edit | Blocks `.env` files (not `.env.example`) and `data/raw/`. |
| `guard-commands.mjs` | Before a shell command | Asks for confirmation on `DROP`, `TRUNCATE`, `DELETE` without `WHERE`, and removal of Docker volumes. Blocks shell writes to `.env` and `data/raw/`. |
| `format-lint.mjs` | After an edit | Ruff on Python, Prettier and ESLint on TypeScript. |
| `run-tests.mjs` | When Claude stops | Runs pytest or `npm test` for the layers edited in the session. |

The format and test hooks do nothing for a layer until its tools are installed (`.venv` with ruff and pytest; `node_modules` with prettier, eslint and a `test` script).

## Working here

- Windows is the development platform; the team shares this setup through git. Personal settings go in `.claude/settings.local.json`, which is gitignored.
- Secrets go in `.env`, never in code or git. Change `.env.example` when a variable is added.
- Schema changes are a new numbered file in `db/migrations/`. Never edit a committed migration.
- Report results as measured. If a check was skipped or a test fails, say so.
