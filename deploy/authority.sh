# shellcheck shell=bash disable=SC2218,SC2024
# SC2218 is a false alarm of version 0.11 for $(functions). SC2024: the user reads the file, not root.
# The certificate authority of this home, for HTTPS. server.sh loads this file.
#
# Each one has a folder of its own:
#
#   root.crt   its certificate, which people install on their phones
#   root.key   its key. Whoever has it can imitate this server for these phones
#   caddy/     what Caddy makes with it: certificates for a few hours or days
#   used       exists if a version with it was installed, so phones can know it
#
# The certificate is only valid for our own name. So even a stolen key cannot imitate a bank.
#
# Each installed version says which one is its own (HCR_AUTHORITY in its .env). So another authority
# becomes final together with a version, in the step that changes the link data/installed. Until then
# the old one stays where it is, and after an error or interruption there is nothing to bring back.

AUTHORITIES=/var/lib/home-control-room/authorities
AUTHORITY= # the one of the version that is being installed
PROXY_UID=10002 # the user of Caddy in the container
AUTHORITY_DAYS=3650

# Print the folder of the authority that phones can know, or nothing.
current_authority() {
    local folder=
    if is_installed; then folder=$(sed -n 's/^HCR_AUTHORITY=//p' "$INSTALLED/.env"); fi
    # After an uninstall, or if the installed version is from before HTTPS.
    if [[ -z $folder && -d $AUTHORITIES ]]; then
        folder=$(sudo find "$AUTHORITIES" -mindepth 2 -maxdepth 2 -name used -printf '%h' -quit)
    fi
    echo "$folder"
}

# Delete all others. Only the installed version decides which one stays. Without it, nothing is deleted.
remove_other_authorities() {
    local current folder old
    current=$(current_authority)
    [[ -n $current ]] && sudo test -e "$current/root.key" || return 0
    sudo touch "$current/used"
    for folder in "$AUTHORITIES"/*/; do
        folder=${folder%/}
        if [[ $folder == "$current" ]]; then continue; fi
        # Before it is deleted. So after an interruption, the next command says it again.
        if ! sudo test -e "$folder/used"; then
            echo "Removed a certificate authority that was never in use"
        else
            old=$(authority_fingerprint "$folder" 2>/dev/null) || old=unknown
            if [[ $old != "$(authority_fingerprint "$current")" ]]; then
                echo "The server has another certificate authority now. Your devices need its certificate:"
                echo "deploy/server.sh certificate"
                echo "Remove the old one from all devices. Its SHA-256 fingerprint: $old"
            fi
        fi
        sudo rm -rf "${folder:?}"
    done
}

prepare_authority_folder() {
    command -v openssl >/dev/null || fail "openssl is missing. Install it with: sudo apt install openssl"
    sudo install -d -m 0755 "$(dirname "$AUTHORITIES")" "$AUTHORITIES"
    AUTHORITY=$(sudo mktemp -d "$AUTHORITIES/$(date +%Y%m%d-%H%M%S)-XXXXXX") # only for root
}

finish_authority_folder() {
    sudo chmod 0600 "$AUTHORITY/root.key" "$AUTHORITY/root.crt"
    sudo chown -R "$PROXY_UID:$PROXY_UID" "$AUTHORITY"
}

# make_authority NAME
make_authority() {
    prepare_authority_folder
    # Everything that the authority may not do is listed, because what is not listed is allowed.
    sudo openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -noenc -sha256 \
        -days "$AUTHORITY_DAYS" -config /dev/stdin -keyout "$AUTHORITY/root.key" \
        -out "$AUTHORITY/root.crt" 2>/dev/null <<TEXT || fail "openssl could not make the certificate."
[req]
prompt = no
distinguished_name = name
x509_extensions = authority
[name]
CN = Home Control Room Local CA
[authority]
basicConstraints = critical, CA:TRUE, pathlen:1
keyUsage = critical, keyCertSign, cRLSign
subjectKeyIdentifier = hash
nameConstraints = critical, permitted;DNS:$1, permitted;email:$1, excluded;IP:0.0.0.0/0.0.0.0, excluded;IP:0:0:0:0:0:0:0:0/0:0:0:0:0:0:0:0
TEXT
    finish_authority_folder
}

# certificate_info FOLDER OPTION...   what openssl says about the certificate
certificate_info() { sudo cat "$1/root.crt" | openssl x509 -noout "${@:2}"; }
authority_name() { certificate_info "$1" -ext nameConstraints | sed -n 's/^ *DNS://p'; }
authority_fingerprint() { certificate_info "$1" -fingerprint -sha256 | sed 's/^.*=//'; }

# choose_authority NAME   use the current one, which must be for this name, or make the first one
choose_authority() {
    local other
    AUTHORITY=$(current_authority)
    if [[ -z $AUTHORITY ]]; then
        make_authority "$1"
        echo "Created the certificate authority of this home"
        return
    fi
    if ! { sudo test -f "$AUTHORITY/root.crt" && sudo test -f "$AUTHORITY/root.key"; }; then
        fail "the certificate authority in $AUTHORITY is not complete. Use restore-authority or" \
            "replace-authority."
    fi
    other=$(authority_name "$AUTHORITY")
    [[ $other == "$1" ]] || fail "the certificate is for the name $other, not for $1. Change" \
        "HCR_HOSTNAME in .env back, or run: deploy/server.sh replace-authority"
}

# openssl asks for passwords in the terminal. No sudo may run then, because it reads the terminal too.
# So the key is in a variable for this moment. It is never in the arguments of a program.

# write_authority_backup FOLDER   print the certificate and the encrypted key. openssl asks for a password
write_authority_backup() {
    local key
    sudo cat "$1/root.crt" && key=$(sudo cat "$1/root.key") &&
        openssl pkcs8 -topk8 -in /dev/stdin -v2 aes-256-cbc -v2prf hmacWithSHA256 -iter 600000 \
            <<<"$key"
}

# read_authority_backup FILE NAME   prepare a folder from a backup. openssl asks for the password
read_authority_backup() {
    local name key
    prepare_authority_folder
    openssl x509 -in "$1" 2>/dev/null | sudo tee "$AUTHORITY/root.crt" >/dev/null ||
        fail "$1 is not a backup of the certificate authority."
    name=$(authority_name "$AUTHORITY")
    [[ $name == "$2" ]] || fail "this backup is for the name ${name:-?}, but HCR_HOSTNAME in .env is $2."
    certificate_info "$AUTHORITY" -checkend 86400 >/dev/null || fail "this certificate has expired."
    key=$(openssl pkey -in "$1") || fail "the key in $1 could not be read. Is the password right?"
    sudo tee "$AUTHORITY/root.key" >/dev/null <<<"$key"
    [[ $(sudo openssl pkey -in "$AUTHORITY/root.key" -pubout) == \
        "$(certificate_info "$AUTHORITY" -pubkey)" ]] ||
        fail "the key in $1 does not belong to the certificate."
    finish_authority_folder
}
