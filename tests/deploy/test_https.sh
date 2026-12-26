#!/bin/bash
# Tests who can reach the server in the home network, HTTPS and the certificate authority. Like
# test_server.sh, it needs a throwaway Debian 13 system and must NEVER run on the real Pi: it changes
# the firewall.
#
# Two network namespaces play other computers: "home" with two addresses in the home network, and
# "internet" with a public address. Both know the way to the containers, like a neighbour who tries it.

set -euo pipefail

# shellcheck source=tests/deploy/helpers.sh
source "$(dirname "${BASH_SOURCE[0]}")/helpers.sh"
AUTHORITIES=/var/lib/home-control-room/authorities
PI=192.168.77.1
PHONE=192.168.77.2
TABLET=192.168.77.3
PUBLIC=203.0.113.1
running() { healthy api && healthy worker && healthy caddy; }

# Docker allows everyone in its containers to use low ports, and this system is one. A Pi does not.
sudo sysctl --quiet --write net.ipv4.ip_unprivileged_port_start=1024

# --- Other computers ---

create_networks() {
    local name
    for name in home internet; do
        sudo ip netns add "$name"
        sudo ip link add "to-$name" type veth peer name eth0 netns "$name"
        sudo ip link set "to-$name" up
        sudo ip netns exec "$name" ip link set eth0 up
        sudo ip netns exec "$name" ip link set lo up
    done
    sudo ip address add "$PI/24" dev to-home
    sudo ip address add fd00:77::1/64 dev to-home nodad
    sudo ip netns exec home ip address add "$PHONE/24" dev eth0
    sudo ip netns exec home ip address add "$TABLET/24" dev eth0
    sudo ip netns exec home ip address add fd00:77::2/64 dev eth0 nodad
    sudo ip netns exec home ip route add default via "$PI"
    sudo ip address add "$PUBLIC/24" dev to-internet
    sudo ip netns exec internet ip address add 203.0.113.2/24 dev eth0
    sudo ip netns exec internet ip route add default via "$PUBLIC"
}
# Print which of these places accept a connection. All at the same time, because a firewall that
# does not answer costs the full time.
open_places() { # open_places NETWORK ADDRESS:PORT...
    sudo ip netns exec "$1" python3 - "${@:2}" <<'PYTHON'
import socket, sys
from concurrent.futures import ThreadPoolExecutor

def is_open(place):
    address, _, port = place.rpartition(":")
    try:
        socket.create_connection((address, int(port)), 3).close()
    except OSError:
        return False
    return True

places = sys.argv[1:]
with ThreadPoolExecutor(len(places)) as pool:
    print(*(place for place, found in zip(places, pool.map(is_open, places)) if found))
PYTHON
}
# Every port of every container, and the same ports at an address of the Pi.
private_places() { # private_places ADDRESS_OF_THE_PI
    local address port
    for address in "$1" $(in_docker inspect -f \
        '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' "$(container mqtt)" \
        "$(container db)" "$(container api)" "$(container worker)"); do
        for port in 1883 5432 8080 2019 80; do echo "$address:$port"; done
    done
}
docker_rules() { sudo iptables -t nat -S DOCKER && sudo iptables -S DOCKER; }

