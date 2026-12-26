-- Browsers in which a user has logged in before. They have their own limit for failed logins.
-- Two users of one browser have two rows with the same token. As for a session, only its hash is
-- stored.
CREATE TABLE known_devices (
    token_hash bytea NOT NULL CHECK (length(token_hash) = 32),
    user_id integer NOT NULL REFERENCES users (id),
    last_login_at timestamptz NOT NULL,
    -- The order of the logins. The time is no help after the clock was set back.
    login_number bigint GENERATED ALWAYS AS IDENTITY,
    -- After a new password. The row stays, so that this user never becomes known again by a copy of
    -- the token, which can still be valid for another user of the browser.
    forgotten boolean NOT NULL DEFAULT false,
    PRIMARY KEY (token_hash, user_id)
);
CREATE INDEX known_devices_user ON known_devices (user_id);

-- Null: not a known device. It is no reference, because a device can be forgotten at any time.
ALTER TABLE login_attempts ADD COLUMN device_hash bytea CHECK (length(device_hash) = 32);

GRANT SELECT, INSERT, DELETE ON known_devices TO hcr_app;
GRANT UPDATE (last_login_at, login_number, forgotten) ON known_devices TO hcr_app;
