#!/bin/bash
# Tests the collector for an IKEA gateway: the pairing in a terminal, its container and files,
# updates, and how to remove it again. The gateway is invented and runs next to the containers.
# Like test_server.sh, it needs a throwaway Debian 13 system and must NEVER run on the real Pi.
#
# shellcheck disable=SC2218 # a false alarm of version 0.11 for $(functions) that are used twice

set -euo pipefail

# shellcheck source=tests/deploy/helpers.sh
source "$(dirname "${BASH_SOURCE[0]}")/helpers.sh"
FOLDER=/etc/home-control-room/ikea
REQUESTS=$WORK/requests
CODE=Invented1234Code # as in simulator.py
ADDRESS=$(hostname -I | cut -d' ' -f1)
CTRL_C=$'\003'

says() { grep -qF -- "$1" "$(output)"; }
running() { healthy api && healthy worker && healthy mqtt; }
exists() { in_docker inspect "$(container "$1")" >/dev/null 2>&1; }
container_id() { in_docker inspect -f '{{.Id}}' "$(container "$1")"; }
network_exists() { in_docker network inspect "${PROJECT}_ikea" >/dev/null 2>&1; }
no_trace() { ! exists ikea && ! network_exists && sudo test ! -e "$FOLDER"; }
# pair ANSWER...   in a terminal, like a person
pair() {
    quietly python3 "$REPO/tests/support/terminal.py" "$@" -- "$CHECKOUT/deploy/server.sh" pair-ikea
}
start_gateway() {
    "$REPO/.venv/bin/python" "$REPO/tests/support/tradfri_gateway.py" "$ADDRESS" >>"$REQUESTS" &
    GATEWAY=$!
    gateway_runs() { grep -q ':1634 ' /proc/net/udp; } # the port 5684
    wait_for 10 gateway_runs || failed "the gateway does not start"
}
stop_gateway() {
    kill "$GATEWAY"
    wait "$GATEWAY" || true
}
# lights_since SECONDS   the lights that have reported something since then
lights_since() {
    query "SELECT string_agg(DISTINCT name || '/' || light, ', ' ORDER BY name || '/' || light)
        FROM light_states JOIN rooms ON rooms.id = room_id WHERE confirmed_at >= to_timestamp($1)"
}
reported() { [[ $(lights_since "$1") == "$2" ]]; }
THREE="bathroom/Mirror, bedroom/Night light, living_room/Ceiling"
ALL="$THREE, living_room/Reading lamp"
# state LIGHT   whether it is reachable and on, and its brightness, for each row
state() {
    query "SELECT is_reachable, is_on, brightness FROM light_states WHERE light = '$1' ORDER BY changed_at"
}
has_state() { [[ $(state "$1") == "$2" ]]; }
files() { sudo find "$FOLDER" -mindepth 1 -printf '%f\n' | sort; }
log_says() { in_docker logs "$(container ikea)" 2>&1 | grep -qF -- "$1"; }

test_without_gateway() {
    echo "== Without a gateway"
    expect "everything runs" running
    expect "nothing of it exists" no_trace
    refuse "the installation does not talk about it" grep -qi ikea "$(output)"
    refuse "the pairing needs a terminal" quietly script pair-ikea </dev/null
    expect "it says why" says "run this in a terminal"
    expect "there is nothing to remove" quietly script unpair-ikea
    expect "it says so" says "There is no pairing with the IKEA gateway."
    refuse "a person can stop the pairing" pair "$CTRL_C"
    expect "nothing of it is left" no_trace
}

test_pairing() {
    echo "== Pairing"
    local since installed=$CHECKOUT/data/installed/compose.yaml
    sed -i.original 's/profiles: \[ikea\]/profiles: [other]/' "$installed"
    refuse "a server from before this version cannot do it" pair "$ADDRESS"
    expect "it says what to do" says "the running server is too old for this"
    mv "$installed.original" "$installed"

    since=$(date +%s)
    query "INSERT INTO rooms (name) VALUES ('bathroom')"
    # Not every light must be used. The first code is wrong.
    expect "pair with three of four lights" pair "$ADDRESS" Wrong1234Letters "$CODE" \
        living_room "" - bedroom "Night light" bathroom ""
    expect "it noticed the wrong code" says "The gateway did not accept this code"
    expect "it suggests the rooms that the server knows" says "Rooms until now: bathroom"
    refuse "it did not show the code" says "$CODE"
    expect "the collector runs" healthy ikea
    expect "its lights arrive in the database" wait_for 20 reported "$since" "$THREE"
    expect "one is on, with its brightness" has_state Ceiling "t|t|60"
    expect "one is on and cannot be dimmed" has_state Mirror "t|t|"
    expect "one is not reachable, and not on" has_state "Night light" "f||"
}

