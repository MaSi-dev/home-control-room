# shellcheck shell=bash
# The collector for a Bosch Smart Home Controller. server.sh loads this file.
#
# Its container only exists after a person has paired it with the controller. Until then, and after
# `unpair-bosch`, nothing here does anything.
#
#   /etc/home-control-room/bosch/   key, address and rooms; only the user of the container may read it
#   data/bosch-paired               exists while the collector belongs to the server

BOSCH_FOLDER=$CONFIG_DIR/bosch
BOSCH_USER=10003 # the same as in compose.yaml
BOSCH_PAIRED=$ROOT/data/bosch-paired

# The demo has an invented controller, and nothing to do with the real one.
bosch_is_paired() { [[ -e $BOSCH_PAIRED && $PROJECT != hcr-demo ]]; }

# Whether the collector can use the saved files. This does not contact the controller.
bosch_files_work() {
    compose run --rm -T --no-deps bosch python -m home_control_room.collectors.bosch --check
}

# Before an update changes something.
check_bosch() {
    if bosch_is_paired && ! bosch_files_work; then
        fail "the pairing with the Bosch controller does not work, see above. Nothing was changed." \
            "Run deploy/server.sh pair-bosch again, or unpair-bosch."
    fi
}

start_bosch() {
    if bosch_is_paired; then start_services "$@" bosch; fi
}

stop_bosch() {
    compose rm --stop --force bosch >/dev/null 2>&1 || true
    "${DOCKER[@]}" network rm "${PROJECT}_bosch" >/dev/null 2>&1 || true
    rm -f "${BOSCH_PAIRED:?}"
}

# The program in the container asks the questions. The password never passes through this script.
pair_bosch() {
    local rooms result=0
    require_installation
    [[ -d $INSTALLED ]] || fail "the server does not run. Run first: deploy/server.sh install"
    [[ -t 3 ]] || fail "run this in a terminal, because it asks for a password."
    only_one_at_a_time
    find_docker
    use_installed
    [[ $'\n'$(compose --profile bosch config --services)$'\n' == *$'\n'bosch$'\n'* ]] ||
        fail "the running server is too old for this. Run first: deploy/server.sh install"
    start_services db
    rooms=$(query --tuples-only --no-align --command="
        SELECT coalesce(json_agg(name ORDER BY name), '[]') FROM hcr.rooms") ||
        fail "the database does not answer."
    if ! sudo test -e "$BOSCH_FOLDER"; then
        sudo install -d -m 0700 -o "$BOSCH_USER" -g "$BOSCH_USER" "$BOSCH_FOLDER"
    fi
    # Only this container may write in the folder.
    compose run --rm --no-deps --volume "$BOSCH_FOLDER:/run/bosch" --env HCR_ROOMS="$rooms" \
        bosch python -m home_control_room.collectors.bosch --pair <&3 || result=$?
    # Somebody who stops in the middle can still have a pairing that works, the old or the new one.
    if bosch_files_work 2>/dev/null; then
        touch "$BOSCH_PAIRED"
        start_bosch --force-recreate
    else
        stop_bosch
        sudo rmdir "$BOSCH_FOLDER" 2>/dev/null || true # stays if there is something in it
        ((result != 0)) || result=1
    fi
    if ((result != 0)); then
        if bosch_is_paired; then fail "not finished. The collector runs with what was saved last."; fi
        fail "the pairing is not finished."
    fi
    echo "The collector is running. The first values are in the web app in about a minute."
}

# Also possible after `uninstall`, which keeps the pairing.
unpair_bosch() {
    [[ $(uname) == Linux ]] || fail "this works only on Linux."
    only_one_at_a_time
    find_docker
    use_installed
    if ! remove_bosch; then echo "There is no pairing with a Bosch controller."; fi
}

# Return whether there was something to remove.
remove_bosch() {
    local name
    stop_bosch
    if ! sudo test -e "$BOSCH_FOLDER"; then return 1; fi
    name=$(sudo find "$BOSCH_FOLDER" -name 'oss_*.crt' -printf '%f\n' | sed 's/\.crt$//')
    sudo rm -rf "${BOSCH_FOLDER:?}"
    echo "The collector for the Bosch controller and its key are removed."
    if [[ -n $name ]]; then
        echo "The controller still knows this client. Remove it in the Bosch app too, under"
        echo "Management > Mobile devices: $name"
    fi
}
