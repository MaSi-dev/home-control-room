#!/bin/bash
# Tests the server and its connection to the collector on a throwaway Debian 13 system with
# systemd and Docker, as in CI. It uses invented data and a fake BlueZ service. NEVER run it on
# the real Pi: it installs and removes everything, with all data.
#
# Three things run side by side to save time:
#   1. The demo, while its database, broker and worker fail. Nothing may get lost.
#   2. The installed collector service. Its first reading needs more than 60 seconds.
#   3. All other tests, with a normal installation.

set -euo pipefail

# shellcheck source=tests/deploy/helpers.sh
source "$(dirname "${BASH_SOURCE[0]}")/helpers.sh"
SOCKET=/var/lib/home-control-room/mqtt/mqtt.sock

# The tests use rooms whose names start with test. The collector may add others at any time.
test_data() {
    # The worker goes on checking, so this time changes.
    query "SELECT to_jsonb(rooms) - 'humidity_checked_until', readings.*
        FROM readings JOIN rooms ON rooms.id = room_id
        WHERE name LIKE 'test%' ORDER BY name, measured_at"
    query "SELECT tickets.*, ticket_history.*
        FROM ticket_history JOIN tickets ON tickets.id = ticket_id ORDER BY ticket_history.id"
    # Older readings create no tickets, also in rooms that become known after a restore.
    query "SELECT 'checked since ' || column_default FROM information_schema.columns
        WHERE table_name = 'rooms' AND column_name = 'humidity_checked_until'"
}

# --- 1. The demo while parts of it fail ---

# What the simulator printed, and what the database contains, in the same format.
simulated() {
    in_docker logs "$(container simulator)" 2>/dev/null | python3 -c '
import json, sys
for line in sys.stdin:
    print(*json.loads(line).values())' | sort
}
stored_simulation() {
    query "SELECT to_char(measured_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"'),
        name, temperature, humidity, battery, rssi
        FROM readings JOIN rooms ON rooms.id = room_id
        WHERE measured_at >= '$(in_docker inspect -f '{{.State.StartedAt}}' \
        "$(container simulator)")'" | tr '|' ' ' | sort # without the invented history
}
demo_attack_noticed() {
    [[ $(query "SELECT string_agg(name, ' ') FROM rooms WHERE last_rejected_at IS NOT NULL") == bedroom ]]
}
# The rooms with an open ticket.
open_tickets() {
    query "SELECT string_agg(name, ' ') FROM tickets JOIN rooms ON rooms.id = room_id
        WHERE status <> 'closed'"
}
has_open_ticket() { [[ $(open_tickets) == "$1" ]]; }
all_stored() { [[ $(simulated) == "$(stored_simulation)" ]]; }

test_demo() {
    PROJECT=hcr-demo
    expect "the demo starts next to a real installation" quietly script demo --quiet-logins
    expect "it has no proxy" test -z "$(in_docker ps -aq --filter name=hcr-demo-caddy)"
    expect "its network gets no answers from the internet" test "$(in_docker network inspect -f \
        '{{index .Options "com.docker.network.bridge.enable_ip_masquerade"}}' hcr-demo_web)" = false
    refuse "it can hide the passwords, for a public log" grep -qF \
        -e "$(secret demo/demo_admin_password)" -e "$(secret demo/demo_resident_password)" "$(output)"
    test_demo_logins
    expect "one room of the demo has a ticket" has_open_ticket bathroom
    expect "one room of the demo is suspicious" wait_for 10 demo_attack_noticed
    in_docker stop "$(container db)" >/dev/null
    sleep 6
    in_docker restart "$(container mqtt)" >/dev/null # with waiting messages
    sleep 6
    refuse "the worker is not healthy without a database" healthy_file
    in_docker start "$(container db)" >/dev/null
    expect "readings from an outage of the database and the broker arrive" \
        wait_for 40 all_stored
    in_docker kill "$(container worker)" >/dev/null
    sleep 6
    in_docker start "$(container worker)" >/dev/null
    sleep 6
    in_docker stop "$(container simulator)" >/dev/null
    expect "no reading is lost or stored twice" wait_for 20 all_stored
    local count
    count=$(simulated | wc -l)
    expect "the test had enough readings ($count)" test "$count" -ge 15
    expect "the demo has only invented rooms" \
        test "$(query "SELECT string_agg(name, ' ' ORDER BY name) FROM rooms")" = \
        "bathroom bedroom living_room"
    expect "each of them has a heating" test "$(query "SELECT string_agg(DISTINCT name, ' ' ORDER BY name)
        FROM heating_readings JOIN rooms ON rooms.id = room_id")" = "bathroom bedroom living_room"
    expect "its simulator is healthy" healthy bosch-simulator
    expect "each room has lights" test "$(query "SELECT string_agg(DISTINCT name, ' ' ORDER BY name)
        FROM light_states JOIN rooms ON rooms.id = room_id")" = "bathroom bedroom living_room"
    expect "their simulator is healthy" healthy ikea-simulator

    test_too_much_for_the_broker # before the next one, which throws the worker out of the broker
    test_topics "$(secret demo/mqtt_collector_password)" "$(secret demo/mqtt_worker_password)"

    quietly script demo-stop
    refuse "nothing is left of the demo" grep -q hcr-demo <(
        in_docker ps -a
        in_docker volume ls
        in_docker network ls
        in_docker image ls
        find "$CHECKOUT/secrets"
    )
}

