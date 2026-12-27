# shellcheck shell=bash disable=SC2034 # the tests use the variables
# What the tests of the server have in common. test_server.sh, test_https.sh and test_update.sh
# load this file.

[[ ${THROWAWAY_SYSTEM:-} == yes ]] || {
    echo "This test changes the system. Set THROWAWAY_SYSTEM=yes only on a test machine." >&2
    exit 1
}
if [[ -e /opt/home-control-room || -e /etc/home-control-room || -d /sys/class/bluetooth ]]; then
    echo "This is not a clean test machine." >&2
    exit 1
fi

COLLECTOR=govee-collector
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
WORK=$(mktemp -d)
CHECKOUT=$WORK/checkout
DOCKER=(docker)
docker version >/dev/null 2>&1 || DOCKER=(sudo docker)

passed() { echo "ok: $* ($SECONDS s)"; }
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
says() { grep -qF -- "$1" "$(output)"; }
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
# as_role ROLE PASSWORD STATEMENT   in the database, like the program with this role
as_role() {
    in_docker exec -e PGPASSWORD="$2" "$(container db)" \
        psql --host=db --username="hcr_$1" --dbname=hcr --command="$3"
}
secret() { cat "$CHECKOUT/secrets/$1"; }
# Sends each line of its input as a message. The real collector uses the same login, so it can
# throw this client out. mosquitto_pub then loses messages and still reports success. So this
# counts what the broker has confirmed and, as the real collector does, sends the rest again.
publish() {
    local messages
    messages=$(cat)
    # shellcheck disable=SC2329 # wait_for calls it
    all_confirmed() {
        [[ $(as_user collector "$(secret mqtt_collector_password)" mosquitto_pub -d \
            -t hcr/readings/test -q 1 -l <<<"$messages" | grep -c "received PUBACK") == \
            $(wc -l <<<"$messages") ]]
    }
    wait_for 20 all_confirmed || failed "the broker did not confirm the messages of this test"
}
# reading ROOM MINUTES_AGO [TEMPERATURE [HUMIDITY]]
# "Ago" counts from the start of the test. So the same number always means the same reading.
START=$(date +%s)
reading() {
    printf '{"time": "%s", "room": "%s", "temperature": %s, "humidity": %s, "battery": 90, "rssi": -60}\n' \
        "$(date -u -d "@$((START - 60 * $2))" +%Y-%m-%dT%H:%M:00Z)" "$1" "${3:-20.5}" "${4:-50.0}"
}
stored() { # stored ROOM COUNT
    [[ $(query "SELECT count(*) FROM readings JOIN rooms ON rooms.id = room_id WHERE name = '$1'") == "$2" ]]
}
# The folder with the certificate authority of the installed version.
authority() { sed -n 's/^HCR_AUTHORITY=//p' "$CHECKOUT/data/installed/.env" | tail -n 1; }
# api ADDRESS METHOD PATH [COOKIE [BODY]]   prints the status, and the cookie of a login
# An address with a port has no HTTPS. Without a port, it is the real server, and only its own
# certificate authority is trusted. More settings:
#   HOST_NAME   another name in the request than in the certificate
#   NETWORK     a network namespace, CLIENT an address in it, SERVER the address of the server there
#   HEADERS     more headers, as JSON
ADDRESS=$(uname -n | cut -d. -f1).local
api() {
    local authority=$WORK/authority.crt from=()
    # shellcheck disable=SC2024 # the file belongs to the user
    [[ $1 == *:* ]] || sudo cat "$(authority)/root.crt" >"$authority"
    [[ -z ${NETWORK:-} ]] || from=(sudo ip netns exec "$NETWORK")
    "${from[@]}" env HOST_NAME="${HOST_NAME:-$1}" CLIENT="${CLIENT:-}" HEADERS="${HEADERS:-}" \
        SERVER="${SERVER:-127.0.0.1}" python3 - "$authority" "$@" <<'PYTHON'
import http.client, json, os, socket, ssl, sys

authority, address, method, path, cookie, body = [*sys.argv[1:], "", ""][:6]
name, _, port = address.partition(":")
scheme = "http" if port else "https"
connection = http.client.HTTPConnection(address, timeout=20)
connection.sock = socket.create_connection(
    (os.environ["SERVER"], int(port or 443)), 20, source_address=(os.environ["CLIENT"], 0)
)
if not port:
    context = ssl.create_default_context(cafile=authority)
    connection.sock = context.wrap_socket(connection.sock, server_hostname=name)
headers = {"Host": os.environ["HOST_NAME"], "Origin": f"{scheme}://{address}", "Content-Type": "application/json"}
headers |= json.loads(os.environ["HEADERS"] or "{}")
if cookie:
    headers["Cookie"] = cookie
connection.request(method, path, body or None, headers)
answer = connection.getresponse()
print(answer.status, "; ".join(one.split(";")[0] for one in answer.headers.get_all("Set-Cookie", [])))
PYTHON
}
# log_in ADDRESS USERNAME PASSWORD [COOKIES]   prints the new cookies, as a browser sends them back
log_in() {
    local answer
    answer=$(api "$1" POST /api/session "${4:-}" "{\"username\": \"$2\", \"password\": \"$3\"}")
    [[ $answer == "200 __Host-hcr_session="* ]] && echo "${answer#* }"
}
# answers STATUS ADDRESS METHOD PATH [COOKIE]
answers() {
    local answer
    answer=$(api "${@:2}") || return 1
    [[ $answer == "$1 "* ]] || { echo "$3 $4: ${answer%% *} instead of $1" >&2 && return 1; }
}
# All databases of the server. During a restore, or after a killed one, there is more than one.
databases() {
    query "SELECT string_agg(datname, ' ' ORDER BY datname) FROM pg_database WHERE datname LIKE 'hcr%'"
}
healthy() { [[ $(in_docker inspect -f '{{.State.Health.Status}}' "$(container "$1")") == healthy ]]; }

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

