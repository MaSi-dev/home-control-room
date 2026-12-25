#!/bin/bash
# Installs the Govee collector as a system service on Debian 13 or Raspberry Pi OS.
# Run it as your normal user. It uses sudo only for the steps that need it.
#
# Nothing in /home is used when the service runs:
#   /opt/home-control-room/releases/   the current and the previous version
#   /etc/home-control-room/            the config file

set -euo pipefail

SERVICE=govee-collector
ROOT=/opt/home-control-room
CONFIG=/etc/home-control-room/config.local.yaml
PYTHON=/usr/bin/python3.13
UNIT_FILE=/etc/systemd/system/$SERVICE.service
DBUS_FILE=/etc/dbus-1/system.d/$SERVICE.conf
JOURNAL_FILE=/etc/systemd/journald@$SERVICE.conf
CHECK_SECONDS=15

SOURCE=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=deploy/collector-account.sh
source "$SOURCE/deploy/collector-account.sh"

usage() {
    cat <<TEXT
Usage: deploy/govee-service.sh COMMAND

  install     install this version and start it, also to update
  rollback    return to the previous version that worked
  uninstall   remove the service, its programs, its user and its log
TEXT
}

fail() {
    echo "Error: $*" >&2
    exit 1
}

# Print the release that a link points to, or nothing.
release_of() {
    if [[ -L $ROOT/$1 ]]; then readlink "$ROOT/$1"; fi
}

set_link() {
    # Replaced in one step, so that the link always exists.
    sudo ln -sfn "$2" "$ROOT/$1.new"
    sudo mv -T "$ROOT/$1.new" "$ROOT/$1"
}

check_requirements() {
    [[ -x $PYTHON ]] || fail "$PYTHON is missing. Install it with: sudo apt install python3"
    command -v uv >/dev/null || fail "uv is missing. The README explains how to install it."
    command -v git >/dev/null || fail "git is missing. Install it with: sudo apt install git"
    if pgrep -u "$(id -u)" -f 'bin/govee-collector( |$)' >/dev/null; then
        fail "a manually started collector is still running. Stop it with Ctrl+C first."
    fi
    check_account
    if ! sudo test -e "$CONFIG" && [[ ! -f $SOURCE/config.local.yaml ]]; then
        fail "config.local.yaml is missing. Create it with:" \
            "install -m 600 config.example.yaml config.local.yaml, and enter your sensors."
    fi
}

create_user_and_config() {
    create_account
    sudo install -d -m 0750 -o root -g "$SERVICE" "$(dirname "$CONFIG")"
    if sudo test -e "$CONFIG"; then
        # The account can be new, for example after an uninstall.
        sudo chown "root:$SERVICE" "$CONFIG"
        sudo chmod 0640 "$CONFIG"
        echo "Keeping the config file $CONFIG"
    else
        sudo install -m 0640 -o root -g "$SERVICE" "$SOURCE/config.local.yaml" "$CONFIG"
        echo "Copied config.local.yaml to $CONFIG"
    fi
    give_server_connection_to "$SERVICE"
}

# Build a release. The running version is not touched.
build() {
    local release=$1
    sudo install -d -m 0755 "$ROOT" "$ROOT/releases"
    # Built as the normal user, so that no downloaded code runs as root.
    sudo install -d -m 0755 -o "$(id -u)" -g "$(id -g)" "$ROOT/$release"
    # Copies, because links would lead into the cache in /home. And always a new build of our
    # own code: uv would use an old one from its cache if only files in src/ have changed.
    (umask 022 && cd "$SOURCE" && UV_PROJECT_ENVIRONMENT="$ROOT/$release/venv" UV_LINK_MODE=copy \
        uv sync --quiet --locked --no-dev --no-editable --compile-bytecode \
        --refresh-package home-control-room --python "$PYTHON" --no-python-downloads) || return 1
    install -m 0644 "$SOURCE/deploy/$SERVICE".{service,dbus.conf,journald.conf} "$ROOT/$release/" \
        || return 1
    sudo chown -R root:root "$ROOT/$release" || return 1
    # Start it without the rights of root or of the owner of the files.
    (cd / && sudo -u nobody "$ROOT/$release/venv/bin/$SERVICE" --help >/dev/null) || return 1
}

# check_config RELEASE FILE [COMMAND...]   let this release check a config file. COMMAND can
# change the user. The check never prints names or addresses of sensors.
check_config() {
    local release=$1 file=$2
    shift 2
    (cd / && "$@" "$ROOT/$release/venv/bin/$SERVICE" --check-config --config "$file")
}

# Return whether a release has the check. The versions before the protection against imitated
# sensors do not have it.
has_config_check() {
    grep -q -- --check-config <("$ROOT/$1/venv/bin/$SERVICE" --help)
}

