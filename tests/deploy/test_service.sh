#!/bin/bash
# Tests the installed service on a throwaway Debian 13 system with systemd, as in CI.
# It uses a fake BlueZ service, so it needs no Bluetooth. NEVER run it on the real Pi:
# it installs and removes the service, and leaves some test files behind.
#
# Usage: test_service.sh basics|updates|old-version. The parts need separate systems, so that they can
# run at the same time.
#
# New versions of ShellCheck wrongly say that functions are used before they are defined.
# shellcheck disable=SC2218

set -euo pipefail

[[ ${THROWAWAY_SYSTEM:-} == yes ]] || {
    echo "This test changes the system. Set THROWAWAY_SYSTEM=yes only on a test machine." >&2
    exit 1
}
if [[ -e /opt/home-control-room || -e /etc/home-control-room || -d /sys/class/bluetooth ]]; then
    echo "This is not a clean test machine." >&2
    exit 1
fi

PART=${1:-}
[[ $PART == basics || $PART == updates || $PART == old-version ]] || {
    echo "Which part? basics, updates or old-version" >&2
    exit 1
}

SERVICE=govee-collector
DEVICE=/org/bluez/hci0/dev_fake
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
CHECKOUT=$(mktemp -d)/checkout
# The last version before the protection against imitated sensors.
OLD_VERSION=63754fd
SOCKET_FOLDER=/var/lib/home-control-room/mqtt

passed() { echo "ok: $*"; }
failed() {
    echo "FAILED: $*" >&2
    sudo journalctl --namespace="+$SERVICE" -u "$SERVICE" --no-pager -n 40 >&2 || true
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
        sleep 1
    done
}
property() { systemctl show --value -p "$1" "$SERVICE.service"; }
service_log() { sudo journalctl --namespace="$SERVICE" --no-pager --output=cat; }
has_readings() { grep -q '"temperature"' <(service_log); }
fake_log() { sudo journalctl -u fake-bluez --no-pager --output=cat; }
scans() { grep -c '^StartDiscovery' <(fake_log) || true; }
more_scans_than() { (($(scans) > $1)); }
installed() { readlink "/opt/home-control-room/$1"; }
find_installed() { grep -q . <(sudo find /opt/home-control-room "$@"); }
start_fake_bluez() {
    sudo systemd-run --quiet --collect --unit=fake-bluez \
        "$REPO/.venv/bin/python" "$REPO/tests/support/fake_bluez.py" GVH5075_AB12 "$@"
}
# The example config with addresses that the collector accepts. They are invented too, and put
# together here, so that the search for private data does not find them.
config_with_addresses() {
    sed 's/00:00:5E:00:53:0/02:00:00:00:00:A/' "$CHECKOUT/config.example.yaml"
}
script() { "$CHECKOUT/deploy/govee-service.sh" "$@"; }
OUTPUT=$(mktemp)
logged() { "$@" >"$OUTPUT" 2>&1; } # keeps the output for the next checks
no_private_data_in() { ! grep -qiE 'GVH5075|AB12|00:00:5E|02:00:00' "$1"; }
commit() {
    git -C "$CHECKOUT" -c user.name=test -c user.email=test@example.invalid \
        commit --quiet --all --allow-empty -m "$1"
}
denied() {
    grep -qi "access denied" <(sudo -u "$SERVICE" busctl --timeout=5 "$@" 2>&1)
}

test_conflicts() {
    echo "== Conflicts"
    config_with_addresses >"$CHECKOUT/config.local.yaml"
    sudo useradd --system --user-group --groups sudo "$SERVICE"
    refuse "install does not use another account with the same name" script install
    script uninstall
    expect "uninstall does not delete another account" getent passwd "$SERVICE"
    sudo userdel "$SERVICE"
    rm "$CHECKOUT/config.local.yaml"
}

