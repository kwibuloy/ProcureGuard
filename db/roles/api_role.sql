-- The database role the API connects as: only the rights it needs.
--
-- Not a migration: roles belong to the database server, not the schema, and
-- the password is set separately (python -m pipeline.api_role --set-password).
-- Safe to run again; pipeline.migrate runs it after each migration when the
-- role exists, so tables added later get their grants too.
--
-- Created with SQL on purpose. On Neon, roles made in the console join
-- neon_superuser, which can read and change everything.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'procureguard_api') THEN
        -- LOGIN, but with no password it cannot sign in until one is set.
        CREATE ROLE procureguard_api LOGIN;
    END IF;
END
$$;

-- The server cancels any one query after 15 s (api/README.md, Database pool).
ALTER ROLE procureguard_api SET statement_timeout = '15s';

DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO procureguard_api', current_database());
END
$$;
GRANT USAGE ON SCHEMA public TO procureguard_api;

-- Start from nothing, so a right removed here is removed from the database too.
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM procureguard_api;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM procureguard_api;

-- Reading: contracts, notices, scores and their explanations, load reports,
-- and the reviews shown on the site.
GRANT SELECT ON contracts, bid_notices, scoring_runs, contract_scores, contract_indicators,
    load_reports, contract_reviews, contract_responses
    TO procureguard_api;

-- Sign-in: read accounts, record failures and successes, keep sessions.
GRANT SELECT ON reviewers TO procureguard_api;
GRANT UPDATE (failed_logins, locked_until, last_failed_at, password_hash)
    ON reviewers TO procureguard_api;
GRANT SELECT, INSERT, DELETE ON reviewer_sessions TO procureguard_api;
GRANT SELECT, INSERT, UPDATE, DELETE ON login_failures TO procureguard_api;

-- Review writes are append-only: insert, never change or delete.
GRANT INSERT ON contract_reviews, contract_responses TO procureguard_api;
GRANT USAGE ON SEQUENCE contract_reviews_id_seq, contract_responses_id_seq TO procureguard_api;

-- Not granted on purpose: creating reviewer accounts (npm run reviewer:add
-- uses the owner's address), changing contracts or scores (pipeline/ and ml/),
-- schema_migrations, and any DDL.
