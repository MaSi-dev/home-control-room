#!/bin/bash
# Runs the server in containers: MQTT broker, database and our own programs.
# Run it as your normal user. It uses sudo only for the steps that need it.
#
#   secrets/        random passwords, created once
#   .env            settings, created once from .env.example
#   data/backups/   backups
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
    mqtt_collector_password mqtt_worker_password)
OLD_SECRETS=(db_app_password) # of older versions
# All services that use the database. They stop during a restore.
PROGRAMS=(worker api)

# shellcheck source=deploy/collector-account.sh
source "$ROOT/deploy/collector-account.sh"
BROKER_UID=1883 # the user mosquitto in the container

DOCKER=(docker)
COMPOSE_OPTIONS=(--project-directory "$ROOT" --file "$ROOT/compose.yaml")

usage() {
    cat <<TEXT
Usage: deploy/server.sh COMMAND

  install                    install this version and start it, also to update
  status                     show whether everything runs
  backup [FILE]              save the database, by default in data/backups/
  restore FILE [--yes]       replace the database by a backup
  uninstall [--delete-data]  remove the server; keeps the data by default

  create-admin               create the first user of the web app
  reset-password USERNAME    give a user a temporary password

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
    "${DOCKER[@]}" compose --progress quiet --project-name "$PROJECT" "${COMPOSE_OPTIONS[@]}" "$@"
}

# start_services [OPTION...] SERVICE...   start them and wait until they are healthy
start_services() {
    if ! compose up --detach --wait --no-deps "$@"; then
        echo "Last messages:" >&2
        compose logs --tail 20 >&2 || true
        fail "the server does not start."
    fi
}

migrate() {
    compose run --rm -T migrate || fail "the tables could not be updated. The data is unchanged."
}

# Print the answer of the database to one query.
query() {
    compose exec -T db psql --username=hcr_owner --dbname=hcr --no-psqlrc "$@"
}

# For the databases themselves, so it must not be connected to ours.
admin_query() {
    compose exec -T db psql --username=hcr_owner --dbname=postgres --no-psqlrc --quiet \
        --set=ON_ERROR_STOP=1 "$@"
}

# What a restore leaves behind if it is interrupted. Neither of them is ever the real one.
remove_leftovers() {
    admin_query --command="SET client_min_messages = warning" \
        --command="DROP DATABASE IF EXISTS hcr_restore WITH (FORCE)" \
        --command="DROP DATABASE IF EXISTS hcr_replaced WITH (FORCE)"
}

start_everything() {
    local name
    echo "Building"
    compose build --quiet
    start_services db
    remove_leftovers
    # Always new, because Docker does not notice changes in deploy/mosquitto.
    start_services --force-recreate mqtt
    migrate
    start_services "${PROGRAMS[@]}"
    for name in "${OLD_SECRETS[@]}"; do rm -f "${SECRETS_DIR:?}/${name:?}"; done
    # The images that were just replaced.
    "${DOCKER[@]}" image prune --force --filter label=home-control-room=server >/dev/null
}

# --- Files ---

