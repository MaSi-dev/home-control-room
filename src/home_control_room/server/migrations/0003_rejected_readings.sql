-- When the collector last rejected readings of this room, because they may be false. The
-- readings themselves are never stored.
ALTER TABLE rooms ADD COLUMN last_rejected_at timestamptz;

-- Only this column. The programs still cannot rename a room.
GRANT UPDATE (last_rejected_at) ON rooms TO hcr_app;
