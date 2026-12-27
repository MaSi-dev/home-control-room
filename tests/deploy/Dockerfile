# A throwaway Debian 13 system with systemd for the scripts in this folder.
# It has the same Debian version, Python and BlueZ package as the Pi, but no Bluetooth.
# in_throwaway_system.sh builds and starts it.
FROM debian:trixie-20261218@sha256:db311a288aef4e4e0a3c2c1de9a948150774c7a16ac449fc117c899faff8902c

ARG PACKAGES=""
RUN apt-get update \
    && apt-get install --yes --no-install-recommends \
        bluez ca-certificates dbus git procps python3 sudo systemd systemd-sysv $PACKAGES \
    && useradd --create-home tester \
    && echo "tester ALL=(ALL) NOPASSWD: ALL" >/etc/sudoers.d/tester
COPY --from=ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /usr/local/bin/uv
COPY --chown=tester:tester . /home/tester/repo

STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
