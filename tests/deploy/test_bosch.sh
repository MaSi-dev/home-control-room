#!/bin/bash
# Tests the collector for a Bosch controller: the pairing in a terminal, its container and files,
# updates, and how to remove it again. The controller is invented and runs next to the containers.
# Like test_server.sh, it needs a throwaway Debian 13 system and must NEVER run on the real Pi.
#
# shellcheck disable=SC2218 # a false alarm of version 0.11 for $(functions) that are used twice

set -euo pipefail

# shellcheck source=tests/deploy/helpers.sh
source "$(dirname "${BASH_SOURCE[0]}")/helpers.sh"
FOLDER=/etc/home-control-room/bosch
CONTROLLER=$WORK/controller
REQUESTS=$WORK/requests
CONTROLLER_ID=00-00-5e-00-53-10
PASSWORD="invented password"
ADDRESS=$(hostname -I | cut -d' ' -f1)
CTRL_C=$'\003'

says() { grep -qF -- "$1" "$(output)"; }
running() { healthy api && healthy worker && healthy mqtt; }
exists() { in_docker inspect "$(container "$1")" >/dev/null 2>&1; }
container_id() { in_docker inspect -f '{{.Id}}' "$(container "$1")"; }
network_exists() { in_docker network inspect "${PROJECT}_bosch" >/dev/null 2>&1; }
no_trace() { ! exists bosch && ! network_exists && sudo test ! -e "$FOLDER"; }
# pair ANSWER...   in a terminal, like a person
pair() {
    quietly python3 "$REPO/tests/support/terminal.py" "$@" -- "$CHECKOUT/deploy/server.sh" pair-bosch
}
start_controller() {
    "$REPO/.venv/bin/python" "$REPO/tests/support/bosch_controller.py" "$CONTROLLER" >>"$REQUESTS" &
    CONTROLLER_PID=$!
    controller_runs() { (exec 4<>"/dev/tcp/$ADDRESS/8443") 2>/dev/null; }
    wait_for 10 controller_runs || failed "the controller does not start"
}
stop_controller() {
    kill "$CONTROLLER_PID"
    wait "$CONTROLLER_PID" || true
}
# rooms_since SECONDS   the rooms whose heating has reported something since then
rooms_since() {
    query "SELECT string_agg(DISTINCT name, ' ' ORDER BY name) FROM heating_readings
        JOIN rooms ON rooms.id = room_id WHERE measured_at >= to_timestamp($1)"
}
reported() { [[ $(rooms_since "$1") == "$2" ]]; }
files() { sudo find "$FOLDER" -mindepth 1 -printf '%f\n' | sort; }

test_without_controller() {
    echo "== Without a controller"
    expect "everything runs" running
    expect "nothing of it exists" no_trace
    refuse "the installation does not talk about it" grep -qi bosch "$(output)"
    refuse "the pairing needs a terminal" quietly script pair-bosch </dev/null
    expect "it says why" says "run this in a terminal"
    expect "there is nothing to remove" quietly script unpair-bosch
    expect "it says so" says "There is no pairing"
    refuse "a person can stop the pairing" pair "$CTRL_C"
    expect "nothing of it is left" no_trace
}

# Our program trusts only the authority of Bosch, and the invented controller has another one.
test_unknown_controller() {
    echo "== A controller that is not from Bosch"
    refuse "the pairing stops" pair "$ADDRESS" ""
    expect "it says why" says "this may be a wrong controller"
    refuse "the password was never asked" says "System password of the controller"
    expect "the controller got no request" test ! -s "$REQUESTS"
    expect "nothing is left" no_trace
}

# From now on, the server is built with the authority of the invented controller.
trust_the_controller() {
    local fingerprint package=$CHECKOUT/src/home_control_room/collectors/bosch
    fingerprint=$(openssl x509 -in "$CONTROLLER/root.crt" -outform DER | sha256sum | cut -d' ' -f1)
    cp "$CONTROLLER/root.crt" "$package/root_ca.crt"
    sed -i "s/^ROOT_SHA256 = .*/ROOT_SHA256 = \"$fingerprint\"/" "$package/connection.py"
    quietly script install
}

