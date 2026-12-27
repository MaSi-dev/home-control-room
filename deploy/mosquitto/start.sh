#!/bin/sh
# Runs in the container of the MQTT broker, as the user mosquitto.
set -eu

# Mosquitto warns if these files belong to somebody else or if others can read them.
umask 077
cp /config/acl /tmp/acl
for user in collector bosch ikea worker; do
    echo "$user:$(cat "/run/secrets/mqtt_${user}_password")"
done >/tmp/passwords
# Replaces the passwords by hashes.
mosquitto_passwd -U /tmp/passwords

# The socket gets the group of its folder. Nobody else may use it.
umask 007
exec mosquitto -c /config/mosquitto.conf
