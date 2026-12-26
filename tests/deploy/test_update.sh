#!/bin/bash
# Tests what happens to the data if an update or a restore of the server fails or is interrupted,
# and the way back to an older version. Like test_server.sh, it needs a throwaway Debian 13 system
# and must NEVER run on the real Pi.
#
# Usage: test_update.sh updates|restores|old-port. The parts need separate systems, so that they can
# run at the same time. "old-port" starts with the last version without HTTPS.
#
# The "new version" is this one with one more migration.
#
# shellcheck disable=SC2218 # a false alarm of version 0.11 for $(functions) that are used twice

set -euo pipefail

# shellcheck source=tests/deploy/helpers.sh
source "$(dirname "${BASH_SOURCE[0]}")/helpers.sh"
PART=${1:-}
[[ $PART == updates || $PART == restores || $PART == old-port ]] || {
    echo "Which part? updates, restores or old-port" >&2
    exit 1
}
BACKUPS=$CHECKOUT/data/backups
SOURCE=$CHECKOUT/src/home_control_room/server

says() { grep -qF -- "$1" "$(output)"; }
port_is_open() { (exec 4<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }
running() { healthy api && healthy worker && healthy mqtt && healthy caddy; }
version() { query "SELECT max(version) FROM schema_migrations"; }
rooms() { query "SELECT string_agg(name, ' ' ORDER BY name) FROM rooms"; }
add_room() { query "INSERT INTO rooms (name) VALUES ('$1')"; }
checkout() { git -C "$CHECKOUT" switch --quiet --detach "$1"; }
set_up() { # set_up NAME VALUE   change .env
    sed -i "/^$1=/d" "$CHECKOUT/.env"
    [[ -z $2 ]] || echo "$1=$2" >>"$CHECKOUT/.env"
}
# With this, the worker ends at once. The API is not affected, so it is already running then.
break_worker() { set_up READINGS_RETENTION_DAYS 5; }
repair_worker() { set_up READINGS_RETENTION_DAYS 365; }
break_proxy() { echo "}" >>"$CHECKOUT/deploy/caddy/Caddyfile"; }
repair_proxy() { git -C "$CHECKOUT" checkout --quiet deploy/caddy/Caddyfile; }

commit() {
    git -C "$CHECKOUT" add --all
    git -C "$CHECKOUT" -c user.name=test -c user.email=test@example.invalid commit --quiet -m "$1"
    git -C "$CHECKOUT" rev-parse --short HEAD
}
add_migration() { # add_migration NUMBER
    echo "ALTER TABLE rooms ADD COLUMN extra integer; CREATE TABLE extra (id integer);" \
        >"$SOURCE/migrations/$(printf %04d "$1")_extra.sql"
    sed -i 's/^LEFT_OUT = (/&\n    "extra",/' "$SOURCE/backup.py"
}
create_versions() {
    local number
    OLD=$(git -C "$CHECKOUT" rev-parse --short HEAD)
    number=$(find "$SOURCE/migrations" -name '*.sql' | wc -l)
    OLD_TABLES=$number
    checkout "$OLD"
    add_migration $((number + 1))
    NEW=$(commit "New version")
    echo "SELECT invented_error;" >"$SOURCE/migrations/$(printf %04d $((number + 2)))_error.sql"
    BROKEN=$(commit "Broken version")
    checkout "$OLD"
}

# --- Interruptions ---

# A `docker` that ends server.sh right before one step, and passes everything else on.
# TERM is like Ctrl+C or a lost connection: the script can still clean up. KILL is like a power
# failure for the script, but the database goes on.
install_interrupter() {
    mkdir "$WORK/bin"
    cat >"$WORK/bin/docker" <<TEXT
#!/bin/bash
if [[ -n \${STOP_BEFORE:-} && "\$*" == *\$STOP_BEFORE* && ! -e $WORK/stopped ]]; then
    touch $WORK/stopped
    pkill -"\$STOP_SIGNAL" -f "$CHECKOUT/deploy/server.sh"
    exit 1
fi
exec ${DOCKER[*]/#docker//usr/bin/docker} "\$@"
TEXT
    chmod +x "$WORK/bin/docker"
}
# interrupted SIGNAL STEP COMMAND...   run a command of server.sh until this step
interrupted() {
    rm -f "$WORK/stopped"
    refuse "$1 before '$2' ends the command" env PATH="$WORK/bin:$PATH" STOP_SIGNAL="$1" \
        STOP_BEFORE="$2" "$CHECKOUT/deploy/server.sh" "${@:3}" >"$(output)" 2>&1
    expect "SIG$1 before: $2" test -e "$WORK/stopped"
    wait_for 60 flock --nonblock /etc true || failed "something of the command is still running"
}

# --- Tests ---

containers() {
    in_docker inspect -f '{{.Id}}' "$(container api)" "$(container worker)" "$(container db)" \
        "$(container mqtt)" "$(container caddy)"
}

test_failed_update_with_the_same_tables() {
    echo "== A failed update that does not change the tables"
    local before
    before=$(containers)
    in_docker stop "$(container caddy)" >/dev/null
    sudo python3 -m http.server --bind 127.0.0.1 443 >/dev/null 2>&1 &
    wait_for 10 port_is_open 443 || failed "the other program does not run"
    refuse "a port that another program uses is noticed" quietly script install
    expect "it says which" says "another program uses the port 443"
    refuse "also before a restore" quietly script restore "$BACKUPS/first.tar.gz" --yes
    sudo pkill -f "http.server --bind 127.0.0.1 443"
    in_docker start "$(container caddy)" >/dev/null
    expect "nothing was touched" test "$(containers)" = "$before"

    break_proxy
    refuse "an update whose proxy does not start fails" quietly script install
    repair_proxy
    expect "the version from before runs again" running
    expect "it says so" says "The version from before runs again, with the data from before."
    expect "it is really the old one" answers 200 "$ADDRESS" GET /api/health
    refuse "no backup was needed" compgen -G "$BACKUPS/before-update-*"
}

follow() { # follow COMMANDS   what the script advises after a failed update
    (cd "$CHECKOUT" && bash -euc "${1/%.tar.gz/.tar.gz --yes}") >"$(output)" 2>&1 ||
        { cat "$(output)" && failed "the way back"; }
}

test_failed_update_with_new_tables() {
    echo "== Failed updates that change the tables"
    add_room before_update
    checkout "$BROKEN"
    refuse "an update with an error in its last migration fails" quietly script install
    expect "the version from before runs again" running
    expect "it says so" says "The version from before runs again"
    expect "also the first migration changed nothing" test "$(version)" = "$OLD_TABLES"
    expect "there is a backup from before" compgen -G "$BACKUPS/before-update-*"
    rm "$BACKUPS"/before-update-*

    checkout "$NEW"
    break_worker
    refuse "an update whose worker does not start fails" quietly script install
    expect "the tables are new" test "$(version)" = $((OLD_TABLES + 1))
    add_room after_update
    expect "it says so" says "The tables were already changed for the new version"
    refuse "a second attempt also fails" quietly script install
    expect "and also says it" says "The tables were already changed for the new version"
    cp "$(output)" "$WORK/advice"
    expect "the new data can still be saved" quietly script backup "$BACKUPS/failed-update.tar.gz"

    echo "== Back to the old version"
    local commands mode
    mode=$(stat -c %a "$CHECKOUT/.env")
    commands=$(grep '^  ' "$WORK/advice")
    expect "it says which commands lead back" test "$(wc -l <<<"$commands")" = 3
    expect "also to the old settings" grep -q "cp data/installed/settings .env" <<<"$commands"
    reading test_waiting 1 | publish
    follow "$commands"
    expect "the old version runs" running
    expect "with the old tables" test "$(version)" = "$OLD_TABLES"
    refuse "the setting that broke the worker is gone" \
        grep -q "^READINGS_RETENTION_DAYS=5$" "$CHECKOUT/.env"
    expect "the settings are still private" test "$(stat -c %a "$CHECKOUT/.env")" = "$mode"
    expect "it is the old commit" test "$(git -C "$CHECKOUT" rev-parse --short HEAD)" = "$OLD"
    expect "readings that waited are stored" wait_for 20 stored test_waiting 1
    expect "what came after the backup is gone" test "$(rooms)" = "before_update first test_waiting"
    expect "only one database is left" test "$(databases)" = hcr
}

test_update_and_way_back() {
    echo "== An update that works, and the way back"
    rm -f "$BACKUPS"/before-update-*
    checkout "$NEW"
    expect "update" quietly script install
    expect "the tables are new" test "$(version)" = $((OLD_TABLES + 1))
    expect "the data is still there" test "$(rooms)" = "before_update first test_waiting"
    add_room new_version
    quietly script backup "$BACKUPS/new.tar.gz"
    checkout "$OLD"
    refuse "an old version refuses the new tables" quietly script install
    expect "it says what to do" says "restore a backup from that time"
    expect "nothing changed" running
    refuse "it also refuses a backup of the new version" \
        quietly script restore "$BACKUPS/new.tar.gz" --yes
    expect "it says why" says "Install a newer version of the server"
    expect "it noticed this before it changed anything" says "Nothing was changed."
    expect "the new version still runs" running
    expect "with its data" test "$(rooms)" = "before_update first new_version test_waiting"
    expect "go back" quietly script restore "$(compgen -G "$BACKUPS/before-update-*")" --yes
    expect "the old version runs" running
    expect "with the data from before the update" test "$(rooms)" = "before_update first test_waiting"
}

# Restores $BACKUPS/first.tar.gz. The database has the room "later", the backup does not.
test_failed_restores() {
    echo "== Failed restores"
    add_room later
    break_worker
    refuse "a restore whose worker does not start fails" \
        quietly script restore "$BACKUPS/first.tar.gz" --yes
    repair_worker
    expect "the old data is back" has_room later
    expect "it says so" says "The version from before runs again, with the data from before."
    expect "everything runs" running
    expect "nothing is left behind" test "$(databases)" = hcr
    keep_busy ""
    refuse "a database in use is not replaced" quietly script restore "$BACKUPS/first.tar.gz" --yes
    expect "it says why" says "the database is in use"
    stop_busy
    expect "the old data is still there" has_room later
    expect "everything runs again" running
}
has_room() { [[ " $(rooms) " == *" $1 "* ]]; }

test_interruptions() {
    echo "== Interruptions"
    local step
    for step in "backup load" "RENAME TO hcr_replaced" "self_test worker"; do
        interrupted TERM "$step" restore "$BACKUPS/first.tar.gz" --yes
        expect "everything runs again" running
        expect "with the old data" has_room later
        expect "nothing is left behind" test "$(databases)" = hcr
    done

    for step in "backup load" "RENAME TO hcr_replaced"; do
        interrupted KILL "$step" restore "$BACKUPS/first.tar.gz" --yes
        expect "the old data is still there" has_room later
        expect "install repairs it" quietly script install
        expect "the old data is there afterwards" has_room later
        expect "nothing is left behind" test "$(databases)" = hcr
        expect "everything runs again" running
    done

    # From now on, the backup is in place, and the data from before is still there.
    interrupted KILL "self_test api" restore "$BACKUPS/first.tar.gz" --yes
    expect "both are there" grep -qE '^hcr hcr_replaced_[0-9_]+$' <(databases)
    break_worker
    refuse "an install that fails" quietly script install
    repair_worker
    expect "deletes neither of them" grep -qE '^hcr hcr_replaced_[0-9_]+$' <(databases)
    expect "it says that a restore was interrupted" says "An earlier restore was interrupted"
    interrupted KILL "self_test api" restore "$BACKUPS/first.tar.gz" --yes
    expect "a second killed restore deletes nothing either" test "$(databases | wc -w)" = 3
    expect "install finishes the restore" quietly script install
    refuse "the data is from the backup" has_room later
    expect "only one database is left" test "$(databases)" = hcr
    expect "everything runs again" running

    add_room later
    interrupted KILL "DROP DATABASE hcr_replaced" restore "$BACKUPS/first.tar.gz" --yes
    expect "a restore that was killed at its end is complete" running
    refuse "with the data from the backup" has_room later
    add_room after_restore
    expect "install works" quietly script install
    expect "data that was added since then stays" has_room after_restore
    expect "only one database is left" test "$(databases)" = hcr

    checkout "$NEW"
    interrupted KILL "backup save" install
    expect "an update that was killed before its backup changed nothing" \
        test "$(version)" = "$OLD_TABLES"
    # The programs are still stopped, and this must start them again.
    interrupted TERM "backup save" install
    expect "everything runs" running
    interrupted KILL "self_test api" install
    expect "an update that was killed after the tables were changed" \
        test "$(version)" = $((OLD_TABLES + 1))
    expect "is finished by the next one" quietly script install
    expect "everything runs again" running
    expect "with its data" has_room after_restore
}

# --- The folder of the socket, whose name somebody can choose ---

refused_folder() { # refused_folder DESCRIPTION FOLDER TEXT
    set_up MQTT_SOCKET_DIR "$2"
    refuse "$1 is refused" quietly script install
    expect "it says why" says "$3"
}
test_socket_folder() {
    echo "== Folder of the socket"
    local before
    sudo install -d -m 0700 /srv/closed
    sudo install -d -m 0755 /srv/other /srv/other/mqtt /srv/ours
    sudo ln -s /srv/other /srv/link
    sudo ln -s /srv/other/mqtt /srv/ours/link
    sudo install -d -m 2750 -o 1883 /srv/ours/full
    sudo touch /srv/ours/full/file
    before=$(sudo find /srv -printf '%p %m %u %g %l\n' | sort)
    refused_folder "a link" /srv/ours/link "not a normal folder"
    refused_folder "a link above it" /srv/link/mqtt "not a normal folder"
    refused_folder "a folder of somebody else" /srv/other/mqtt "is not from this script"
    refused_folder "a folder with other files" /srv/ours/full "is not from this script"
    expect "nothing was changed" test "$(sudo find /srv -printf '%p %m %u %g %l\n' | sort)" = "$before"
    refused_folder "a folder in a closed one" /srv/closed/mqtt "or a folder above it is closed"
    expect "it is still closed" test "$(sudo stat -c %a /srv/closed)" = 700

    # The broker can write in its folder. So it can replace the socket by a link.
    sudo touch /srv/victim
    sudo ln -s /srv/victim /srv/ours/mqtt.sock
    echo "HCR_MQTT_SOCKET=/srv/ours/mqtt.sock" >"$WORK/settings"
    touch "$WORK/password"
    bash -euc "source '$CHECKOUT/deploy/collector-account.sh'
        SERVER_SETTINGS=$WORK/settings SERVER_PASSWORD=$WORK/password
        give_server_connection_to $COLLECTOR"
    expect "the folder gets the group" test "$(stat -c %G /srv/ours)" = "$COLLECTOR"
    expect "the target of a link does not" test "$(stat -c %G /srv/victim)" = root
    set_up MQTT_SOCKET_DIR /var/lib/home-control-room/mqtt
}

# --- From the version without HTTPS, which has a port only for the Pi itself ---

old_port_works() { healthy api && healthy worker && answers 200 localhost:8080 GET /api/health; }
proxy_is_gone() { ! port_is_open 443 && ! in_docker inspect "$(container caddy)" >/dev/null 2>&1; }

test_old_port() {
    local new added number
    new=$(git -C "$CHECKOUT" rev-parse HEAD)
    added=$(git -C "$CHECKOUT" log --diff-filter=A --format=%H -- deploy/caddy/Caddyfile | tail -n 1)
    checkout "$added^" || failed "this test needs the full history of Git"
    expect "install the version without HTTPS" quietly script install
    expect "it has a port" old_port_works
    add_room first

    echo "== A failed update returns to it"
    checkout "$new"
    # Later versions have more tables than the one without HTTPS. This one may not, so it gets one.
    number=$(find "$SOURCE/migrations" -name '*.sql' | wc -l)
    add_migration $((number + 1))
    commit "With other tables" >/dev/null
    break_proxy
    refuse "an update whose proxy does not start fails" quietly script install </dev/null
    repair_proxy
    expect "it says so" says "The tables were already changed for the new version"
    follow "$(grep '^  ' "$(output)")"
    expect "the commands that it says lead back to the port" old_port_works
    refuse "Docker has not created the folder of the proxy" test -e "$CHECKOUT/deploy/caddy"
    expect "there is no proxy" proxy_is_gone
    expect "the data is there" test "$(rooms)" = first
    rm "$BACKUPS"/before-update-*

    echo "== The update"
    checkout "$new"
    expect "it asks no questions" quietly script install </dev/null
    expect "everything runs" running
    expect "it says the new address" says "https://$ADDRESS"
    expect "the web app has HTTPS" answers 200 "$ADDRESS" GET /api/health
    refuse "the port is closed" port_is_open 8080
    refuse "its network is gone" grep -q "${PROJECT}_web" <(in_docker network ls)
    expect "the data is there" test "$(rooms)" = first

    echo "== The way back"
    checkout "$added^"
    if (($(version) > $(find "$SOURCE/migrations" -name '*.sql' | wc -l))); then
        quietly script restore "$BACKUPS"/before-update-*.tar.gz --yes || failed "restore the old data"
    else
        quietly script install || failed "install the old version"
    fi
    expect "the port is there again" old_port_works
    expect "there is no proxy" proxy_is_gone
    expect "the data is there" test "$(rooms)" = first
    checkout "$new"
    expect "update again" quietly script install
    expect "everything runs" running
}

finish() {
    quietly script uninstall --delete-data
    refuse "nothing is left" grep -q "$PROJECT" \
        <(in_docker ps -a && in_docker volume ls && in_docker image ls)
    echo "All tests of the part $PART passed in $SECONDS seconds."
}

echo "== Install"
git clone --quiet "$REPO" "$CHECKOUT"
if [[ $PART == old-port ]]; then
    test_old_port
    finish
    exit
fi
create_versions
install_interrupter
expect "install the server" quietly script install
expect "everything runs" running
add_room first
quietly script backup "$BACKUPS/first.tar.gz"
if [[ $PART == updates ]]; then
    test_failed_update_with_the_same_tables
    test_failed_update_with_new_tables
    test_update_and_way_back
else
    test_failed_restores
    test_interruptions
    test_socket_folder
fi
finish