test_basics() {
    echo "== Install"
    refuse "install without a config file stops" logged script install
    expect "it says how to create a private one" \
        grep -q "install -m 600 config.example.yaml config.local.yaml" "$OUTPUT"
    expect "nothing was installed" test ! -e /opt/home-control-room
    cp "$CHECKOUT/config.example.yaml" "$CHECKOUT/config.local.yaml"
    sed -i 's/^requires = .*/requires = ["hatchling==0"]/' "$CHECKOUT/pyproject.toml"
    refuse "a first install that cannot be built fails" script install
    expect "it leaves nothing behind" \
        test ! -e /opt/home-control-room -a ! -e /etc/home-control-room
    refuse "it leaves no account behind" getent passwd "$SERVICE"
    git -C "$CHECKOUT" checkout --quiet pyproject.toml
    refuse "a first install with the addresses of the example fails" logged script install
    expect "it says why" grep -q "still has the address of an example" "$OUTPUT"
    expect "it leaves nothing behind either" \
        test ! -e /opt/home-control-room -a ! -e /etc/home-control-room
    refuse "nor an account" getent passwd "$SERVICE"
    config_with_addresses >"$CHECKOUT/config.local.yaml"
    script install &
    sleep 2
    refuse "a second install at the same time stops" script install
    wait $!
    expect "starts at boot" systemctl is-enabled --quiet "$SERVICE"
    expect "systemd accepts the service file" sudo systemd-analyze verify "$SERVICE.service"
    expect "retries without a limit" test "$(property StartLimitIntervalUSec)" = 0
    expect "readings arrive" wait_for 75 has_readings

    echo "== Permissions"
    pid=$(property MainPID)
    expect "runs as its own user" test "$(sudo stat -c %U "/proc/$pid")" = "$SERVICE"
    expect "has no capabilities" sudo grep -q '^CapEff:[[:space:]]*0*$' "/proc/$pid/status"
    refuse "uses nothing from /home" sudo grep -q /home/ "/proc/$pid/maps"
    refuse "has no links into /home" find_installed -lname '/home/*'
    refuse "shares no files with a cache" find_installed -type f -links +1
    refuse "belongs only to root" find_installed ! -user root
    refuse "contains no packages of the server" find_installed -iname '*psycopg*'
    expect "uses the Python of the system" \
        test "$(sudo readlink "/proc/$pid/exe")" = "$(readlink -f /usr/bin/python3.13)"
    expect "is separated from the network" \
        test "$(sudo readlink "/proc/$pid/ns/net")" != "$(sudo readlink /proc/1/ns/net)"
    expect "other users cannot read the config file" \
        test "$(sudo stat -c '%a %U %G' /etc/home-control-room/config.local.yaml)" = "640 root $SERVICE"
    expect "may not connect" denied call org.bluez "$DEVICE" org.bluez.Device1 Connect
    expect "may not pair" denied call org.bluez "$DEVICE" org.bluez.Device1 Pair
    expect "may not change the adapter" \
        denied set-property org.bluez /org/bluez/hci0 org.bluez.Adapter1 Powered b false
    expect "may not use other services" \
        denied call org.freedesktop.systemd1 /org/freedesktop/systemd1 org.freedesktop.DBus.Peer Ping
    signals=$(mktemp)
    # shellcheck disable=SC2024 # the file belongs to the user of this test
    sudo -u nobody dbus-monitor --system "path=/invented" >"$signals" 2>&1 &
    monitor=$!
    sleep 1
    sudo -u "$SERVICE" busctl emit /invented invented.Test Forbidden 2>/dev/null || true
    sudo busctl emit /invented invented.Test Allowed
    expect "another user can send signals, so the next test works" \
        wait_for 5 grep -q 'member=Allowed' "$signals"
    refuse "may not send signals" grep -q 'member=Forbidden' "$signals"
    sudo kill "$monitor" 2>/dev/null || true
    refuse "BlueZ received no such call" grep -qE '^(Connect|Pair)$' <(fake_log)
    expect "another user could do it, so the test works" \
        sudo busctl call org.bluez "$DEVICE" org.bluez.Device1 Connect

    echo "== Log"
    refuse "no readings in the log of the system" \
        grep -q '"temperature"' <(sudo journalctl --no-pager --output=cat)
    service_log >"$OUTPUT"
    expect "no names or addresses in the own log" no_private_data_in "$OUTPUT"
    expect "the log has its own limits" \
        grep -q '^MaxRetentionSec=7day' "/etc/systemd/journald@$SERVICE.conf"

    echo "== Recovery"
    count=$(scans)
    sudo systemctl kill --signal=KILL fake-bluez
    sleep 1
    start_fake_bluez
    expect "scans again after a restart of Bluetooth" wait_for 40 more_scans_than "$count"
    expect "systemd restarted the service" test "$(property NRestarts)" -ge 1
    count=$(scans)
    sudo systemctl kill --signal=KILL "$SERVICE"
    expect "scans again after a crash" wait_for 20 more_scans_than "$count"

    echo "== Scan that does not start"
    sudo systemctl stop "$SERVICE"
    sudo systemctl kill --signal=KILL fake-bluez
    sleep 1
    start_fake_bluez --stuck
    refuse "is not reported as running" sudo systemctl start "$SERVICE"
    sudo systemctl kill --signal=KILL fake-bluez
    sleep 1
    start_fake_bluez
    expect "the service recovers by itself" wait_for 45 systemctl is-active --quiet "$SERVICE"
}

