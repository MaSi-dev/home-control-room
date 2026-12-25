#!/bin/bash
# Tests the installed service on a throwaway Debian 13 system with systemd, as in CI.
# It uses a fake BlueZ service, so it needs no Bluetooth. NEVER run it on the real Pi:
# it installs and removes the service, and leaves some test files behind.

set -euo pipefail

[[ ${THROWAWAY_SYSTEM:-} == yes ]] || {
    echo "This test changes the system. Set THROWAWAY_SYSTEM=yes only on a test machine." >&2
    exit 1
}
if [[ -e /opt/home-control-room || -e /etc/home-control-room || -d /sys/class/bluetooth ]]; then
    echo "This is not a clean test machine." >&2
    exit 1
fi

SERVICE=govee-collector
DEVICE=/org/bluez/hci0/dev_fake
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
CHECKOUT=$(mktemp -d)/checkout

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
        "$REPO/.venv/bin/python" "$REPO/tests/support/fake_bluez.py" GVH5075_AB12
}
script() { "$CHECKOUT/deploy/govee-service.sh" "$@"; }
commit() {
    git -C "$CHECKOUT" -c user.name=test -c user.email=test@example.invalid \
        commit --quiet --all --allow-empty -m "$1"
}
denied() {
    grep -qi "access denied" <(sudo -u "$SERVICE" busctl --timeout=5 "$@" 2>&1)
}

echo "== Prepare"
git clone --quiet "$REPO" "$CHECKOUT"
start_fake_bluez

echo "== Install"
refuse "install without a config file stops" script install
expect "nothing was installed" test ! -e /opt/home-control-room
cp "$CHECKOUT/config.example.yaml" "$CHECKOUT/config.local.yaml"
script install
first=$(installed current)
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
refuse "BlueZ received no such call" grep -qE '^(Connect|Pair)$' <(fake_log)
expect "another user could do it, so the test works" \
    sudo busctl call org.bluez "$DEVICE" org.bluez.Device1 Connect

echo "== Log"
refuse "no readings in the log of the system" \
    grep -q '"temperature"' <(sudo journalctl --no-pager --output=cat)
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

echo "== Update and rollback"
commit "second version"
script install
second=$(installed current)
expect "the update is active" test "$second" != "$first"
expect "the previous version is kept" test "$(installed previous)" = "$first"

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

echo "== Wrong config file"
echo "govee: {sensors: {}}" | sudo tee /etc/home-control-room/config.local.yaml >/dev/null
sudo systemctl restart "$SERVICE"
sleep 12
expect "a config error stops the service" \
    test "$(property ActiveState) $(property NRestarts)" = "failed 0"

echo "== Uninstall"
script uninstall
for path in /opt/home-control-room "/etc/systemd/system/$SERVICE.service" \
    "/etc/dbus-1/system.d/$SERVICE.conf" "/etc/systemd/journald@$SERVICE.conf" \
    "/var/log/journal/$(cat /etc/machine-id).$SERVICE"; do
    expect "$path is gone" sudo test ! -e "$path"
done
refuse "the user is gone" getent passwd "$SERVICE"
expect "the config file is still there" sudo test -f /etc/home-control-room/config.local.yaml

echo "All service tests passed."
