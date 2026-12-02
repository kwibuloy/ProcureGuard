# api

Read-only Express API between PostgreSQL and the dashboard (Objective 5). It never computes or changes a score; `ml/` stores scores and this layer serves them.

## Run

PostgreSQL must be up (`docker compose up -d` from the repo root) and `.env` must exist at the repo root.

```
cd api
npm install
npm run dev
```

Listens on `http://127.0.0.1:3001` (`API_PORT` in `.env` changes the port). It accepts connections from this machine only.

## Endpoints

Each takes an optional `run` (a scoring run id) and otherwise serves the latest run.

| Endpoint                                        | Returns                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| ----------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET /api/health`                               | `{ "status": "ok" }` when the database answers; 503 with `{ "status": "unavailable" }` when it does not                                                                                                                                                                                                                                                                                                                                                                                  |
| `GET /api/runs`                                 | Stored scoring runs, newest first                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| `GET /api/overview`                             | Run details, totals, score histogram, main-reason counts, filter options                                                                                                                                                                                                                                                                                                                                                                                                                 |
| `GET /api/contracts`                            | A page of contracts, each with the figures behind its indicators. Query: `q`, `region`, `province`, `city` (names joined with `\|`), `entityType`, `entity`, `awardee`, `reason`, `scoreFrom`, `scoreTo`, `flagged=true`, `new=true` (flagged in this run, not in the previous one), `awardFrom`, `awardTo` (YYYY-MM-DD), `group=true` (one row per bid notice), `sort` (`rank`, `amount`, `recent`), `page`, `pageSize` (max 100; a page starting past row 100,000 is refused with 400) |
| `GET /api/contracts.csv`                        | Contracts matching the same filters, as a CSV download, at most 12,000 (see below). The first line is a note naming the run and saying a flag is not evidence of wrongdoing                                                                                                                                                                                                                                                                                                              |
| `GET /api/contracts/:id`                        | One contract with its score, indicators, contributions and document request count                                                                                                                                                                                                                                                                                                                                                                                                        |
| `GET /api/contracts/:id/price-peers`            | Where the contract's award-to-budget share sits among the contracts its price was compared with: 1-point bars from 80% to 100%, the median, and how many were lower                                                                                                                                                                                                                                                                                                                      |
| `GET /api/profile`                              | Totals, counterparties and contracts by award month for one procuring entity or awardee. Query: `kind` (`entity` or `awardee`), `name`                                                                                                                                                                                                                                                                                                                                                   |
| `GET /api/places`                               | Contracts, flagged contracts and flagged value per region, province and city as PhilGEPS names them (where the procuring entity is based), for the map                                                                                                                                                                                                                                                                                                                                   |
| `GET /api/data-quality`                         | The latest load report, field completeness, impossible values and document request coverage                                                                                                                                                                                                                                                                                                                                                                                              |
| `GET /api/suggest`                              | Up to four contracts, procuring entities, awardees and places matching what is typed so far (two characters or more), for the search box. Query: `q`. Counts against the search rate limit                                                                                                                                                                                                                                                                                               |
| `GET /api/run-compare`                          | The top contracts of one scoring run with their rank in another, and how many contracts both, only the earlier, or only the later run flag. Query: `from`, `to`, `limit` (at most 100)                                                                                                                                                                                                                                                                                                   |
| `GET /api/feed.xml`                             | RSS feed of up to 50 contracts flagged in the latest run but not the previous one. Query: `region`. Links use `SITE_URL`                                                                                                                                                                                                                                                                                                                                                                 |
| `GET /api/review-status`                        | Latest review status of up to 200 contracts. Query: `ids` (comma-separated). Never cached                                                                                                                                                                                                                                                                                                                                                                                                |
| `GET /api/reviews/:contractId`                  | Review history and verified replies for one contract, newest first. Never cached                                                                                                                                                                                                                                                                                                                                                                                                         |
| `GET /api/auth/me`                              | The signed-in reviewer, or 401                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| `POST /api/auth/login`, `POST /api/auth/logout` | Reviewer sign-in and sign-out (see Reviews)                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| `POST /api/reviews`                             | Signed-in reviewers: a status (`not_reviewed`, `explained`, `needs_follow_up`) and a note for a contract                                                                                                                                                                                                                                                                                                                                                                                 |
| `POST /api/responses`                           | Signed-in reviewers: a reply from the entity or supplier, after checking it came from them                                                                                                                                                                                                                                                                                                                                                                                               |

## Search

`q` is split into words; every word must match somewhere in the title, procuring entity, awardee, award or bid reference, city or province (`contracts.search_text`, migration 005). A word that appears nowhere in the data falls back to close spellings through the `pg_trgm` trigram index ("imuz" finds Imus); the response lists those words in `closeMatches`. Typo matching is not used for words that do match exactly, because it adds noise ("imus" would also find "various improvement"). When the flagged list is empty, `screenedMatches` says how many screened contracts match.

## Query speed

Measured with `EXPLAIN ANALYZE` on run 24 (90,204 contracts, 16 runs stored), local Docker PostgreSQL 17, page 1 of 25 rows, median of three, after migration 006 (a covering index for each contract's main reason): flagged list 368 ms, grouped flagged list 421 ms, search "imus road" 142 ms, typo search "imuz" 300 ms, main-reason filter 449 ms. Without that index the same queries took 566, 586, 378, 533 and 619 ms. "All screened" (every contract, no filter) stays at about 1 s (1,015 ms ungrouped, 1,034 ms grouped): that time is the window functions sorting all 90,204 wide rows, which spills to disk at PostgreSQL's default `work_mem`, and an index cannot remove it. Narrowing the inner query to ids before joining the other columns would; not done yet.

### NFR-02: ranked list within 3 seconds for 95% of requests

```
npm run time:list -- [base URL, default http://127.0.0.1:3001] [requests, default 100]
```

`src/tools/time-ranked-list.ts` sends the list requests the review queue makes (25 rows a page: flagged contracts by rank, later pages, the amount and recent sorts, main-reason and score filters, a search, and the all-screened list), one at a time and spaced under the list rate limit, and times each until the whole body is read. It exits with code 1 when fewer than 95% finish within 3 seconds or any request fails.

Measured on 26 November 2026, local API against local Docker PostgreSQL, scoring run 27 (90,204 contracts): 100 requests, 0 failed, median 505 ms, 95th percentile 1,140 ms, slowest 1,642 ms, 100 of 100 within 3 seconds. NFR-02 is met locally. For the deployed site (Vercel `sin1` and Neon), see Deploy below.

## Checks

```
npm test          # Vitest, uses a fake database
npm run lint
npm run typecheck
```

Request values only ever reach SQL as parameters. Sort order, the main-reason filter and the profile kind are chosen from fixed lists; a value outside the list is ignored. The CSV export prefixes any cell that starts with `=`, `+`, `-` or `@`, so published names cannot run as spreadsheet formulas.

The end-to-end test in `tests/e2e/` starts this API against a real test database.

## Limits, caching and headers

**CSV export size.** Vercel refuses a function response over 4.5 MB. Measured on scoring run 24 (90,204 contracts of 2024): an export row is 236.5 bytes on average (median 233, 99th percentile 306, largest 532), and a full export of every screened contract is 21.3 MB. The 14,318 largest rows together fit in 4,000,000 bytes, so an export holds at most `EXPORT_ROW_LIMIT` = 12,000 rows, in the list's order, and stops early if it would pass `EXPORT_MAX_BYTES` = 4,000,000 bytes. The flagged list (4,511 contracts) always exports in full. A cut-short export is named `procureguard-run-<id>-first-<n>.csv` and carries `X-Export-Truncated: true` and `X-Export-Rows`; `GET /api/contracts` returns `exportLimit`, and the dashboard says above the list when an export would leave contracts out.

**Rate limits** (per client address, per minute, kept in memory per function instance, so on Vercel the real ceiling is this times the warm instances): any endpoint 300, `GET /api/contracts` 120, a request with search words (`q`) 60 more strictly, the CSV export 10. Over the limit the answer is 429 with `Retry-After` and `RateLimit-*` headers. Behind Vercel the client address is the first `x-forwarded-for` entry, which Vercel sets; locally that header is ignored, so it cannot be used to dodge the limit. For a hard limit across instances use a Vercel Firewall rule.

**Caching.** A response for a run named in the URL (`?run=24`) describes a stored run, which `ml/` never changes: `Cache-Control: public, max-age=600, s-maxage=86400, stale-while-revalidate=86400`. Without `run`, or for an unknown run (which falls back to the latest), the response follows "the latest run" and is kept 30 seconds. Every run response has an ETag built from the URL, the run and a data version (the newest scoring run, contract load and document request fetch), so a browser revalidating a current copy gets 304 before any list query runs. The CDN can keep a copy for up to a day after contracts or document request counts are reloaded; a redeploy clears it. Errors and `/api/health` are `no-store`.

**Security headers** on every response: `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cross-Origin-Resource-Policy` and `Cross-Origin-Opener-Policy: same-origin`, a closed `Permissions-Policy`, and on Vercel `Strict-Transport-Security`. These cover `/api/*` only. The dashboard's pages get their own policy from the `headers` rule in the root `vercel.json` (scripts, styles, fonts and requests from the site itself only; no framing); `npm run preview` in `dashboard/` sends the same headers so the built site can be checked locally.

**Database pool** (`src/db.ts`): on Vercel at most 5 connections per instance, idle ones closed after 10 s; locally 10 and 30 s. Connecting gives up after 5 s. Each query is cancelled by PostgreSQL after 15 s (`statement_timeout`), with a client-side 20 s backstop. Through Neon's pooled address (host name with `-pooler`, PgBouncer) `statement_timeout` cannot be sent when connecting, so set it on the role once: `ALTER ROLE <role> SET statement_timeout = '15s';`. Set on the hosted database's `neondb_owner` role on 2 December 2026; a 16 s query there is now cancelled by the server.

## Deploy (Vercel)

`vercel.json` at the repo root deploys this API and the dashboard as one Vercel project: `/api/*` goes to this service, everything else to the dashboard. The service runs `src/server.ts`, which exports the app; it only opens a port when `VERCEL` is not set.

Vercel cannot reach the Docker database. Set `DATABASE_URL` in the Vercel project settings to a hosted PostgreSQL that holds the same schema and data; when it is set, it replaces the `POSTGRES_*` variables.

**The deployment as it stands** (checked 2 December 2026):

- Vercel project `procureguard`, Node 24.x, functions in `sin1` (Singapore). The database is Neon in `ap-southeast-1` (Singapore), so the two are in the same region. Neon runs PostgreSQL 18; local Docker and CI run 17.
- The variables come from Vercel's Neon integration. Its `DATABASE_URL` is Neon's pooled address (PgBouncer); `DATABASE_URL_UNPOOLED` is the direct one. The API uses `DATABASE_URL`.
- **The API's own role.** `db/roles/api_role.sql` defines `procureguard_api`: it reads contracts, scores, reviews and accounts; records sign-in failures and sessions; and appends reviews and replies. It cannot change contracts or scores, edit or delete reviews, create reviewer accounts, or change the schema, and the server stops any one of its queries after 15 s. The end-to-end test runs the API as this role. It is created with SQL on purpose: on Neon, roles made in the console join `neon_superuser`, which can read and change everything. `python -m pipeline.migrate` re-applies its grants after each new migration, so a new table is never left unreadable. Until the steps below are done, the deployed API still connects as `neondb_owner`, the database owner.

  To switch the deployed API to it (once; again only to change the password):

  1. From the repo root: `.venv\Scripts\python -m pipeline.api_role --hosted --set-password`. It creates the role on Neon, sets its rights, generates a password and prints the pooled address once. Nothing stores the password.
  2. In the Vercel project settings, Environment Variables, add a new variable `API_DATABASE_URL` for Production (mark it Sensitive) with that address. Leave `DATABASE_URL` alone: the Neon integration manages it and Vercel will not let you edit it. The API uses `API_DATABASE_URL` when it is set (`src/db.ts`).
  3. Redeploy (Deployments, the latest one, Redeploy), then check `https://procureguard-bcd.vercel.app/api/health` and a reviewer sign-in.

  To undo, delete `API_DATABASE_URL` in Vercel and redeploy; the API goes back to the integration's `DATABASE_URL`.

- `statement_timeout` is 15 s on the role (set 2 December 2026, see Database pool above), so the server cancels a runaway query. `pipeline/db.py` turns it off for its own hosted connections, so migrations and loads are not cut off. Queries in Neon's SQL editor also stop after 15 s.
- Schema: apply new migrations to Neon with `python -m pipeline.migrate --hosted` (uses `NEON_DATABASE_URL`, the unpooled address) **before** pushing code that needs them.
- Data: the hosted database was first copied from a local one by hand (contracts on 13 October 2026; its latest run, 16, has the same scores, ranks and flags as local run 27). Since 2 December 2026, `python -m pipeline.publish` copies contracts, document request counts, the latest local run and its load report to Neon; it shows what would change and writes only with `--apply`. It matches contracts by source series and award reference, never deletes one (that would delete its reviews), skips a run the site already has, refuses demonstration data, and writes everything in one transaction. Reviewer accounts, reviews, replies, sessions and sign-in failures exist **only** in the hosted database, and publish never writes them; do not copy the database over Neon any other way. A preview or publish takes about four minutes, most of it sending 90,247 contracts.
- Response time (NFR-02) on the deployed site, 2 December 2026, `npm run time:list -- https://procureguard-bcd.vercel.app`: 100 requests, 0 failed, median 176 ms, 95th percentile 1,564 ms, slowest 5,888 ms (a cold start), 98 of 100 within 3 s. Met. Many of those were answered by Vercel's cache; 20 requests made uncacheable with an extra query parameter took a median of 1.35 s, 95th percentile 2.41 s, slowest 2.76 s.

`vercel dev` does not work for this service yet: Vercel's local Node dev server cannot resolve the `./app.js` imports to `app.ts` files. Deployed builds compile to `.js` first and are unaffected. Develop locally with `npm run dev` here and in `dashboard/`.

## Reviews

Reading reviews is public, like the rest of the site. Writing needs a reviewer account. Accounts are created from the command line, never through the site:

```
cd api
npm run reviewer:add -- <username> "<Display name>"
npm run reviewer:disable -- <username>
```

The password (at least 12 characters) is typed at a hidden prompt. With `DATABASE_URL` set the account is created in the hosted database, otherwise in the local one. For the hosted database use the owner's address (the value of `NEON_DATABASE_URL`), not the API role's: `procureguard_api` cannot create accounts, on purpose. Running `reviewer:add` again for the same username sets a new password and signs the account out everywhere.

- Passwords are hashed with scrypt at one of OWASP's equivalent minimums, N = 2^15, r = 8, p = 3 (`src/reviews/passwords.ts`). It is as much work as N = 2^17, p = 1, used until November 2026, but takes 32 MiB per hash instead of 128 MiB, and at most four hashes run at once per instance, so a burst of sign-ins cannot run a function out of memory. A hash made with older settings still verifies and is replaced with a current one at the next successful sign-in. A disabled account's password is still checked, so its answer takes as long as an active one's.
- Five wrong passwords for one username from one address lock that address out for 15 minutes; the account stays usable from elsewhere, so nobody can keep a reviewer signed out by guessing. Fifty failures from all addresses together lock the account itself, against guessing spread over many addresses. Unknown usernames are counted the same way, so a lockout does not reveal whether an account exists. Only SHA-256 hashes of the username and address are stored (`login_failures`, migration 009), and rows older than a day are deleted at the next sign-in. Sign-in is also rate-limited per address.
- Notes and reply summaries are public, so a write that names wrongdoing ("fraud", "corrupt", "rigged" and similar, `src/reviews/wording.ts`) is refused with a message asking the reviewer to describe what was checked instead.
- A session is a random token in an `HttpOnly`, `SameSite=Strict` cookie (`Secure` on Vercel), valid 12 hours. Only its SHA-256 is stored (`reviewer_sessions`).
- Every write must carry the header `X-ProcureGuard-Request: 1`, which a form on another site cannot send.
- Reviews and replies are append-only (`contract_reviews`, `contract_responses`, migration 008): the history is the audit trail, with the reviewer and the scoring run they were looking at.
- Notes and replies are shown publicly. Describe the records checked, never conclusions about people.
