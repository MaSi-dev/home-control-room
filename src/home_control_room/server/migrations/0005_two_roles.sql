-- The API and the worker get a role each, with only what they need. So a mistake in one of them
-- does not open the data of the other. Until now, both used hcr_app.

GRANT USAGE ON SCHEMA hcr TO hcr_api, hcr_worker;

GRANT SELECT ON rooms, readings, tickets TO hcr_api;
GRANT UPDATE (humidity_open_above, humidity_close_below, humidity_minutes) ON rooms TO hcr_api;
GRANT SELECT ON users, audit_log, ticket_history TO hcr_api;
GRANT INSERT (username, display_name, role, password_hash, must_change_password)
    ON users TO hcr_api;
GRANT INSERT (time, actor_id, action, target, details) ON audit_log TO hcr_api;
GRANT INSERT (ticket_id, time, actor_id, kind, changes, text) ON ticket_history TO hcr_api;
GRANT UPDATE (display_name, role, active, password_hash, password_changed_at,
    must_change_password, last_login_at) ON users TO hcr_api;
GRANT SELECT, DELETE ON sessions, login_attempts TO hcr_api;
GRANT INSERT (token_hash, user_id) ON sessions TO hcr_api;
GRANT INSERT (attempted_at, address, username_hash) ON login_attempts TO hcr_api;
GRANT UPDATE (last_used_at) ON sessions TO hcr_api;
GRANT UPDATE (status, priority, assignee_id, closed_at, version, highest_humidity)
    ON tickets TO hcr_api;

-- A new room and a new ticket get their other values from the database. So the worker cannot give
-- a room its own limits, or a ticket to a person.
GRANT SELECT ON rooms, tickets TO hcr_worker;
GRANT INSERT (name) ON rooms TO hcr_worker;
GRANT INSERT (room_id, opened_at, open_above, close_below, minutes, highest_humidity)
    ON tickets TO hcr_worker;
GRANT UPDATE (last_rejected_at, humidity_checked_until) ON rooms TO hcr_worker;
GRANT SELECT, DELETE ON readings TO hcr_worker;
GRANT INSERT (room_id, measured_at, temperature, humidity, battery, rssi) ON readings TO hcr_worker;
GRANT UPDATE (clock_was_wrong) ON readings TO hcr_worker;
GRANT UPDATE (status, closed_at, version, highest_humidity) ON tickets TO hcr_worker;
-- Without the person: what the worker writes is always from the system.
GRANT INSERT (ticket_id, time, kind, changes) ON ticket_history TO hcr_worker;
GRANT INSERT (time, action, target, details) ON audit_log TO hcr_worker;
-- Not the comments, and nothing of a user except for the name.
GRANT SELECT (ticket_id, time, actor_id, kind) ON ticket_history TO hcr_worker;
GRANT SELECT (id, display_name) ON users TO hcr_worker;

-- The role itself stays, because older backups contain rights for it.
REVOKE ALL ON ALL TABLES IN SCHEMA hcr FROM hcr_app;
REVOKE ALL ON SCHEMA hcr FROM hcr_app;