test_without_firewall() {
    echo "== The network without a firewall"
    local places other
    mapfile -t places < <(private_places "$PI")
    expect "there are containers to try" test "${#places[@]}" = 25
    expect "in the home network, only HTTPS is open" \
        test "$(open_places home "$PI:443" "${places[@]}")" = "$PI:443"
    mapfile -t places < <(private_places "$PUBLIC")
    expect "nothing else is open for the internet" test -z "$(open_places internet "${places[@]}")"
    expect "nothing is open with IPv6" test -z "$(open_places home fd00:77::1:443 fd00:77::1:80)"
    NETWORK=home SERVER=$PI expect "a phone reaches the web app" answers 200 "$ADDRESS" GET /
    NETWORK=internet SERVER=$PUBLIC refuse "a public address gets no answer" \
        quietly answers 200 "$ADDRESS" GET /
    expect "it was the proxy that refused it" grep -qE "RemoteDisconnected|ConnectionReset" "$(output)"
    expect "Docker has opened nothing for us" test -z "$(docker_rules | grep -E 'DNAT|ACCEPT')"

    # This shows that the test would notice a port that only seems to be private, see decision 0010.
    in_docker run --rm --detach --name open-port --publish 127.0.0.1:9999:9999 \
        "$(in_docker inspect -f '{{.Config.Image}}' "$(container api)")" \
        python -m http.server 9999 >/dev/null
    other=$(in_docker inspect -f '{{.NetworkSettings.IPAddress}}' open-port):9999
    expect "a published port would be open for neighbours" wait_for 10 is_open home "$other"
    in_docker rm --force open-port >/dev/null
}
is_open() { [[ $(open_places "$1" "$2") == "$2" ]]; }

# With the commands from the README, only the name of the network is replaced.
test_firewall() {
    echo "== The network with the firewall of the README"
    local commands places
    commands=$(grep -E '^ *sudo ufw (allow|default|enable)' "$REPO/README.md" |
        sed "s|YOUR_NETWORK|192.168.77.0/24|")
    expect "the first rule is for SSH" grep -q "port 22 " <(head -n 1 <<<"$commands")
    expect "ufw starts last" test "$(tail -n 1 <<<"$commands" | xargs)" = "sudo ufw enable"
    # Other programs on the Pi.
    sudo systemd-run --quiet --collect --unit=other-ssh python3 -m http.server 22
    sudo systemd-run --quiet --collect --unit=other-program python3 -m http.server 9000
    expect "without the firewall, other programs are open" wait_for 10 is_open home "$PI:9000"
    expect "the commands work" quietly bash -euc "$commands"
    sudo ufw status verbose

    mapfile -t places < <(private_places "$PI")
    expect "in the home network, only HTTPS and SSH are open" test \
        "$(open_places home "$PI:443" "$PI:22" "$PI:9000" "${places[@]}")" = "$PI:443 $PI:22"
    mapfile -t places < <(private_places "$PUBLIC")
    expect "for the internet, nothing is open" test -z \
        "$(open_places internet "$PUBLIC:443" "$PUBLIC:22" "$PUBLIC:9000" "${places[@]}")"
    NETWORK=home SERVER=$PI expect "a phone reaches the web app" answers 200 "$ADDRESS" GET /
    expect "the name of the Pi can still be found" grep -qE -- \
        "-d 224.0.0.251/32 -p udp .*--dport 5353 -j ACCEPT" <(sudo iptables -S ufw-before-input)
    in_docker restart "$(container worker)" "$(container api)" "$(container caddy)" >/dev/null
    expect "the containers still reach each other" wait_for 60 running
    NETWORK=home SERVER=$PI expect "also after a restart" answers 200 "$ADDRESS" GET /api/health
}

# --- The proxy ---

openssl_client() { # openssl_client NAME OPTION...
    openssl s_client -connect 127.0.0.1:443 -servername "$1" -verify_hostname "$1" \
        -CAfile "$WORK/authority.crt" -verify_return_error "${@:2}" </dev/null
}
refused_login() { # refused_login STATUS CLIENT USERNAME [HEADERS]
    NETWORK=home SERVER=$PI CLIENT=$2 HEADERS=${4:-} answers_login "$1" "$3"
}
answers_login() {
    local answer
    answer=$(api "$ADDRESS" POST /api/session "" "{\"username\": \"$2\", \"password\": \"invented but wrong\"}")
    [[ $answer == "$1 "* ]] || { echo "${answer%% *} instead of $1" >&2 && return 1; }
}

