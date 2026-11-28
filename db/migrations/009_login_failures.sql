-- Failed reviewer sign-ins, counted per username and client address.
--
-- Until now five wrong passwords locked the account for everyone, so anyone
-- who knew a reviewer's username could keep that reviewer signed out. Now five
-- failures lock out only the address they came from. The account-wide count
-- on reviewers stays as a backstop against guessing spread over many
-- addresses, with a much higher limit (api/src/reviews/routes.ts).
--
-- Neither the username nor the address is stored, only SHA-256 hashes of them,
-- and rows older than a day are deleted at the next successful sign-in.
-- Unknown usernames are counted too, so a lockout does not reveal whether an
-- account exists.

CREATE TABLE login_failures (
    username_hash   TEXT NOT NULL,
    client_hash     TEXT NOT NULL,
    failed_logins   INTEGER NOT NULL,
    locked_until    TIMESTAMPTZ,
    last_failed_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (username_hash, client_hash)
);

CREATE INDEX login_failures_last_failed_idx ON login_failures (last_failed_at);

-- So the account-wide count can start again once failures stop for a while.
ALTER TABLE reviewers ADD COLUMN last_failed_at TIMESTAMPTZ;
