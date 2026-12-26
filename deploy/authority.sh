# shellcheck shell=bash disable=SC2218,SC2024
# SC2218 is a false alarm of version 0.11 for $(functions). SC2024: the user reads the file, not root.
# The certificate authority of this home, for HTTPS. server.sh loads this file.
#
#   root.crt   its certificate, which people install on their phones
#   root.key   its key. Whoever has it can imitate this server for these phones
#   caddy/     what Caddy makes with it: certificates for a few hours or days
#
# The certificate is only valid for our own name. So even a stolen key cannot imitate a bank.

AUTHORITY=/var/lib/home-control-room/caddy
# A folder that is being prepared. After an exchange, it is the one from before.
AUTHORITY_NEW=$AUTHORITY.new
PROXY_UID=10002 # the user of Caddy in the container
AUTHORITY_DAYS=3650

remove_unused_authority() { sudo rm -rf "${AUTHORITY_NEW:?}"; }

prepare_authority_folder() {
    command -v openssl >/dev/null || fail "openssl is missing. Install it with: sudo apt install openssl"
    remove_unused_authority
    sudo install -d -m 0755 "$(dirname "$AUTHORITY")"
    sudo install -d -m 0700 "$AUTHORITY_NEW" # of root, until it is complete
}

finish_authority_folder() {
    sudo chmod 0600 "$AUTHORITY_NEW/root.key" "$AUTHORITY_NEW/root.crt"
    sudo chown -R "$PROXY_UID:$PROXY_UID" "$AUTHORITY_NEW"
}

# make_authority NAME
make_authority() {
    prepare_authority_folder
    # Everything that the authority may not do is listed, because what is not listed is allowed.
    sudo openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -noenc -sha256 \
        -days "$AUTHORITY_DAYS" -config /dev/stdin -keyout "$AUTHORITY_NEW/root.key" \
        -out "$AUTHORITY_NEW/root.crt" 2>/dev/null <<TEXT || fail "openssl could not make the certificate."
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

# have_authority_for NAME   make sure that there is one, and that it is for this name
have_authority_for() {
    local other
    if ! sudo test -e "$AUTHORITY"; then
        make_authority "$1"
        sudo mv --no-target-directory "$AUTHORITY_NEW" "$AUTHORITY"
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
    remove_unused_authority
}

# Both folders change places in one step, so there is always a complete one. This also changes what
# Caddy has made with the old one.
exchange_authority() {
    sudo mv --exchange --no-target-directory "$AUTHORITY_NEW" "$AUTHORITY"
}

# openssl asks for passwords in the terminal. No sudo may run then, because it reads the terminal too.
# So the key is in a variable for this moment. It is never in the arguments of a program.

# write_authority_backup   print the certificate and the encrypted key. openssl asks for a password
write_authority_backup() {
    local key
    sudo cat "$AUTHORITY/root.crt" && key=$(sudo cat "$AUTHORITY/root.key") &&
        openssl pkcs8 -topk8 -in /dev/stdin -v2 aes-256-cbc -v2prf hmacWithSHA256 -iter 600000 \
            <<<"$key"
}

# read_authority_backup FILE NAME   prepare a folder from a backup. openssl asks for the password
read_authority_backup() {
    local name key
    prepare_authority_folder
    openssl x509 -in "$1" 2>/dev/null | sudo tee "$AUTHORITY_NEW/root.crt" >/dev/null ||
        fail "$1 is not a backup of the certificate authority."
    name=$(authority_name "$AUTHORITY_NEW")
    [[ $name == "$2" ]] || fail "this backup is for the name ${name:-?}, but HCR_HOSTNAME in .env is $2."
    certificate_info "$AUTHORITY_NEW" -checkend 86400 >/dev/null || fail "this certificate has expired."
    key=$(openssl pkey -in "$1") || fail "the key in $1 could not be read. Is the password right?"
    sudo tee "$AUTHORITY_NEW/root.key" >/dev/null <<<"$key"
    [[ $(sudo openssl pkey -in "$AUTHORITY_NEW/root.key" -pubout) == \
        "$(certificate_info "$AUTHORITY_NEW" -pubkey)" ]] ||
        fail "the key in $1 does not belong to the certificate."
    finish_authority_folder
}
