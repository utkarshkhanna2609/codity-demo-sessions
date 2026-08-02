-- Accounts, their sessions, and the activity feed we count alongside a session.

CREATE TABLE IF NOT EXISTS users (
    id    serial PRIMARY KEY,
    email text NOT NULL,
    plan  text NOT NULL DEFAULT 'free'
);

CREATE TABLE IF NOT EXISTS sessions (
    token      text PRIMARY KEY,
    user_id    integer NOT NULL REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS activity (
    id      bigserial PRIMARY KEY,
    user_id integer NOT NULL,
    kind    text NOT NULL,
    at      timestamptz NOT NULL DEFAULT now()
);

INSERT INTO users (email, plan)
SELECT 'user' || i || '@example.com',
       (ARRAY['free', 'pro', 'team'])[1 + (i % 3)]
FROM generate_series(1, 2000) AS i
WHERE NOT EXISTS (SELECT 1 FROM users);

-- One live session per user, with a stable token so the load profile can hit a
-- realistic hot set.
INSERT INTO sessions (token, user_id)
SELECT 'sess-' || lpad(id::text, 6, '0'), id
FROM users
WHERE NOT EXISTS (SELECT 1 FROM sessions);

INSERT INTO activity (user_id, kind)
SELECT 1 + (i % 2000),
       (ARRAY['login', 'view', 'edit', 'export'])[1 + (i % 4)]
FROM generate_series(1, 6000000) AS i
WHERE NOT EXISTS (SELECT 1 FROM activity);

ANALYZE users;
ANALYZE sessions;
ANALYZE activity;
