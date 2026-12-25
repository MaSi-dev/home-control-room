# A throwaway Debian 13 system with systemd for the scripts in this folder.
# It has the same Debian version, Python and BlueZ package as the Pi, but no Bluetooth.
# test_server.sh also needs: --build-arg "PACKAGES=docker.io docker-cli docker-compose"
FROM debian:trixie

ARG PACKAGES=""
RUN apt-get update \
    && apt-get install --yes --no-install-recommends \
        bluez ca-certificates dbus git procps python3 sudo systemd systemd-sysv $PACKAGES \
    && useradd --create-home tester \
    && echo "tester ALL=(ALL) NOPASSWD: ALL" >/etc/sudoers.d/tester
# Only for Docker inside of a container, where limits do not work with the default.
RUN mkdir -p /etc/docker && echo '{"default-cgroupns-mode": "host"}' >/etc/docker/daemon.json
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
COPY --chown=tester:tester . /home/tester/repo

STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
