#!/bin/bash
# Tests what happens to the data if an update or a restore of the server fails or is interrupted,
# and the way back to an older version. Like test_server.sh, it needs a throwaway Debian 13 system
# and must NEVER run on the real Pi.
#
# Usage: test_update.sh updates|restores|interruptions|old-port. The parts need separate systems, so
# that they can run at the same time. "old-port" starts with the last version without HTTPS.
#
# The "new version" is this one with one more migration, and the "newer version" has two more.
#
# shellcheck disable=SC2218 # a false alarm of version 0.11 for $(functions) that are used twice

set -euo pipefail

# shellcheck source=tests/deploy/helpers.sh
source "$(dirname "${BASH_SOURCE[0]}")/helpers.sh"
PART=${1:-}
[[ $PART == updates || $PART == restores || $PART == interruptions || $PART == old-port ]] || {
    echo "Which part? updates, restores, interruptions or old-port" >&2
    exit 1
}
BACKUPS=$CHECKOUT/data/backups
SOURCE=$CHECKOUT/src/home_control_room/server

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
break_api() { echo "raise SystemExit(1)" >"$SOURCE/api/__main__.py"; }
break_proxy() { echo "}" >>"$CHECKOUT/deploy/caddy/Caddyfile"; }
repair_files() { git -C "$CHECKOUT" checkout --quiet .; }

commit() {
    git -C "$CHECKOUT" add --all
    git -C "$CHECKOUT" -c user.name=test -c user.email=test@example.invalid commit --quiet -m "$1"
    git -C "$CHECKOUT" rev-parse --short HEAD
}
add_migration() { # add_migration NUMBER
    echo "ALTER TABLE rooms ADD COLUMN extra integer; CREATE TABLE extra (id integer);" \
        >"$SOURCE/migrations/$(printf %04d "$1")_extra.sql"
    sed -i "s/^LEFT_OUT = {/&\n    \"extra\": $1,/" "$SOURCE/backup.py"
    grep -q '"extra": ' "$SOURCE/backup.py" || failed "the list of tables was not changed"
    add_column extra "$1"
}
add_column() { # add_column NAME VERSION   to the list of columns of the rooms, for the backup
    sed -i "s/^    \"rooms\": {\$/&\n        $2: [\"$1 integer\"],/" "$SOURCE/backup.py"
    grep -q "$2: \[\"$1 integer\"\]" "$SOURCE/backup.py" || failed "the list of columns was not changed"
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
    checkout "$NEW"
    echo "ALTER TABLE rooms ADD COLUMN newer integer;" \
        >"$SOURCE/migrations/$(printf %04d $((number + 2)))_newer.sql"
    add_column newer $((number + 2))
    NEWER=$(commit "Newer version")
    checkout "$OLD"
}

web_app_answers() { answers 200 "$ADDRESS" GET /api/health 2>/dev/null; }

# --- Tests ---

use_port_443() {
    sudo python3 -m http.server --bind 127.0.0.1 443 >/dev/null 2>&1 &
    wait_for 10 port_is_open 443 || failed "the other program does not run"
}
free_port_443() { sudo pkill -f "http.server --bind 127.0.0.1 443"; }
containers() {
    in_docker inspect -f '{{.Id}}' "$(container api)" "$(container worker)" "$(container db)" \
        "$(container mqtt)" "$(container caddy)"
}

