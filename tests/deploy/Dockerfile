# A throwaway Debian 13 system with systemd for the scripts in this folder.
# It has the same Debian version, Python and BlueZ package as the Pi, but no Bluetooth.
# in_throwaway_system.sh builds and starts it.
FROM debian:trixie

ARG PACKAGES=""
RUN apt-get update \
    && apt-get install --yes --no-install-recommends \
        bluez ca-certificates dbus git procps python3 sudo systemd systemd-sysv $PACKAGES \
    && useradd --create-home tester \
    && echo "tester ALL=(ALL) NOPASSWD: ALL" >/etc/sudoers.d/tester
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
COPY --chown=tester:tester . /home/tester/repo

STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
