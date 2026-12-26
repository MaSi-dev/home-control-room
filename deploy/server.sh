#!/bin/bash
# Runs the server in containers: MQTT broker, database, our own programs and a proxy for HTTPS.
# Run it as your normal user. It uses sudo only for the steps that need it.
#
#   secrets/        random passwords, created once
#   .env            settings, created once from .env.example
#   data/backups/   backups
#   data/installed/ the last version that ran, to return to it after a failed update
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
# All services that use the database, in the order of their start. The worker is the last one,
# because the broker forgets each reading that it has stored. Until then, everything can be undone.
PROGRAMS=(api worker)
PROXY=caddy # empty in the demo
BACKUPS=$ROOT/data/backups
INSTALLED=$ROOT/data/installed

# shellcheck source=deploy/collector-account.sh
source "$ROOT/deploy/collector-account.sh"
# shellcheck source=deploy/authority.sh
source "$ROOT/deploy/authority.sh"
BROKER_UID=1883 # the user mosquitto in the container
# shellcheck source=deploy/pairing.sh
source "$ROOT/deploy/pairing.sh"

DOCKER=(docker)
COMPOSE_OPTIONS=() # see use_checkout and use_installed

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

# Use the version in this folder, or the one that was installed last. They differ after a `git pull`.
use_checkout() { COMPOSE_OPTIONS=(--project-directory "$ROOT" --file "$ROOT/compose.yaml"); }
use_installed() {
    if [[ -d $INSTALLED ]]; then
        COMPOSE_OPTIONS=(--project-directory "$INSTALLED" --file "$INSTALLED/compose.yaml")
    fi
}
use_checkout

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
# hcr is always the real one. A restore fills hcr_restore, which is never the only copy of anything.
# Then hcr gets a name like hcr_replaced_20300101_120000 and hcr_restore becomes hcr, in one step.
# The replaced one is deleted only after all programs run with the new one. If a restore is killed
# in between, both stay until an install or restore has succeeded.

remove_unfinished_restore() {
    admin_query --command="SET client_min_messages = warning" \
        --command="DROP DATABASE IF EXISTS hcr_restore WITH (FORCE)"
}

replaced_databases() {
    admin_query --command="SELECT datname FROM pg_database WHERE datname LIKE 'hcr\_replaced\_%'"
}

remove_replaced() {
    local name
    for name in $(replaced_databases); do
        admin_query --command="DROP DATABASE $name WITH (FORCE)"
    done
}

# rename_databases OLD NEW OLD NEW   both or none
rename_databases() {
    admin_query --single-transaction --command="ALTER DATABASE $1 RENAME TO $2" \
        --command="ALTER DATABASE $3 RENAME TO $4"
}

# Nobody knows how far a restore came that failed or was interrupted. So this looks.
undo_replacement() {
    local replaced
    compose up --detach --wait --no-deps db && replaced=$(replaced_databases) || return 1
    if [[ $replaced != *"$REPLACED"* ]]; then return 0; fi
    echo "Going back to the data from before"
    compose stop "${PROGRAMS[@]}" || return 1
    admin_query --command="SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity
        WHERE datname = 'hcr'" >/dev/null && rename_databases hcr hcr_restore "$REPLACED" hcr
}

clean_databases() {
    remove_unfinished_restore
    if [[ -n $(replaced_databases) ]]; then
        echo "An earlier restore was interrupted after it had replaced the data. The data from before"
        echo "is deleted as soon as the server runs."
    fi
}

# --- Start a version, or return to the one before ---

# check_space FOLDER BYTES
check_space() {
    local free
    free=$(df --output=avail --block-size=1 "$1" | tail -n 1)
    ((free >= $2)) || fail "$1 has only $((free / 1000000)) MB of free space, but this needs" \
        "$(($2 / 1000000)) MB. Nothing was changed."
}

docker_folder() { "${DOCKER[@]}" info --format '{{.DockerRootDir}}'; }

check_port() {
    if [[ -n $(compose ps --quiet --status running caddy) ]]; then return; fi # it is ours
    if [[ -n $(ss --listening --tcp --numeric --no-header "sport = :443") ]]; then
        fail "another program uses the port 443. Stop it first. Nothing was changed."
    fi
}

# The running containers keep their image, and data/installed/ has a tag of its own.
build() {
    echo "Building"
    compose build --quiet || fail "the build failed. Nothing was changed."
}

# Everything that can be found out before something changes.
prepare_version() {
    set_hostname
    if [[ -z $NEW_AUTHORITY ]]; then have_authority_for "$(setting HCR_HOSTNAME)"; fi
    check_space "$(docker_folder)" 1000000000
    build
    check_port
    check_paired_collectors
    use_installed
    start_services db
    use_checkout
    clean_databases
}