test_failed_update_with_the_same_tables() {
    echo "== A failed update that does not change the tables"
    local before program
    before=$(containers)
    in_docker stop "$(container caddy)" >/dev/null
    use_port_443
    refuse "a port that another program uses is noticed" quietly script install
    expect "it says which" says "another program uses the port 443"
    refuse "also before a restore" quietly script restore "$BACKUPS/first.tar.gz" --yes
    free_port_443
    in_docker start "$(container caddy)" >/dev/null
    expect "nothing was touched" test "$(containers)" = "$before"

    sed -i "s|image: caddy:.*|image: localhost:1/caddy:missing|" "$CHECKOUT/compose.yaml"
    refuse "an update that needs a missing image fails" quietly script install
    repair_files
    expect "it says why" says "could not be downloaded. Nothing was changed."
    expect "this is true" test "$(containers)" = "$before"

    for program in api proxy; do
        "break_$program"
        refuse "an update whose $program does not start fails" quietly script install
        repair_files
        expect "the version from before runs again" running
        expect "it says so" says "The version from before runs again, with the data from before."
        expect "it is really the old one" web_app_answers
    done
    expect "an update that works" before "nothing" "" install
    refuse "the web app was closed from the first change until the new version was final" \
        was_open_between "--force-recreate mqtt" "$COMMIT"
    expect "it is open again" web_app_answers
    refuse "no backup was needed" compgen -G "$BACKUPS/before-update-*"
}

follow() { # follow COMMANDS   what the script advises after a failed update
    (cd "$CHECKOUT" && bash -euc "${1/%.tar.gz/.tar.gz --yes}") >"$(output)" 2>&1 ||
        { cat "$(output)" && failed "the way back"; }
}

test_failed_update_with_new_tables() {
    echo "== Failed updates that change the tables"
    local first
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
    expect "it says so" says "The tables were already changed for the new version"
    refuse "nobody can change data that would get lost on the way back" web_app_answers
    refuse "no program runs" runs worker
    expect "the broker runs" healthy mqtt
    add_room after_update
    reading test_waiting 1 | publish
    first=$(compgen -G "$BACKUPS/before-update-*")

    checkout "$NEWER"
    mv "$first" "$WORK/first"
    refuse "an update to a third version also fails" before "nothing" "" install
    expect "the tables are even newer" test "$(version)" = $((OLD_TABLES + 2))
    expect "it says that the backup is missing" says "The backup of the version from before"
    refuse "it does not print another backup" says "restore data/backups"
    refuse "the web app was closed from the backup to the end" \
        was_open_between "backup save" "image rm"
    mv "$WORK/first" "$first"
    refuse "a second attempt also fails" quietly script install
    expect "and also says it" says "The tables were already changed for the new version"
    expect "there are two backups" test "$(compgen -G "$BACKUPS/before-update-*" | wc -l)" = 2
    expect "it prints the one of the installed version" says "restore ${first#"$CHECKOUT/"}"
    cp "$(output)" "$WORK/advice"
    expect "the new data can still be saved" quietly script backup "$BACKUPS/failed-update.tar.gz"
    refuse "nobody can create a user now" quietly python3 "$REPO/tests/support/terminal.py" -- \
        "$CHECKOUT/deploy/server.sh" create-admin
    expect "it says why" says "the last update failed"

    echo "== Back to the old version"
    local commands mode
    mode=$(stat -c %a "$CHECKOUT/.env")
    commands=$(grep '^  ' "$WORK/advice")
    expect "it says which commands lead back" test "$(wc -l <<<"$commands")" = 3
    expect "also to the old settings" grep -q "cp data/installed/settings .env" <<<"$commands"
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
    expect "only one version is left" test "$(versions)" = "1 1"
}
runs() { [[ $(in_docker inspect -f '{{.State.Running}}' "$(container "$1")") == true ]]; }
versions() { # the number of folders and of images
    echo "$(find "$CHECKOUT/data/versions" -mindepth 1 -maxdepth 1 | wc -l)" \
        "$(in_docker image ls --quiet "$PROJECT-server" | wc -l)"
}

