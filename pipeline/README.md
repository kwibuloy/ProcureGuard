# pipeline

Data ingestion and preprocessing (Objective 1). Read `docs/data-source.md` first: it records what the PhilGEPS portal actually provides.

## Setup

From the repo root:

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

## Decisions

- **Years:** 2024 only, set in `config.py` (`YEARS`). It is the only recent year PhilGEPS publishes in full.
- **Scope:** `Classification = Civil Works`.
- **Document request scrape:** awarded civil works notices procured through Public Bidding only (`SCRAPE_PROCUREMENT_MODE`). A notice that was never awarded is skipped, because only awarded contracts are scored. For the 2024 files that is 80,422 notice pages, two to three days at one page every two seconds.

## Commands

Run from the repo root with the virtual environment's Python.

| Step | Command |
|---|---|
| Apply database migrations | `python -m pipeline.migrate` |
| Apply them to the hosted (Neon) database | `python -m pipeline.migrate --hosted` (needs `NEON_DATABASE_URL` in `.env`) |
| Copy contracts, document request counts and the latest run to the hosted database | `python -m pipeline.publish` shows what would change; add `--apply` to write it (see `api/README.md`, Deploy) |
| Download the quarterly CSV files into `data/raw/` | `python -m pipeline.download` |
| Count what the files contain, before cleaning | `python -m pipeline.inventory` |
| Clean, standardize, collapse to contracts and load PostgreSQL | `python -m pipeline.load` |
| Report data quality from the database | `python -m pipeline.quality` |
| Collect document request counts from notice pages | `python -m pipeline.notices` |
| Every step at once when a new quarter is out: migrate, download, load, notices, score | `python -m pipeline.refresh` (`--no-scrape` to skip notices) |
| Load the committed counts instead of scraping | `python -m pipeline.notices --import data/notices/bid_notices_2024.csv` |
| Load demonstration contracts for the dashboard | `python -m pipeline.demo` |

Order for real data: `migrate`, `download`, `load`, `notices`, then score (`ml/README.md`).

`download` never overwrites a file already in `data/raw/`, resumes an interrupted download, and records each file's size and SHA-256 in `data/raw/manifest.json`. About 1.4 GB for 2024. Google Drive throttles these downloads to a few KB/s after a short burst; the downloader then stops and keeps its `.part` file, so run it again later to continue.

`notices` fetches 100 notices per run by default, two seconds apart, and stores each result in `bid_notices`. Stored notices are skipped, so it can be stopped and restarted. `--all` fetches every remaining notice; `--refs` fetches named references. It stops by itself if the site fails repeatedly.

**Splitting the scrape between two people.** Each person needs the same `data/raw/` downloads (check `manifest.json`). Each runs one half, at the usual pace, never more than one copy each:

```
.venv\Scripts\python -m pipeline.notices --all --part 1 --of 2     (first person)
.venv\Scripts\python -m pipeline.notices --all --part 2 --of 2     (second person)
```

A notice's half depends only on its reference number: for 2024 that is 40,200 and 40,222 notices. Results stay in each person's own database, so share them as files. `--export data/notices/part1.csv` writes every stored notice (reference, status and counts only, no names), which can be committed. `--import data/notices/part2.csv` adds a partner's export and keeps any notice already stored. Import both halves into the database that will be scored.

`load` keeps awarded civil works contracts only, one per award. Every row left out is counted by reason, and the counts are stored in `load_reports` for the dashboard's data quality page. Missing or unreadable values stay missing. It refuses to run while demonstration contracts are in the database.

`demo` writes generated contracts. Nothing in it describes a real organization. Score them with `python -m ml.score`. Run `python -m pipeline.demo --clear` before loading real data.

## What cleaning does

- **One contract per award.** A published row is a line item; contract fields repeat on each of an award's rows, so the first is kept and the rest counted.
- **Study period.** PhilGEPS groups its files by when the notice was published. A notice published in late 2024 can carry an award dated 2025; it is in scope. The period is set by which files are downloaded (`YEARS`).
- **Names.** Case, punctuation and common short forms (Corp., Inc., Const., &) are standardized so one organization is counted once. The published spelling is kept beside it.
- **Lots.** One notice can be awarded in several lots that share one approved budget. Each lot is its own contract; `ml/` sums them when comparing price to budget.
- **Line items.** `line_items` records the `Line Item No` values each award covers (legacy series; the 2.0 files have no line number). In 2024, 96 notices have more than one award notice for the same line item, always to the same awardee; `ml/` uses this to avoid adding them up. `load` fills `line_items` in for contracts stored before the column existed.

## Tests

```
.venv\Scripts\python -m pytest pipeline
```
