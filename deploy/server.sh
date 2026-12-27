#!/bin/bash
# Runs the server in containers: MQTT broker, database, our own programs and a proxy for HTTPS.
# Run it as your normal user. It uses sudo only for the steps that need it.
#
#   secrets/          random passwords, created once
#   .env              settings, created once from .env.example
#   data/backups/     backups
#   data/versions/    what is needed to run a version: its settings, and an image with the same name
#   data/installed    a link to the version that is in use
#   data/tried        a link to the last version that wanted to change the tables, until an update works
#   data/restoring    exists while a restore exchanges the databases
#   data/tmp/         a private copy of a backup while it is restored
#   data/unfinished   a list of the temporary files of this script, so that it never deletes others
#
# An update or restore first prepares everything, starts it closed, and checks it. Then it changes the
# link data/installed, which is one step that happens or does not. Before it, each error and each
# interruption leads back. After it, nothing is undone: the server opens, and what is old is removed.
# The certificate authority belongs to the version, see authority.sh, so this is also true for it.
#
# This must also work with the old bash 3.2 of a Mac, for the demo.

set -euo pipefail

# Docker would read the input of this script, for example the rest of a script that calls it.
# Only the question before a restore uses the real input, as number 3.
exec 3<&0 </dev/null

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
PROJECT=${COMPOSE_PROJECT_NAME:-home-control-room}
SECRETS_DIR=$ROOT/secrets
SECRETS=(db_owner_password db_api_password db_worker_password
    mqtt_collector_password mqtt_worker_password mqtt_bosch_password mqtt_ikea_password)
OLD_SECRETS=(db_app_password) # of older versions
# All services that use the database, in the order of their start.
PROGRAMS=(api worker)
BACKUPS=$ROOT/data/backups
VERSIONS=$ROOT/data/versions
INSTALLED=$ROOT/data/installed
TRIED=$ROOT/data/tried
JOURNAL=$ROOT/data/restoring
TEMPORARY=$ROOT/data/tmp
TEMPORARY_FILES=$ROOT/data/unfinished
TEMPORARY_FILES_TITLE="Temporary files of deploy/server.sh, which it deletes itself:"

# shellcheck source=deploy/collector-account.sh
source "$ROOT/deploy/collector-account.sh"
# shellcheck source=deploy/authority.sh
source "$ROOT/deploy/authority.sh"
BROKER_UID=1883 # the user mosquitto in the container
# shellcheck source=deploy/pairing.sh
source "$ROOT/deploy/pairing.sh"

DOCKER=(docker)
COMPOSE_OPTIONS=() # see use_checkout and use_version

usage() {
    cat <<TEXT
Usage: deploy/server.sh COMMAND

  install                    install this version and start it, also to update
  status                     show whether everything runs
  backup [FILE]              save the database, by default in data/backups/
  restore FILE [--yes]       replace the database by a backup, also to go back to an older version
  uninstall [--delete-data]  remove the server; keeps the data by default

  pair-bosch                 read the thermostats of a Bosch controller, or choose its rooms again
  unpair-bosch               stop this, and delete the key
  pair-ikea                  read the lights of an IKEA TRADFRI gateway, or choose them again
  unpair-ikea                stop this, and delete the key

  create-admin               create the first user of the web app
  reset-password USERNAME    give a user a temporary password

  certificate                copy the certificate for the phones, and show its fingerprint
  backup-authority [FILE]    save the certificate authority with its key, encrypted
  restore-authority FILE     use a saved certificate authority again
  replace-authority [--yes]  create a new one, for example if the key was stolen

  demo [--quiet-logins]      start a second server with invented sensors; can hide the passwords
  demo-logins                show the address and the logins of the demo again
  demo-stop                  remove the demo and its data
TEXT
}

fail() {
    echo "Error: $*" >&2
    exit 1
}

# Only one at a time, or two of them could swap and remove each other's databases. The lock ends
# with the script and creates no file. The demo has its own database and works without it.
only_one_at_a_time() {
    exec 9</etc
    flock --nonblock 9 || fail "this script is already running."
    remove_temporary_files # now nobody uses them, and this command has not created its own yet
}

# --- Docker ---

find_docker() {
    local help="The README explains how to install it."
    command -v docker >/dev/null || fail "Docker is missing. $help"
    docker compose version >/dev/null 2>&1 || fail "Docker Compose is missing. $help"
    if docker version >/dev/null 2>&1; then return; fi
    [[ $(uname) == Linux ]] || fail "Docker does not run. Start it first."
    # Only members of the group docker, who are almost root, may use it directly.
    DOCKER=(sudo docker)
    "${DOCKER[@]}" version >/dev/null || fail "Docker does not run. Try: sudo systemctl start docker"
}

compose() {
    local name options=("${COMPOSE_OPTIONS[@]}")
    for name in "${PAIRED_COLLECTORS[@]}"; do
        if is_paired "$name"; then options+=(--profile "$name"); fi
    done
    "${DOCKER[@]}" compose --progress quiet --project-name "$PROJECT" "${options[@]}" "$@"
}

# start_services [OPTION...] SERVICE...   start them and wait until they are healthy
start_services() {
    if ! compose up --detach --wait --no-deps "$@"; then
        echo "Last messages:" >&2
        compose logs --tail 20 >&2 || true
        fail "the server does not start."
    fi
}

# Nobody may get in while something changes, so this comes first. It does not use Compose, because a
# version from before HTTPS does not know the proxy.
stop_proxy() {
    local container
    container=$("${DOCKER[@]}" ps --quiet --filter label=com.docker.compose.service=caddy \
        --filter label=com.docker.compose.oneoff=False \
        --filter "label=com.docker.compose.project=$PROJECT") || return 1
    [[ -z $container ]] || "${DOCKER[@]}" stop "$container" >/dev/null
}

# New readings wait in the MQTT broker.
close_server() { stop_proxy && compose stop "${PROGRAMS[@]}"; }