test_update_and_way_back() {
    echo "== An update that works, and the way back"
    rm -f "$BACKUPS"/before-update-*
    checkout "$NEW"
    expect "update" before "nothing" "" install
    refuse "the web app is closed until the new version is final" \
        was_open_between "stop api worker" "$COMMIT"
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

# These restore $BACKUPS/first.tar.gz. The database has the room "later", the backup does not.
has_room() { [[ " $(rooms) " == *" $1 "* ]]; }
restore_first() { quietly script restore "$BACKUPS/first.tar.gz" --yes; }
old_data_is_back() {
    expect "the old data is back" has_room later
    expect "it says so" says "The version from before runs again, with the data from before."
    expect "everything runs again" running
    expect "the web app is open" web_app_answers
    expect "nothing is left behind" test "$(databases) $(versions)" = "hcr 1 1"
}

test_failed_restores() {
    echo "== Failed restores"
    local action file=$BACKUPS/copy.tar.gz
    add_room later
    break_worker
    refuse "a restore whose worker does not start fails" \
        before "nothing" "" restore "$BACKUPS/first.tar.gz" --yes
    repair_worker
    refuse "nobody could use the restored data" \
        was_open_between "RENAME TO hcr_replaced" "RENAME TO hcr_restore"
    old_data_is_back

    # A program that was healthy, but not until the end.
    for action in stop restart; do
        refuse "a restore during which the API does a $action fails" before "--remove-orphans worker" \
            "sudo /usr/bin/docker $action $(container api)" restore "$BACKUPS/first.tar.gz" --yes
        expect "it noticed it" says "api stopped, was started again"
        old_data_is_back
    done
    for action in stop restart; do
        refuse "a restore during whose last check the worker does a $action fails" before "caddy run" \
            "sudo /usr/bin/docker $action $(container worker)" restore "$BACKUPS/first.tar.gz" --yes
        expect "it noticed it" says "worker stopped, was started again"
        old_data_is_back
    done
    in_docker stop "$(container worker)" >/dev/null
    reading test_waiting 1 | publish
    refuse "a restore whose API stops after the start of the worker fails" before "exec -T api" \
        "sudo /usr/bin/docker stop $(container api)" restore "$BACKUPS/first.tar.gz" --yes
    expect "it noticed that too" says "the API does not answer any more"
    old_data_is_back
    expect "a reading that the new worker has seen is not lost" wait_for 20 stored test_waiting 1

    keep_busy ""
    refuse "a database in use is not replaced" restore_first
    expect "it says why" says "is being accessed by other users"
    stop_busy
    old_data_is_back

    echo "== Restores that work"
    add_room other
    quietly script backup "$BACKUPS/other.tar.gz"
    cp "$BACKUPS/first.tar.gz" "$file"
    expect "a restore of a file that changes meanwhile" before "backup load" \
        "cp $BACKUPS/other.tar.gz $file" restore "$file" --yes
    expect "it was changed" cmp "$BACKUPS/other.tar.gz" "$file"
    refuse "the data is the one that was checked" has_room other
    refuse "nobody could use it before it was final" was_open_between "stop api worker" "$COMMIT"
    expect "the web app is open" web_app_answers
    expect "everything runs" running
    expect "nothing is left behind" test "$(databases) $(versions)" = "hcr 1 1"
    refuse "also no copy of the file" private_copy_exists

    in_docker stop "$(container caddy)" >/dev/null
    use_port_443
    refuse "a restore needs the port" restore_first
    free_port_443
    refuse "a restore that cannot open the web app fails" before "$OPEN" \
        "sudo python3 -m http.server --bind 127.0.0.1 443 & sleep 2" \
        restore "$BACKUPS/other.tar.gz" --yes
    free_port_443
    expect "it says that nothing is undone" says "nothing is undone"
    expect "the data is from the backup" has_room other
    expect "install opens it" quietly script install
    expect "the data is still from the backup" has_room other
    expect "the web app is open" web_app_answers
    expect "nothing is left behind" test "$(databases) $(versions)" = "hcr 1 1"
}

test_files_and_states_of_the_user() {
    echo "== Files of the user"
    local file
    mkdir -p "$CHECKOUT/data/tmp"
    cp "$BACKUPS/first.tar.gz" "$CHECKOUT/data/tmp/mine.tar.gz"
    add_room third
    expect "a restore from the folder of the script" \
        quietly script restore "$CHECKOUT/data/tmp/mine.tar.gz" --yes
    refuse "the data is from the backup" has_room third
    expect "the file is still there" cmp "$BACKUPS/first.tar.gz" "$CHECKOUT/data/tmp/mine.tar.gz"

    # The names look like those of the script.
    local own=("$CHECKOUT/data/tmp/restore.backup" "$BACKUPS/20300101-000000.tar.gz.unfinished.ABCdef")
    for file in "${own[@]}"; do
        expect "a backup with a similar name: $(basename "$file")" quietly script backup "$file"
        cp "$file" "$WORK/copy"
        expect "a restore of it" quietly script restore "$file" --yes
        expect "the next command too" quietly script backup "$WORK/next"
        expect "the file is still there" cmp "$WORK/copy" "$file"
        rm "$WORK/next"
    done
    rm "$CHECKOUT/data/tmp/mine.tar.gz" "${own[@]}"

    # Where the script keeps the list of its temporary files.
    cp "$BACKUPS/first.tar.gz" "$CHECKOUT/data/unfinished"
    refuse "a backup while a file of the user is in the way" quietly script backup "$WORK/next"
    expect "it says why" says "data/unfinished is not from this script"
    refuse "a restore too" restore_first
    expect "the file is still there" cmp "$BACKUPS/first.tar.gz" "$CHECKOUT/data/unfinished"
    refuse "there is no new file" compgen -G "$WORK/next*"
    : >"$CHECKOUT/data/unfinished"
    expect "an empty list of a killed command is no problem" quietly script backup "$WORK/next"
    rm "$WORK/next"

    unfinished() { compgen -G "$BACKUPS/*.unfinished.*" >/dev/null; }
    interrupted KILL "server.backup check" backup
    expect "an interrupted backup leaves a file" unfinished
    expect "the next backup" quietly script backup "$WORK/next"
    refuse "it has deleted the file" unfinished
    rm "$WORK/next"

    echo "== A backup that nobody could restore"
    query "ALTER TABLE readings RENAME COLUMN rssi TO signal"
    refuse "it is not written" quietly script backup "$BACKUPS/useless.tar.gz"
    expect "it says why" says "does not have the columns of its version in readings"
    refuse "there is no file" compgen -G "$BACKUPS/useless*"
    query "ALTER TABLE readings RENAME COLUMN signal TO rssi"
    query "ALTER TABLE readings ALTER COLUMN rssi TYPE integer"
    refuse "the same with another type" quietly script backup "$BACKUPS/useless.tar.gz"
    query "ALTER TABLE readings ALTER COLUMN rssi TYPE smallint"
    expect "without the change, it is" quietly script backup "$WORK/next"
    rm "$WORK/next"

    echo "== The old data cannot be deleted"
    refuse "the restore does not say that everything is done" before "$OPEN" \
        "echo 'hcr?_replaced' >$WORK/fails" restore "$BACKUPS/first.tar.gz" --yes
    expect "it says that steps are missing" says "the last steps are"
    expect "the old data is still there" grep -qE '^hcr hcr_replaced_[0-9_]+$' <(databases)
    rm "$WORK/fails"
    expect "install finishes it" quietly script install
    expect "nothing is left behind" test "$(databases) $(versions)" = "hcr 1 1"

    echo "== A restore after an uninstall"
    expect "uninstall" quietly script uninstall
    refuse "a restore needs an installed server" restore_first
    expect "it says so" says "Run deploy/server.sh install first"
    expect "install still works" quietly script install
    expect "everything runs" running
    expect "a restore too" restore_first
}
private_copy_exists() { compgen -G "$CHECKOUT/data/tmp/*" >/dev/null; }

test_interruptions() {
    echo "== Interrupted before the restore is final"
    local step
    add_room later
    for step in "backup load" "RENAME TO hcr_replaced" "self_test worker" "$COMMIT"; do
        interrupted TERM "$step" restore "$BACKUPS/first.tar.gz" --yes
        old_data_is_back
        interrupted KILL "$step" restore "$BACKUPS/first.tar.gz" --yes
        expect "install repairs it" quietly script install
        expect "the old data is there" has_room later
        expect "everything runs" running
        expect "nothing is left behind" test "$(databases) $(versions)" = "hcr 1 1"
        refuse "also no copy of the file" private_copy_exists
    done

    echo "== The journal of an interrupted restore cannot be read"
    interrupted KILL "$COMMIT" restore "$BACKUPS/first.tar.gz" --yes
    chmod 000 "$CHECKOUT/data/restoring"
    for step in install uninstall backup; do
        refuse "this stops: $step" quietly script "$step"
        expect "it says why" says "data/restoring cannot be read"
        expect "both databases are still there" grep -qE '^hcr hcr_replaced_[0-9_]+$' <(databases)
    done
    chmod 600 "$CHECKOUT/data/restoring"
    cp "$CHECKOUT/data/restoring" "$WORK/journal"
    expect "an older version understands the first line" \
        grep -qxE 'hcr_replaced_[0-9_]+ [^ ]+' <(head -n 1 "$WORK/journal")
    for step in "s/.*//" 's/. /X /' 's/$/ more/' 's/-/_/' 's/^/ /' 's/$/\nanother line/' \
        '1d' '2d' '2s/[0-9]/x/'; do
        sed "$step" "$WORK/journal" >"$CHECKOUT/data/restoring"
        refuse "a damaged one stops it too: $step" quietly script install
        expect "it says why" says "data/restoring cannot be read or is damaged"
        expect "both databases are still there" grep -qE '^hcr hcr_replaced_[0-9_]+$' <(databases)
    done
    cp "$WORK/journal" "$CHECKOUT/data/restoring"
    expect "install repairs it" quietly script install
    expect "the old data is there" has_room later
    expect "nothing is left behind" test "$(databases) $(versions)" = "hcr 1 1"

    echo "== A command that changes nothing after an interruption"
    interrupted KILL "self_test api" install
    refuse "a file that is no backup" quietly script restore "$CHECKOUT/README.md" --yes
    in_docker restart "$(container mqtt)" >/dev/null
    expect "the broker of the interrupted update still has its files" wait_for 60 healthy mqtt
    expect "install works" quietly script install
    expect "nothing is left behind" test "$(databases) $(versions)" = "hcr 1 1"

    echo "== Docker fails, also on the way back"
    local command
    for command in "install" "restore $BACKUPS/first.tar.gz --yes"; do
        # shellcheck disable=SC2086 # one word for each argument
        refuse "this fails: ${command%% *}" before "self_test worker" \
            "sudo systemctl stop docker.socket docker.service" $command
        expect "Docker was stopped" test -e "$WORK/stopped"
        refuse "and does not run" quietly in_docker ps
        expect "the containers of the new version still have their files" \
            test "$(find "$CHECKOUT/data/versions" -name mosquitto.conf | wc -l)" = 2
        sudo systemctl start docker.service
        expect "install repairs it" quietly script install
        expect "the old data is there" has_room later
        expect "everything runs" running
        expect "nothing is left behind" test "$(databases) $(versions)" = "hcr 1 1"
    done

    interrupted KILL "self_test api" restore "$BACKUPS/first.tar.gz" --yes
    expect "both are there" grep -qE '^hcr hcr_replaced_[0-9_]+$' <(databases)
    refuse "nobody can save data that is not final" quietly script backup
    expect "it says why" says "an earlier restore was interrupted"
    refuse "the status says it too" quietly script status
    echo "keep" >"$BACKUPS/restoring.backup"
    break_worker
    refuse "an install that fails" quietly script install
    repair_worker
    expect "it says what happened" says "An earlier restore was interrupted before it was complete"
    old_data_is_back
    expect "a file of the user is still there" grep -q keep "$BACKUPS/restoring.backup"

    break_worker
    interrupted KILL "RENAME TO hcr_restore" restore "$BACKUPS/first.tar.gz" --yes
    repair_worker
    expect "install finishes a way back that was interrupted" quietly script install
    expect "the old data is there" has_room later
    expect "nothing is left behind" test "$(databases) $(versions)" = "hcr 1 1"

    echo "== Interrupted after the restore is final"
    interrupted TERM "$OPEN" restore "$BACKUPS/first.tar.gz" --yes
    expect "it says that nothing is undone" says "nothing is undone"
    refuse "the web app is closed" web_app_answers
    refuse "the data is from the backup" has_room later
    expect "the data from before is still there" grep -qE '^hcr hcr_replaced_[0-9_]+$' <(databases)
    break_worker
    refuse "an install that fails" quietly script install
    repair_worker
    expect "it says which data is active" says "The active data is from a backup that was restored"
    expect "and where the other one is" says "$(databases | cut -d' ' -f2)"
    refuse "this is true" has_room later
    expect "and the web app is open" web_app_answers
    expect "install finishes the restore" quietly script install
    refuse "the data is still from the backup" has_room later
    expect "nothing is left behind" test "$(databases) $(versions)" = "hcr 1 1"

    for step in "$OPEN" "DROP DATABASE hcr_replaced" "image rm"; do
        add_room later
        interrupted KILL "$step" restore "$BACKUPS/first.tar.gz" --yes
        refuse "the data is from the backup" has_room later
        add_room after_restore
        expect "install works" quietly script install
        expect "data that was added since then stays" has_room after_restore
        refuse "the data is still from the backup" has_room later
        expect "nothing is left behind" test "$(databases) $(versions)" = "hcr 1 1"
    done

    echo "== Interrupted updates"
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
    refuse "the web app is closed" web_app_answers
    interrupted KILL "$OPEN" install
    expect "is finished by the next one" quietly script install
    expect "everything runs again" running
    expect "the web app is open" web_app_answers
    expect "with its data" has_room after_restore
    expect "nothing is left behind" test "$(databases) $(versions)" = "hcr 1 1"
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
    sudo install -d -m 0755 /srv/other /srv/other/mqtt /srv/other/deep /srv/ours
    sudo ln -s /srv/other /srv/link
    sudo ln -s /srv/other/mqtt /srv/ours/link
    sudo install -d -m 2750 -o 1883 /srv/ours/full
    sudo touch /srv/ours/full/file
    before=$(sudo find /srv -printf '%p %m %u %g %l\n' | sort)
    refused_folder "a link" /srv/ours/link "than /srv/other/mqtt."
    refused_folder "a link with a slash at its end" /srv/ours/link/ "than /srv/other/mqtt."
    refused_folder "a link above it" /srv/link/mqtt "than /srv/other/mqtt."
    refused_folder "a link higher above it" /srv/link/deep/mqtt "than /srv/other/deep/mqtt."
    refused_folder "a way through another folder" /srv/other/../ours/new "than /srv/ours/new."
    refused_folder "a file" /srv/ours/full/file/mqtt "is not a folder"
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

# The installation is only compatible since the version that added compose.closed.yaml.
last_version_without_https() {
    local commit
    for commit in $(git -C "$CHECKOUT" rev-list --topo-order HEAD); do
        if in_commit compose.closed.yaml && ! in_commit deploy/caddy; then
            echo "$commit"
            return
        fi
    done
    return 1
}
in_commit() { git -C "$CHECKOUT" cat-file -e "$commit:$1" 2>/dev/null; }

test_old_port() {
    local new old number folder
    new=$(git -C "$CHECKOUT" rev-parse HEAD)
    old=$(last_version_without_https) || failed "this test needs the full history of Git"
    checkout "$old"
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
    repair_files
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
    expect "the web app has HTTPS" web_app_answers
    folder=$(authority)
    refuse "the port is closed" port_is_open 8080
    refuse "its network is gone" grep -q "${PROJECT}_web" <(in_docker network ls)
    expect "the data is there" test "$(rooms)" = first

    echo "== The way back"
    checkout "$old"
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
    expect "the devices do not need a new certificate" test "$(authority)" = "$folder"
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
elif [[ $PART == restores ]]; then
    test_failed_restores
    test_files_and_states_of_the_user
    test_socket_folder
else
    test_interruptions
fi
finish
