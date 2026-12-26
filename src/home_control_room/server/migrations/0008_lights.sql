-- What the lights of a room report. One row is a time in which a light kept the same state and
-- reported it without a longer pause. So the last row of a light is its latest state.
CREATE TABLE light_states (
    room_id integer NOT NULL REFERENCES rooms (id),
    light text NOT NULL,
    changed_at timestamptz NOT NULL, -- the first message with this state
    confirmed_at timestamptz NOT NULL, -- the last one
    is_reachable boolean NOT NULL,
    is_on boolean, -- null: unknown
    brightness smallint CHECK (brightness BETWEEN 1 AND 100), -- %. Null: unknown, or not dimmable
    PRIMARY KEY (room_id, light, changed_at),
    CHECK (confirmed_at >= changed_at),
    -- Nobody knows the state of a light that does not answer, and only one that is on is bright.
    CHECK (is_reachable = (is_on IS NOT NULL)),
    CHECK (brightness IS NULL OR coalesce(is_on, false))
);

GRANT SELECT ON light_states TO hcr_api, hcr_worker;
GRANT DELETE ON light_states TO hcr_worker;
GRANT INSERT (room_id, light, changed_at, confirmed_at, is_reachable, is_on, brightness)
    ON light_states TO hcr_worker;
GRANT UPDATE (confirmed_at) ON light_states TO hcr_worker;