# Which version the commands above use. The demo uses the files in this folder.
use_checkout() { COMPOSE_OPTIONS=(--project-directory "$ROOT" --file "$ROOT/compose.yaml"); }
# use_version NAME [closed]   "closed" keeps everybody out, see compose.closed.yaml
use_version() {
    local folder=$VERSIONS/$1
    COMPOSE_OPTIONS=(--project-directory "$folder" --file "$folder/compose.yaml")
    if [[ ${2:-} == closed ]]; then COMPOSE_OPTIONS+=(--file "$folder/compose.closed.yaml"); fi
}
use_checkout

is_installed() { [[ -e $INSTALLED/compose.yaml ]]; }
# Print the name of the version to which a link points, or nothing.
version_of() { basename "$(readlink "$1" || true)"; }
use_installed() {
    is_installed || fail "the server is not installed. Run: deploy/server.sh install"
    use_version "$(version_of "$INSTALLED")"
}
# point LINK NAME   in one step, so an interruption leaves the old or the new link
point() {
    ln -sfn "versions/$2" "$1.new"
    sync
    mv -T "$1.new" "$1"
    sync
}

# tables [status]   bring the tables up to date, or only print their version and what is missing
tables() {
    compose run --rm -T --no-deps migrate python -m home_control_room.server.migrate "$@"
}

# backup_tool save|check|load   the file is the input or output
backup_tool() {
    compose run --rm -T --no-deps migrate python -m home_control_room.server.backup "$1"
}

# Print the answer of the database to one query.
query() {
    compose exec -T db psql --username=hcr_owner --dbname=hcr --no-psqlrc "$@"
}

# For the databases themselves, so it must not be connected to ours.
admin_query() {
    compose exec -T db psql --username=hcr_owner --dbname=postgres --no-psqlrc --quiet \
        --tuples-only --no-align --set=ON_ERROR_STOP=1 "$@"
}

# --- The databases of a restore ---
#
# A restore fills hcr_restore, which is never the only copy of anything. Then hcr, which is the active
# one, gets a name like hcr_replaced_20300101_120000, and hcr_restore becomes hcr, in one step. Before
# that, the journal gets this name and the version that will be installed. So after an interruption:
#
#   the journal names the installed version     the restore is complete, only the old data is still there
#   it names another version                    the restore is not complete, and the old data comes back

remove_unfinished_restore() {
    admin_query --command="SET client_min_messages = warning" \
        --command="DROP DATABASE IF EXISTS hcr_restore WITH (FORCE)"
}

replaced_databases() {
    admin_query --command="SELECT datname FROM pg_database WHERE datname LIKE 'hcr\_replaced\_%'"
}

remove_replaced() {
    local names name
    names=$(replaced_databases) || return 1
    for name in $names; do
        admin_query --command="DROP DATABASE $name WITH (FORCE)"
    done
}

# rename_databases OLD NEW OLD NEW   both or none
rename_databases() {
    admin_query --single-transaction --command="ALTER DATABASE $1 RENAME TO $2" \
        --command="ALTER DATABASE $3 RENAME TO $4"
}

# The second line is a checksum. So a damaged journal is noticed, whatever has changed in it. An older
# version of this script reads only the first line, so this must stay as it is.
journal_text() { # journal_text NAME_OF_THE_DATABASE VERSION
    echo "$1 $2"
    echo "checksum $(cksum <<<"$1 $2")"
}

# Without the journal, nobody knows which database is the right one. So an error while reading it must
# never look like "there is none". It is read here and nowhere else.
JOURNAL_REPLACED= # empty: there is no journal
JOURNAL_VERSION=
JOURNAL_ERROR=
journal_is_clear() {
    local text
    JOURNAL_REPLACED=
    JOURNAL_VERSION=
    [[ -e $JOURNAL || -L $JOURNAL ]] || return 0
    text=$(cat "$JOURNAL" 2>/dev/null) || text=
    read -r JOURNAL_REPLACED JOURNAL_VERSION <<<"$text"
    if [[ $text == "$(journal_text "$JOURNAL_REPLACED" "$JOURNAL_VERSION")" ]]; then
        return 0 # with the number, see clean_up
    fi
    if [[ -n $JOURNAL_ERROR ]]; then return 1; fi # it was already said
    JOURNAL_ERROR=yes
    echo "$JOURNAL cannot be read or is damaged. It says which data is the right one after a restore"
    echo "that was interrupted. Nothing was deleted. Repair the file and run: deploy/server.sh install"
    return 1
} >&2

restore_is_pending() {
    journal_is_clear || exit 1
    [[ -n $JOURNAL_VERSION && $JOURNAL_VERSION != "$(version_of "$INSTALLED")" ]]
}

# Nobody knows how far a restore came that failed or was interrupted. So this looks. It needs
# restore_is_pending before.
undo_replacement() {
    local names
    compose up --detach --wait --no-deps db &&
        names=$(admin_query --command="SELECT datname FROM pg_database") || return 1
    if grep -qx "$JOURNAL_REPLACED" <<<"$names"; then
        echo "Going back to the data from before"
        close_server && admin_query --command="SELECT count(pg_terminate_backend(pid))
            FROM pg_stat_activity WHERE datname = 'hcr'" >/dev/null &&
            rename_databases hcr hcr_restore "$JOURNAL_REPLACED" hcr || return 1
    elif ! grep -qx hcr_restore <<<"$names"; then
        # The two are exchanged in one step, so one of them is always there.
        echo "The journal names the database $JOURNAL_REPLACED, but it does not exist." >&2
        return 1
    fi
    rm -f "${JOURNAL:?}"
}

# For commands that use the data, but must not decide about it.
require_settled() {
    if restore_is_pending; then
        fail "an earlier restore was interrupted before it was complete. Run deploy/server.sh install" \
            "first. It goes back to the data from before the restore."
    fi
}

# Finish or undo what an interrupted command has left. After this, hcr has the right data.
settle() {
    if is_installed; then use_installed; else use_version "$NEW"; fi
    if restore_is_pending; then
        echo "An earlier restore was interrupted before it was complete"
        CHANGING=yes
        NOTHING_CHANGED=
        undo_replacement || fail "the database does not go back to the data from before it."
    fi
    start_services db
    rm -f "${JOURNAL:?}"
    remove_unfinished_restore
    tell_about_replaced
}

