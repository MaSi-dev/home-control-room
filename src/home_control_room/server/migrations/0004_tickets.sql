-- The limits of each room, and the time of the newest reading that was checked against them.
-- Readings from before this migration do not create tickets. This is the same time for all rooms,
-- also for those that become known later.
ALTER TABLE rooms
    ADD COLUMN humidity_open_above numeric(4, 1) NOT NULL DEFAULT 65, -- %
    ADD COLUMN humidity_close_below numeric(4, 1) NOT NULL DEFAULT 60, -- %
    ADD COLUMN humidity_minutes smallint NOT NULL DEFAULT 30,
    ADD COLUMN humidity_checked_until timestamptz NOT NULL DEFAULT now(),
    ADD CHECK (humidity_close_below >= 30 AND humidity_close_below < humidity_open_above
        AND humidity_open_above <= 95),
    ADD CHECK (humidity_minutes BETWEEN 5 AND 240);
DO $$ BEGIN
    EXECUTE format('ALTER TABLE rooms ALTER COLUMN humidity_checked_until SET DEFAULT %L', now());
END $$;

-- Readings from a time in which the clock was wrong. They never open or close a ticket again.
ALTER TABLE readings ADD COLUMN clock_was_wrong boolean NOT NULL DEFAULT false;

CREATE TABLE tickets (
    id integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    number text NOT NULL UNIQUE
        GENERATED ALWAYS AS ('INC-' || lpad(id::text, greatest(length(id::text), 6), '0')) STORED,
    room_id integer NOT NULL REFERENCES rooms (id),
    status text NOT NULL DEFAULT 'new'
        CHECK (status IN ('new', 'in_progress', 'on_hold', 'closed')),
    priority text NOT NULL DEFAULT 'medium'
        CHECK (priority IN ('critical', 'high', 'medium', 'low')),
    assignee_id integer REFERENCES users (id),
    opened_at timestamptz NOT NULL,
    closed_at timestamptz,
    version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
    -- The limits when the ticket was opened. The room can have others now.
    open_above numeric(4, 1) NOT NULL,
    close_below numeric(4, 1) NOT NULL,
    minutes smallint NOT NULL,
    -- Stored here, because the readings are deleted some day.
    highest_humidity numeric(4, 1) NOT NULL CHECK (highest_humidity BETWEEN 0 AND 100),
    CHECK ((status = 'closed') = (closed_at IS NOT NULL)),
    CHECK (closed_at >= opened_at)
);
CREATE UNIQUE INDEX tickets_one_open_per_room ON tickets (room_id) WHERE status <> 'closed';
CREATE INDEX tickets_closed ON tickets (room_id, closed_at) WHERE status = 'closed';

CREATE TABLE ticket_history (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ticket_id integer NOT NULL REFERENCES tickets (id),
    time timestamptz NOT NULL DEFAULT now(),
    actor_id integer REFERENCES users (id), -- null: the system
    kind text NOT NULL CHECK (kind IN ('opened', 'changed', 'comment', 'closed')),
    changes jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(changes) = 'object'),
    text text CHECK (length(text) BETWEEN 1 AND 2000),
    CHECK ((kind = 'comment') = (text IS NOT NULL))
);
CREATE INDEX ticket_history_ticket ON ticket_history (ticket_id, id);
CREATE TRIGGER append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON ticket_history
    FOR EACH STATEMENT EXECUTE FUNCTION refuse_change();
ALTER TABLE ticket_history ENABLE ALWAYS TRIGGER append_only;

GRANT UPDATE (humidity_open_above, humidity_close_below, humidity_minutes,
    humidity_checked_until) ON rooms TO hcr_app;
GRANT UPDATE (clock_was_wrong) ON readings TO hcr_app;
GRANT SELECT, INSERT ON tickets TO hcr_app;
GRANT UPDATE (status, priority, assignee_id, closed_at, version, highest_humidity)
    ON tickets TO hcr_app;
GRANT SELECT, INSERT ON ticket_history TO hcr_app;