# Return whether a release without the check can load the config file. This uses its own code.
# Its messages are hidden, because we do not know what they contain.
can_load_config() {
    (cd / && sudo -u "$SERVICE" "$ROOT/$1/venv/bin/python" -I -c '
import sys
from pathlib import Path
from home_control_room.collectors.govee.config import load_sensors
load_sensors(Path(sys.argv[1]))' "$CONFIG") >/dev/null 2>&1
}

remove_empty_folders() {
    local folder
    for folder in "$ROOT/releases" "$ROOT"; do
        if [[ -d $folder ]]; then sudo rmdir --ignore-fail-on-non-empty "$folder"; fi
    done
}

# Install the files of the version that the link "current" points to.
activate() {
    local files=$ROOT/current/$SERVICE
    sudo install -m 0644 "$files.service" "$UNIT_FILE"
    sudo install -m 0644 "$files.dbus.conf" "$DBUS_FILE"
    sudo install -m 0644 "$files.journald.conf" "$JOURNAL_FILE"
    sudo systemctl daemon-reload
    sudo systemctl reload dbus.service
    sudo systemctl try-restart "systemd-journald@$SERVICE.service"
    sudo systemctl enable --quiet "$SERVICE.service"
}

# Return whether the service starts, scans for sensors, and keeps running without a restart.
starts_and_stays_up() {
    # This waits until the collector reports that its scan is running.
    sudo systemctl restart "$SERVICE.service" || return 1
    echo "Checking the service for $CHECK_SECONDS seconds ..."
    sleep "$CHECK_SECONDS" 9<&- # without the lock, in case only this script is killed
    [[ $(systemctl show --value -p SubState "$SERVICE.service") == running &&
        $(systemctl show --value -p NRestarts "$SERVICE.service") == 0 ]]
}

show_problem() {
    echo "Error: the service does not run." >&2
    echo "Last messages, without readings:" >&2
    sudo journalctl --namespace="$SERVICE" --quiet --no-pager --output=cat --lines=50 |
        { grep -v '^{' || true; } | tail -n 5 >&2
}

install_release() {
    local current release
    check_requirements
    current=$(release_of current)
    release=releases/$(date +%Y%m%d-%H%M%S)-$(git -C "$SOURCE" describe --always --dirty --exclude '*')
    echo "Building $release"
    if ! build "$release"; then
        remove_release "$release"
        fail "the build failed. The installed version was not changed."
    fi

    # Before anything else changes, because a wrong config file would stop a running service.
    if ! sudo test -e "$CONFIG" && ! check_config "$release" "$SOURCE/config.local.yaml" env; then
        remove_release "$release"
        fail "your config.local.yaml must be corrected first. Nothing was installed."
    fi
    create_user_and_config
    if ! check_config "$release" "$CONFIG" sudo -u "$SERVICE"; then
        remove_release "$release"
        fail "the config file does not fit to the new version. The installed version was not" \
            "changed. Correct the file with: sudo nano $CONFIG"
    fi

    # Only a version that worked is worth returning to.
    if [[ -n $current && -e $ROOT/$current/worked ]]; then set_link previous "$current"; fi
    set_link current "$release"
    activate
    if ! starts_and_stays_up; then
        show_problem
        if [[ -n $(release_of previous) ]]; then
            echo "Return to the previous version with: deploy/govee-service.sh rollback" >&2
        fi
        exit 1
    fi
    sudo touch "$ROOT/$release/worked"
    remove_old_releases
    echo "The service is running: $release"
}

remove_release() {
    sudo rm -rf "${ROOT:?}/$1"
    remove_empty_folders
}

remove_old_releases() {
    local path release
    for path in "$ROOT"/releases/*; do
        release=releases/$(basename "$path")
        if [[ $release != "$(release_of current)" && $release != "$(release_of previous)" ]]; then
            sudo rm -rf "${ROOT:?}/$release"
        fi
    done
}

rollback() {
    local current previous
    current=$(release_of current)
    previous=$(release_of previous)
    [[ -n $previous && -d $ROOT/$previous ]] || fail "there is no previous version."
    if has_config_check "$previous"; then
        check_config "$previous" "$CONFIG" sudo -u "$SERVICE" ||
            fail "the config file does not fit to the previous version. Nothing was changed."
    elif ! can_load_config "$previous"; then
        fail "the previous version does not accept the config file. Nothing was changed. It may" \
            "need your old file without addresses. The README explains how to return to it."
    fi
    # "previous" changes only at the end. So after an interruption, another rollback goes to
    # the same version again.
    set_link current "$previous"
    activate
    if ! starts_and_stays_up; then
        show_problem
        exit 1
    fi
    if [[ $current != "$previous" && -e $ROOT/$current/worked ]]; then
        set_link previous "$current"
    fi
    echo "The service is running: $previous"
}

uninstall() {
    if [[ -e $UNIT_FILE ]]; then
        sudo systemctl disable --quiet --now "$SERVICE.service"
    fi
    sudo systemctl stop "systemd-journald@$SERVICE.service" "systemd-journald@$SERVICE.socket" \
        "systemd-journald-varlink@$SERVICE.socket" 2>/dev/null || true
    sudo rm -f "$UNIT_FILE" "$DBUS_FILE" "$JOURNAL_FILE"
    # Only what this script created. Other parts of the project may use the folder too.
    sudo rm -rf "$ROOT/releases" "$ROOT"/{current,previous}{,.new} "/var/log/journal/$(cat /etc/machine-id).$SERVICE" \
        "/run/log/journal/$(cat /etc/machine-id).$SERVICE"
    remove_empty_folders
    sudo systemctl daemon-reload
    sudo systemctl reload dbus.service
    # Before the account is deleted: Linux may give its number to another account later.
    give_server_connection_to root
    if sudo test -d "$(dirname "$CONFIG")"; then
        sudo chown -R root:root "$(dirname "$CONFIG")"
        sudo chmod -R go= "$(dirname "$CONFIG")"
    fi
    if account_exists; then
        if account_is_ours; then
            sudo userdel "$SERVICE"
        else
            echo "The account $SERVICE was not created by this script. It stays."
        fi
    fi
    echo "The service is removed. Your config file is still there: $CONFIG"
}

[[ $(id -u) != 0 ]] || fail "run this as your normal user, without sudo."
# Only one at a time. The lock ends with the script and creates no file.
exec 9</etc/systemd/system
flock --nonblock 9 || fail "this script is already running."
case ${1:-} in
install) install_release ;;
rollback) rollback ;;
uninstall) uninstall ;;
*)
    usage
    exit 1
    ;;
esac