tell_about_replaced() {
    local names name
    names=$(replaced_databases) || return 1
    for name in $names; do
        echo "The active data is from a backup that was restored. The data from before that restore is"
        echo "still in the database $name. It is deleted as soon as a new version runs."
    done
}

# --- Start a version, or return to the one before ---

# check_space FOLDER BYTES
check_space() {
    local free
    free=$(df --output=avail --block-size=1 "$1" | tail -n 1)
    ((free >= $2)) || fail "$1 has only $((free / 1000000)) MB of free space, but this needs" \
        "$(($2 / 1000000)) MB. $NOTHING_CHANGED"
}

docker_folder() { "${DOCKER[@]}" info --format '{{.DockerRootDir}}'; }

# Whether something else already uses the address. If it is only noticed after the last check, the new
# version is final and cannot be opened.
check_port() {
    local ours used
    { ours=$(compose ps --quiet --status running caddy) &&
        used=$(ss --listening --tcp --numeric --no-header "sport = :443"); } ||
        fail "cannot find out who uses the port 443. $NOTHING_CHANGED"
    if [[ -z $ours && -n $used ]]; then
        fail "another program uses the port 443. Stop it first. $NOTHING_CHANGED"
    fi
}

build() {
    echo "Building"
    compose build --quiet || fail "the build failed. $NOTHING_CHANGED"
}

# Copy what is needed to run the version in this folder, also after the next `git pull`.
new_version() {
    local folder
    install -d -m 0700 "$ROOT/data" "$VERSIONS"
    folder=$(mktemp -d "$VERSIONS/$(date +%Y%m%d-%H%M%S)-XXXXXX")
    NEW=$(basename "$folder")
    mkdir "$folder/deploy"
    cp "$ROOT/compose.yaml" "$ROOT/compose.closed.yaml" "$folder/"
    cp -R "$ROOT/deploy/mosquitto" "$ROOT/deploy/caddy" "$folder/deploy/"
    cp "$ROOT/.env" "$folder/settings"
    {
        cat "$folder/settings"
        echo
        echo "SECRETS_DIR='$SECRETS_DIR'"
        echo "HCR_IMAGE_TAG=$NEW"
        echo "HCR_SOURCE='$ROOT'"
        echo "HCR_AUTHORITY=$AUTHORITY"
    } >"$folder/.env"
    git -C "$ROOT" rev-parse --short HEAD >"$folder/commit" 2>/dev/null || rm "$folder/commit"
}

# Everything that can be found out before something changes.
prepare_version() {
    set_hostname
    if [[ -z $AUTHORITY ]]; then choose_authority "$(setting HCR_HOSTNAME)"; fi
    new_version
    settle
    use_version "$NEW" closed
    check_space "$(docker_folder)" 1000000000
    build
    # Otherwise the server would be closed during the download, or stay closed if it fails.
    compose pull --quiet --policy missing db mqtt caddy ||
        fail "the images of the other programs could not be downloaded. $NOTHING_CHANGED"
    check_port
}

# state SERVICE   which container it is, since when it runs, and whether it is healthy
state() {
    echo "$1" "$("${DOCKER[@]}" inspect --format \
        '{{.Id}} {{.State.StartedAt}} {{.RestartCount}} {{.State.Status}} {{.State.Health.Status}}' \
        "$(compose ps --all --quiet "$1")" 2>/dev/null)"
}

start_version() {
    local program
    STARTED=$(state db)
    # Always new, because Docker does not notice changes in deploy/mosquitto.
    start_services --force-recreate mqtt
    STARTED+=$'\n'$(state mqtt)
    for program in "${PROGRAMS[@]}"; do
        compose run --rm -T --no-deps "$program" \
            python -m home_control_room.server.self_test "$program" ||
            fail "the program $program cannot work with the database."
    done
    for program in "${PROGRAMS[@]}"; do
        start_services --remove-orphans "$program"
        STARTED+=$'\n'$(state "$program")
    done
}

# Each program was healthy after its start, but maybe not for long. This only looks: a command like
# `compose up` would start a dead container again and hide the problem.
check_programs() {
    local service now
    for service in db mqtt "${PROGRAMS[@]}"; do
        now=$(state "$service")
        # If Docker does not answer, both are empty and also the same.
        { [[ $now == *" running healthy" ]] && grep -qxF "$now" <<<"$STARTED"; } ||
            fail "$service stopped, was started again, or is not healthy any more."
    done
    # Docker looks only every 30 seconds.
    compose exec -T api python -m home_control_room.server.api.healthcheck ||
        fail "the API does not answer any more."
}

