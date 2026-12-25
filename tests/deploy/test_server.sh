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

[[ ${THROWAWAY_SYSTEM:-} == yes ]] || {
    echo "This test changes the system. Set THROWAWAY_SYSTEM=yes only on a test machine." >&2
    exit 1
}
if [[ -e /opt/home-control-room || -e /etc/home-control-room || -d /sys/class/bluetooth ]]; then
    echo "This is not a clean test machine." >&2
    exit 1
fi

COLLECTOR=govee-collector
SOCKET=/var/lib/home-control-room/mqtt/mqtt.sock
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
WORK=$(mktemp -d)
CHECKOUT=$WORK/checkout
DOCKER=(docker)
docker version >/dev/null 2>&1 || DOCKER=(sudo docker)

passed() { echo "ok: $*"; }
failed() {
    echo "FAILED: $*" >&2
    in_docker logs --tail 15 "$(container worker)" >&2 || true
    exit 1
}
expect() { # expect DESCRIPTION COMMAND...
    local description=$1
    shift
    if "$@"; then passed "$description"; else failed "$description"; fi
}
refuse() { # the command must fail
    local description=$1
    shift
    if "$@"; then failed "$description"; else passed "$description"; fi
}
wait_for() { # wait_for SECONDS COMMAND...
    local end=$((SECONDS + $1))
    shift
    until "$@"; do
        ((SECONDS < end)) || return 1
        sleep 0.5
    done
}

PROJECT=home-control-room # the other one is hcr-demo
script() { "$CHECKOUT/deploy/server.sh" "$@"; }
# The demo runs at the same time, so each project has its own file.
output() { echo "$WORK/output-$PROJECT"; }
quietly() {
    local result=0
    "$@" >"$(output)" 2>&1 || result=$?
    ((result == 0)) || cat "$(output)" >&2
    return "$result"
}
in_docker() { "${DOCKER[@]}" "$@"; }
container() { echo "$PROJECT-$1-1"; }
query() {
    in_docker exec -i "$(container db)" psql --username=hcr_owner --dbname=hcr --no-psqlrc \
        --quiet --tuples-only --no-align --command="SET search_path = hcr" --command="$1"
}
# as_user USER PASSWORD TOOL ARGUMENT...   an MQTT client in the container of the broker
as_user() {
    local user=$1 password=$2 tool=$3
    shift 3
    in_docker exec -i "$(container mqtt)" "$tool" -V 5 -u "$user" -P "$password" "$@"
}
secret() { cat "$CHECKOUT/secrets/$1"; }
publish() { # sends each line of its input as a message
    as_user collector "$(secret mqtt_collector_password)" mosquitto_pub \
        -t hcr/readings/test -q 1 -l
}
# reading ROOM MINUTES_AGO [TEMPERATURE]
# "Ago" counts from the start of the test. So the same number always means the same reading.
START=$(date +%s)
reading() {
    printf '{"time": "%s", "room": "%s", "temperature": %s, "humidity": 50.0, "battery": 90, "rssi": -60}\n' \
        "$(date -u -d "@$((START - 60 * $2))" +%Y-%m-%dT%H:%M:00Z)" "$1" "${3:-20.5}"
}
stored() { # stored ROOM COUNT
    [[ $(query "SELECT count(*) FROM readings JOIN rooms ON rooms.id = room_id WHERE name = '$1'") == "$2" ]]
}
# The tests use rooms whose names start with test. The collector may add others at any time.
test_data() {
    query "SELECT rooms.*, readings.* FROM readings JOIN rooms ON rooms.id = room_id
        WHERE name LIKE 'test%' ORDER BY name, measured_at"
}
healthy() { [[ $(in_docker inspect -f '{{.State.Health.Status}}' "$(container "$1")") == healthy ]]; }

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
        FROM readings JOIN rooms ON rooms.id = room_id" | tr '|' ' ' | sort
}
all_stored() { [[ $(simulated) == "$(stored_simulation)" ]]; }

