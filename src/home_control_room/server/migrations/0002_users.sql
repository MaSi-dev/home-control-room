-- Users are never deleted, because the audit log and the tickets refer to them.
CREATE TABLE users (
    id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username text NOT NULL UNIQUE CHECK (username ~ '^[a-z0-9._-]{3,32}$'),
    display_name text NOT NULL CHECK (length(display_name) BETWEEN 1 AND 60),
    role text NOT NULL CHECK (role IN ('resident', 'admin')),
    active boolean NOT NULL DEFAULT true,
    password_hash text NOT NULL,
    password_changed_at timestamptz NOT NULL DEFAULT now(),
    must_change_password boolean NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_login_at timestamptz
);

-- Only the hash of the token. So nobody can use a session with a copy of this table.
CREATE TABLE sessions (
    token_hash bytea PRIMARY KEY CHECK (length(token_hash) = 32),
    user_id integer NOT NULL REFERENCES users (id),
    created_at timestamptz NOT NULL DEFAULT now(),
    last_used_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX sessions_user ON sessions (user_id);

-- Failed logins and those that are being checked. Deleted when they no longer count.
CREATE TABLE login_attempts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    attempted_at timestamptz NOT NULL,
    address inet NOT NULL,
    -- A hash, because people sometimes type their password into the wrong field.
    username_hash bytea NOT NULL CHECK (length(username_hash) = 32)
);
CREATE INDEX login_attempts_address ON login_attempts (address, attempted_at);
CREATE INDEX login_attempts_username ON login_attempts (username_hash, attempted_at);

CREATE TABLE audit_log (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    time timestamptz NOT NULL DEFAULT now(),
    actor_id integer REFERENCES users (id), -- null: the system or the command line
    action text NOT NULL CHECK (length(action) BETWEEN 1 AND 100),
    target text CHECK (length(target) BETWEEN 1 AND 100),
    details jsonb NOT NULL CHECK (jsonb_typeof(details) = 'object')
);

-- The rights below stop the programs. This also stops the owner of the table, for example
-- in a later migration.
CREATE FUNCTION refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME USING ERRCODE = 'insufficient_privilege';
END $$;
CREATE TRIGGER append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION refuse_change();
ALTER TABLE audit_log ENABLE ALWAYS TRIGGER append_only;

GRANT SELECT, INSERT ON users TO hcr_app;
GRANT UPDATE (display_name, role, active, password_hash, password_changed_at,
    must_change_password, last_login_at) ON users TO hcr_app;
GRANT SELECT, INSERT, DELETE ON sessions TO hcr_app;
GRANT UPDATE (last_used_at) ON sessions TO hcr_app;
GRANT SELECT, INSERT, DELETE ON login_attempts TO hcr_app;
GRANT SELECT, INSERT ON audit_log TO hcr_app;