start_version() {
    local program
    # Always new, because Docker does not notice changes in deploy/mosquitto.
    start_services --force-recreate mqtt
    start_paired_collectors
    for program in "${PROGRAMS[@]}"; do
        compose run --rm -T --no-deps "$program" \
            python -m home_control_room.server.self_test "$program" ||
            fail "the program $program cannot work with the database."
    done
    for program in "${PROGRAMS[@]}"; do
        start_services --remove-orphans "$program"
        # The proxy needs the API for its health check. It is always new, like the broker.
        if [[ $program == api && -n $PROXY ]]; then start_services --force-recreate "$PROXY"; fi
    done
}

# Images that were replaced, and containers of commands that were killed.
remove_remains() {
    "${DOCKER[@]}" container prune --force --filter label=com.docker.compose.oneoff=True \
        --filter "label=com.docker.compose.project=$PROJECT" >/dev/null
    "${DOCKER[@]}" image prune --force --filter label=home-control-room=server >/dev/null
}

tables_version() {
    query --tuples-only --no-align --command="SELECT max(version) FROM hcr.schema_migrations"
}

# Everything runs. From now on, this is the version to which a failed update returns.
finish_version() {
    local new=$INSTALLED.new name
    CHANGING=
    REPLACED=
    NEW_AUTHORITY=
    remove_unused_authority
    rm -rf "${new:?}"
    install -d -m 0700 "$ROOT/data" "$new" "$new/deploy"
    cp "$ROOT/compose.yaml" "$new/"
    cp -R "$ROOT/deploy/mosquitto" "$ROOT/deploy/caddy" "$new/deploy/"
    {
        cat "$ROOT/.env"
        echo
        echo "SECRETS_DIR='$SECRETS_DIR'"
        echo "HCR_IMAGE_TAG=installed"
    } >"$new/.env"
    cp "$ROOT/.env" "$new/settings"
    tables_version >"$new/tables"
    git -C "$ROOT" rev-parse --short HEAD >"$new/commit" 2>/dev/null || echo "?" >"$new/commit"
    "${DOCKER[@]}" tag "$PROJECT-server:latest" "$PROJECT-server:installed"
    rm -rf "${INSTALLED:?}"
    mv "$new" "$INSTALLED"
    for name in "${OLD_SECRETS[@]}"; do rm -f "${SECRETS_DIR:?}/${name:?}"; done
    # Older versions had a port for the web app, in this network.
    "${DOCKER[@]}" network rm "${PROJECT}_web" >/dev/null 2>&1 || true
    remove_replaced
    remove_remains
}

# After a failed or interrupted update or restore. It must also work if the new version is broken.
return_to_installed() {
    local services backup settings=
    if [[ ! -d $INSTALLED ]]; then
        echo "The server is not running. Solve the problem and run: deploy/server.sh install"
        return 0
    fi
    use_installed
    if ! compose up --detach --wait --no-deps db; then
        echo "The database does not start. Its data is still there."
        return 0
    fi
    if [[ $(tables_version) == $(<"$INSTALLED/tables") ]]; then
        # Without `migrate`, which only runs once.
        services=$(compose config --services | grep -vx migrate)
        # shellcheck disable=SC2086 # one word for each service
        if compose up --detach --wait --no-deps --remove-orphans $services; then
            echo "The version from before runs again, with the data from before."
        else
            echo "The data is unchanged, but the version from before does not start either."
        fi
        return 0
    fi
    backup=$(find "$BACKUPS" -name 'before-update-*.tar.gz' 2>/dev/null | sort | tail -n 1)
    # The new settings can be the reason for the failure, or unknown to the old version.
    if ! cmp --silent "$ROOT/.env" "$INSTALLED/settings"; then
        settings=$'\n  cp data/installed/settings .env'
    fi
    cat <<TEXT
The tables were already changed for the new version, so the version from before cannot use them.
Nothing is lost: new readings wait. Solve the problem and run "deploy/server.sh install" again.
Or go back to the version and the data from before the update. This loses everything after it:

  git switch --detach $(<"$INSTALLED/commit")$settings
  deploy/server.sh restore ${backup:-data/backups/FILE}
TEXT
}

# What clean_up still has to undo or remove.
UNFINISHED_BACKUP=
CHANGING=  # the containers are not those of data/installed/
RESTORING= # hcr_restore may exist
REPLACED=  # the name that the real database gets during a restore
NEW_AUTHORITY= # "prepared" or "used", while the certificate authority is replaced

