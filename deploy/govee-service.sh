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

usage() {
    cat <<TEXT
Usage: deploy/govee-service.sh COMMAND

  install     install this version and start it, also to update
  rollback    return to the previous version; run it again to undo that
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
    if ! sudo test -e "$CONFIG" && [[ ! -f $SOURCE/config.local.yaml ]]; then
        fail "config.local.yaml is missing. Copy config.example.yaml and enter your sensors."
    fi
}

create_user_and_config() {
    if ! getent passwd "$SERVICE" >/dev/null; then
        sudo useradd --system --user-group --no-create-home --home-dir /nonexistent \
            --shell /usr/sbin/nologin "$SERVICE"
    fi
    sudo install -d -m 0750 -o root -g "$SERVICE" "$(dirname "$CONFIG")"
    if sudo test -e "$CONFIG"; then
        echo "Keeping the config file $CONFIG"
    else
        sudo install -m 0640 -o root -g "$SERVICE" "$SOURCE/config.local.yaml" "$CONFIG"
        echo "Copied config.local.yaml to $CONFIG"
    fi
}

# Build a release. The running version is not touched.
build() {
    local release=$1
    sudo install -d -m 0755 "$ROOT" "$ROOT/releases"
    # Built as the normal user, so that no downloaded code runs as root.
    sudo install -d -m 0755 -o "$(id -u)" -g "$(id -g)" "$ROOT/$release"
    # Copies, because links would lead into the cache in /home.
    (umask 022 && cd "$SOURCE" && UV_PROJECT_ENVIRONMENT="$ROOT/$release/venv" UV_LINK_MODE=copy \
        uv sync --quiet --locked --no-dev --no-editable --compile-bytecode \
        --python "$PYTHON" --no-python-downloads) || return 1
    install -m 0644 "$SOURCE/deploy/$SERVICE".{service,dbus.conf,journald.conf} "$ROOT/$release/" \
        || return 1
    sudo chown -R root:root "$ROOT/$release" || return 1
    # The service user must be able to start it.
    (cd / && sudo -u "$SERVICE" "$ROOT/$release/venv/bin/$SERVICE" --help >/dev/null) || return 1
}

# Start the version that the link "current" points to.
activate() {
    local files=$ROOT/current/$SERVICE
    sudo install -m 0644 "$files.service" "$UNIT_FILE"
    sudo install -m 0644 "$files.dbus.conf" "$DBUS_FILE"
    sudo install -m 0644 "$files.journald.conf" "$JOURNAL_FILE"
    sudo systemctl daemon-reload
    sudo systemctl reload dbus.service
    sudo systemctl try-restart "systemd-journald@$SERVICE.service"
    sudo systemctl enable --quiet "$SERVICE.service"
    sudo systemctl restart "$SERVICE.service"
}

# Return whether the service has been running without a restart since it was activated.
stays_up() {
    echo "Checking the service for $CHECK_SECONDS seconds ..."
    sleep "$CHECK_SECONDS"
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
    create_user_and_config
    current=$(release_of current)
    release=releases/$(date +%Y%m%d-%H%M%S)-$(git -C "$SOURCE" describe --always --dirty --exclude '*')
    echo "Building $release"
    if ! build "$release"; then
        sudo rm -rf "${ROOT:?}/$release"
        fail "the build failed. The installed version was not changed."
    fi

    # Only a version that worked is worth returning to.
    if [[ -n $current && -e $ROOT/$current/worked ]]; then set_link previous "$current"; fi
    set_link current "$release"
    activate
    if ! stays_up; then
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
    set_link current "$previous"
    set_link previous "$current"
    activate
    if ! stays_up; then
        show_problem
        exit 1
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
    sudo rm -rf "$ROOT" "/var/log/journal/$(cat /etc/machine-id).$SERVICE" \
        "/run/log/journal/$(cat /etc/machine-id).$SERVICE"
    sudo systemctl daemon-reload
    sudo systemctl reload dbus.service
    if getent passwd "$SERVICE" >/dev/null; then sudo userdel "$SERVICE"; fi
    echo "The service is removed. Your config file is still there: $CONFIG"
}

[[ $(id -u) != 0 ]] || fail "run this as your normal user, without sudo."
case ${1:-} in
install) install_release ;;
rollback) rollback ;;
uninstall) uninstall ;;
*)
    usage
    exit 1
    ;;
esac