# not_touched PID RELEASE   whether the same service still runs
not_touched() {
    [[ $(property MainPID) == "$1" && $(property SubState) == running && $(installed current) == "$2" ]]
}

# A config file from before the protection against imitated sensors must not stop the service.
test_old_config() {
    local config=/etc/home-control-room/config.local.yaml pid current releases
    pid=$(property MainPID) current=$(installed current)
    releases=$(ls /opt/home-control-room/releases)
    printf 'govee:\n  sensors:\n    "GVH5075_AB12": bedroom\n' | sudo tee "$config" >/dev/null
    refuse "an update with an old config file fails" logged script install
    expect "it says why" grep -q "sensor 1 in the list has no Bluetooth address" "$OUTPUT"
    expect "it says what to do" grep -q "sudo nano $config" "$OUTPUT"
    expect "it shows no names or addresses" no_private_data_in "$OUTPUT"
    refuse "a rollback with an old config file fails too" logged script rollback
    expect "the old service still runs" not_touched "$pid" "$current"
    expect "no new version is left" test "$(ls /opt/home-control-room/releases)" = "$releases"
    config_with_addresses | sudo tee "$config" >/dev/null
}

# The update from the real old version and the way back, with the steps from the README.
test_old_version() {
    local config=/etc/home-control-room/config.local.yaml pid old new branch
    branch=$(git -C "$CHECKOUT" rev-parse HEAD)
    git -C "$CHECKOUT" checkout --quiet "$OLD_VERSION" ||
        failed "this test needs the full history of Git"
    printf 'govee:\n  sensors:\n    "GVH5075_AB12": bedroom\n' >"$CHECKOUT/config.local.yaml"
    script install
    old=$(installed current) pid=$(property MainPID)
    git -C "$CHECKOUT" checkout --quiet "$branch"

    echo "== Update from a version without addresses"
    refuse "the update stops because of the old config file" logged script install
    expect "it says why" grep -q "sensor 1 in the list has no Bluetooth address" "$OUTPUT"
    expect "the old version still runs" not_touched "$pid" "$old"
    sudo cp -p "$config" /etc/home-control-room/config.old.yaml
    config_with_addresses | sudo tee "$config" >/dev/null
    script install
    new=$(installed current) pid=$(property MainPID)
    expect "the old version is kept" test "$(installed previous)" = "$old"

    echo "== Return to a version without addresses"
    refuse "a rollback with the new config file stops" logged script rollback
    expect "it says why" grep -q "the previous version does not accept the config file" "$OUTPUT"
    expect "it shows no names or addresses" no_private_data_in "$OUTPUT"
    expect "the service still runs" not_touched "$pid" "$new"
    echo "govee: {sensors: {}}" | sudo tee "$config" >/dev/null
    refuse "a rollback with a file that no version accepts stops" logged script rollback
    expect "the service still runs" not_touched "$pid" "$new"
    sudo cp -p /etc/home-control-room/config.old.yaml "$config"
    script rollback
    expect "a rollback with the old config file works" test "$(installed current)" = "$old"
    pid=$(property MainPID)
    refuse "the new version does not come back with the old file" logged script rollback
    expect "the service still runs" not_touched "$pid" "$old"
}