test_demo_logins() {
    local address=127.0.0.1:8081 admin resident cookie
    expect "show the logins" quietly script demo-logins
    expect "with the address" grep -q "http://$address\$" "$(output)"
    HOST_NAME=localhost:8081 expect "the demo has another name, because of the cookies" \
        answers 400 "$address" GET /
    admin=$(awk '/Admin:/ {print $3}' "$(output)")
    resident=$(awk '/Resident:/ {print $3}' "$(output)")
    cookie=$(log_in "$address" alex "$admin") || failed "the admin of the demo cannot log in"
    expect "the admin of the demo sees the users" answers 200 "$address" GET /api/users "$cookie"
    cookie=$(log_in "$address" sam "$resident") || failed "the resident cannot log in"
    expect "the resident sees 30 days" answers 200 "$address" GET \
        "/api/rooms/1/history?range=30d" "$cookie"
    expect "and the ticket" answers 200 "$address" GET /api/tickets/1 "$cookie"
    expect "but not the users" answers 403 "$address" GET /api/users "$cookie"
    expect "the history has 30 days" test "$(query "SELECT count(*) FROM (
        SELECT DISTINCT measured_at::date FROM readings) AS days")" -ge 30
}

# What the logins may do. The broker allows one connection per login, so this disturbs the real
# clients. In the demo, the collector is already stopped and the worker has nothing left to do.
test_topics() { # test_topics COLLECTOR_PASSWORD WORKER_PASSWORD
    local result=0
    # The broker accepts each subscription, but it passes on only what the user may read. So
    # this client sends a reading and waits for it itself. 27 means that nothing came.
    quietly as_user collector "$1" mosquitto_rr -q 1 -W 3 \
        -t hcr/readings/test -e hcr/readings/test -m "$(reading test_topics 1)" || result=$?
    expect "the collector cannot read messages" test "$result" = 27
    expect "the same reading arrives in the database" wait_for 10 stored test_topics 1
    expect "the collector cannot send to other topics" refused_by_broker \
        collector "$1" mosquitto_pub -q 1 -t hcr/other -m x
    expect "the worker cannot send messages" refused_by_broker \
        worker "$2" mosquitto_pub -q 1 -t hcr/readings/test -m x
}

# 120 MB of waiting messages, for a broker with 96 MB of memory. They come from another container,
# which has more memory.
test_too_much_for_the_broker() {
    local before
    started() { in_docker inspect -f '{{.State.StartedAt}} {{.RestartCount}}' "$(container mqtt)"; }
    before=$(started)
    in_docker stop "$(container worker)" >/dev/null
    expect "all messages were sent" quietly in_docker run --rm -i --network "${PROJECT}_internal" \
        -e PASSWORD="$(secret demo/mqtt_collector_password)" "$PROJECT-server" python - <<'PYTHON'
import os
from paho.mqtt.client import CallbackAPIVersion, Client, MQTTv5
client = Client(CallbackAPIVersion.VERSION2, protocol=MQTTv5)
client.username_pw_set("collector", os.environ["PASSWORD"])
client.connect("mqtt")
client.loop_start()
messages = [client.publish("hcr/readings/test", b"x" * 4000, qos=1) for _ in range(30_000)]
for message in messages:
    message.wait_for_publish(60)
assert all(message.is_published() for message in messages)
PYTHON
    expect "the broker survives too many large messages" test "$(started)" = "$before"
    in_docker logs "$(container mqtt)" >"$(output)" 2>&1
    expect "it drops some of them" grep -q "messages are being dropped" "$(output)"
    in_docker start "$(container worker)" >/dev/null
    expect "the worker skips the others" wait_for 60 healthy worker
    # `publish` belongs to the other installation.
    as_user collector "$(secret demo/mqtt_collector_password)" mosquitto_pub -q 1 \
        -t hcr/readings/test -m "$(reading test_after_flood 1)"
    expect "and stores new readings" wait_for 20 stored test_after_flood 1
}