create_secrets() {
    local name bytes
    if [[ ! -e $SECRETS_DIR/db_owner_password ]] &&
        "${DOCKER[@]}" volume inspect "${PROJECT}_db-data" >/dev/null 2>&1; then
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

create_socket_folder() {
    local folder=$1
    create_account # the collector itself can also be installed later
    # Files in this folder get its group (2...), so that only the collector can use the socket.
    sudo install -d -m 0755 "$(dirname "$folder")"
    sudo install -d -m 2750 -o "$BROKER_UID" -g "$COLLECTOR" "$folder"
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
    local folder
    [[ $(uname) == Linux ]] || fail "this works only on Linux. Try: deploy/server.sh demo"
    only_one_at_a_time
    check_account
    check_collector
    find_docker
    if [[ ! -e $ROOT/.env ]]; then
        cp "$ROOT/.env.example" "$ROOT/.env"
        echo "Created .env with the default settings"
    fi
    folder=$(setting MQTT_SOCKET_DIR)
    [[ $folder == /?*/?* ]] || fail "MQTT_SOCKET_DIR is missing in .env. See .env.example."
    create_secrets
    create_socket_folder "$folder"
    start_everything
    connect_collector "$folder"
    echo "The server is running."
    if [[ $(query --tuples-only --no-align --command="
        SELECT count(*) FROM hcr.users WHERE active AND role = 'admin'") == 0 ]]; then
        echo "Next, create the first user of the web app: deploy/server.sh create-admin"
    fi
}

# Asks for passwords, so it needs the real input. The passwords never pass through this script.
manage_users() {
    require_installation
    find_docker
    [[ -t 3 ]] || fail "run this in a terminal, because it asks for a password."
    start_services db
    compose run --rm --no-deps api python -m home_control_room.server.admin "$@" <&3
}

# For queries of readings, as in the web app: a clock can be wrong.
NOT_WRONG="NOT clock_was_wrong AND measured_at <= now() + interval '5 minutes'"

status() {
    require_installation
    find_docker
    compose ps --all
    echo
    query --tuples-only --no-align --command="
        SELECT count(*) || ' readings, the newest one from ' || coalesce(max(measured_at)::text, '-')
        FROM hcr.readings WHERE $NOT_WRONG" || fail "the database does not answer."
}

# Whatever happens during a backup or restore, clean up and start the programs again.
UNFINISHED_BACKUP=
UNFINISHED_RESTORE=
PROGRAMS_STOPPED=
clean_up() {
    if [[ -n $UNFINISHED_BACKUP ]]; then rm -f "${UNFINISHED_BACKUP:?}"; fi
    if [[ -n $UNFINISHED_RESTORE ]]; then remove_leftovers || true; fi
    if [[ -n $PROGRAMS_STOPPED ]]; then
        compose up --detach --no-deps "${PROGRAMS[@]}" || true
    fi
}
trap clean_up EXIT

# Return whether the file is a complete backup of our tables. This reads all of it.
is_backup() {
    local list
    compose exec -T db pg_restore --file=/dev/null <"$1" || return 1
    list=$(compose exec -T db pg_restore --list <"$1") || return 1
    [[ $list == *"TABLE DATA hcr schema_migrations "* && $list == *"TABLE DATA hcr readings "* ]]
}

backup() {
    local file=${1:-}
    require_installation
    only_one_at_a_time
    find_docker
    if [[ -z $file ]]; then
        install -d -m 0700 "$ROOT/data" "$ROOT/data/backups"
        file=$ROOT/data/backups/$(date +%Y%m%d-%H%M%S).dump
    fi
    [[ ! -e $file && ! -L $file ]] || fail "$file already exists."
    start_services db
    # A new file that only the user may read. Nobody can prepare its random name.
    UNFINISHED_BACKUP=$(mktemp "$file.unfinished.XXXXXX") || fail "cannot create $file."
    compose exec -T db \
        pg_dump --username=hcr_owner --dbname=hcr --schema=hcr --format=custom \
        --exclude-table-data=hcr.sessions --exclude-table-data=hcr.login_attempts \
        >"$UNFINISHED_BACKUP" || fail "the backup failed."
    is_backup "$UNFINISHED_BACKUP" || fail "the new backup cannot be read."
    sync # before the rename, so that a power failure leaves no incomplete backup
    mv --no-target-directory --update=none-fail "$UNFINISHED_BACKUP" "$file" ||
        fail "$file already exists."
    UNFINISHED_BACKUP=
    echo "Saved $file"
}

# The backup goes into a second database, which is checked and brought up to date there. The real
# one is replaced only at the end, in one step. So the old data survives every error before.
restore() {
    local file='' confirmed='' argument answer is_demo
    for argument in "$@"; do
        case $argument in
        --yes) confirmed=yes ;;
        *) file=$argument ;;
        esac
    done
    [[ -n $file ]] || fail "which file? Example: deploy/server.sh restore data/backups/FILE"
    [[ -f $file ]] || fail "$file does not exist."
    require_installation
    only_one_at_a_time
    find_docker
    start_services db
    is_backup "$file" || fail "$file is not a complete backup. Nothing was changed."
    if [[ -z $confirmed ]]; then
        echo "This replaces ALL data by the backup: readings, limits, tickets, users with their"
        echo "passwords, and the log."
        read -r -p "Type yes to continue: " answer <&3 || true
        [[ ${answer:-} == yes ]] || fail "stopped. Nothing was changed."
    fi
    # New readings wait in the MQTT broker.
    PROGRAMS_STOPPED=yes
    compose stop "${PROGRAMS[@]}"
    UNFINISHED_RESTORE=yes
    remove_leftovers
    admin_query --command="CREATE DATABASE hcr_restore"
    compose exec -T db pg_restore --username=hcr_owner --dbname=hcr_restore \
        --exit-on-error --single-transaction <"$file" ||
        fail "the restore failed. The old data is unchanged."
    compose run --rm -T --no-deps --env PGDATABASE=hcr_restore migrate ||
        fail "the backup does not fit this version of the server. The old data is unchanged."
    # Nobody should log in here with a password that was shown on a screen.
    is_demo=$(compose exec -T db psql --username=hcr_owner --dbname=hcr_restore --no-psqlrc \
        --tuples-only --no-align --command="
        SELECT EXISTS (SELECT FROM hcr.audit_log WHERE action = 'demo.created')") ||
        fail "the restore failed. The old data is unchanged."
    [[ $is_demo == f ]] || fail "this is a backup of the demo. The old data is unchanged."
    # Our backups do not contain them. But no old session may ever work again, whatever is in
    # the file.
    compose exec -T db psql --username=hcr_owner --dbname=hcr_restore --no-psqlrc --quiet \
        --set=ON_ERROR_STOP=1 --command="DELETE FROM hcr.sessions" \
        --command="DELETE FROM hcr.login_attempts" ||
        fail "the restore failed. The old data is unchanged."
    admin_query --single-transaction \
        --command="ALTER DATABASE hcr RENAME TO hcr_replaced" \
        --command="ALTER DATABASE hcr_restore RENAME TO hcr" ||
        fail "the restore failed, because the database is in use. The old data is unchanged."
    remove_leftovers
    UNFINISHED_RESTORE=
    start_services "${PROGRAMS[@]}"
    PROGRAMS_STOPPED=
    echo "Restored $file"
}

uninstall() {
    local delete_data='' folder name
    case ${1:-} in
    '') ;;
    --delete-data) delete_data=yes ;;
    *) fail "unknown option $1" ;;
    esac
    only_one_at_a_time
    find_docker

    if sudo test -e "$SERVER_SETTINGS"; then
        sudo rm -f "${SERVER_SETTINGS:?}" "${SERVER_PASSWORD:?}"
        restart_collector
    fi
    if [[ -n $delete_data ]]; then
        compose down --remove-orphans --volumes
        for name in "${SECRETS[@]}" "${OLD_SECRETS[@]}"; do rm -f "${SECRETS_DIR:?}/${name:?}"; done
    else
        compose down --remove-orphans
    fi
    "${DOCKER[@]}" image rm "$PROJECT-server" >/dev/null 2>&1 || true

    if [[ -e $ROOT/.env ]]; then
        folder=$(setting MQTT_SOCKET_DIR)
        if [[ -n $folder ]]; then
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
        echo "The server and its data are removed. Backups and .env are still there."
    else
        echo "The server is removed. The readings, secrets/ and .env are still there."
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
    start_everything
    compose run --rm -T --no-deps demo-data ||
        fail "no invented data. If this demo is from an older version, run demo-stop first."
    compose up --detach --no-deps simulator
    echo "Waiting for the first readings"
    end=$((SECONDS + 30))
    # The history ends a minute before it was created.
    until [[ $(query --tuples-only --no-align --command="
        SELECT count(*) FROM hcr.readings WHERE measured_at > now() - interval '20 seconds'") != 0 ]]; do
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
create-admin) manage_users create-admin ;;
reset-password)
    [[ $# == 1 ]] || fail "which user? Example: deploy/server.sh reset-password alex"
    manage_users reset-password -- "$1" # a name can start with a dash
    ;;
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
