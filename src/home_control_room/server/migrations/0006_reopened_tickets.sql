-- A closed ticket can be opened again, with a reason. The target time then counts from this time.
ALTER TABLE tickets
    ADD COLUMN reopened_at timestamptz, -- the last time, null: never
    -- The first reading that counted when the ticket was opened. The highest humidity is from the
    -- time since then.
    ADD COLUMN counts_from timestamptz,
    ADD CHECK (closed_at >= reopened_at);
UPDATE tickets SET counts_from = opened_at - minutes * interval '1 minute';
ALTER TABLE tickets
    ALTER COLUMN counts_from SET NOT NULL,
    ADD CHECK (counts_from <= opened_at);

ALTER TABLE ticket_history
    DROP CONSTRAINT ticket_history_kind_check,
    DROP CONSTRAINT ticket_history_check, -- only comments had a text
    ADD CONSTRAINT ticket_history_kind_check
        CHECK (kind IN ('opened', 'changed', 'comment', 'closed', 'reopened')),
    ADD CONSTRAINT ticket_history_text_needed
        CHECK ((kind IN ('comment', 'reopened')) = (text IS NOT NULL));

-- When a person last closed or reopened a ticket of this room. Readings from before do not count
-- any more, and after a closing there is a pause. Null: never, or the system closed one since then.
ALTER TABLE rooms ADD COLUMN humidity_reset_at timestamptz;
UPDATE rooms SET humidity_reset_at = time
FROM (
    SELECT DISTINCT ON (room_id) room_id, time, actor_id
    FROM ticket_history JOIN tickets ON tickets.id = ticket_id
    WHERE kind = 'closed' ORDER BY room_id, ticket_history.id DESC
) AS last_closing
WHERE room_id = rooms.id AND actor_id IS NOT NULL;

GRANT UPDATE (reopened_at) ON tickets TO hcr_api;
GRANT INSERT (counts_from) ON tickets TO hcr_worker;
GRANT UPDATE (humidity_reset_at) ON rooms TO hcr_api, hcr_worker;

-- The worker found the last closing there. Now it is in the room.
DROP INDEX tickets_closed;
REVOKE SELECT (ticket_id, time, actor_id, kind) ON ticket_history FROM hcr_worker;
REVOKE SELECT (id, display_name) ON users FROM hcr_worker;