test_demo() {
    PROJECT=hcr-demo
    expect "the demo starts next to a real installation" quietly script demo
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
# 135 is the answer "not authorized" of MQTT 5.
refused_by_broker() { grep -q "RC:135" <(as_user "$@" -d 2>&1); }

# Whether a restore left one of its databases behind.
leftovers() { [[ $(query "SELECT count(*) FROM pg_database WHERE datname LIKE 'hcr\_%'") != 0 ]]; }

# keep_busy STATEMENTS   an open connection to the database that holds back other commands
keep_busy() {
    in_docker exec --detach "$(container db)" \
        psql --username=hcr_owner --dbname=hcr --command="$1 SELECT pg_sleep(60)"
    wait_for 10 busy
}
busy() { [[ $(query "SELECT count(*) FROM pg_stat_activity WHERE wait_event = 'PgSleep'") == 1 ]]; }
stop_busy() {
    query "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE wait_event = 'PgSleep'" \
        >/dev/null
}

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
    for service in mqtt db worker; do
        settings=$(in_docker inspect -f '{{.HostConfig.ReadonlyRootfs}} {{.HostConfig.CapDrop}}
            {{.HostConfig.SecurityOpt}} {{.HostConfig.RestartPolicy.Name}} {{.HostConfig.PortBindings}}
            {{gt .HostConfig.Memory 0}} {{index .HostConfig.LogConfig.Config "max-size"}}' \
            "$(container "$service")" | tr -s ' \n' ' ')
        expect "$service has few permissions, limits and no published port" test "$settings" = \
            "true [ALL] [no-new-privileges:true] unless-stopped map[] true 5m "
        refuse "$service does not run as root" \
            test "$(in_docker exec "$(container "$service")" id -u)" = 0
    done
    expect "the network has no way out" \
        test "$(in_docker network inspect -f '{{.Internal}}' "${PROJECT}_internal")" = true

    local name file=$WORK/traces
    in_docker inspect "$(container mqtt)" "$(container db)" "$(container worker)" >"$file"
    in_docker history --no-trunc "$PROJECT-server" >>"$file"
    for service in mqtt db worker; do in_docker logs "$(container "$service")" >>"$file" 2>&1; done
    for name in db_owner_password db_app_password mqtt_collector_password mqtt_worker_password; do
        refuse "$name is not in settings, logs or the image" grep -qF "$(secret "$name")" "$file"
    done
    expect "other users cannot read the secrets" test "$(stat -c %a "$CHECKOUT/secrets")" = 700
    expect "Git ignores all created files" test -z "$(git -C "$CHECKOUT" status --porcelain)"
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

    as_app() {
        in_docker exec -e PGPASSWORD="$1" "$(container db)" \
            psql --host=db --username=hcr_app --dbname=hcr --command="$2"
    }
    refuse "the database needs a password" quietly as_app wrong "SELECT 1"
    expect "programs can read" quietly as_app "$(secret db_app_password)" "SELECT * FROM hcr.readings"
    refuse "programs cannot change the tables" quietly as_app "$(secret db_app_password)" \
        "ALTER TABLE hcr.readings ADD COLUMN x integer"
    expect "PostgreSQL says why" grep -q "must be owner of table readings" "$(output)"
    refuse "the database checks names" quietly as_app "$(secret db_app_password)" \
        "INSERT INTO hcr.rooms (name) VALUES (repeat('private', 20))"
    in_docker logs "$(container db)" >"$(output)" 2>&1
    expect "its log contains the error" grep -q "violates check constraint" "$(output)"
    refuse "its log contains no data" grep -q "private" "$(output)"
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
    expect "valid messages are stored once, also after invalid ones" \
        wait_for 10 stored test_messages 2
    reading test_messages 4 | publish
    reading test_messages 5 | publish
    expect "a repeated message is ignored" wait_for 10 stored test_messages 3
    expect "invalid messages are logged" \
        test "$(grep -c "skipping an invalid message" <(in_docker logs "$(container worker)" 2>&1))" = 5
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
}

test_backup() {
    echo "== Backup and restore"
    local file=$CHECKOUT/data/backups/test.dump before
    before=$(test_data)
    quietly script backup
    quietly script backup "$file"
    expect "only the user can read a backup" test "$(stat -c %a "$file")" = 600
    refuse "a backup is never replaced" quietly script backup "$file"

    reading test_later 1 | publish
    expect "a reading after the backup arrives" wait_for 10 stored test_later 1
    head -c "$(($(stat -c %s "$file") * 3 / 4))" "$file" >"$WORK/incomplete.dump"
    refuse "an incomplete backup is refused" quietly script restore "$WORK/incomplete.dump" --yes
    refuse "another file is refused" quietly script restore "$CHECKOUT/README.md" --yes
    refuse "a restore needs a confirmation" quietly script restore "$file" </dev/null

    test_backup_files
    test_bad_backups "$file"

    in_docker rm --force "$(container worker)" "$(container db)" >/dev/null
    in_docker volume rm "${PROJECT}_db-data" >/dev/null
    quietly script install
    expect "a new database is empty" test "$(query "SELECT count(*) FROM readings")" = 0
    in_docker stop "$(container worker)" >/dev/null
    reading test_meanwhile 1 | publish
    quietly script restore "$file" --yes
    refuse "only one database is left" leftovers
    expect "a reading that arrived meanwhile is stored" wait_for 20 stored test_meanwhile 1
    query "DELETE FROM readings USING rooms WHERE rooms.id = room_id AND name = 'test_meanwhile'"
    expect "the restored data is the same" test "$(test_data)" = "$before"
    expect "the data was not empty" test "$(wc -l <<<"$before")" -ge 19
}

test_backup_files() {
    local file=$CHECKOUT/data/backups/other.dump job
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

# Backups that are complete, but do not fit this version. The old data must survive each of them.
test_bad_backups() {
    local good=$1 undo
    undo=$(query "SELECT 'DELETE FROM schema_migrations;' || string_agg(format(
        'INSERT INTO schema_migrations VALUES (%L, %L, %L, %L)', version, name, checksum,
        applied_at), ';') FROM schema_migrations")
    query "INSERT INTO schema_migrations SELECT max(version) + 1, 'newer', '' FROM schema_migrations"
    quietly script backup "$WORK/newer.dump"
    query "$undo; UPDATE schema_migrations SET checksum = 'other'"
    quietly script backup "$WORK/changed.dump"
    query "DELETE FROM schema_migrations"
    quietly script backup "$WORK/failing.dump"
    query "$undo"
    reading test_later 2 | publish
    expect "another reading arrives" wait_for 10 stored test_later 2

    local problem name text
    for problem in "newer:Install a newer version of the program" \
        "changed:0001_readings.sql was changed" 'failing:relation "rooms" already exists'; do
        name=${problem%%:*} text=${problem#*:}
        refuse "a $name backup is refused" quietly script restore "$WORK/$name.dump" --yes
        expect "it says why" grep -q "$text" "$(output)"
        expect "the old data is still there" stored test_later 2
        refuse "nothing is left behind" leftovers
    done
    expect "the worker runs again" wait_for 20 healthy worker

    # Killed in the middle. The open connection makes sure that it cannot finish before.
    keep_busy ""
    script restore "$good" --yes >"$(output)" 2>&1 &
    expect "the restore has begun" wait_for 20 leftovers
    pkill -KILL -f "$CHECKOUT/deploy/server.sh restore"
    wait "$!" 2>/dev/null || true
    expect "the old data survives an interruption" stored test_later 2
    stop_busy
    wait_for 20 flock --nonblock /etc true
    quietly script install
    refuse "install cleans up" leftovers
    expect "the data is still there" stored test_later 2
    expect "the worker runs again after it" wait_for 20 healthy worker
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
    expect "backups are still there" test -e "$CHECKOUT/data/backups/test.dump"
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
wait_for 20 getent passwd "$COLLECTOR" >/dev/null # both scripts create it if it is missing
expect "install the server" quietly script install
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
test_messages
test_retention
test_backup
test_first_start_without_database
# From now on, somebody imitates the sensor. Not earlier: the collector would then use its
# connection to the broker more often, and disturb the test client that has the same login.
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
