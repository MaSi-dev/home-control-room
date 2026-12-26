# shellcheck shell=bash disable=SC2218,SC2024
# SC2218 is a false alarm of version 0.11 for $(functions). SC2024: the user reads the file, not root.
# The certificate authority of this home, for HTTPS. server.sh loads this file.
#
# Each one has a folder of its own:
#
#   root.crt   its certificate, which people install on their phones
#   root.key   its key. Whoever has it can imitate this server for these phones
#   used       phones can only know an authority with this file. It is written just before the first
#              version with it becomes final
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

not_certain() {
    fail "it is not certain which certificate authority your devices know, so this command stops and" \
        "deletes none: $*"
}

# Print the folder of the authority that phones can know, or nothing if there is none. If this is not
# certain, it fails: an error must never look like "there is none".
current_authority() {
    local folder status=0
    if [[ -e $INSTALLED || -L $INSTALLED ]]; then
        folder=$(sed -n 's/^HCR_AUTHORITY=//p' "$INSTALLED/.env" | tail -n 1) ||
            not_certain "$INSTALLED/.env cannot be read. Make it readable again. If it is lost, delete" \
                "the link $INSTALLED and run: deploy/server.sh install"
        if [[ -n $folder ]]; then
            echo "$folder"
            return 0 # with the number, see clean_up
        fi
        # grep says 1 if there is no such line. Then this version is from before HTTPS.
        grep -q HCR_AUTHORITY "$INSTALLED/compose.yaml" || status=$?
        [[ $status == 1 ]] || not_certain "$INSTALLED/.env does not name it."
    fi
    # Creating the folder shows the difference between "it does not exist" and an error.
    { sudo install -d -m 0755 "$(dirname "$AUTHORITIES")" "$AUTHORITIES" &&
        folder=$(sudo find "$AUTHORITIES" -mindepth 2 -maxdepth 2 -name used -printf '%h\n'); } ||
        not_certain "$AUTHORITIES cannot be read."
    [[ $folder != *$'\n'* ]] ||
        not_certain "there are several in $AUTHORITIES, and no installed version names one. Use" \
            "restore-authority or replace-authority."
    echo "$folder"
}

# Before the authority of an installed version is replaced. Without one, replacing it is the way out.
require_certainty() {
    if [[ -e $INSTALLED || -L $INSTALLED ]]; then current_authority >/dev/null; fi
}

# Delete all others, if it is certain which one is right and that no container uses them.
remove_other_authorities() {
    local current folder mounted old
    current=$(current_authority) || return 1
    if [[ -z $current ]] || ! sudo test -f "$current/root.key"; then return 0; fi
    mounted=$(mounted_paths) || return 1
    for folder in "$AUTHORITIES"/*/; do
        folder=${folder%/}
        if [[ $folder == "$current" || $mounted == *"$folder"* ]]; then continue; fi
        # Before it is deleted. So after an interruption, the next command says it again.
        if sudo test -e "$folder/used"; then
            old=$(authority_fingerprint "$folder" 2>/dev/null) || old=unknown
            if [[ $old != "$(authority_fingerprint "$current")" ]]; then
                echo "Deleting a certificate authority from before. The right one for all devices:"
                echo "deploy/server.sh certificate"
                echo "If a device has the old one, remove it there. Its SHA-256 fingerprint: $old"
            fi
        else
            echo "Deleting a certificate authority that was never in use"
        fi
        sudo rm -rf "${folder:?}"
    done
}

prepare_authority_folder() {
    command -v openssl >/dev/null || fail "openssl is missing. Install it with: sudo apt install openssl"
    sudo install -d -m 0755 "$(dirname "$AUTHORITIES")" "$AUTHORITIES"
    AUTHORITY=$(sudo mktemp -d "$AUTHORITIES/$(date +%Y%m%d-%H%M%S)-XXXXXX") # only for root
}

# An error while writing does not always stop openssl, so this looks at the result.
finish_authority_folder() {
    local key
    key=$(sudo cat "$AUTHORITY/root.key" | openssl pkey -pubout) &&
        [[ -n $key && $key == "$(certificate_info "$AUTHORITY" -pubkey)" ]] ||
        fail "the key and the certificate in $AUTHORITY do not belong together."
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
    AUTHORITY=$(current_authority) || exit 1
    if [[ -z $AUTHORITY ]]; then
        make_authority "$1"
        echo "Created the certificate authority of this home"
        return
    fi
    if ! { sudo test -f "$AUTHORITY/root.crt" && sudo test -f "$AUTHORITY/root.key"; }; then
        fail "the certificate authority in $AUTHORITY is not complete. Use restore-authority or" \
            "replace-authority."
    fi
    other=$(authority_name "$AUTHORITY") || fail "the certificate in $AUTHORITY cannot be read."
    [[ $other == "$1" ]] || fail "the certificate is for the name $other, not for $1. Change" \
        "HCR_HOSTNAME in .env back, or run: deploy/server.sh replace-authority"
}

# In a backup, the key is encrypted with a password. Neither of them is ever in a file without
# encryption or in the arguments of a program: they are in variables, and pass through pipes.

# write_authority_backup FOLDER FILE PASSWORD   and read the file again
write_authority_backup() {
    local certificate key encrypted
    certificate=$(sudo cat "$1/root.crt") && key=$(sudo cat "$1/root.key") &&
        encrypted=$(openssl pkcs8 -topk8 -in /dev/stdin -v2 aes-256-cbc -v2prf hmacWithSHA256 \
            -iter 600000 -passout fd:4 <<<"$key" 4< <(printf '%s\n' "$3")) || return 1
    # openssl does not notice a full disk, so it must not write the file itself.
    printf '%s\n' "$certificate" "$encrypted" | cat >"$2" && sync "$2" || return 1
    [[ -n $certificate && $(openssl x509 -in "$2") == "$(openssl x509 <<<"$certificate")" ]] || return 1
    [[ -n $key && $(openssl pkey -in "$2" -passin fd:4 4< <(printf '%s\n' "$3")) == "$key" ]]
}

# read_authority_backup FILE NAME   prepare a folder from a backup. openssl asks for the password in the
# terminal. No sudo may run then, because it reads the terminal too.
read_authority_backup() {
    local name key
    prepare_authority_folder
    openssl x509 -in "$1" 2>/dev/null | sudo tee "$AUTHORITY/root.crt" >/dev/null ||
        fail "$1 is not a backup of the certificate authority."
    name=$(authority_name "$AUTHORITY") || fail "the certificate in $1 cannot be read."
    [[ $name == "$2" ]] || fail "this backup is for the name ${name:-?}, but HCR_HOSTNAME in .env is $2."
    certificate_info "$AUTHORITY" -checkend 86400 >/dev/null || fail "this certificate has expired."
    key=$(openssl pkey -in "$1") || fail "the key in $1 could not be read. Is the password right?"
    sudo tee "$AUTHORITY/root.key" >/dev/null <<<"$key"
    finish_authority_folder
}
