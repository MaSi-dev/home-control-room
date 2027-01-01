#!/bin/bash
# Runs a test of this folder on a throwaway Debian 13 system with systemd, as in CI. The system
# is a container, so this needs only Docker, and it leaves nothing behind.
#
# Usage: tests/deploy/in_throwaway_system.sh test_service.sh basics
#        tests/deploy/in_throwaway_system.sh test_service.sh updates
#        tests/deploy/in_throwaway_system.sh test_service.sh old-version
#        tests/deploy/in_throwaway_system.sh test_bosch.sh
#        tests/deploy/in_throwaway_system.sh test_ikea.sh
#        tests/deploy/in_throwaway_system.sh test_server.sh
#        tests/deploy/in_throwaway_system.sh test_https.sh network
#        tests/deploy/in_throwaway_system.sh test_https.sh authority
#        tests/deploy/in_throwaway_system.sh test_browsers.sh
#        tests/deploy/in_throwaway_system.sh test_update.sh updates
#        tests/deploy/in_throwaway_system.sh test_update.sh restores
#        tests/deploy/in_throwaway_system.sh test_update.sh interruptions
#        tests/deploy/in_throwaway_system.sh test_update.sh old-port

set -euo pipefail

[[ $# -ge 1 && -f $(dirname "${BASH_SOURCE[0]}")/$1 ]] || {
    echo "Which test? See the start of this file." >&2
    exit 1
}
cd "$(dirname "${BASH_SOURCE[0]}")/../.."

NAME=throwaway-$$
PACKAGES=
# The versions of Debian, as on the Pi.
if [[ $1 != test_service.sh ]]; then PACKAGES="docker.io docker-cli docker-compose iproute2"; fi
if [[ $1 == test_https.sh ]]; then PACKAGES+=" curl iptables ufw"; fi

clean_up() {
    docker rm --force --volumes "$NAME"
    docker image rm "$NAME"
} >/dev/null 2>&1
trap clean_up EXIT

docker build --quiet --tag "$NAME" --build-arg "PACKAGES=$PACKAGES" \
    --file tests/deploy/Dockerfile . >/dev/null
# Docker inside of the container cannot store images in the file system of the container.
docker run --detach --name "$NAME" --privileged --tmpfs /run --tmpfs /run/lock \
    --volume /var/lib/docker "$NAME" >/dev/null
# `docker exec` starts programs next to the groups of systemd. Linux then refuses to turn on the
# limits for memory and processes, which Docker needs. So this one moves itself away first.
# systemd can turn the limits off again while it still starts units, so this tries again.
docker exec "$NAME" timeout 60 bash -euc '
    until systemctl is-active --quiet multi-user.target 2>/dev/null; do sleep 0.5; done
    echo $$ >/sys/fs/cgroup/init.scope/cgroup.procs
    echo $PPID >/sys/fs/cgroup/init.scope/cgroup.procs
    turn_on() { echo "+cpu +memory +pids" >"$1/cgroup.subtree_control"; } 2>/dev/null
    until turn_on /sys/fs/cgroup && turn_on /sys/fs/cgroup/system.slice; do sleep 0.5; done' || {
    echo "The throwaway system did not start." >&2
    exit 1
}
docker exec --user tester --workdir /home/tester/repo "$NAME" bash -c '
    uv sync --quiet --locked --python /usr/bin/python3.13 --no-python-downloads &&
    THROWAWAY_SYSTEM=yes "tests/deploy/$1" "${@:2}"' bash "$@"