test_pairing() {
    echo "== Pairing"
    local since installed=$CHECKOUT/data/installed/compose.yaml
    sed -i.original 's/profiles: \[bosch\]/profiles: [other]/' "$installed"
    refuse "a server from before this version cannot do it" pair "$ADDRESS"
    expect "it says what to do" says "the running server is too old for this"
    mv "$installed.original" "$installed"

    since=$(date +%s)
    query "INSERT INTO rooms (name) VALUES ('bathroom')"
    # Not every room must be used. The first password is wrong.
    expect "pair with two of three rooms" pair "$ADDRESS" "" y "invented but wrong" "$PASSWORD" \
        "" - ""
    expect "it showed the ID of the controller" says "$CONTROLLER_ID"
    expect "it suggests the rooms that the server knows" says "Rooms until now: bathroom"
    refuse "it did not show the password" says "$PASSWORD"
    expect "the collector runs" healthy bosch
    expect "its values arrive in the database" wait_for 20 reported "$since" "bathroom bedroom"
    expect "they make sense" test "$(query "SELECT count(*) FROM heating_readings
        WHERE temperature NOT BETWEEN 15 AND 25 OR target_temperature NOT BETWEEN 15 AND 25
        OR valve_position IS NULL")" = 0
}

test_files() {
    echo "== Files and rights"
    local file
    expect "the folder is private" test "$(sudo stat -c '%a %u %g' "$FOLDER")" = "700 10003 10003"
    expect "there are three files" test "$(files | wc -l)" = 3
    for file in $(files); do
        expect "only the container can read ${file/oss_*./the }" \
            test "$(sudo stat -c '%a %u' "$FOLDER/$file")" = "400 10003"
    done
    refuse "it cannot change them" in_docker exec "$(container bosch)" touch /run/bosch/file
    expect "it has few permissions, limits and no port" test "$(in_docker inspect -f \
        '{{.HostConfig.ReadonlyRootfs}} {{.HostConfig.CapDrop}} {{.HostConfig.SecurityOpt}} {{.HostConfig.RestartPolicy.Name}} {{.HostConfig.PortBindings}} {{gt .HostConfig.Memory 0}} {{.Config.User}}' \
        "$(container bosch)")" = \
        "true [ALL] [no-new-privileges:true] unless-stopped map[] true 10003:10003"
    expect "nobody else is in its network" test "$(in_docker network inspect -f \
        '{{range .Containers}}{{.Name}} {{end}}' "${PROJECT}_bosch")" = "$(container bosch) "
    expect "the network with the database still has no way out" \
        test "$(in_docker network inspect -f '{{.Internal}}' "${PROJECT}_internal")" = true
    refuse "the worker cannot reach the controller" in_docker exec "$(container worker)" python -c \
        "import socket; socket.create_connection(('$ADDRESS', 8444), 3)"

    file=$WORK/traces
    in_docker inspect "$(container bosch)" "$(container worker)" "$(container mqtt)" >"$file"
    for service in bosch worker mqtt db; do
        in_docker logs "$(container "$service")" >>"$file" 2>&1
    done
    query "SELECT to_jsonb(heating_readings), to_jsonb(rooms) FROM heating_readings, rooms" >>"$file"
    refuse "the password, the address, the ID, our key and names are nowhere else" grep -qiF \
        -e "$PASSWORD" -e "$ADDRESS" -e "$CONTROLLER_ID" -e "$(files | grep '\.key$')" \
        -e Schlafzimmer -e "$(secret mqtt_bosch_password)" "$file"
}