# In a trap, a `return` without a number returns the error from before the trap.
clean_up() {
    trap '' INT TERM HUP
    if [[ -n $UNFINISHED_BACKUP ]]; then rm -f "${UNFINISHED_BACKUP:?}"; fi
    if [[ -n $REPLACED ]] && ! undo_replacement; then
        echo "This failed. The data from before is still there, in the database $REPLACED or hcr."
        echo "Solve the problem and run: deploy/server.sh install"
        return 0
    fi
    if [[ -n $RESTORING ]]; then remove_unfinished_restore || true; fi
    if [[ $NEW_AUTHORITY == used ]]; then
        compose rm --stop --force caddy && exchange_authority || true
    fi
    if [[ -n $NEW_AUTHORITY ]]; then remove_unused_authority || true; fi
    if [[ -n $CHANGING ]]; then return_to_installed || true; fi
} >&2
trap clean_up EXIT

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
    local folder=$1 parent path
    parent=$(dirname "$folder")
    for path in "$parent" "$folder"; do
        if sudo test -L "$path" || { sudo test -e "$path" && ! sudo test -d "$path"; }; then
            fail "$path is not a normal folder. Choose another MQTT_SOCKET_DIR in .env."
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
    status=$(tables status) || fail "this version of the server does not fit to the data. Nothing" \
        "was changed. To go back to an older version, restore a backup from that time."
    read -r version missing <<<"$status"
    CHANGING=yes
    if ((version > 0 && missing > 0)); then
        echo "The tables will change, so this saves them first"
        compose stop "${PROGRAMS[@]}" # new readings wait in the MQTT broker
        write_backup "$BACKUPS/before-update-$(date +%Y%m%d-%H%M%S).tar.gz"
    fi
    if [[ -n $NEW_AUTHORITY ]]; then
        compose rm --stop --force caddy
        exchange_authority
        NEW_AUTHORITY=used
    fi
    start_services db
    tables || fail "the tables could not be updated."
    start_version
    finish_version
    connect_collector "$folder"
    echo "The server is running: https://$(setting HCR_HOSTNAME)"
    if [[ $(query --tuples-only --no-align --command="
        SELECT count(*) FROM hcr.users WHERE active AND role = 'admin'") == 0 ]]; then
        echo "Next, create the first user of the web app: deploy/server.sh create-admin"
        echo "Then get the certificate for your devices: deploy/server.sh certificate"
    fi
}

# --- The certificate authority ---

# A copy without the key, at a place that the user can reach from another computer.
certificate() {
    local file=$ROOT/data/certificate/home-control-room.crt
    require_installation
    sudo test -e "$AUTHORITY/root.crt" || fail "there is no certificate yet. Run: deploy/server.sh install"
    install -d -m 0700 "$ROOT/data" "$ROOT/data/certificate"
    sudo cat "$AUTHORITY/root.crt" | openssl x509 -out "$file"
    cat <<TEXT
Certificate for your devices: $file
Only valid for:               $(authority_name "$AUTHORITY")
$(certificate_info "$AUTHORITY" -startdate -enddate | sed 's/^notBefore=/Valid from:                   /
    s/^notAfter=/Valid until:                  /')
SHA-256 fingerprint:
  $(authority_fingerprint "$AUTHORITY")

It contains no secret. How to install it: docs/guides/phone.en.md or phone.de.md
TEXT
}

backup_authority() {
    local file=${1:-$ROOT/data/authority-$(date +%Y%m%d-%H%M%S).pem}
    require_installation
    [[ -t 3 ]] || fail "run this in a terminal, because it asks for a password."
    [[ ! -e $file && ! -L $file ]] || fail "$file already exists."
    sudo test -e "$AUTHORITY/root.key" || fail "there is no certificate authority yet."
    UNFINISHED_BACKUP=$(mktemp "$file.unfinished.XXXXXX") || fail "cannot create $file."
    echo "Choose a password for the file, with at least 5 words. Without it, the file is useless."
    write_authority_backup >"$UNFINISHED_BACKUP" || fail "the backup failed."
    sync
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
    set_hostname
    NEW_AUTHORITY=prepared
    read_authority_backup "$1" "$(setting HCR_HOSTNAME)"
    install_server
    echo "The server uses the certificate authority from $1."
}

replace_authority() {
    local old='' answer
    require_installation
    only_one_at_a_time
    if [[ ${1:-} != --yes ]]; then
        echo "After this, no device can open the web app until you have installed the new certificate"
        echo "on it, see docs/guides/. The old key is deleted."
        read -r -p "Type yes to continue: " answer <&3 || true
        [[ ${answer:-} == yes ]] || fail "stopped. Nothing was changed."
    fi
    if sudo test -e "$AUTHORITY/root.crt"; then old=$(authority_fingerprint "$AUTHORITY"); fi
    set_hostname
    NEW_AUTHORITY=prepared
    make_authority "$(setting HCR_HOSTNAME)"
    install_server
    echo "The server has a new certificate authority. Remove the old certificate from all devices."
    echo "Its SHA-256 fingerprint: ${old:-unknown}"
    echo
    certificate
}

# Asks for passwords, so it needs the real input. The passwords never pass through this script.
manage_users() {
    require_installation
    find_docker
    [[ -t 3 ]] || fail "run this in a terminal, because it asks for a password."
    use_installed
    start_services db
    compose run --rm --no-deps api python -m home_control_room.server.admin "$@" <&3
}

status() {
    require_installation
    find_docker
    use_installed
    compose ps --all
    echo
    query --tuples-only --no-align --command="
        SELECT count(*) || ' readings, the newest one from ' || coalesce(max(measured_at)::text, '-')
        FROM hcr.readings WHERE NOT clock_was_wrong" || fail "the database does not answer."
}

# write_backup FILE   save the database and read the file again
write_backup() {
    local file=$1
    install -d -m 0700 "$ROOT/data" "$BACKUPS"
    [[ ! -e $file && ! -L $file ]] || fail "$file already exists."
    # A new file that only the user may read. Nobody can prepare its random name.
    UNFINISHED_BACKUP=$(mktemp "$file.unfinished.XXXXXX") || fail "cannot create $file."
    backup_tool save >"$UNFINISHED_BACKUP" || fail "the backup failed."
    backup_tool check <"$UNFINISHED_BACKUP" >/dev/null || fail "the new backup cannot be read."
    sync # before the rename, so that a power failure leaves no incomplete backup
    mv --no-target-directory --update=none-fail "$UNFINISHED_BACKUP" "$file" ||
        fail "$file already exists."
    UNFINISHED_BACKUP=
    echo "Saved $file"
}

backup() {
    require_installation
    only_one_at_a_time
    find_docker
    use_installed
    start_services db
    # After a failed update, only the new version can read the tables.
    if [[ -d $INSTALLED && $(tables_version) != $(<"$INSTALLED/tables") ]]; then use_checkout; fi
    write_backup "${1:-$BACKUPS/$(date +%Y%m%d-%H%M%S).tar.gz}"
}

# This also installs the version in this folder. So it is the way back to an older version, and does
# not care which tables the real database has.
restore() {
    local file='' confirmed='' argument answer size summary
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
    create_secrets # an older version can need others
    prepare_version
    summary=$(backup_tool check <"$file") || fail "$file cannot be restored. Nothing was changed."
    read -r size summary <<<"$summary"
    # The database needs more space than the text in the backup, also for its own log.
    check_space "$(docker_folder)" $((3 * size + 500000000))
    if [[ -z $confirmed ]]; then
        echo "This replaces ALL data by the backup $summary:"
        echo "readings, limits, tickets, users with their passwords, and the log."
        read -r -p "Type yes to continue: " answer <&3 || true
        [[ ${answer:-} == yes ]] || fail "stopped. Nothing was changed."
    fi
    CHANGING=yes
    compose stop "${PROGRAMS[@]}" # new readings wait in the MQTT broker
    start_services db
    RESTORING=yes
    backup_tool load <"$file" || fail "the restore failed."
    REPLACED=hcr_replaced_$(date +%Y%m%d_%H%M%S)
    rename_databases hcr "$REPLACED" hcr_restore hcr ||
        fail "the restore failed, because the database is in use."
    start_version
    finish_version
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
    use_installed
    if [[ -n $delete_data ]]; then remove_paired_collectors; fi

    if sudo test -e "$SERVER_SETTINGS"; then
        sudo rm -f "${SERVER_SETTINGS:?}" "${SERVER_PASSWORD:?}"
        restart_collector
    fi
    if [[ -n $delete_data ]]; then
        compose down --remove-orphans --volumes
        for name in "${SECRETS[@]}" "${OLD_SECRETS[@]}"; do rm -f "${SECRETS_DIR:?}/${name:?}"; done
        remove_unused_authority
        sudo rm -rf "${AUTHORITY:?}"
    else
        compose down --remove-orphans
    fi
    "${DOCKER[@]}" image rm "$PROJECT-server:latest" "$PROJECT-server:installed" >/dev/null 2>&1 ||
        true
    rm -rf "${INSTALLED:?}"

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
        echo "The server, its data and its certificate authority are removed. Backups and .env are"
        echo "still there. Remove the certificate from your devices, see docs/guides/."
    else
        echo "The server is removed. The readings, the certificate authority, secrets/ and .env are"
        echo "still there."
    fi
}

use_demo() {
    PROJECT=hcr-demo
    PROXY=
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
        FROM hcr.readings JOIN hcr.rooms ON rooms.id = room_id ORDER BY name, measured_at DESC"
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