test_changes() {
    echo "== Changes"
    in_docker restart "$(container ikea)" >/dev/null # it asks at once
    expect "the collector runs again" wait_for 20 healthy ikea
    kill -USR1 "$GATEWAY"
    # It asks every 60 seconds.
    expect "a light that was switched off gets a new row" \
        wait_for 75 has_state Ceiling "$(printf 't|t|60\nt|f|')"
    expect "a light without a change does not" has_state Mirror "t|t|"
    expect "but it was confirmed" test "$(query "SELECT confirmed_at - changed_at > interval '50 s'
        FROM light_states WHERE light = 'Mirror'")" = t
}

test_files() {
    echo "== Files and rights"
    local file
    expect "the folder is private" test "$(sudo stat -c '%a %u %g' "$FOLDER")" = "700 10004 10004"
    expect "there are two files" test "$(files | wc -l)" = 2
    for file in $(files); do
        expect "only the container can read ${file/hcr-*./the }" \
            test "$(sudo stat -c '%a %u' "$FOLDER/$file")" = "400 10004"
    done
    refuse "it cannot change them" in_docker exec "$(container ikea)" touch /run/ikea/file
    expect "it has few permissions, limits and no port" test "$(in_docker inspect -f \
        '{{.HostConfig.ReadonlyRootfs}} {{.HostConfig.CapDrop}} {{.HostConfig.SecurityOpt}} {{.HostConfig.RestartPolicy.Name}} {{.HostConfig.PortBindings}} {{gt .HostConfig.Memory 0}} {{.Config.User}}' \
        "$(container ikea)")" = \
        "true [ALL] [no-new-privileges:true] unless-stopped map[] true 10004:10004"
    expect "nobody else is in its network" test "$(in_docker network inspect -f \
        '{{range .Containers}}{{.Name}} {{end}}' "${PROJECT}_ikea")" = "$(container ikea) "
    local connect="import socket; socket.socket(type=socket.SOCK_DGRAM).connect(('$ADDRESS', 5684))"
    expect "it has a way to the gateway" in_docker exec "$(container ikea)" python -c "$connect"
    refuse "the worker has none" in_docker exec "$(container worker)" python -c "$connect"

    file=$WORK/traces
    in_docker inspect "$(container ikea)" "$(container worker)" "$(container mqtt)" >"$file"
    for service in ikea worker mqtt db; do
        in_docker logs "$(container "$service")" >>"$file" 2>&1
    done
    refuse "the log does not say which lights there are" grep -qF -e Ceiling -e "Night light" "$file"
    query "SELECT to_jsonb(light_states), to_jsonb(rooms) FROM light_states, rooms" >>"$file"
    refuse "the code, the address, our name and key, and names of IKEA are nowhere else" \
        grep -qiF -e "$CODE" -e "$ADDRESS" -e "$(files | sed -n 's/\.key$//p')" -e Bedside \
        -e "$(sudo sh -c "cat $FOLDER/*.key")" -e "$(secret mqtt_ikea_password)" "$file"
    refuse "the code is not in our files" sudo grep -rqF "$CODE" "$FOLDER" "$CHECKOUT/data"
}

# The broker allows one connection for each login, so the collector is stopped meanwhile.
test_topics() {
    echo "== Rights in the broker"
    local password topic user result=0
    password=$(secret mqtt_ikea_password)
    in_docker stop "$(container ikea)" >/dev/null
    # 135 is the answer "not authorized" of MQTT 5.
    for topic in hcr/readings/bedroom hcr/heating/bosch hcr/lights/other hcr/other; do
        expect "the collector cannot send to $topic" grep -q "RC:135" \
            <(as_user ikea "$password" mosquitto_pub -d -q 1 -t "$topic" -m x 2>&1)
    done
    # The broker accepts the subscription, but passes nothing on. 27 means that nothing came.
    quietly as_user ikea "$password" mosquitto_rr -q 1 -W 3 -t hcr/lights/ikea \
        -e hcr/lights/ikea -m x || result=$?
    expect "it cannot read messages" test "$result" = 27
    for user in collector bosch; do
        expect "the user $user cannot send states of lights" grep -q "RC:135" <(as_user "$user" \
            "$(secret "mqtt_${user}_password")" mosquitto_pub -d -q 1 -t hcr/lights/ikea -m x 2>&1)
    done
    in_docker start "$(container ikea)" >/dev/null
    expect "the collector runs again" wait_for 20 healthy ikea
}

test_other_lights() {
    echo "== Choose the lights again"
    local before since
    before=$(files)
    since=$(date +%s)
    expect "with the same pairing" pair y "" "" "" living_room "" "" "" "" ""
    expect "all four report" wait_for 20 reported "$since" "$ALL"
    expect "the key is the same" test "$(files)" = "$before"
    refuse "stop in the middle" pair y "" "$CTRL_C"
    expect "it says what happens now" says "The collector runs with what was saved last."
    expect "the collector still runs" healthy ikea
}

# Whether the collector and the API are from the same version.
same_version() {
    [[ $(in_docker inspect -f '{{.Config.Image}}' "$(container ikea)") == \
        $(in_docker inspect -f '{{.Config.Image}}' "$(container api)") ]]
}
one_version() { [[ $(find "$CHECKOUT/data/versions" -mindepth 1 -maxdepth 1 | wc -l) == 1 ]]; }
# With this, the worker ends at once.
break_worker() { sed -i 's/^READINGS_RETENTION_DAYS=.*/READINGS_RETENTION_DAYS=5/' "$CHECKOUT/.env"; }
repair_worker() { sed -i 's/^READINGS_RETENTION_DAYS=.*/READINGS_RETENTION_DAYS=365/' "$CHECKOUT/.env"; }

test_updates() {
    echo "== Updates"
    local before key name backup=$CHECKOUT/data/backups/lights.tar.gz
    before=$(container_id ikea)
    break_worker
    refuse "an update whose worker does not start fails" quietly script install
    expect "the version from before runs again" says "The version from before runs again"
    expect "the collector was not touched" test "$(container_id ikea)" = "$before"
    expect "and it runs" healthy ikea
    repair_worker

    stop_gateway
    expect "an update does not need the gateway" quietly script install
    refuse "it is no fault" says "the collector for the IKEA gateway does not"
    refuse "the collector is a new one" test "$(container_id ikea)" = "$before"
    expect "from the new version" same_version
    expect "it waits for the gateway" healthy ikea
    expect "nothing of the old version is left" one_version

    key=$(sudo find "$FOLDER" -name '*.key' -exec cat {} \;)
    name=$(files | sed -n 's/\.key$//p')
    expect "there is a key" test "${#key}" -ge 16
    quietly script backup "$backup"
    gzip -dc "$backup" >"$WORK/backup"
    expect "the backup has the lights" grep -qa "Reading lamp" "$WORK/backup"
    refuse "the pairing is not in the backup or in the folder of the version" \
        sudo grep -rqaF -e "$key" -e "$name" -e "$CODE" -e "$ADDRESS" "$WORK/backup" "$CHECKOUT/data"
}

test_broken_collector() {
    echo "== A collector that does not work"
    local backup=$CHECKOUT/data/backups/lights.tar.gz
    sudo mv "$FOLDER/settings.json" "$FOLDER/other.json"
    expect "an update works also with broken files" quietly script install
    expect "it says what does not work" says "the collector for the IKEA gateway does not"
    expect "it says what to do" says "run deploy/server.sh pair-ikea again, or unpair-ikea"
    expect "everything else runs" running
    break_worker
    refuse "an update whose worker does not start fails" quietly script install
    expect "the version from before runs again" says "The version from before runs again"
    expect "with everything else" running
    repair_worker
    expect "a restore works" quietly script restore "$backup" --yes
    expect "everything else runs" running
    expect "the lights are back" test -n "$(state "Reading lamp")"
    sudo mv "$FOLDER/other.json" "$FOLDER/settings.json"

    sudo mv "$FOLDER" "$FOLDER.other"
    expect "an update works also without the folder" quietly script install
    expect "it says it too" says "the collector for the IKEA gateway does not"
    expect "everything else runs" running
    expect "Docker did not create the folder" sudo test ! -e "$FOLDER"
    sudo mv "$FOLDER.other" "$FOLDER"
    expect "the next update repairs the collector" quietly script install
    expect "it runs" healthy ikea
    expect "from the new version" same_version
    expect "nothing of the old versions is left" one_version
}

# This gateway has lost its memory, so it does not know our key any more.
test_new_pairing() {
    echo "== Pair again"
    local before since
    before=$(files)
    start_gateway
    in_docker restart "$(container ikea)" >/dev/null
    expect "the log says what to do" wait_for 60 log_says "Run: deploy/server.sh pair-ikea"
    since=$(date +%s)
    # The address is the same, so Enter takes the lights from before.
    expect "with a new key" pair n "" "$CODE" "" "" "" "" "" "" "" ""
    expect "it says what is only a suggestion" says "Check each of them"
    expect "the lights arrive" wait_for 20 reported "$since" "$ALL"
    refuse "the key is new" test "$(files)" = "$before"
    expect "the old one is deleted" test "$(files | wc -l)" = 2

    # The numbers could be other lights now. So nothing may run with the choice from before.
    refuse "stop after the new key" pair n "" "$CODE" "$CTRL_C"
    expect "it says that something is missing" says "the pairing is not finished."
    refuse "the collector does not run with the old lights" exists ikea
    expect "the new key is not lost" test "$(files | wc -l)" = 2
    before=$(files)
    expect "an update works meanwhile" quietly script install
    refuse "and does not start the collector" exists ikea
    since=$(date +%s)
    expect "choose the lights with this key" pair y "" living_room "" living_room "" \
        bedroom "Night light" bathroom ""
    expect "the lights arrive" wait_for 20 reported "$since" "$ALL"
    expect "the key is the same" test "$(files)" = "$before"
}

test_removal() {
    echo "== Remove it"
    local since name
    quietly script uninstall
    refuse "the container is gone" exists ikea
    expect "the pairing is still there" test "$(files | wc -l)" = 2
    since=$(date +%s)
    expect "install the server again" quietly script install
    expect "the collector runs again without a new pairing" wait_for 20 reported "$since" "$ALL"

    name=$(files | sed -n 's/\.key$//p')
    expect "remove the collector" quietly script unpair-ikea
    expect "it says what stays in the gateway" says "The gateway still knows this name: $name"
    expect "nothing of it is left" no_trace
    expect "the states from before are still there" reported "$since" "$ALL"
    expect "the server still runs" running
    expect "an update does not bring it back" quietly script install
    expect "there is no trace of it" no_trace

    expect "pair again" pair "$ADDRESS" "$CODE" living_room "" - - -
    quietly script uninstall
    expect "remove the collector after the server" quietly script unpair-ikea
    expect "it says what stays in the gateway" says "The gateway still knows this name"
    expect "nothing of it is left" no_trace
    expect "install the server again" quietly script install
    expect "pair again" pair "$ADDRESS" "$CODE" living_room "" - - -
    quietly script uninstall --delete-data
    expect "it says what stays in the gateway" says "The gateway still knows this name"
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
    echo "== What the gateway was asked"
    sort "$REQUESTS" | uniq -c
    expect "only what reads, and the pairing" test "$(sort -u "$REQUESTS")" = \
        "GET /15001
GET /15001/65536
GET /15001/65537
GET /15001/65538
GET /15001/65539
GET /15001/65540
GET /15001/65541
POST /15011/9063"
}

echo "== Install"
git clone --quiet "$REPO" "$CHECKOUT"
start_gateway
trap 'kill "$GATEWAY" 2>/dev/null || true' EXIT
expect "install the server" quietly script install
test_without_gateway
test_pairing
test_changes
test_files
test_topics
test_other_lights
test_updates
test_broken_collector
test_new_pairing
test_removal
test_requests
echo "All tests of the IKEA collector passed in $SECONDS seconds."
