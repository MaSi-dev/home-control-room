-- Browsers in which a user has logged in before. They have their own limit for failed logins.
-- Two users of one browser have two rows with the same token. As for a session, only its hash is
-- stored.
CREATE TABLE known_devices (
    token_hash bytea NOT NULL CHECK (length(token_hash) = 32),
    user_id integer NOT NULL REFERENCES users (id),
    last_login_at timestamptz NOT NULL,
    -- The order of the logins. The time is no help after the clock was set back.
    login_number bigint GENERATED ALWAYS AS IDENTITY,
    -- After a new password, or if there are too many. The row stays as long as the token is valid for
    -- another user of the browser, so that this user never becomes known again by a copy of it.
    forgotten boolean NOT NULL DEFAULT false,
    PRIMARY KEY (token_hash, user_id)
);
CREATE INDEX known_devices_user ON known_devices (user_id);

-- Null: not a known device. It is no reference, because a device can be forgotten at any time.
ALTER TABLE login_attempts ADD COLUMN device_hash bytea CHECK (length(device_hash) = 32);

GRANT INSERT (device_hash) ON login_attempts TO hcr_api;
GRANT SELECT, DELETE ON known_devices TO hcr_api;
GRANT INSERT (token_hash, user_id, last_login_at) ON known_devices TO hcr_api;
GRANT UPDATE (last_login_at, login_number, forgotten) ON known_devices TO hcr_api;
