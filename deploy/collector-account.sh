# shellcheck shell=bash
# The account of the collector. govee-service.sh and server.sh load this file, because both
# need the account and can be installed in any order.

COLLECTOR=govee-collector
# Marks the account as ours, so that no other account is used or deleted.
ACCOUNT_NOTE="Home Control Room collector"
CONFIG_DIR=/etc/home-control-room
# Written by server.sh. With them, the collector also sends its readings to the server.
SERVER_SETTINGS=$CONFIG_DIR/mqtt.env
SERVER_PASSWORD=$CONFIG_DIR/mqtt_password

account_exists() { getent passwd "$COLLECTOR" >/dev/null; }

# Return whether the account is the one that create_account makes, without extra rights.
account_is_ours() {
    [[ $(getent passwd "$COLLECTOR") == "$COLLECTOR:x:"*":$ACCOUNT_NOTE:/nonexistent:/usr/sbin/nologin" &&
        $(id -Gn "$COLLECTOR") == "$COLLECTOR" ]]
}

check_account() {
    if account_exists && ! account_is_ours; then
        fail "there is already another account with the name $COLLECTOR. Nothing was changed."
    fi
}

create_account() {
    if ! account_exists; then
        sudo useradd --comment "$ACCOUNT_NOTE" --system --user-group --no-create-home \
            --home-dir /nonexistent --shell /usr/sbin/nologin "$COLLECTOR"
    fi
}

# Let only this group use the connection to the server, if there is one. The account can be
# new, for example after an uninstall, and then has another number than before.
give_server_connection_to() {
    local group=$1 socket path
    if ! sudo test -e "$SERVER_SETTINGS"; then return; fi
    for path in "$SERVER_SETTINGS" "$SERVER_PASSWORD"; do
        sudo chown "root:$group" "$path"
        sudo chmod 0640 "$path"
    done
    socket=$(sudo sed -n 's/^HCR_MQTT_SOCKET=//p' "$SERVER_SETTINGS")
    # The broker may write in this folder, so it could replace the socket by a link.
    for path in "$(dirname "$socket")" "$socket"; do
        if sudo test -e "$path"; then sudo chgrp --no-dereference "$group" "$path"; fi
    done
}