# The broker allows one connection for each login, so the collector is stopped meanwhile.
test_topics() {
    echo "== Rights in the broker"
    local password topic result=0
    password=$(secret mqtt_bosch_password)
    in_docker stop "$(container bosch)" >/dev/null
    # 135 is the answer "not authorized" of MQTT 5.
    for topic in hcr/readings/bedroom hcr/heating/other hcr/other; do
        expect "the collector cannot send to $topic" grep -q "RC:135" \
            <(as_user bosch "$password" mosquitto_pub -d -q 1 -t "$topic" -m x 2>&1)
    done
    # The broker accepts the subscription, but passes nothing on. 27 means that nothing came.
    quietly as_user bosch "$password" mosquitto_rr -q 1 -W 3 -t hcr/heating/bosch \
        -e hcr/heating/bosch -m x || result=$?
    expect "it cannot read messages" test "$result" = 27
    expect "the sensors cannot send values of the heating" grep -q "RC:135" <(as_user collector \
        "$(secret mqtt_collector_password)" mosquitto_pub -d -q 1 -t hcr/heating/bosch -m x 2>&1)
    in_docker start "$(container bosch)" >/dev/null
    expect "the collector runs again" wait_for 20 healthy bosch
}

test_other_rooms() {
    echo "== Choose the rooms again"
    local before since
    before=$(files)
    since=$(date +%s)
    expect "with the same pairing" pair y "" "" living_room ""
    expect "all three report" wait_for 20 reported "$since" "bathroom bedroom living_room"
    expect "the key is the same" test "$(files)" = "$before"
    refuse "stop in the middle" pair y "" "$CTRL_C"
    expect "it says what happens now" says "The collector runs with what was saved last."
    expect "the collector still runs" healthy bosch
}

# Whether the collector and the API are from the same version.
same_version() {
    [[ $(in_docker inspect -f '{{.Config.Image}}' "$(container bosch)") == \
        $(in_docker inspect -f '{{.Config.Image}}' "$(container api)") ]]
}
one_version() { [[ $(find "$CHECKOUT/data/versions" -mindepth 1 -maxdepth 1 | wc -l) == 1 ]]; }
# With this, the worker ends at once.
break_worker() { sed -i 's/^READINGS_RETENTION_DAYS=.*/READINGS_RETENTION_DAYS=5/' "$CHECKOUT/.env"; }
repair_worker() { sed -i 's/^READINGS_RETENTION_DAYS=.*/READINGS_RETENTION_DAYS=365/' "$CHECKOUT/.env"; }

test_updates() {
    echo "== Updates"
    local before key backup=$CHECKOUT/data/backups/heating.tar.gz
    before=$(container_id bosch)
    break_worker
    refuse "an update whose worker does not start fails" quietly script install
    expect "the version from before runs again" says "The version from before runs again"
    expect "the collector was not touched" test "$(container_id bosch)" = "$before"
    expect "and it runs" healthy bosch
    repair_worker

    stop_controller
    expect "an update does not need the controller" quietly script install
    refuse "it is no fault" says "the collector for the Bosch controller does not"
    refuse "the collector is a new one" test "$(container_id bosch)" = "$before"
    expect "from the new version" same_version
    expect "it waits for the controller" healthy bosch
    expect "nothing of the old version is left" one_version

    key=$(sudo find "$FOLDER" -name '*.key' -exec sed -n 2p {} \;) # its first line
    quietly script backup "$backup"
    gzip -dc "$backup" >"$WORK/backup"
    expect "the backup has the heating" grep -qa heating_readings "$WORK/backup"
    refuse "the key and the address are not in the backup or in the folder of the version" \
        sudo grep -rqaF -e "$key" -e "$ADDRESS" -e "$CONTROLLER_ID" \
        "$WORK/backup" "$CHECKOUT/data"
}