# An error of the proxy would otherwise only appear when nothing can be undone any more. So this starts
# it for a moment in a container without a network, and opens the web app from inside. Everything else
# is real: its settings, the certificate authority and the socket of the API.
try_proxy() {
    local messages
    # shellcheck disable=SC2016 # the variables are those of the container
    messages=$(compose run --rm -T --no-deps caddy sh -c '
        caddy run --config /etc/caddy/Caddyfile --adapter caddyfile &
        for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
            sleep 1
            if sh /etc/caddy/healthcheck.sh; then exit 0; fi
            kill -0 $! || exit 1
        done
        exit 1' 2>&1) && return
    echo "$messages" | tail -n 20 >&2
    return 1
}

# Let everybody in. Only this starts the proxy, and lets the worker store readings.
open_version() {
    use_version "$NEW"
    compose up --detach --wait --no-deps "${PROGRAMS[@]}" caddy
}

tables_version() {
    query --tuples-only --no-align --command="SELECT max(version) FROM hcr.schema_migrations"
}
# Whether the installed version can use the tables. This is not the case after a failed update.
tables_fit() {
    local version
    version=$(tables_version) || fail "the database does not answer."
    [[ $version == "$(<"$INSTALLED/tables")" ]]
}

# Start the new version closed, check it, make it the installed one, and open it.
install_version() {
    local name
    start_version
    tables_version >"$VERSIONS/$NEW/tables"
    check_programs
    try_proxy || fail "the proxy does not start, or cannot open the web app."
    sudo touch "$AUTHORITY/used" # from here on, it can become the one that the devices know
    check_programs # again, because the trial takes some seconds
    point "$INSTALLED" "$NEW"
    # From here on, nothing is undone.
    open_version || fail "the server could not be opened."
    for name in "${OLD_SECRETS[@]}"; do rm -f "${SECRETS_DIR:?}/${name:?}"; done
    # Older versions had a port for the web app, in this network.
    "${DOCKER[@]}" network rm "${PROJECT}_web" >/dev/null 2>&1 || true
    rm -f "${JOURNAL:?}" "${TRIED:?}"
    remove_replaced
    update_paired_collectors
    remove_remains
    remove_other_authorities
    AUTHORITY=
    remove_other_versions
}

# Images that were replaced, and containers of commands that were killed.
remove_remains() {
    "${DOCKER[@]}" container prune --force --filter label=com.docker.compose.oneoff=True \
        --filter "label=com.docker.compose.project=$PROJECT" >/dev/null
    "${DOCKER[@]}" image prune --force --filter label=home-control-room=server >/dev/null
}

# The folders and files that our containers use, also stopped ones. After an interruption, these can
# belong to a version that was never installed.
mounted_paths() {
    local containers
    containers=$("${DOCKER[@]}" ps --all --quiet --filter "label=com.docker.compose.project=$PROJECT") &&
        xargs -r "${DOCKER[@]}" inspect --format '{{range .Mounts}}{{println .Source}}{{end}}' \
            <<<"$containers"
}

# Versions that are not in use, with their images.
remove_other_versions() {
    local folder name image used
    used=$(mounted_paths) || return 0 # nobody knows, so nothing is deleted
    for folder in "$VERSIONS"/*/; do
        name=$(basename "$folder")
        image=$PROJECT-server:$name
        if [[ ! -d $folder || $name == "$(version_of "$INSTALLED")" || $name == "$(version_of "$TRIED")" ]]; then
            continue
        fi
        if [[ $used == *"/data/versions/$name/"* ]]; then continue; fi
        # An image that a container still uses stays, and its folder too, for the next time.
        if "${DOCKER[@]}" image inspect "$image" >/dev/null 2>&1; then
            "${DOCKER[@]}" image rm "$image" >/dev/null 2>&1 || continue
        fi
        rm -rf "${VERSIONS:?}/${name:?}"
    done
}

stop_programs() {
    if close_server; then
        echo "The server is stopped."
    else
        echo "The server could not be stopped."
    fi
}

# After a failed or interrupted update or restore. It must also work if the new version is broken.
return_to_installed() {
    local services version
    if ! is_installed; then
        stop_programs
        echo "Solve the problem and run: deploy/server.sh install"
        return 0
    fi
    use_installed
    if ! compose up --detach --wait --no-deps db || ! version=$(tables_version); then
        stop_programs
        echo "The database does not answer. No data was deleted. Solve the problem and run:"
        echo "deploy/server.sh install"
        return 0
    fi
    if [[ $version != "$(<"$INSTALLED/tables")" ]]; then
        show_way_back
    else
        rm -f "${TRIED:?}"
        # Without `migrate`, which only runs once, and the paired collectors, which were not touched yet.
        services=$(compose config --services | grep -vx -e migrate "${PAIRED_COLLECTORS[@]/#/-e}")
        # shellcheck disable=SC2086 # one word for each service
        if compose up --detach --wait --no-deps --remove-orphans $services; then
            echo "The version from before runs again, with the data from before."
        else
            echo "The data is the one from before, but the version from before does not start either."
        fi
    fi
    tell_about_replaced
}

# The installed version cannot use the tables any more. Nobody could use the new version yet.
show_way_back() {
    local backup='' settings=''
    echo "The tables were already changed for the new version, so the version from before cannot use them."
    stop_programs
    if compose up --detach --wait --no-deps mqtt; then
        echo "New readings wait in the broker."
    else
        echo "The broker does not start either, so new readings cannot wait there."
    fi
    echo "Solve the problem and run again: deploy/server.sh install"
    if [[ -e $INSTALLED/backup ]]; then backup=$(<"$INSTALLED/backup"); fi
    if [[ -z $backup || ! -f $ROOT/$backup || ! -e $INSTALLED/commit ]]; then
        echo "The backup of the version from before, or the name of that version, is missing. So this"
        echo "script cannot say how to go back to it."
        return 0
    fi
    # The new settings can be the reason for the failure, or unknown to the old version.
    if ! cmp --silent "$ROOT/.env" "$INSTALLED/settings"; then
        settings=$'\n  cp data/installed/settings .env'
    fi
    cat <<TEXT
Or go back to the version and the data from before the update. This loses everything after it:

  git switch --detach $(<"$INSTALLED/commit")$settings
  deploy/server.sh restore $backup
TEXT
}

# What clean_up still has to undo or remove.
UNFINISHED_BACKUP=
PRIVATE_COPY= # of the backup that is restored
NEW=          # the version that is being installed
CHANGING=     # the containers are not those of the installed version
RESTORING=    # hcr_restore may exist
STARTED=      # see check_programs
NOTHING_CHANGED="Nothing was changed."

# In a trap, a `return` without a number returns the error from before the trap.
clean_up() {
    trap '' INT TERM HUP
    if [[ -n $UNFINISHED_BACKUP ]]; then rm -f "${UNFINISHED_BACKUP:?}"; fi
    if [[ -n $PRIVATE_COPY ]]; then rm -f "${PRIVATE_COPY:?}"; fi
    if [[ -z $NEW ]]; then
        if [[ -n $AUTHORITY ]]; then remove_other_authorities || true; fi
        return 0
    fi
    if [[ $(version_of "$INSTALLED") == "$NEW" ]]; then
        echo "The new version and its data are complete, and nothing is undone. But the last steps are"
        echo "missing, so the web app can still be closed. Solve the problem and run:"
        echo "deploy/server.sh install"
        return 0
    fi
    journal_is_clear || return 0
    if restore_is_pending && ! undo_replacement; then
        echo "The restore failed, and the script could not go back to the data from before it. Nothing was"
        echo "deleted. Solve the problem and run deploy/server.sh install. It tries this again."
        return 0
    fi
    if [[ -n $RESTORING ]]; then remove_unfinished_restore || true; fi
    if [[ -n $CHANGING ]]; then return_to_installed || true; fi
    remove_other_authorities || true
    remove_other_versions || true
} >&2
trap clean_up EXIT

# --- Files ---

create_secrets() {
    local name bytes volumes
    volumes=$("${DOCKER[@]}" volume ls --quiet) || fail "Docker does not answer."
    if [[ ! -e $SECRETS_DIR/db_owner_password ]] && grep -qx "${PROJECT}_db-data" <<<"$volumes"; then
        fail "there is already a database, but its passwords are missing in $SECRETS_DIR."
    fi
    install -d -m 0700 "$ROOT/secrets" "$SECRETS_DIR"
    for name in "${SECRETS[@]}"; do
        if [[ -e $SECRETS_DIR/$name ]]; then continue; fi
        # Someone has to type the passwords of the demo, so they are shorter.
        if [[ $name == demo_* ]]; then bytes=8; else bytes=32; fi
        head -c "$bytes" /dev/urandom | od -An -tx1 | tr -d ' \n' >"$SECRETS_DIR/$name.new"
        # The folder keeps other users out. The containers, which have other users, get single
        # files from it and must be able to read them.
        chmod 0644 "$SECRETS_DIR/$name.new"
        mv "$SECRETS_DIR/$name.new" "$SECRETS_DIR/$name"
    done
}

# The name of the web app in the home network. Its certificate is only valid for this name.
set_hostname() {
    local name label='[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?'
    name=$(setting HCR_HOSTNAME)
    if [[ -z $name ]]; then
        # Raspberry Pi OS announces this name in the network (mDNS).
        name=$(uname -n | cut -d. -f1 | tr '[:upper:]' '[:lower:]').local
        printf '\n# The web app has the address https://HCR_HOSTNAME\nHCR_HOSTNAME=%s\n' "$name" \
            >>"$ROOT/.env"
    fi
    [[ ${#name} -le 253 && $name =~ ^($label\.)+[a-z]([a-z0-9-]{0,61}[a-z0-9])?$ ]] ||
        fail "HCR_HOSTNAME in .env must be a name like raspberrypi.local, in small letters."
}

setting() {
    sed -n "s/^$1=//p" "$ROOT/.env" | tail -n 1
}

require_installation() {
    [[ -e $ROOT/.env && -e $SECRETS_DIR/db_owner_password ]] ||
        fail "the server is not installed. Run: deploy/server.sh install"
}

# --- Connection to the collector, which runs outside of the containers ---

COLLECTOR_UNIT=/etc/systemd/system/$COLLECTOR.service
collector_installed() { [[ -e $COLLECTOR_UNIT ]]; }

check_collector() {
    if collector_installed && ! grep -q "^EnvironmentFile=.*$SERVER_SETTINGS" "$COLLECTOR_UNIT"; then
        fail "the installed collector is too old to send readings to the server." \
            "Update it first: deploy/govee-service.sh install"
    fi
}

restart_collector() {
    # A collector that was stopped on purpose stays stopped.
    if systemctl is-active --quiet "$COLLECTOR" || systemctl is-failed --quiet "$COLLECTOR"; then
        sudo systemctl restart "$COLLECTOR"
        echo "Restarted the collector"
    fi
}

# This runs as root in a folder that somebody chose in .env. So it never changes the rights of a
# folder that is not ours, and never follows a link.
create_socket_folder() {
    local folder=$1 parent real path
    parent=$(dirname "$folder")
    real=$(sudo realpath -m -- "$folder")
    [[ $real == "$folder" ]] ||
        fail "$folder is a link, contains one, or is written in another way than $real." \
            "Write the real folder as MQTT_SOCKET_DIR in .env."
    for path in "$parent" "$folder"; do
        if sudo test -e "$path" && ! sudo test -d "$path"; then
            fail "$path is not a folder. Choose another MQTT_SOCKET_DIR in .env."
        fi
    done
    if sudo test -e "$folder" && ! { [[ $(sudo stat -c '%u %a' "$folder") == "$BROKER_UID 2750" ]] &&
        [[ -z $(sudo find "$folder" -mindepth 1 ! \( -name mqtt.sock -type s \) -print -quit) ]]; }; then
        fail "$folder already exists and is not from this script." \
            "Choose another MQTT_SOCKET_DIR in .env."
    fi
    create_account # the collector itself can also be installed later
    if ! sudo test -e "$parent"; then sudo install -d -m 0755 "$parent"; fi
    if sudo test -e "$folder"; then
        sudo chgrp --no-dereference "$COLLECTOR" "$folder" # the account can be new
    else
        # Files in this folder get its group (2...), so that only the collector can use the socket.
        sudo install -d -m 2750 -o "$BROKER_UID" -g "$COLLECTOR" "$folder"
    fi
    sudo -u "$COLLECTOR" test -x "$folder" ||
        fail "the collector cannot reach $folder, because $parent or a folder above it is closed."
}

connect_collector() {
    local folder=$1
    sudo install -d -m 0750 -o root -g "$COLLECTOR" "$CONFIG_DIR"
    sudo install -m 0640 -o root -g "$COLLECTOR" "$SECRETS_DIR/mqtt_collector_password" \
        "$SERVER_PASSWORD"
    sudo install -m 0640 -o root -g "$COLLECTOR" /dev/stdin "$SERVER_SETTINGS" <<TEXT
# Written by deploy/server.sh. With this file, the collector also sends readings to the server.
HCR_MQTT_SOCKET=$folder/mqtt.sock
HCR_MQTT_USERNAME=collector
HCR_MQTT_PASSWORD_FILE=$SERVER_PASSWORD
TEXT
    restart_collector
}

# --- Commands ---

install_server() {
    local folder status version missing
    [[ $(uname) == Linux ]] || fail "this works only on Linux. Try: deploy/server.sh demo"
    only_one_at_a_time
    check_account
    check_collector
    find_docker
    if [[ ! -e $ROOT/.env ]]; then
        install -m 0600 "$ROOT/.env.example" "$ROOT/.env"
        echo "Created .env with the default settings"
    fi
    folder=$(setting MQTT_SOCKET_DIR)
    [[ $folder == /?*/?* ]] || fail "MQTT_SOCKET_DIR is missing in .env. See .env.example."
    create_secrets
    create_socket_folder "$folder"
    prepare_version
    start_services db
    status=$(tables status) || fail "this version of the server does not fit to the data." \
        "$NOTHING_CHANGED To go back to an older version, restore a backup from that time."
    read -r version missing <<<"$status"
    CHANGING=yes
    stop_proxy
    if ((version > 0 && missing > 0)); then save_before_update "$version"; fi
    if ((missing > 0)); then point "$TRIED" "$NEW"; fi
    tables || fail "the tables could not be updated."
    install_version
    connect_collector "$folder"
    NEW=
    echo "The server is running: https://$(setting HCR_HOSTNAME)"
    if [[ $(query --tuples-only --no-align --command="
        SELECT count(*) FROM hcr.users WHERE active AND role = 'admin'") == 0 ]]; then
        echo "Next, create the first user of the web app: deploy/server.sh create-admin"
        echo "Then get the certificate for your devices: deploy/server.sh certificate"
    fi
}

# save_before_update VERSION_OF_THE_TABLES
save_before_update() {
    local file
    file=data/backups/before-update-$(date +%Y%m%d-%H%M%S).tar.gz
    echo "The tables will change, so this saves them first"
    close_server
    write_backup "$ROOT/$file"
    # The way back to the installed version. After a failed update, the tables are already newer, and
    # a backup of them does not lead back.
    if is_installed && [[ $1 == "$(<"$INSTALLED/tables")" ]]; then
        echo "$file" >"$INSTALLED/backup.new"
        sync
        mv "$INSTALLED/backup.new" "$INSTALLED/backup"
    fi
}

# --- The certificate authority ---

# A copy without the key, at a place that the user can reach from another computer.
certificate() {
    local folder name dates fingerprint file=$ROOT/data/certificate/home-control-room.crt
    require_installation
    folder=$(current_authority) || exit 1
    { [[ -n $folder ]] && sudo test -e "$folder/root.crt"; } ||
        fail "there is no certificate yet. Run: deploy/server.sh install"
    install -d -m 0700 "$ROOT/data" "$ROOT/data/certificate"
    # Through cat, because openssl does not notice a full disk.
    { sudo cat "$folder/root.crt" | openssl x509 | cat >"$file" && name=$(authority_name "$folder") &&
        dates=$(certificate_info "$folder" -startdate -enddate) &&
        fingerprint=$(authority_fingerprint "$folder"); } || fail "the certificate could not be copied."
    cat <<TEXT
Certificate for your devices: $file
Only valid for:               $name
$(sed 's/^notBefore=/Valid from:                   /; s/^notAfter=/Valid until:                  /' <<<"$dates")
SHA-256 fingerprint:
  $fingerprint

It contains no secret. How to install it: docs/guides/phone.en.md or phone.de.md
TEXT
}

backup_authority() {
    local folder password again file=${1:-$ROOT/data/authority-$(date +%Y%m%d-%H%M%S).pem}
    require_installation
    [[ -t 3 ]] || fail "run this in a terminal, because it asks for a password."
    [[ ! -e $file && ! -L $file ]] || fail "$file already exists."
    folder=$(current_authority) || exit 1
    { [[ -n $folder ]] && sudo test -e "$folder/root.key"; } ||
        fail "there is no certificate authority yet."
    UNFINISHED_BACKUP=$(mktemp "$file.unfinished.XXXXXX") || fail "cannot create $file."
    echo "Choose a password for the file, with at least 5 words. Without it, the file is useless."
    IFS= read -r -s -p "Password: " password <&3 || fail "no password."
    echo
    IFS= read -r -s -p "Repeat the password: " again <&3 || fail "no password."
    echo
    [[ $password == "$again" ]] || fail "the passwords are different."
    ((${#password} >= 12)) || fail "the password needs at least 12 characters."
    write_authority_backup "$folder" "$UNFINISHED_BACKUP" "$password" ||
        fail "the backup could not be written, or not be read again. Is the disk full?"
    mv --no-target-directory --update=none-fail "$UNFINISHED_BACKUP" "$file" ||
        fail "$file already exists."
    UNFINISHED_BACKUP=
    echo "Saved $file"
}

restore_authority() {
    [[ -f ${1:-} ]] || fail "which file? Example: deploy/server.sh restore-authority FILE"
    require_installation
    only_one_at_a_time
    [[ -t 3 ]] || fail "run this in a terminal, because it asks for a password."
    find_docker
    require_certainty
    set_hostname
    read_authority_backup "$1" "$(setting HCR_HOSTNAME)"
    install_server
    echo "The server uses the certificate authority from $1."
}

replace_authority() {
    local answer
    require_installation
    only_one_at_a_time
    if [[ ${1:-} != --yes ]]; then
        echo "After this, no device can open the web app until you have installed the new certificate"
        echo "on it, see docs/guides/. The old key is deleted."
        read -r -p "Type yes to continue: " answer <&3 || true
        [[ ${answer:-} == yes ]] || fail "stopped. Nothing was changed."
    fi
    find_docker
    require_certainty
    set_hostname
    make_authority "$(setting HCR_HOSTNAME)"
    install_server
    certificate
}

# Asks for passwords, so it needs the real input. The passwords never pass through this script.
manage_users() {
    require_installation
    find_docker
    [[ -t 3 ]] || fail "run this in a terminal, because it asks for a password."
    only_one_at_a_time # a restore would throw this change away
    require_settled
    use_installed
    start_services db
    tables_fit ||
        fail "the last update failed. Run deploy/server.sh install first."
    compose run --rm --no-deps api python -m home_control_room.server.admin "$@" <&3
}

# For queries of readings, as in the web app: a clock can be wrong.
NOT_WRONG="NOT clock_was_wrong AND measured_at <= now() + interval '5 minutes'"

status() {
    require_installation
    find_docker
    use_installed
    compose ps --all
    echo
    query --tuples-only --no-align --command="
        SELECT count(*) || ' readings, the newest one from ' || coalesce(max(measured_at)::text, '-')
        FROM hcr.readings WHERE $NOT_WRONG" || fail "the database does not answer."
    tables_fit || echo "The last update failed. Run: deploy/server.sh install"
    require_settled
}

# write_backup FILE   save the database and read the file again
write_backup() {
    local file=$1
    install -d -m 0700 "$ROOT/data" "$BACKUPS"
    [[ ! -e $file && ! -L $file ]] || fail "$file already exists."
    UNFINISHED_BACKUP=$(temporary_file "$file.unfinished") || fail "cannot create $file."
    backup_tool save >"$UNFINISHED_BACKUP" || fail "the backup failed."
    backup_tool check <"$UNFINISHED_BACKUP" >/dev/null || fail "the new backup cannot be read."
    sync # before the rename, so that a power failure leaves no incomplete backup
    mv --no-target-directory --update=none-fail "$UNFINISHED_BACKUP" "$file" ||
        fail "$file already exists."
    UNFINISHED_BACKUP=
    echo "Saved $file"
}

# temporary_file START_OF_THE_NAME   create a file that only the user may read, and print its name.
# Nobody can prepare its random name. The list is for the next command, if this one is killed.
temporary_file() {
    local file
    if [[ ! -s $TEMPORARY_FILES && ! -L $TEMPORARY_FILES ]]; then # not there, or without any content
        echo "$TEMPORARY_FILES_TITLE" >"$TEMPORARY_FILES" || return 1
    elif ! is_our_list; then
        echo "$TEMPORARY_FILES is not from this script. Move it to another place." >&2
        return 1
    fi
    file=$(mktemp "$(realpath -m -- "$1").XXXXXX") || return 1
    echo "$(stat --format=%i "$file") $file" >>"$TEMPORARY_FILES" || return 1
    echo "$file"
}

# Somebody can have saved a backup with this name.
is_our_list() {
    local title
    [[ -f $TEMPORARY_FILES && ! -L $TEMPORARY_FILES ]] && read -r title <"$TEMPORARY_FILES" &&
        [[ $title == "$TEMPORARY_FILES_TITLE" ]]
}

# Files of commands that were killed. Only those that this script has created, and that nobody has
# replaced since then. Users can have files with similar names.
remove_temporary_files() {
    local number file
    if ! is_our_list; then return 0; fi
    while read -r number file; do
        if [[ -f $file && ! -L $file && $(stat --format=%i "$file") == "$number" ]]; then
            rm -f "${file:?}"
        fi
    done <"$TEMPORARY_FILES"
    rm -f "${TEMPORARY_FILES:?}"
}

backup() {
    require_installation
    only_one_at_a_time
    find_docker
    require_settled
    if is_installed || [[ ! -e $TRIED ]]; then
        use_installed
        start_services db
    fi
    # After a failed update, only the new version can read the tables.
    if [[ -e $TRIED ]] && ! { is_installed && tables_fit; }; then
        use_version "$(version_of "$TRIED")"
        start_services db
    fi
    write_backup "${1:-$BACKUPS/$(date +%Y%m%d-%H%M%S).tar.gz}"
}

# This also installs the version in this folder. So it is the way back to an older version, and does
# not care which tables the real database has.
restore() {
    local file='' confirmed='' argument answer size summary replaced
    for argument in "$@"; do
        case $argument in
        --yes) confirmed=yes ;;
        *) file=$argument ;;
        esac
    done
    [[ -n $file ]] || fail "which file? Example: deploy/server.sh restore data/backups/FILE"
    [[ -f $file ]] || fail "$file does not exist."
    require_installation
    # Only `install` makes the folder of the broker and the connection to the collector.
    is_installed || fail "the server is not installed. Run deploy/server.sh install first, and then this."
    only_one_at_a_time
    find_docker
    # From now on only this copy, which nobody else changes. So what was checked is what is loaded.
    install -d -m 0700 "$ROOT/data" "$TEMPORARY"
    check_space "$TEMPORARY" $(($(stat --dereference --format=%s "$file") + 10000000))
    PRIVATE_COPY=$(temporary_file "$TEMPORARY/restore") || fail "cannot create a file in $TEMPORARY."
    cat "$file" >"$PRIVATE_COPY" || fail "$file cannot be copied. $NOTHING_CHANGED"
    create_secrets # an older version can need others
    prepare_version
    summary=$(backup_tool check <"$PRIVATE_COPY") || fail "$file cannot be restored. $NOTHING_CHANGED"
    read -r size summary <<<"$summary"
    # The database needs more space than the text in the backup, also for its own log.
    check_space "$(docker_folder)" $((3 * size + 500000000))
    if [[ -z $confirmed ]]; then
        echo "This replaces ALL data by the backup $summary:"
        echo "readings, limits, tickets, users with their passwords, and the log."
        read -r -p "Type yes to continue: " answer <&3 || true
        [[ ${answer:-} == yes ]] || fail "stopped. $NOTHING_CHANGED"
    fi
    CHANGING=yes
    close_server
    start_services db
    RESTORING=yes
    backup_tool load <"$PRIVATE_COPY" || fail "the restore failed."
    replaced=hcr_replaced_$(date +%Y%m%d_%H%M%S)
    journal_text "$replaced" "$NEW" >"$JOURNAL.new"
    sync
    mv "$JOURNAL.new" "$JOURNAL"
    sync
    rename_databases hcr "$replaced" hcr_restore hcr || fail "the databases could not be exchanged."
    install_version
    NEW=
    echo "Restored $file"
}

uninstall() {
    local delete_data='' pending='' folder name
    case ${1:-} in
    '') ;;
    --delete-data) delete_data=yes ;;
    *) fail "unknown option $1" ;;
    esac
    only_one_at_a_time
    find_docker
    # If a restore is not complete, the next install needs the journal.
    if [[ -z $delete_data ]] && restore_is_pending; then pending=yes; fi
    if is_installed; then use_installed; fi
    if [[ -n $delete_data ]]; then remove_paired_collectors; fi

    if sudo test -e "$SERVER_SETTINGS"; then
        sudo rm -f "${SERVER_SETTINGS:?}" "${SERVER_PASSWORD:?}"
        restart_collector
    fi
    if [[ -n $delete_data ]]; then
        compose down --remove-orphans --volumes
        for name in "${SECRETS[@]}" "${OLD_SECRETS[@]}"; do rm -f "${SECRETS_DIR:?}/${name:?}"; done
        sudo rm -rf "${AUTHORITIES:?}"
    else
        compose down --remove-orphans
        # As long as the link says which one is right.
        if is_installed; then remove_other_authorities || echo "All certificate authorities stay."; fi
    fi
    if [[ -z $pending ]]; then rm -f "${JOURNAL:?}"; fi
    rm -f "${INSTALLED:?}" "${TRIED:?}"
    remove_other_versions

    if [[ -e $ROOT/.env ]]; then
        folder=$(setting MQTT_SOCKET_DIR)
        if [[ -n $folder && $(sudo realpath -m -- "$folder") == "$folder" ]]; then
            sudo rm -f "${folder:?}/mqtt.sock"
            sudo rmdir "$folder" "$(dirname "$folder")" 2>/dev/null || true
        fi
    fi
    if ! collector_installed && account_exists && account_is_ours; then
        # Before the account is deleted: Linux may give its number to another account later.
        sudo chown root:root "$CONFIG_DIR"
        sudo rmdir "$CONFIG_DIR" 2>/dev/null || true
        sudo userdel "$COLLECTOR"
    fi

    if [[ -n $delete_data ]]; then
        echo "The server, its data and its certificate authority are removed. Backups and .env are"
        echo "still there. Remove the certificate from your devices, see docs/guides/."
    else
        echo "The server is removed. The readings, the certificate authority, secrets/ and .env are"
        echo "still there."
    fi
}