# --- Interruptions ---

# Commands that write down each call, and do something right before one of them: end server.sh, or run
# a command of the test. TERM is like Ctrl+C or a lost connection: the script can still clean up. KILL
# is like a power failure for the script, but the containers go on.
install_interrupter() {
    mkdir "$WORK/bin"
    local tool
    for tool in docker mv; do
        cat >"$WORK/bin/$tool" <<TEXT
#!/bin/bash
call="$tool \$*"
if (exec 4<>/dev/tcp/127.0.0.1/443) 2>/dev/null; then web=open; else web=closed; fi
echo "\$web \$call" >>$WORK/calls
if [[ -n \${BEFORE:-} && \$call == *\$BEFORE* && ! -e $WORK/stopped ]]; then
    touch $WORK/stopped
    if [[ \$ACTION == KILL || \$ACTION == TERM ]]; then
        pkill -"\$ACTION" -f "$CHECKOUT/deploy/server.sh"
        exit 1
    fi
    bash -c "\$ACTION" >/dev/null 2>&1
fi
if [[ -e $WORK/fails && \$call == *\$(<$WORK/fails)* ]]; then exit 1; fi
exec $([[ $tool == docker ]] && echo "${DOCKER[*]/#docker//usr/bin/docker}" || echo "/usr/bin/$tool") "\$@"
TEXT
        chmod +x "$WORK/bin/$tool"
    done
}
# before STEP ACTION COMMAND...   run a command of server.sh, and ACTION right before this step
before() {
    rm -f "$WORK/stopped" "$WORK/calls"
    quietly env PATH="$WORK/bin:$PATH" BEFORE="$1" ACTION="$2" "$CHECKOUT/deploy/server.sh" "${@:3}"
}
# interrupted SIGNAL STEP COMMAND...   run a command of server.sh until this step
interrupted() {
    refuse "$1 before '$2' ends the command" before "$2" "$1" "${@:3}"
    expect "SIG$1 before: $2" test -e "$WORK/stopped"
    wait_for 60 flock --nonblock /etc true || failed "something of the command is still running"
}
# Whether the port was open at a call from the first one with BEGIN until the next one with END.
was_open_between() { # was_open_between BEGIN END
    awk -v begin="$1" -v end="$2" '
        inside && index($0, end) { found = 1; exit }
        index($0, begin) { inside = 1 }
        inside && /^open/ { open = 1 }
        END { if (!found) print "no such calls"; else if (open) print "open" }' "$WORK/calls" | grep .
}

# The last steps of server.sh. The version is final with COMMIT.
COMMIT="mv -T $CHECKOUT/data/installed.new"
OPEN="--no-deps api worker caddy"