test_broken_collector() {
    echo "== A collector that does not work"
    local backup=$CHECKOUT/data/backups/heating.tar.gz
    sudo mv "$FOLDER/settings.json" "$FOLDER/other.json"
    expect "an update works also with broken files" quietly script install
    expect "it says what does not work" says "the collector for the Bosch controller does not"
    expect "it says what to do" says "run deploy/server.sh pair-bosch again, or unpair-bosch"
    expect "everything else runs" running
    break_worker
    refuse "an update whose worker does not start fails" quietly script install
    expect "the version from before runs again" says "The version from before runs again"
    expect "with everything else" running
    repair_worker
    expect "a restore works" quietly script restore "$backup" --yes
    expect "everything else runs" running
    sudo mv "$FOLDER/other.json" "$FOLDER/settings.json"

    sudo mv "$FOLDER" "$FOLDER.other"
    expect "an update works also without the folder" quietly script install
    expect "it says it too" says "the collector for the Bosch controller does not"
    expect "everything else runs" running
    expect "Docker did not create the folder" sudo test ! -e "$FOLDER"
    sudo mv "$FOLDER.other" "$FOLDER"
    expect "the next update repairs the collector" quietly script install
    expect "it runs" healthy bosch
    expect "from the new version" same_version
    expect "nothing of the old versions is left" one_version
}

# This controller has lost its memory, so it does not know our key any more.
test_new_pairing() {
    echo "== Pair again"
    local before since
    before=$(files)
    start_controller
    since=$(date +%s)
    # The names fit to those in the controller, so Enter takes them again.
    expect "with a new key" pair n "" "" y "$PASSWORD" "" "" ""
    expect "the values arrive" wait_for 20 reported "$since" "bathroom bedroom living_room"
    refuse "the key is new" test "$(files)" = "$before"
    expect "the old one is deleted" test "$(files | wc -l)" = 3
}

test_removal() {
    echo "== Remove it"
    local since name
    quietly script uninstall
    refuse "the container is gone" exists bosch
    expect "the pairing is still there" test "$(files | wc -l)" = 3
    since=$(date +%s)
    expect "install the server again" quietly script install
    expect "the collector runs again without a new pairing" \
        wait_for 20 reported "$since" "bathroom bedroom living_room"

    name=$(files | sed -n 's/\.key$//p')
    expect "remove the collector" quietly script unpair-bosch
    expect "it says what is left to do in the Bosch app" says "$name"
    expect "nothing of it is left" no_trace
    expect "the values from before are still there" reported "$since" "bathroom bedroom living_room"
    expect "the server still runs" running
    expect "an update does not bring it back" quietly script install
    expect "there is no trace of it" no_trace

    expect "pair again" pair "$ADDRESS" "" y "$PASSWORD" "" "" ""
    quietly script uninstall
    expect "remove the collector after the server" quietly script unpair-bosch
    expect "it says what is left to do in the Bosch app" says "Management > Mobile devices"
    expect "nothing of it is left" no_trace
    expect "install the server again" quietly script install
    expect "pair again" pair "$ADDRESS" "" y "$PASSWORD" "" "" ""
    quietly script uninstall --delete-data
    expect "it says what is left to do in the Bosch app" says "Management > Mobile devices"
    expect "nothing of it is left" no_trace
    expect "the folder of our settings is gone too" sudo test ! -e "$(dirname "$FOLDER")"
    refuse "containers, volumes, networks and images are gone" grep -q "$PROJECT" <(
        in_docker ps -a
        in_docker volume ls
        in_docker network ls
        in_docker image ls
    )
}

test_requests() {
    echo "== What the controller was asked"
    sort "$REQUESTS" | uniq -c
    expect "only what reads, long polling and the pairing" test "$(sort -u "$REQUESTS")" = \
        "GET /smarthome/devices
GET /smarthome/rooms
GET /smarthome/services
POST /remote/json-rpc
POST /smarthome/clients"
}

echo "== Install"
git clone --quiet "$REPO" "$CHECKOUT"
"$REPO/.venv/bin/python" "$REPO/tests/support/bosch_controller.py" "$CONTROLLER" --create
touch "$REQUESTS"
start_controller
trap 'kill "$CONTROLLER_PID" 2>/dev/null || true' EXIT
expect "install the server" quietly script install
test_without_controller
test_unknown_controller
expect "install a version that trusts the invented controller" trust_the_controller
test_pairing
test_files
test_topics
test_other_rooms
test_updates
test_broken_collector
test_new_pairing
test_removal
test_requests
echo "All tests of the Bosch collector passed in $SECONDS seconds."