response_headers() {
    python3 - "$ADDRESS" "$WORK/authority.crt" <<'PYTHON'
import socket, ssl, sys
name, authority = sys.argv[1:]
context = ssl.create_default_context(cafile=authority)
with context.wrap_socket(socket.create_connection(("127.0.0.1", 443)), server_hostname=name) as connection:
    connection.sendall(f"GET / HTTP/1.1\r\nHost: {name}\r\nConnection: close\r\n\r\n".encode())
    print(connection.makefile("rb").read().partition(b"\r\n\r\n")[0].decode().lower())
PYTHON
}

test_proxy() {
    echo "== The proxy"
    local settings headers name
    settings=$(in_docker inspect -f '{{.HostConfig.ReadonlyRootfs}} {{.HostConfig.CapDrop}}
        {{.HostConfig.CapAdd}} {{.Config.User}} {{.HostConfig.NetworkMode}} {{.HostConfig.Privileged}}
        {{gt .HostConfig.Memory 0}} {{index .HostConfig.LogConfig.Config "max-size"}}' \
        "$(container caddy)" | tr -s ' \n' ' ')
    expect "it has few permissions and limits" test "$settings" = \
        "true [ALL] [NET_BIND_SERVICE] 10002:10002 host false true 5m "
    expect "its image has no files that give more" test "$(in_docker exec "$(container caddy)" \
        find / -xdev -perm /6000 2>/dev/null)" = ""
    refuse "others in the Pi cannot use the socket of the API" sudo -u nobody test -e \
        "$(in_docker volume inspect -f '{{.Mountpoint}}' "${PROJECT}_api-socket")/api.sock"

    expect "openssl accepts the certificate" quietly openssl_client "$ADDRESS"
    expect "with TLS 1.3" says "TLSv1.3"
    expect "TLS 1.2 works" quietly openssl_client "$ADDRESS" -tls1_2
    refuse "TLS 1.1 does not" quietly openssl_client "$ADDRESS" -tls1_1 -cipher ALL:@SECLEVEL=0
    refuse "there is no certificate for another name" quietly openssl_client other.example
    HOST_NAME=other.example refuse "a request for another name gets no answer" \
        quietly answers 200 "$ADDRESS" GET /

    headers=$(response_headers)
    for name in "strict-transport-security: max-age=31536000" "x-content-type-options: nosniff" \
        "frame-ancestors 'none'" "referrer-policy: no-referrer" "permissions-policy: camera=()"; do
        expect "the browser gets: $name" grep -qF "$name" <<<"$headers"
    done
    refuse "but not which programs answer" grep -qE "^(server|via|alt-svc):" <<<"$headers"

    in_docker stop "$(container api)" >/dev/null
    expect "without the API there is an error" answers 502 "$ADDRESS" GET "/api/rooms?private=1"
    headers=$(response_headers)
    expect "the browser still learns to use HTTPS" grep -q "^strict-transport-security: " <<<"$headers"
    refuse "but not which program answers" grep -qE "^(server|via):" <<<"$headers"
    in_docker start "$(container api)" >/dev/null
    expect "the proxy finds the API again" wait_for 60 quietly answers 200 "$ADDRESS" GET /api/health
    in_docker logs "$(container caddy)" >"$(output)" 2>&1
    refuse "the log does not say who asked for what" grep -qE "private|remote_ip" "$(output)"
    refuse "Caddy has no warnings about its settings" grep -q '"warn".*Caddyfile' "$(output)"
}

test_login_limit() {
    echo "== Failed logins of two devices"
    local number forged cookie
    cookie=$(NETWORK=home SERVER=$PI CLIENT=$PHONE log_in "$ADDRESS" alex "$ADMIN_PASSWORD")
    NETWORK=home SERVER=$PI expect "a phone has a session" answers 200 "$ADDRESS" GET /api/session "$cookie"
    # Every login first ends the session that this browser has. This one is the first of the 20.
    expect "a failed login there deletes its cookie" test "$(NETWORK=home SERVER=$PI CLIENT=$PHONE \
        api "$ADDRESS" POST /api/session "$cookie" '{"username": "nobody", "password": "invented but wrong"}')" \
        = '401 __Host-hcr_session=""'
    NETWORK=home SERVER=$PI expect "and ends the session" answers 401 "$ADDRESS" GET /api/session "$cookie"
    for number in {1..19}; do
        forged="{\"X-Forwarded-For\": \"192.168.77.$((number + 100))\", \"Forwarded\": \"for=192.168.77.9\"}"
        refused_login 401 "$PHONE" "nobody$number" "$forged" || failed "attempt $number"
    done
    expect "after 20 failed logins, this device is blocked, whatever it says about its address" \
        refused_login 429 "$PHONE" somebody '{"X-Forwarded-For": "192.168.77.99"}'
    expect "the database has its real address" test \
        "$(query "SELECT DISTINCT host(address) FROM login_attempts")" = "$PHONE"
    NETWORK=home SERVER=$PI CLIENT=$PHONE refuse "it cannot log in with the right password either" \
        quietly log_in "$ADDRESS" alex "$ADMIN_PASSWORD"
    NETWORK=home SERVER=$PI CLIENT=$TABLET expect "another device still can" \
        quietly log_in "$ADDRESS" alex "$ADMIN_PASSWORD"
}

# --- The certificate authority ---

fingerprint() { sudo openssl x509 -in "$(authority)/root.crt" -noout -fingerprint -sha256 | cut -d= -f2; }
in_terminal() { quietly python3 "$REPO/tests/support/terminal.py" "$@"; }
authorities() { find "$AUTHORITIES" -mindepth 1 -maxdepth 1 | wc -l; }
trusted_with() { # trusted_with FILE   whether a phone with this certificate can open the web app
    openssl s_client -connect 127.0.0.1:443 -servername "$ADDRESS" -verify_hostname "$ADDRESS" \
        -CAfile "$1" -verify_return_error </dev/null >/dev/null 2>&1
}
set_name() { sed -i "s/^HCR_HOSTNAME=.*/HCR_HOSTNAME=$1/" "$CHECKOUT/.env"; }

test_certificate() {
    echo "== The certificate"
    local copy=$CHECKOUT/data/certificate/home-control-room.crt file name
    expect "copy the certificate" quietly script certificate
    expect "it says the fingerprint" says "$(fingerprint)"
    expect "it says the name" says "$ADDRESS"
    expect "it is the right one" trusted_with "$copy"
    refuse "the copy has no key" grep -q KEY "$copy"
    expect "the folder is only for the proxy" test \
        "$(sudo stat -c '%a %u %g' "$(authority)")" = "700 10002 10002"
    expect "the key too" test "$(sudo stat -c '%a %u %g' "$(authority)/root.key")" = "600 10002 10002"
    refuse "Git does not see it" grep -q . <(git -C "$CHECKOUT" status --porcelain)
    quietly script backup "$WORK/database.tar.gz"
    refuse "the key is not in a backup of the database" \
        grep -qE "root|\.key|caddy" <(tar --list --file "$WORK/database.tar.gz")

    # What a thief of the key could try. The names are invented.
    sudo cat "$(authority)/root.key" | tee "$WORK/stolen.key" >/dev/null
    for name in "DNS:bank.example" "IP:192.0.2.1" "DNS:$ADDRESS,DNS:bank.example" "DNS:$ADDRESS"; do
        openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -noenc -days 2 -subj "/CN=x" \
            -CA "$copy" -CAkey "$WORK/stolen.key" -addext "subjectAltName=$name" \
            -addext "basicConstraints=critical,CA:FALSE" -keyout /dev/null \
            -out "$WORK/forged.crt" 2>/dev/null
        if [[ $name == "DNS:$ADDRESS" ]]; then
            expect "the same certificate for our name is valid" \
                quietly openssl verify -CAfile "$copy" "$WORK/forged.crt"
        else
            refuse "a stolen key is useless for $name" \
                quietly openssl verify -CAfile "$copy" "$WORK/forged.crt"
            expect "because of the name" grep -q "subtree violation" "$(output)"
        fi
    done
}

test_replace_authority() {
    echo "== Save, replace and restore the certificate authority"
    local first second file=$WORK/authority.pem password="invented words for this file"
    first=$(fingerprint)
    cp "$CHECKOUT/data/certificate/home-control-room.crt" "$WORK/first.crt"
    expect "save it" in_terminal "$password" "$password" -- \
        "$CHECKOUT/deploy/server.sh" backup-authority "$file"
    expect "only the user can read the file" test "$(stat -c %a "$file")" = 600
    expect "the key in it is encrypted" grep -q "BEGIN ENCRYPTED PRIVATE KEY" "$file"
    refuse "there is no other key in it" grep -q "BEGIN .*PRIVATE KEY" \
        <(grep -v ENCRYPTED "$file")
    refuse "an existing file is not replaced" in_terminal -- \
        "$CHECKOUT/deploy/server.sh" backup-authority "$file"

    refuse "a new one needs a confirmation" quietly script replace-authority </dev/null
    echo "}" >>"$CHECKOUT/deploy/caddy/Caddyfile"
    refuse "a replacement that fails" quietly script replace-authority --yes
    git -C "$CHECKOUT" checkout --quiet deploy/caddy/Caddyfile
    expect "goes back to the old one" test "$(fingerprint)" = "$first"
    expect "it says so" says "The version from before runs again"
    expect "and the phones still work" trusted_with "$WORK/first.crt"
    expect "nothing is left behind" test "$(authorities)" = 1

    expect "replace it" quietly script replace-authority --yes
    expect "it says which one to remove" says "Its SHA-256 fingerprint: $first"
    second=$(fingerprint)
    expect "it is another one" test "$second" != "$first"
    refuse "the old certificate is not enough any more" trusted_with "$WORK/first.crt"
    expect "the new one is" trusted_with "$CHECKOUT/data/certificate/home-control-room.crt"

    refuse "a wrong password" in_terminal "invented but wrong" -- \
        "$CHECKOUT/deploy/server.sh" restore-authority "$file"
    expect "changes nothing" test "$(fingerprint)" = "$second"
    refuse "another file" in_terminal -- "$CHECKOUT/deploy/server.sh" restore-authority "$CHECKOUT/README.md"
    expect "restore the first one" in_terminal "$password" -- \
        "$CHECKOUT/deploy/server.sh" restore-authority "$file"
    expect "it is the first one" test "$(fingerprint)" = "$first"
    expect "the phones work again" trusted_with "$WORK/first.crt"
    expect "it says which one to remove" says "Its SHA-256 fingerprint: $second"
    expect "restore it once more" in_terminal "$password" -- \
        "$CHECKOUT/deploy/server.sh" restore-authority "$file"
    refuse "nobody should remove the certificate that is in use" says "Remove the old one"
    expect "there is only one" test "$(authorities)" = 1

    set_name other.example
    refuse "another name needs another certificate" quietly script install
    expect "it says what to do" says "replace-authority"
    expect "nothing was changed" trusted_with "$WORK/first.crt"
    refuse "a backup for the old name" in_terminal -- \
        "$CHECKOUT/deploy/server.sh" restore-authority "$file"
    expect "a new one for the new name" quietly script replace-authority --yes
    ADDRESS=other.example expect "the web app has the new name" answers 200 other.example GET /api/health
    refuse "a wrong name" install_as "Not_a_name.local"
    expect "is explained" says "HCR_HOSTNAME in .env must be a name"
    refuse "an address is not a name" install_as "192.168.77.1"
    set_name other.example
}
install_as() { set_name "$1" && quietly script install; }

# The old authority stays in use until the version with the new one is final.
test_interrupted_replacement() {
    echo "== Interrupted before the new certificate authority is final"
    local first step old=$WORK/old.crt new=$CHECKOUT/data/certificate/home-control-room.crt
    install_interrupter
    first=$(fingerprint)
    quietly script certificate
    cp "$new" "$old"
    for step in "docker stop" "self_test worker" "caddy run" "$COMMIT"; do
        interrupted TERM "$step" replace-authority --yes
        expect "the phones still work" trusted_with "$old"
        expect "nothing is left behind" test "$(authorities)" = 1
        interrupted KILL "$step" replace-authority --yes
        expect "the certificate is still the old one" quietly script certificate
        expect "it says so" says "$first"
        expect "install repairs it" quietly script install
        expect "it says what happened" says "Removed a certificate authority that was never in use"
        expect "the phones work again" trusted_with "$old"
        expect "nothing is left behind" test "$(authorities)" = 1
    done

    echo "== Docker fails, also on the way back"
    refuse "a replacement fails" before "self_test worker" \
        "sudo systemctl stop docker.socket docker.service" replace-authority --yes
    expect "Docker does not run" test -e "$WORK/stopped"
    refuse "really" quietly in_docker ps
    expect "the old authority is still the right one" test "$(fingerprint)" = "$first"
    expect "the containers of the new version still have their files" \
        test "$(find "$CHECKOUT/data/versions" -name mosquitto.conf | wc -l)" = 2
    sudo systemctl start docker.service
    refuse "the web app is closed" trusted_with "$old"
    expect "install repairs it" quietly script install
    expect "the phones work again" trusted_with "$old"
    expect "nothing is left behind" test "$(authorities)" = 1

    echo "== Interrupted after the new certificate authority is final"
    for step in "$OPEN" "network rm"; do
        first=$(fingerprint)
        interrupted KILL "$step" replace-authority --yes
        refuse "there is a new one" test "$(fingerprint)" = "$first"
        expect "both are still there" test "$(authorities)" = 2
        expect "install finishes it" quietly script install
        expect "it says that the devices need another certificate" \
            says "The server has another certificate authority now"
        expect "and which one to remove" says "Its SHA-256 fingerprint: $first"
        expect "only the new one is left" test "$(authorities)" = 1
        refuse "it does not say this again" says_after_install "another certificate authority"
        refuse "the old certificate is not enough" trusted_with "$old"
        quietly script certificate
        expect "the new one is" trusted_with "$new"
    done
}
says_after_install() { quietly script install && says "$1"; }

test_uninstall() {
    echo "== Uninstall"
    local before
    before=$(fingerprint)
    quietly script uninstall
    expect "the authority is still there" test "$(authorities)" = 1
    expect "install again" quietly script install
    expect "the phones do not need a new certificate" test "$(fingerprint)" = "$before"
    quietly script uninstall --delete-data
    expect "the key is gone" sudo test ! -e /var/lib/home-control-room
    refuse "nothing else is left" grep -q "$PROJECT" <(in_docker ps -a && in_docker volume ls && in_docker network ls)
}

echo "== Install"
git clone --quiet "$REPO" "$CHECKOUT"
expect "install the server" quietly script install
expect "it says the address" says "https://$ADDRESS"
expect "other users of the Pi cannot read .env" test "$(stat -c %a "$CHECKOUT/.env")" = 600
ADMIN_PASSWORD="invented admin word"
expect "create a user" in_terminal alex Alex "$ADMIN_PASSWORD" "$ADMIN_PASSWORD" \
    -- "$CHECKOUT/deploy/server.sh" create-admin
create_networks
test_without_firewall
test_proxy
test_login_limit
test_firewall
test_certificate
test_interrupted_replacement
test_replace_authority
test_uninstall
echo "All tests of HTTPS passed in $SECONDS seconds."