# 135 is the answer "not authorized" of MQTT 5.
refused_by_broker() { grep -q "RC:135" <(as_user "$@" -d 2>&1); }

healthy_file() { in_docker exec "$(container worker)" test -e /tmp/healthy; }

# --- 2. The collector service ---

# The example config with addresses that the collector accepts. They are invented too, and put
# together here, so that the search for private data does not find them.
config_with_addresses() {
    sed 's/00:00:5E:00:53:0/02:00:00:00:00:A/' "$CHECKOUT/config.example.yaml"
}
install_collector() {
    config_with_addresses >"$CHECKOUT/config.local.yaml"
    sudo systemd-run --quiet --collect --unit=fake-bluez \
        "$REPO/.venv/bin/python" "$REPO/tests/support/fake_bluez.py" GVH5075_AB12
    "$CHECKOUT/deploy/govee-service.sh" install
}
collector_property() { systemctl show --value -p "$1" "$COLLECTOR.service"; }

# --- 3. Everything else ---

test_containers() {
    echo "== Containers"
    local service settings
    for service in mqtt db worker api; do
        settings=$(in_docker inspect -f '{{.HostConfig.ReadonlyRootfs}} {{.HostConfig.CapDrop}}
            {{.HostConfig.SecurityOpt}} {{.HostConfig.RestartPolicy.Name}} {{.HostConfig.PortBindings}}
            {{.HostConfig.NetworkMode}} {{gt .HostConfig.Memory 0}} {{index .HostConfig.LogConfig.Config "max-size"}}' \
            "$(container "$service")" | tr -s ' \n' ' ')
        expect "$service has few permissions, limits, no port and only the internal network" \
            test "$settings" = "true [ALL] [no-new-privileges:true] unless-stopped map[] \
${PROJECT}_internal true 5m "
        refuse "$service does not run as root" \
            test "$(in_docker exec "$(container "$service")" id -u)" = 0
    done
    expect "the network has no way out" \
        test "$(in_docker network inspect -f '{{.Internal}}' "${PROJECT}_internal")" = true

    local name file=$WORK/traces
    in_docker inspect "$(container mqtt)" "$(container db)" "$(container worker)" \
        "$(container api)" >"$file"
    in_docker history --no-trunc "$(in_docker inspect -f '{{.Config.Image}}' "$(container api)")" >>"$file"
    for service in mqtt db worker api; do in_docker logs "$(container "$service")" >>"$file" 2>&1; done
    for name in db_owner_password db_api_password db_worker_password mqtt_collector_password \
        mqtt_worker_password mqtt_bosch_password mqtt_ikea_password; do
        refuse "$name is not in settings, logs or the image" grep -qF "$(secret "$name")" "$file"
    done
    expect "other users cannot read the secrets" test "$(stat -c %a "$CHECKOUT/secrets")" = 700
    expect "Git ignores all created files" test -z "$(git -C "$CHECKOUT" status --porcelain)"
}

database_log_has() {
    in_docker logs "$(container db)" >"$(output)" 2>&1
    grep -q "$1" "$(output)"
}

test_access() {
    echo "== Logins and rights"
    refuse "no login without a password" quietly in_docker exec "$(container mqtt)" \
        mosquitto_pub -t hcr/readings/test -m x
    refuse "no login with a wrong password" quietly as_user collector wrong \
        mosquitto_pub -t hcr/readings/test -m x
    reading test_access 1 | publish
    expect "a reading arrives" wait_for 10 stored test_access 1

    refuse "other users of the Pi cannot use the socket" quietly sudo -u nobody python3 -c "
import socket; socket.socket(socket.AF_UNIX).connect('$SOCKET')"
    expect "the socket belongs to the collector" \
        test "$(sudo stat -c '%a %u %G' "$SOCKET")" = "770 1883 $COLLECTOR"
    expect "other users cannot read the password of the collector" \
        test "$(sudo stat -c '%a %U %G' /etc/home-control-room/mqtt_password)" = "640 root $COLLECTOR"

    local role
    for role in api worker; do
        refuse "the database needs a password from the $role" quietly as_role "$role" wrong "SELECT 1"
        expect "the $role can read" quietly as_role "$role" "$(secret "db_${role}_password")" \
            "SELECT * FROM hcr.readings"
        refuse "the $role cannot change the tables" quietly as_role "$role" \
            "$(secret "db_${role}_password")" "ALTER TABLE hcr.readings ADD COLUMN x integer"
        expect "PostgreSQL says why" grep -q "must be owner of table readings" "$(output)"
    done
    refuse "the worker has another password than the API" quietly as_role worker \
        "$(secret db_api_password)" "SELECT 1"
    refuse "the worker cannot read the users" quietly as_role worker "$(secret db_worker_password)" \
        "SELECT password_hash FROM hcr.users"
    expect "PostgreSQL says why" grep -q "permission denied for table users" "$(output)"
    refuse "the API cannot delete readings" quietly as_role api "$(secret db_api_password)" \
        "DELETE FROM hcr.readings"
    refuse "the database checks names" quietly as_role worker "$(secret db_worker_password)" \
        "INSERT INTO hcr.rooms (name) VALUES (repeat('private', 20))"
    # Docker writes the log a moment later.
    expect "its log contains the error" wait_for 10 database_log_has "violates check constraint"
    refuse "its log contains no data" grep -q "private" "$(output)"
}

ADMIN_PASSWORD="invented admin word"
TEMPORARY_PASSWORD="invented temporary word"
in_terminal() { quietly python3 "$REPO/tests/support/terminal.py" "$@"; }

test_users() {
    echo "== Users"
    expect "everything of the API works" answers 200 "$ADDRESS" GET /api/health
    expect "the web app is there" answers 200 "$ADDRESS" GET /
    refuse "the tools that built it are not" in_docker exec "$(container api)" \
        sh -c "command -v node || command -v npm"
    refuse "users need a terminal" quietly script create-admin </dev/null
    expect "create the first admin" in_terminal alex Alex "$ADMIN_PASSWORD" "$ADMIN_PASSWORD" \
        -- "$CHECKOUT/deploy/server.sh" create-admin
    refuse "the password is not shown" grep -qF "$ADMIN_PASSWORD" "$(output)"
    refuse "a name is never an option" in_terminal -- "$CHECKOUT/deploy/server.sh" \
        reset-password --help
    expect "it is only an unknown name" grep -q "no such user" "$(output)"
    refuse "there is only one first admin" in_terminal -- "$CHECKOUT/deploy/server.sh" create-admin
    expect "it says why" grep -q "already an active admin" "$(output)"
    refuse "nobody gets in with a wrong password" log_in "$ADDRESS" alex "invented but wrong"
    local cookie
    cookie=$(log_in "$ADDRESS" alex "$ADMIN_PASSWORD") || failed "the admin cannot log in"
    expect "the admin sees the users" answers 200 "$ADDRESS" GET /api/users "$cookie"
    expect "reset the password" in_terminal "$TEMPORARY_PASSWORD" "$TEMPORARY_PASSWORD" \
        -- "$CHECKOUT/deploy/server.sh" reset-password alex
    expect "this ends the session" answers 401 "$ADDRESS" GET /api/session "$cookie"
    refuse "the old password no longer works" log_in "$ADDRESS" alex "$ADMIN_PASSWORD"
    SESSION=$(log_in "$ADDRESS" alex "$TEMPORARY_PASSWORD") || failed "no login after the reset"
    expect "it must be changed first" answers 403 "$ADDRESS" GET /api/rooms "$SESSION"
    expect "both commands are in the audit log" test "$(query "SELECT string_agg(action, ' '
        ORDER BY id) FROM audit_log WHERE actor_id IS NULL AND action <> 'login.failed'")" = \
        "user.created password.reset"
    local session=${SESSION%%; *} device=${SESSION#*; } # two cookies
    expect "there are two different tokens" test "${#session}" -gt 40 -a "${#device}" -gt 40 -a \
        "${session#*=}" != "${device#*=}"
    refuse "passwords and tokens are not in the logs" grep -qE \
        "$ADMIN_PASSWORD|$TEMPORARY_PASSWORD|${session#*=}|${device#*=}" <(
        in_docker logs "$(container api)" 2>&1
        in_docker logs "$(container db)" 2>&1
    )
    expect "no container of a command is left" test -z "$(in_docker ps -aq --filter name=api-run)"
}

test_messages() {
    echo "== Messages"
    {
        reading test_messages 1
        echo "not JSON"
        reading test_messages 2 NaN
        reading test_messages 3 1000
        reading test_messages -60    # in the future
        reading test_messages 900000 # 625 days ago
        reading test_messages 1      # again
        reading test_messages 4
    } | publish
    # The two with a time that does not fit are stored too, because the clock is not trusted yet.
    expect "valid messages are stored once, also after invalid ones" \
        wait_for 10 stored test_messages 4
    reading test_messages 4 | publish
    reading test_messages 5 | publish
    expect "a repeated message is ignored" wait_for 10 stored test_messages 5
    expect "invalid messages are logged" \
        test "$(grep -c "skipping an invalid message" <(in_docker logs "$(container worker)" 2>&1))" -ge 3
    # Too humid for 30 minutes. test_backup needs the ticket. The worker checks once a minute.
    # Normally, readings from before the installation create no ticket, as in the other room.
    query "INSERT INTO rooms (name, humidity_checked_until) VALUES ('test_humid', '2000-01-01')"
    for minute in {131..91}; do reading test_humid_before "$minute" 20.5 71.5; done | publish
    for minute in {31..1}; do reading test_humid "$minute" 20.5 71.5; done | publish
}

test_retention() {
    echo "== Retention"
    query "INSERT INTO rooms (name) VALUES ('test_old');
        INSERT INTO readings SELECT id, now() - days * interval '1 day', 20, 50, 90, -60
        FROM rooms, generate_series(350, 379) AS days WHERE name = 'test_old'"
    in_docker restart "$(container worker)" >/dev/null
    expect "the worker runs again" wait_for 20 healthy worker
    # The unit tests cover when the worker deletes something. This is about its rights.
    expect "nothing is deleted before the clock was right for an hour" stored test_old 30
    quietly in_docker exec "$(container worker)" python -c '
import os
from datetime import UTC, datetime, timedelta
import psycopg
from home_control_room.server.database import connection_options
from home_control_room.server.store import ReadingStore
with psycopg.connect(**connection_options(os.environ)) as connection:
    ReadingStore(connection).delete_older_than(datetime.now(UTC) - timedelta(days=365))'
    expect "readings older than 365 days are deleted" stored test_old 15

    # Clocks may differ by a few minutes. Everything later comes from a wrong clock.
    query "INSERT INTO rooms (name) VALUES ('test_clock');
        INSERT INTO readings SELECT id, date_trunc('minute', now()) + time, 20, 50, 90, -60
        FROM rooms, unnest(ARRAY[interval '4 minutes', '7 minutes', '1 day']) AS time
        WHERE name = 'test_clock';
        UPDATE readings SET clock_was_wrong = true WHERE measured_at > now() + interval '12 hours'"
    expect "the status shows no reading from tomorrow" newest_in_status_is "$(query "
        SELECT min(measured_at) FROM readings JOIN rooms ON rooms.id = room_id
        WHERE name = 'test_clock'")"
    query "DELETE FROM readings USING rooms WHERE id = room_id AND name = 'test_clock';
        DELETE FROM rooms WHERE name = 'test_clock'"
}
newest_in_status_is() {
    quietly script status && grep -q " readings, the newest one from $1\$" "$(output)"
}

test_backup() {
    echo "== Backup and restore"
    local file=$CHECKOUT/data/backups/test.tar.gz before
    expect "the worker has opened a ticket" wait_for 75 has_open_ticket test_humid
    query "INSERT INTO ticket_history (ticket_id, kind, text) VALUES (1, 'comment', 'invented comment');
        UPDATE rooms SET humidity_open_above = 66.5 WHERE name = 'test_humid'"
    before=$(test_data)
    quietly script backup
    quietly script backup "$file"
    refuse "it contains no sessions, known devices and network addresses" \
        grep -qE "sessions|known_devices|login_attempts" <(tar --list --file "$file")
    expect "there is a known device" test "$(query "SELECT count(*) > 0 FROM known_devices")" = t
    expect "only the user can read a backup" test "$(stat -c %a "$file")" = 600
    refuse "a backup is never replaced" quietly script backup "$file"

    reading test_later 1 | publish
    expect "a reading after the backup arrives" wait_for 10 stored test_later 1
    head -c "$(($(stat -c %s "$file") * 3 / 4))" "$file" >"$WORK/incomplete.tar.gz"
    refuse "an incomplete backup is refused" quietly script restore "$WORK/incomplete.tar.gz" --yes
    refuse "another file is refused" quietly script restore "$CHECKOUT/README.md" --yes
    # For a container with 128 MB of memory.
    python3 -c '
import sys, zlib
packer = zlib.compressobj(9, wbits=31)
with open(sys.argv[1], "rb") as backup, open(sys.argv[2], "wb") as bomb:
    bomb.write(packer.compress(zlib.decompress(backup.read(), wbits=31)))
    for _ in range(1000):
        bomb.write(packer.compress(bytes(1_000_000)))
    bomb.write(packer.flush())' "$file" "$WORK/zeros.tar.gz"
    refuse "a file that unpacks to 1 GB is refused" quietly script restore "$WORK/zeros.tar.gz" --yes
    expect "it says why" grep -q "this is not a complete backup" "$(output)"
    in_docker exec "$(container db)" pg_dump --username=hcr_owner --dbname=hcr --schema=hcr \
        --format=custom >"$WORK/old.dump"
    refuse "a backup in the old format is refused" quietly script restore "$WORK/old.dump" --yes
    expect "it says what to do" grep -q "Restore it with that version" "$(output)"
    refuse "a restore needs a confirmation" quietly script restore "$file" </dev/null
    expect "the data is still there" stored test_later 1
    expect "the worker still runs" healthy worker

    test_backup_files

    in_docker rm --force "$(container worker)" "$(container api)" "$(container db)" >/dev/null
    in_docker volume rm "${PROJECT}_db-data" >/dev/null
    quietly script install
    # The collector may already have sent a new reading.
    expect "a new database is empty" test \
        "$(query "SELECT count(*) FROM rooms WHERE name LIKE 'test%'")" = 0
    in_docker stop "$(container worker)" >/dev/null
    reading test_meanwhile 1 | publish
    refuse "without the backup, nobody can log in" log_in "$ADDRESS" alex "$TEMPORARY_PASSWORD"
    quietly script restore "$file" --yes
    expect "only one database is left" test "$(databases)" = hcr
    expect "the API runs again" healthy api
    expect "a session from before the backup does not work" answers 401 "$ADDRESS" GET \
        /api/session "$SESSION"
    expect "no device is known any more" test "$(query "SELECT count(*) FROM known_devices")" = 0
    expect "the user from the backup can log in" quietly log_in "$ADDRESS" alex "$TEMPORARY_PASSWORD"
    expect "a reading that arrived meanwhile is stored" wait_for 20 stored test_meanwhile 1
    query "DELETE FROM readings USING rooms WHERE rooms.id = room_id AND name = 'test_meanwhile'"
    expect "the restored data is the same" test "$(test_data)" = "$before"
    expect "the data was not empty" test "$(wc -l <<<"$before")" -ge 50
    expect "with the limits and the ticket" test \
        "$(grep -cE '"humidity_open_above": 66.5|INC-000001.*invented comment' <<<"$before")" = 32
    expect "and the time from which readings count" grep -q "checked since '20" <<<"$before"
    expect "readings from before the installation created no ticket" test "$(query "SELECT
        (SELECT count(*) FROM readings WHERE room_id = rooms.id) || ' ' ||
        (SELECT count(*) FROM tickets WHERE room_id = rooms.id)
        FROM rooms WHERE name = 'test_humid_before'")" = "41 0"
}

test_backup_files() {
    local file=$CHECKOUT/data/backups/other.tar.gz job
    echo "do not touch" >"$WORK/victim"
    # Names that an older version of the script used, and that others could prepare.
    ln -s "$WORK/victim" "$file.unfinished"
    quietly script backup "$file"
    expect "a prepared link is not used" grep -q "do not touch" "$WORK/victim"
    expect "only the user can read this backup" test "$(stat -c %a "$file")" = 600
    rm "$file" "$file.unfinished"

    ln -s "$WORK/missing" "$file"
    refuse "a broken link is not followed" quietly script backup "$file"
    rm "$file"
    keep_busy "BEGIN; LOCK TABLE hcr.rooms;"
    script backup "$file" >/dev/null 2>&1 &
    job=$!
    unfinished() { compgen -G "$file.unfinished.*" >/dev/null; }
    expect "the backup has begun" wait_for 20 unfinished
    expect "only the user can read it from the start" \
        test "$(stat -c %a "$file".unfinished.*)" = 600
    refuse "only one command runs at a time" quietly script backup
    echo "do not touch" >"$file"
    stop_busy
    refuse "a file that appears meanwhile is not replaced" wait "$job"
    expect "it is unchanged" grep -q "do not touch" "$file"
    refuse "nothing unfinished is left" unfinished
    rm "$file"
}

test_uninstall() {
    echo "== Uninstall"
    quietly script uninstall
    expect "the data is still there" quietly in_docker volume inspect "${PROJECT}_db-data"
    expect "the collector runs without the server" systemctl is-active --quiet "$COLLECTOR"
    refuse "the collector has no settings for it" sudo test -e /etc/home-control-room/mqtt.env
    quietly script uninstall --delete-data
    refuse "containers, volumes, networks and images are gone" grep -q "$PROJECT" <(
        in_docker ps -a
        in_docker volume ls
        in_docker network ls
        in_docker image ls
    )
    expect "the folder of the socket is gone" sudo test ! -e /var/lib/home-control-room
    expect "the passwords are gone" test -z "$(ls "$CHECKOUT/secrets")"
    expect "backups are still there" test -e "$CHECKOUT/data/backups/test.tar.gz"
}

# Until version 4, all programs used the role hcr_app. The tables come from the migrations of that
# version, which never change.
test_old_version() {
    echo "== Update from a version with one role"
    local hash cookie
    hash=$(query "SELECT password_hash FROM users WHERE username = 'alex'")
    query "CREATE DATABASE hcr_old"
    quietly in_docker exec -i -e PGUSER=hcr_owner -e PGDATABASE=hcr_old \
        -e PGPASSWORD="$(secret db_owner_password)" -e HASH="$hash" "$(container worker)" python - <<'PYTHON'
import os
import psycopg
from home_control_room.server.migrate import load_migrations, migrate
with psycopg.connect(autocommit=True) as connection:
    migrate(connection, load_migrations()[:4])
    connection.execute("INSERT INTO hcr.users (username, display_name, role, password_hash, "
        "must_change_password) VALUES ('alex', 'Alex', 'admin', %s, false)", [os.environ["HASH"]])
    connection.execute("INSERT INTO hcr.rooms (name) VALUES ('test_old_version')")
    connection.execute("INSERT INTO hcr.readings VALUES (1, now() - interval '1 day', 20, 50, 90, -60)")
PYTHON

    works() { # works NAME
        expect "$1: the data is there" stored test_old_version 1
        expect "$1: the role of the old version has no rights and no login" test "$(query "
            SELECT (SELECT count(*) FROM information_schema.column_privileges
                WHERE grantee = 'hcr_app' AND table_schema = 'hcr') || ' ' || rolcanlogin
            FROM pg_roles WHERE rolname = 'hcr_app'")" = "0 false"
        cookie=$(log_in "$ADDRESS" alex "$TEMPORARY_PASSWORD") || failed "$1: the user cannot log in"
        expect "$1: the user sees the rooms" answers 200 "$ADDRESS" GET \
            /api/rooms "$cookie"
        reading test_new_version 1 | publish
        expect "$1: new readings arrive" wait_for 20 stored test_new_version 1
    }

    # The same state as after an installation of the old version.
    in_docker stop "$(container worker)" "$(container api)" >/dev/null
    in_docker exec "$(container db)" psql --username=hcr_owner --dbname=postgres --quiet \
        --set=ON_ERROR_STOP=1 --command="DROP DATABASE hcr WITH (FORCE)" \
        --command="ALTER DATABASE hcr_old RENAME TO hcr" \
        --command="DROP ROLE hcr_api, hcr_worker" \
        --command="ALTER ROLE hcr_app LOGIN PASSWORD 'invented old password'"
    rm "$CHECKOUT/secrets/db_api_password" "$CHECKOUT/secrets/db_worker_password"
    echo "invented old password" >"$CHECKOUT/secrets/db_app_password"
    expect "an installation with the old role still works" \
        quietly as_role app "invented old password" "SELECT * FROM hcr.users"
    expect "it can be updated" quietly script install
    works updated
    refuse "the old password does not work any more" \
        quietly as_role app "invented old password" "SELECT 1"
    expect "its file is gone" test ! -e "$CHECKOUT/secrets/db_app_password"
    expect "the backup from before the update can be restored" quietly script restore \
        "$(compgen -G "$CHECKOUT/data/backups/before-update-*")" --yes
    works restored
}

# A new broker keeps messages only after the worker has subscribed.
test_first_start_without_database() {
    echo "== First start without a database"
    in_docker stop "$(container worker)" "$(container mqtt)" "$(container db)" >/dev/null
    in_docker run --rm --volume "${PROJECT}_mqtt-data:/data" --user 1883 --entrypoint sh \
        "$(in_docker inspect -f '{{.Image}}' "$(container mqtt)")" -c 'rm -f /data/*'
    in_docker start "$(container mqtt)" >/dev/null
    expect "the broker is new" wait_for 20 healthy mqtt
    local since
    since=$(date +%s)
    in_docker start "$(container worker)" >/dev/null
    without_database() {
        in_docker logs --since "$since" "$(container worker)" 2>&1 | grep -q "no connection to the database"
    }
    expect "the worker has no database" wait_for 20 without_database
    reading test_first_start 1 | publish
    refuse "a database that does not answer is not a reading" from_collector 0
    in_docker start "$(container db)" >/dev/null
    expect "the reading is not lost" wait_for 40 stored test_first_start 1
}

# from_collector SINCE   whether the real service stored a reading that is not older
from_collector() {
    [[ $(query "SELECT count(*) FROM readings JOIN rooms ON rooms.id = room_id
        WHERE name = 'bedroom' AND measured_at >= to_timestamp($1)") -gt 0 ]]
}

echo "== Install"
git clone --quiet "$REPO" "$CHECKOUT"
install_collector >"$WORK/collector" 2>&1 &
collector_job=$!
# Both scripts create the account if it is missing. The account comes first, then its group.
account_is_complete() { [[ $(id -Gn "$COLLECTOR" 2>/dev/null) == "$COLLECTOR" ]]; }
wait_for 20 account_is_complete
expect "install the server" quietly script install
expect "it says how to create the first user" grep -q "server.sh create-admin" "$(output)"
wait "$collector_job" || { cat "$WORK/collector" >&2 && failed "install the collector"; }
secrets_before=$(cat "$CHECKOUT"/secrets/*)
pid=$(collector_property MainPID)
unit=/etc/systemd/system/$COLLECTOR.service
sudo sed -i.original '/^EnvironmentFile=/d' "$unit" # as in versions before the server
refuse "a collector that is too old for the server is noticed" quietly script install
expect "it says what to do" grep -q "deploy/govee-service.sh install" "$(output)"
expect "nothing was changed" test "$(collector_property MainPID)" = "$pid"
sudo mv "$unit.original" "$unit"
expect "install again" quietly script install
expect "the passwords are the same" test "$(cat "$CHECKOUT"/secrets/*)" = "$secrets_before"
expect "the collector was restarted" test "$(collector_property MainPID)" != "$pid"

test_demo >"$WORK/demo" 2>&1 &
demo_job=$!
test_containers
test_access
test_users
test_messages
test_retention
test_backup
test_old_version
test_first_start_without_database
# From now on, somebody imitates the sensor. Not earlier: the test client has the same login as
# the collector, so the two throw each other out. With more messages from the collector, `publish`
# would have to send again more often.
sudo systemctl kill --signal=USR2 fake-bluez

echo "== Demo with failures"
demo_result=0
wait "$demo_job" || demo_result=$?
cat "$WORK/demo"
((demo_result == 0)) || exit 1

echo "== Collector service"
expect "its sandbox is unchanged" \
    test "$(collector_property PrivateNetwork) $(collector_property RestrictAddressFamilies)" = \
    "yes AF_UNIX"
# Each installation of the server restarts it. The first reading comes 60 seconds later.
collector_start=$(date -d "$(collector_property ActiveEnterTimestamp)" +%s)
expect "its readings arrive in the database" \
    wait_for "$((collector_start + 90 - $(date +%s)))" from_collector "$collector_start"
false_readings() {
    [[ $(query "SELECT count(*) FROM readings JOIN rooms ON rooms.id = room_id
        WHERE name = 'bedroom' AND temperature <> 20.5") != 0 ]]
}
refuse "false readings from another device are not stored" false_readings
rejection_noted() {
    [[ $(query "SELECT name FROM rooms WHERE last_rejected_at > now() - interval '3 minutes'") == bedroom ]]
}
expect "but the server knows about them" wait_for 10 rejection_noted
expect "it was not restarted by an error" test "$(collector_property NRestarts)" = 0

test_uninstall
"$CHECKOUT/deploy/govee-service.sh" uninstall >/dev/null
sudo systemctl stop fake-bluez
echo "All server tests passed in $SECONDS seconds."
