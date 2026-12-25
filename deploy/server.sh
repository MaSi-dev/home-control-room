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
SECRETS=(db_owner_password db_app_password mqtt_collector_password mqtt_worker_password)
# All services that use the database. They stop during a restore.
PROGRAMS=(worker)

COLLECTOR=govee-collector
CONFIG_DIR=/etc/home-control-room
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

  demo                       start a second server with invented sensors
  demo-stop                  remove the demo and its data
TEXT
}

fail() {
    echo "Error: $*" >&2
    exit 1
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

start_everything() {
    echo "Building"
    compose build --quiet
    start_services db
    # Always new, because Docker does not notice changes in deploy/mosquitto.
    start_services --force-recreate mqtt
    migrate
    start_services "${PROGRAMS[@]}"
    # The images that were just replaced.
    "${DOCKER[@]}" image prune --force --filter label=home-control-room=server >/dev/null
}

# --- Files ---

create_secrets() {
    local name
    if [[ ! -e $SECRETS_DIR/db_owner_password ]] &&
        "${DOCKER[@]}" volume inspect "${PROJECT}_db-data" >/dev/null 2>&1; then
        fail "there is already a database, but its passwords are missing in $SECRETS_DIR."
    fi
    install -d -m 0700 "$ROOT/secrets" "$SECRETS_DIR"
    for name in "${SECRETS[@]}"; do
        if [[ -e $SECRETS_DIR/$name ]]; then continue; fi
        head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' >"$SECRETS_DIR/$name.new"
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

collector_installed() { [[ -e /etc/systemd/system/$COLLECTOR.service ]]; }

restart_collector() {
    # A collector that was stopped on purpose stays stopped.
    if systemctl is-active --quiet "$COLLECTOR" || systemctl is-failed --quiet "$COLLECTOR"; then
        sudo systemctl restart "$COLLECTOR"
        echo "Restarted the collector"
    fi
}

create_socket_folder() {
    local folder=$1
    # The same user as in govee-service.sh, which can also be installed later.
    if ! getent passwd "$COLLECTOR" >/dev/null; then
        sudo useradd --system --user-group --no-create-home --home-dir /nonexistent \
            --shell /usr/sbin/nologin "$COLLECTOR"
    fi
    # Files in this folder get its group (2...), so that only the collector can use the socket.
    sudo install -d -m 0755 "$(dirname "$folder")"
    sudo install -d -m 2750 -o "$BROKER_UID" -g "$COLLECTOR" "$folder"
}

connect_collector() {
    local folder=$1
    sudo install -d -m 0750 -o root -g "$COLLECTOR" "$CONFIG_DIR"
    sudo install -m 0640 -o root -g "$COLLECTOR" "$SECRETS_DIR/mqtt_collector_password" \
        "$CONFIG_DIR/mqtt_password"
    sudo install -m 0640 -o root -g "$COLLECTOR" /dev/stdin "$CONFIG_DIR/mqtt.env" <<TEXT
# Written by deploy/server.sh. With this file, the collector also sends readings to the server.
HCR_MQTT_SOCKET=$folder/mqtt.sock
HCR_MQTT_USERNAME=collector
HCR_MQTT_PASSWORD_FILE=$CONFIG_DIR/mqtt_password
TEXT
    restart_collector
}

# --- Commands ---

install_server() {
    local folder
    [[ $(uname) == Linux ]] || fail "this works only on Linux. Try: deploy/server.sh demo"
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
}

status() {
    require_installation
    find_docker
    compose ps --all
    echo
    query --tuples-only --no-align --command="
        SELECT count(*) || ' readings, the newest one from ' || coalesce(max(measured_at)::text, '-')
        FROM hcr.readings" || fail "the database does not answer."
}

# Whatever happens during a backup or restore, clean up and start the programs again.
UNFINISHED_BACKUP=
PROGRAMS_STOPPED=
clean_up() {
    if [[ -n $UNFINISHED_BACKUP ]]; then rm -f "${UNFINISHED_BACKUP:?}"; fi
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
    find_docker
    if [[ -z $file ]]; then
        install -d -m 0700 "$ROOT/data" "$ROOT/data/backups"
        file=$ROOT/data/backups/$(date +%Y%m%d-%H%M%S).dump
    fi
    [[ ! -e $file ]] || fail "$file already exists."
    start_services db
    UNFINISHED_BACKUP=$file.unfinished
    # Only the user may read it.
    (umask 077 && compose exec -T db \
        pg_dump --username=hcr_owner --dbname=hcr --schema=hcr --format=custom \
        >"$UNFINISHED_BACKUP") || fail "the backup failed."
    chmod 0600 "$UNFINISHED_BACKUP"
    is_backup "$UNFINISHED_BACKUP" || fail "the new backup cannot be read."
    sync # before the rename, so that a power failure leaves no incomplete backup
    mv "$UNFINISHED_BACKUP" "$file"
    UNFINISHED_BACKUP=
    echo "Saved $file"
}

# Print one transaction that replaces all our data. Without the last line, nothing changes, so
# that line must come only if everything before it worked.
restore_script() {
    local file=$1 version=$2
    cat <<TEXT
\set ON_ERROR_STOP on
SET client_min_messages = warning;
SET lock_timeout = '30s';
BEGIN;
DROP SCHEMA IF EXISTS hcr CASCADE;
TEXT
    compose exec -T db pg_restore --file=- <"$file" || return 1
    cat <<TEXT
DO \$\$ BEGIN
    IF (SELECT max(version) FROM hcr.schema_migrations) > $version THEN
        RAISE EXCEPTION 'the backup is from a newer version of the server. Update it first.';
    END IF;
END \$\$;
COMMIT;
TEXT
}

restore() {
    local file='' confirmed='' argument answer version
    for argument in "$@"; do
        case $argument in
        --yes) confirmed=yes ;;
        *) file=$argument ;;
        esac
    done
    [[ -n $file ]] || fail "which file? Example: deploy/server.sh restore data/backups/FILE"
    [[ -f $file ]] || fail "$file does not exist."
    require_installation
    find_docker
    start_services db
    is_backup "$file" || fail "$file is not a complete backup. Nothing was changed."
    if [[ -z $confirmed ]]; then
        echo "This replaces ALL readings in the database by those in the backup."
        read -r -p "Type yes to continue: " answer <&3 || true
        [[ ${answer:-} == yes ]] || fail "stopped. Nothing was changed."
    fi
    version=$(compose run --rm -T --no-deps migrate \
        python -m home_control_room.server.migrate --print-version)

    # New readings wait in the MQTT broker.
    PROGRAMS_STOPPED=yes
    compose stop "${PROGRAMS[@]}"
    restore_script "$file" "$version" | query --quiet --output=/dev/null ||
        fail "the restore failed. The old data is unchanged."
    migrate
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
    find_docker

    if sudo test -e "$CONFIG_DIR/mqtt.env"; then
        sudo rm -f "${CONFIG_DIR:?}/mqtt.env" "${CONFIG_DIR:?}/mqtt_password"
        restart_collector
    fi
    if [[ -n $delete_data ]]; then
        compose down --remove-orphans --volumes
        for name in "${SECRETS[@]}"; do rm -f "${SECRETS_DIR:?}/${name:?}"; done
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
    if ! collector_installed && getent passwd "$COLLECTOR" >/dev/null; then
        sudo userdel "$COLLECTOR"
        sudo rmdir "$CONFIG_DIR" 2>/dev/null || true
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
}

demo() {
    local end
    use_demo
    find_docker
    create_secrets
    start_everything
    compose up --detach --no-deps simulator
    echo "Waiting for the first readings"
    end=$((SECONDS + 30))
    until [[ $(query --tuples-only --no-align --command="SELECT count(*) FROM hcr.readings") != 0 ]]; do
        ((SECONDS < end)) || fail "no readings arrive."
        sleep 1
    done
    query --command="
        SELECT DISTINCT ON (name) name AS room, temperature, humidity, measured_at
        FROM hcr.readings JOIN hcr.rooms ON rooms.id = room_id ORDER BY name, measured_at DESC"
    echo "The demo is running with invented sensors. Remove it with: deploy/server.sh demo-stop"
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
demo) demo ;;
demo-stop) demo_stop ;;
*)
    usage
    exit 1
    ;;
esac