use_demo() {
    PROJECT=hcr-demo
    SECRETS_DIR=$ROOT/secrets/demo
    COMPOSE_OPTIONS+=(--file "$ROOT/compose.demo.yaml" --env-file "$ROOT/deploy/demo.env")
    SECRETS+=(demo_admin_password demo_resident_password)
}

demo_logins() {
    [[ -e $SECRETS_DIR/demo_admin_password ]] ||
        fail "the demo does not run. Start it with: deploy/server.sh demo"
    cat <<TEXT

  Address:   $(sed -n 's/^HCR_PUBLIC_ORIGINS=//p' "$ROOT/deploy/demo.env")
  Admin:     alex  $(<"$SECRETS_DIR/demo_admin_password")
  Resident:  sam   $(<"$SECRETS_DIR/demo_resident_password")

Use Chrome, Edge or Firefox. Safari does not keep the login without HTTPS.
TEXT
}

demo() {
    local end quiet=''
    case ${1:-} in
    '') ;;
    --quiet-logins) quiet=yes ;;
    *) fail "unknown option $1" ;;
    esac
    use_demo
    find_docker
    create_secrets
    build
    start_services db
    tables || fail "the tables could not be updated."
    start_version
    remove_remains
    compose run --rm -T --no-deps demo-data ||
        fail "no invented data. If this demo is from an older version, run demo-stop first."
    compose up --detach --no-deps simulator bosch-simulator ikea-simulator
    echo "Waiting for the first readings"
    end=$((SECONDS + 30))
    # The history ends a minute before it was created.
    until [[ $(query --tuples-only --no-align --command="
        SELECT EXISTS (SELECT FROM hcr.readings WHERE measured_at > now() - interval '20 seconds')
            AND EXISTS (SELECT FROM hcr.heating_readings)
            AND EXISTS (SELECT FROM hcr.light_states)") == t ]]; do
        ((SECONDS < end)) || fail "no readings arrive."
        sleep 1
    done
    query --command="
        SELECT DISTINCT ON (name) name AS room, temperature, humidity, measured_at
        FROM hcr.readings JOIN hcr.rooms ON rooms.id = room_id
        WHERE $NOT_WRONG ORDER BY name, measured_at DESC"
    echo "The demo is running with invented data."
    if [[ -z $quiet ]]; then demo_logins; fi
    echo "Show the logins with: deploy/server.sh demo-logins"
    echo "Remove the demo with: deploy/server.sh demo-stop"
}

demo_stop() {
    use_demo
    find_docker
    compose down --remove-orphans --volumes
    "${DOCKER[@]}" image rm "$PROJECT-server" >/dev/null 2>&1 || true
    rm -rf "${ROOT:?}/secrets/demo"
    echo "The demo is removed."
}

[[ $(id -u) != 0 ]] || fail "run this as your normal user, without sudo."
command=${1:-}
[[ $# == 0 ]] || shift
case $command in
install) install_server ;;
status) status ;;
backup) backup "$@" ;;
restore) restore "$@" ;;
uninstall) uninstall "$@" ;;
pair-bosch | pair-ikea) pair_collector "${command#pair-}" ;;
unpair-bosch | unpair-ikea) unpair_collector "${command#unpair-}" ;;
create-admin) manage_users create-admin ;;
reset-password)
    [[ $# == 1 ]] || fail "which user? Example: deploy/server.sh reset-password alex"
    manage_users reset-password -- "$1" # a name can start with a dash
    ;;
certificate) certificate ;;
backup-authority) backup_authority "$@" ;;
restore-authority) restore_authority "$@" ;;
replace-authority) replace_authority "$@" ;;
demo) demo "$@" ;;
demo-logins)
    use_demo
    demo_logins
    ;;
demo-stop) demo_stop ;;
*)
    usage
    exit 1
    ;;
esac
