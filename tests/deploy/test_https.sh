#!/bin/bash
# Tests who can reach the server in the home network, HTTPS and the certificate authority. Like
# test_server.sh, it needs a throwaway Debian 13 system and must NEVER run on the real Pi: it changes
# the firewall.
#
# Usage: test_https.sh network|authority. The parts need separate systems, so that they can run at the
# same time.
#
# Two network namespaces play other computers: "home" with two addresses in the home network, and
# "internet" with a public address. Both know the way to the containers, like a neighbour who tries it.

set -euo pipefail

# shellcheck source=tests/deploy/helpers.sh
source "$(dirname "${BASH_SOURCE[0]}")/helpers.sh"
PART=${1:?network or authority}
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
    sudo ufw allow 22/tcp # as somebody could have done it before
    expect "the commands work" quietly bash -euc "$commands"
    expect "an old rule still lets everyone in" test "$(sudo ufw status numbered | grep -c Anywhere)" = 2
    expect "also from the internet" is_open internet "$PUBLIC:22"
    # The command from the README, with this rule.
    expect "it can be deleted" quietly bash -euc \
        "$(grep -E '^ *sudo ufw delete allow OpenSSH$' "$REPO/README.md" | sed "s|OpenSSH|22/tcp|")"
    refuse "together with the one for IPv6" grep -qE "Anywhere|v6" <(sudo ufw status numbered)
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
home_login() { # home_login CLIENT USERNAME PASSWORD [COOKIES]   prints the new cookies
    NETWORK=home SERVER=$PI CLIENT=$1 log_in "$ADDRESS" "${@:2}"
}
refused_login() { # refused_login STATUS CLIENT USERNAME [HEADERS] [COOKIES]
    local answer
    answer=$(NETWORK=home SERVER=$PI CLIENT=$2 HEADERS=${4:-} api "$ADDRESS" POST /api/session "${5:-}" \
        "{\"username\": \"$3\", \"password\": \"invented but wrong\"}")
    [[ $answer == "$1 "* ]] || { echo "${answer%% *} instead of $1" >&2 && return 1; }
}
forged() { # forged ADDRESS   headers that say that a request is from there
    echo "{\"X-Forwarded-For\": \"$1\", \"X-Real-IP\": \"$1\", \"Forwarded\": \"for=$1\"}"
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

five_tries() { # five_tries ADDRESS
    local number
    for number in {1..5}; do refused_login 401 "$1" alex || failed "attempt $number from $1"; done
}

test_login_limit() {
    echo "== Failed logins of several devices"
    local number cookies phone tablet tablet_session address
    cookies=$(home_login "$PHONE" alex "$ADMIN_PASSWORD")
    phone=${cookies#*; } # after a logout, only this one is left
    expect "after a login, the browser has a cookie for later" test "${phone%%=*}" = __Host-hcr_device
    NETWORK=home SERVER=$PI expect "a phone has a session" answers 200 "$ADDRESS" GET /api/session "$cookies"
    # Every login first ends the session that this browser has. This one is the first of the 20.
    expect "a failed login there deletes its cookie" test "$(NETWORK=home SERVER=$PI CLIENT=$PHONE \
        api "$ADDRESS" POST /api/session "$cookies" '{"username": "nobody", "password": "invented but wrong"}')" \
        = '401 __Host-hcr_session=""'
    NETWORK=home SERVER=$PI expect "and ends the session" answers 401 "$ADDRESS" GET /api/session "$cookies"
    cookies=$(home_login "$TABLET" alex "$ADMIN_PASSWORD")
    tablet_session=${cookies%%; *} tablet=${cookies#*; }

    for number in {1..19}; do
        refused_login 401 "$PHONE" "nobody$number" "$(forged "192.168.77.$((number + 100))")" ||
            failed "attempt $number"
    done
    expect "after 20 failed logins, this address is blocked, whatever it says about itself" \
        refused_login 429 "$PHONE" somebody "$(forged 192.168.77.99)"
    expect "the database has its real address" test \
        "$(query "SELECT DISTINCT host(address) FROM login_attempts")" = "$PHONE"
    refuse "a new browser there cannot log in with the right password either" \
        quietly home_login "$PHONE" alex "$ADMIN_PASSWORD"
    refuse "nor with an invented cookie" \
        quietly home_login "$PHONE" alex "$ADMIN_PASSWORD" "__Host-hcr_device=invented"
    expect "the browser that is known there still can" \
        quietly home_login "$PHONE" alex "$ADMIN_PASSWORD" "$phone"

    for number in {1..10}; do
        refused_login 401 "$PHONE" alex "$(forged "192.168.77.$((number + 100))")" "$phone" ||
            failed "attempt $number of the known browser"
    done
    expect "the known browser has 10 tries of its own" \
        refused_login 429 "$PHONE" alex "$(forged 192.168.77.99)" "$phone"
    expect "also from another address" refused_login 429 "$TABLET" alex "" "$phone"

    # 5 for each address, so the 10th address is the last one that has 5 tries.
    sudo ip netns exec home bash -c \
        'for number in {10..20}; do ip address add "192.168.77.$number/24" dev eth0; done'
    five_tries 192.168.77.10
    expect "an address has 5 tries for one user" \
        refused_login 429 192.168.77.10 alex "$(forged 192.168.77.99)"
    expect "and others for another user" refused_login 401 192.168.77.10 somebody
    for address in 192.168.77.{11..19}; do five_tries "$address"; done
    refuse "after 50 from all addresses, no new browser can log in as this user" \
        quietly home_login 192.168.77.20 alex "$ADMIN_PASSWORD"
    expect "a new address can still try another user" refused_login 401 192.168.77.20 somebody
    expect "another known browser can still log in as this user" \
        quietly home_login "$TABLET" alex "$ADMIN_PASSWORD" "$tablet"
    NETWORK=home SERVER=$PI expect "and its session was never affected" \
        answers 200 "$ADDRESS" GET /api/session "$tablet_session"
}

# Many large uploads at once. Without a limit in the proxy, they need more than its 128 MB of memory.
test_uploads() {
    echo "== 60 uploads of 20 MB at the same moment"
    local proxy started version number answers
    proxy=$(container caddy)
    started=$(in_docker inspect -f '{{.State.StartedAt}} {{.RestartCount}}' "$proxy")
    truncate -s 20M "$WORK/upload"
    head -c 66000 /dev/zero >"$WORK/small"
    for version in --http1.1 --http2; do
        answers=$(for number in {1..60}; do upload "$version" "$WORK/upload" & done; wait)
        expect "the proxy refuses all of them ($version)" test "$(sort -u <<<"$answers")" = 413
        expect "the API still answers for a little too much" test "$(upload "$version" "$WORK/small")" = 400
    done
    echo "The proxy needed at most $(($(in_docker exec "$proxy" cat /sys/fs/cgroup/memory.peak) >> 20)) MB."
    expect "Linux did not end the proxy" test "$started" = \
        "$(in_docker inspect -f '{{.State.StartedAt}} {{.RestartCount}}' "$proxy")"
    NETWORK=home SERVER=$PI expect "a phone reaches the web app" answers 200 "$ADDRESS" GET /
}
upload() { # upload VERSION FILE   prints the status of the answer
    sudo ip netns exec home curl --silent --output /dev/null --write-out '%{http_code}\n' --max-time 30 \
        "$1" --cacert "$WORK/authority.crt" --resolve "$ADDRESS:443:$PI" \
        --header "Origin: https://$ADDRESS" --data-binary "@$2" "https://$ADDRESS/api/session" || true
}

# --- The certificate authority ---

fingerprint() { sudo openssl x509 -in "$(authority)/root.crt" -noout -fingerprint -sha256 | cut -d= -f2; }
in_terminal() { quietly python3 "$REPO/tests/support/terminal.py" "$@"; }
authorities() { find "$AUTHORITIES" -mindepth 1 -maxdepth 1 | wc -l; }
# The files in the memory of the running proxy.
derived() { in_docker exec "$(container caddy)" find /data -name "$1"; }
trusted_with() { # trusted_with FILE   whether a phone with this certificate can open the web app
    openssl s_client -connect 127.0.0.1:443 -servername "$ADDRESS" -verify_hostname "$ADDRESS" \
        -CAfile "$1" -verify_return_error </dev/null >/dev/null 2>&1
}
set_name() { sed -i "s/^HCR_HOSTNAME=.*/HCR_HOSTNAME=$1/" "$CHECKOUT/.env"; }

test_broken_derived_files() {
    echo "== A power failure while the proxy writes its own certificates"
    local file key
    quietly script certificate
    key=$(derived intermediate.key)
    # Without a certificate for the server, as at the first start. An existing one would hide the problem.
    openssl ecparam -name prime256v1 -genkey -noout |
        in_docker exec -i "$(container caddy)" sh -c "cat >'$key' && rm -r /data/caddy/certificates"
    restart_after_power_failure
    expect "it starts with a key that did not fit" wait_for 60 healthy caddy
    for file in intermediate.key intermediate.crt; do
        in_docker exec "$(container caddy)" rm "$(derived "$file")"
        restart_after_power_failure
        expect "it starts after $file was missing" wait_for 60 healthy caddy
    done
    expect "the phones notice nothing" \
        trusted_with "$CHECKOUT/data/certificate/home-control-room.crt"
    refuse "the proxy cannot change the certificate authority" \
        in_docker exec "$(container caddy)" touch /authority/file
}
restart_after_power_failure() {
    in_docker kill "$(container caddy)" >/dev/null
    in_docker start "$(container caddy)" >/dev/null
}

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
    refuse "two different passwords" in_terminal "$password" "$password!" -- \
        "$CHECKOUT/deploy/server.sh" backup-authority "$WORK/other.pem"
    refuse "a short password" in_terminal short short -- \
        "$CHECKOUT/deploy/server.sh" backup-authority "$WORK/other.pem"
    refuse "without a space for the whole file" in_terminal "$password" "$password" -- \
        bash -c 'ulimit -f 1; exec "$@"' bash \
        "$CHECKOUT/deploy/server.sh" backup-authority "$WORK/other.pem"
    sudo install -d "$WORK/full"
    sudo mount -t tmpfs -o size=4k,mode=0777 full "$WORK/full"
    head -c 4096 /dev/zero >"$WORK/full/file"
    refuse "on a full disk" in_terminal "$password" "$password" -- \
        "$CHECKOUT/deploy/server.sh" backup-authority "$WORK/full/other.pem"
    refuse "it does not say that it is saved" says "Saved"
    refuse "it leaves nothing behind" compgen -G "$WORK/full/other.pem*"
    refuse "nowhere" compgen -G "$WORK/other.pem*"
    sudo umount "$WORK/full"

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
    refuse "nobody should remove the certificate that is in use" says "remove it there"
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
        expect "it says what happened" says "Deleting a certificate authority"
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
            says "The right one for all devices"
        expect "and which one to remove" says "Its SHA-256 fingerprint: $first"
        expect "only the new one is left" test "$(authorities)" = 1
        refuse "it does not say this again" says_after_install "Deleting a certificate authority"
        refuse "the old certificate is not enough" trusted_with "$old"
        quietly script certificate
        expect "the new one is" trusted_with "$new"
    done
}

# An error must never look like "there is no authority", or the script deletes the right one.
test_uncertain_authority() {
    echo "== It is not certain which certificate authority is the right one"
    local installed second
    interrupted KILL "network rm" replace-authority --yes
    installed=$(authority)
    second=$(find "$AUTHORITIES" -mindepth 1 -maxdepth 1 ! -path "$installed")
    both_are_there() { [[ -d $installed && -d $second ]]; }

    chmod 000 "$CHECKOUT/data/installed/.env"
    refuse "settings that cannot be read" quietly script install
    expect "nothing was deleted" both_are_there
    expect "it says why" says "it is not certain which certificate authority"
    refuse "also for a new authority" quietly script replace-authority --yes
    refuse "also for the certificate" quietly script certificate
    expect "nothing was deleted" both_are_there
    chmod 600 "$CHECKOUT/data/installed/.env"
    cp "$CHECKOUT/data/installed/.env" "$WORK/settings-of-installed"
    sed -i "/^HCR_AUTHORITY=/d" "$CHECKOUT/data/installed/.env"
    refuse "settings without the authority" quietly script install
    expect "nothing was deleted" both_are_there
    cp "$WORK/settings-of-installed" "$CHECKOUT/data/installed/.env"
    mv "$CHECKOUT/data/installed" "$WORK/link"
    refuse "two that were used, and no installed version" quietly script install
    expect "it says why" says "there are several"
    ln -s versions/missing "$CHECKOUT/data/installed"
    refuse "a version that is gone" quietly script install
    expect "nothing was deleted" both_are_there
    mv --no-target-directory "$WORK/link" "$CHECKOUT/data/installed"

    in_docker create --name other --label "com.docker.compose.project=$PROJECT" \
        --volume "$second:/x" "$(in_docker inspect -f '{{.Config.Image}}' "$(container api)")" >/dev/null
    expect "install finishes the replacement" quietly script install
    expect "but it keeps a folder that a container uses" both_are_there
    in_docker rm other >/dev/null
    expect "until the container is gone" quietly script install
    refuse "then it is deleted" test -e "$second"
    expect "the installed one stays" test "$(authority) $(authorities)" = "$installed 1"
}
says_after_install() { quietly script install && says "$1"; }

test_uninstall() {
    echo "== Uninstall"
    local before
    before=$(fingerprint)
    quietly script uninstall
    expect "the authority is still there" test "$(authorities)" = 1
    # shellcheck disable=SC2016 # the variables are those of the new program
    printf '#!/bin/bash\n[[ $1 != find ]] || exit 1\nexec /usr/bin/sudo "$@"\n' >"$WORK/bin/sudo"
    chmod +x "$WORK/bin/sudo"
    refuse "an error while looking for it" quietly env PATH="$WORK/bin:$PATH" \
        "$CHECKOUT/deploy/server.sh" install
    rm "$WORK/bin/sudo"
    expect "does not look like there is none" test "$(authorities)" = 1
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
if [[ $PART == network ]]; then
    ADMIN_PASSWORD="invented admin word"
    expect "create a user" in_terminal alex Alex "$ADMIN_PASSWORD" "$ADMIN_PASSWORD" \
        -- "$CHECKOUT/deploy/server.sh" create-admin
    create_networks
    test_without_firewall
    test_proxy
    test_login_limit
    test_uploads
    test_firewall
else
    install_interrupter
    test_certificate
    test_broken_derived_files
    test_uncertain_authority
    test_interrupted_replacement
    test_replace_authority
    test_uninstall
fi
echo "All tests of the part $PART passed in $SECONDS seconds."