test_updates() {
    config_with_addresses >"$CHECKOUT/config.local.yaml"
    script install
    first=$(installed current)

    echo "== Update and rollback"
    echo "# only a source file has changed" >>"$CHECKOUT/src/home_control_room/__init__.py"
    commit "second version"
    script install
    second=$(installed current)
    expect "the update is active" test "$second" != "$first"
    expect "the update contains the new code" grep -q "only a source file has changed" \
        /opt/home-control-room/current/venv/lib/python3.13/site-packages/home_control_room/__init__.py
    expect "the previous version is kept" test "$(installed previous)" = "$first"

    echo "== Old config file"
    test_old_config

    echo "== Broken updates"
    sed -i 's/^requires = .*/requires = ["hatchling==0"]/' "$CHECKOUT/pyproject.toml"
    commit "cannot be built"
    pid=$(property MainPID)
    refuse "an update that cannot be built fails" script install
    expect "the running version was not touched" \
        test "$(property MainPID) $(installed current)" = "$pid $second"
    git -C "$CHECKOUT" reset --quiet --hard HEAD~1

    echo 'raise RuntimeError("broken")' \
        >"$CHECKOUT/src/home_control_room/collectors/govee/bluez_monitor.py"
    echo "# broken version" >>"$CHECKOUT/deploy/$SERVICE.service"
    commit "does not run"
    refuse "an update that does not run is reported" script install
    commit "still does not run"
    refuse "a second try that does not run is reported" script install
    script rollback
    expect "rollback returns to the last version that worked" test "$(installed current)" = "$second"
    refuse "rollback also returns the service file" \
        grep -q "broken version" "/etc/systemd/system/$SERVICE.service"
    git -C "$CHECKOUT" reset --quiet --hard HEAD~2

    echo "== Interrupted rollback"
    script install
    expect "there are two versions that worked" test "$(installed previous)" = "$second"
    timeout --foreground 3 "$CHECKOUT/deploy/govee-service.sh" rollback || true
    expect "the rollback was interrupted" test "$(installed current)" = "$second"
    script rollback
    expect "a second rollback goes to the same version" test "$(installed current)" = "$second"

    echo "== Wrong config file"
    echo "govee: {sensors: {}}" | sudo tee /etc/home-control-room/config.local.yaml >/dev/null
    sudo systemctl restart "$SERVICE" || true
    sleep 12
    expect "a config error stops the service" \
        test "$(property ActiveState) $(property NRestarts)" = "failed 0"

    echo "== Uninstall"
    # The files of the server that belong to the collector, see deploy/server.sh.
    sudo install -d -m 2750 -o 1883 -g "$SERVICE" "$SOCKET_FOLDER"
    echo "invented password" | sudo install -m 0640 -g "$SERVICE" /dev/stdin \
        /etc/home-control-room/mqtt_password
    sudo install -m 0640 -g "$SERVICE" /dev/stdin /etc/home-control-room/mqtt.env <<TEXT
HCR_MQTT_SOCKET=$SOCKET_FOLDER/mqtt.sock
HCR_MQTT_USERNAME=collector
HCR_MQTT_PASSWORD_FILE=/etc/home-control-room/mqtt_password
TEXT
    old_group=$(getent group "$SERVICE" | cut -d: -f3)
    sudo touch /opt/home-control-room/not-ours
    script uninstall
    expect "files of others are still there" test -e /opt/home-control-room/not-ours
    sudo rm -r /opt/home-control-room
    for path in /opt/home-control-room "/etc/systemd/system/$SERVICE.service" \
        "/etc/dbus-1/system.d/$SERVICE.conf" "/etc/systemd/journald@$SERVICE.conf" \
        "/var/log/journal/$(cat /etc/machine-id).$SERVICE"; do
        expect "$path is gone" sudo test ! -e "$path"
    done
    refuse "the user is gone" getent passwd "$SERVICE"
    expect "only root can read the config file that is left" \
        test "$(sudo stat -c '%a %U %G' /etc/home-control-room{,/config.local.yaml} | paste -sd ,)" = \
        "700 root root,600 root root"
    expect "nor the password for the server" \
        test "$(sudo stat -c '%a %U %G' /etc/home-control-room/mqtt{.env,_password} | paste -sd ,)" = \
        "600 root root,600 root root"
    expect "nobody else can use the connection to the server" \
        test "$(sudo stat -c '%a %u %G' "$SOCKET_FOLDER")" = "2750 1883 root"

    echo "== Install again"
    # Now the account gets another number than before.
    sudo groupadd --gid "$old_group" somebody-else
    config_with_addresses | sudo tee /etc/home-control-room/config.local.yaml >/dev/null
    script install
    expect "the kept config file is used" test "$(property SubState)" = running
    expect "the collector can use the connection to the server again" test "$(
        sudo stat -c '%a %G' /etc/home-control-room/mqtt{.env,_password} "$SOCKET_FOLDER" | sort -u | paste -sd ,
    )" = "2750 $SERVICE,640 $SERVICE"
    expect "it looks for the server, and runs without it" \
        grep -q "no connection to the MQTT broker (No such file or directory)" <(service_log)
    expect "it did not restart" test "$(property NRestarts)" = 0
    script uninstall
}

echo "== Prepare"
git clone --quiet "$REPO" "$CHECKOUT"
start_fake_bluez

if [[ $PART == basics ]]; then
    test_conflicts
    test_basics
elif [[ $PART == updates ]]; then
    test_updates
else
    test_old_version
fi
echo "All service tests passed."
