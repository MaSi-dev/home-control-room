# shellcheck shell=bash
# The collectors that need a pairing with a device in the home network. server.sh loads this file.
#
# The container of such a collector only exists after a person has paired it. Until then, and after
# `unpair-NAME`, nothing here does anything. NAME is `bosch` or `ikea`, also in compose.yaml.
#
# The server works without them. So a fault here never stops an update or the way back: the
# containers are not touched before the new version is final, and then a problem is only reported.
#
#   /etc/home-control-room/NAME/   key, address and rooms; only the user of the container may read it
#   data/NAME-paired               exists while the collector belongs to the server

PAIRED_COLLECTORS=(bosch ikea)

device_of() {
    case $1 in
    bosch) echo "Bosch controller" ;;
    ikea) echo "IKEA gateway" ;;
    esac
}
module_of() {
    case $1 in
    bosch) echo home_control_room.collectors.bosch ;;
    ikea) echo home_control_room.collectors.tradfri ;;
    esac
}
user_of() { # the same as in compose.yaml
    case $1 in
    bosch) echo 10003 ;;
    ikea) echo 10004 ;;
    esac
}

# The demo has invented devices, and nothing to do with the real ones.
is_paired() { [[ -e $ROOT/data/$1-paired && $PROJECT != hcr-demo ]]; }

# Whether the collector can use the saved files. This does not contact the device.
paired_files_work() {
    compose run --rm -T --no-deps "$1" python -m "$(module_of "$1")" --check
}

# start_paired_collector NAME [OPTION...]   return whether it runs
start_paired_collector() {
    local name=$1
    shift
    if compose up --detach --wait --wait-timeout 60 --no-deps "$@" "$name"; then return; fi
    echo "Last messages of the collector for the $(device_of "$name"):"
    compose logs --tail 5 "$name" || true
    return 1
} >&2

# Replace the containers by those of the new version.
update_paired_collectors() {
    local name
    for name in "${PAIRED_COLLECTORS[@]}"; do
        # shellcheck disable=SC2218 # a false alarm of version 0.11
        if ! is_paired "$name" || start_paired_collector "$name"; then continue; fi
        echo "The server works, but the collector for the $(device_of "$name") does not, see above. If this"
        echo "does not end by itself, run deploy/server.sh pair-$name again, or unpair-$name."
    done
} >&2

# Without the files of any version, because this must also work after `uninstall`.
stop_paired_collector() {
    local containers
    containers=$("${DOCKER[@]}" ps --all --quiet --filter "label=com.docker.compose.service=$1" \
        --filter "label=com.docker.compose.project=$PROJECT") || fail "Docker does not answer."
    if [[ -n $containers ]]; then
        # shellcheck disable=SC2086 # one word for each container
        { "${DOCKER[@]}" stop $containers && "${DOCKER[@]}" rm --force $containers; } >/dev/null ||
            fail "the collector for the $(device_of "$1") cannot be stopped."
    fi
    "${DOCKER[@]}" network rm "${PROJECT}_$1" >/dev/null 2>&1 || true
    rm -f "${ROOT:?}/data/${1:?}-paired"
}

# The program in the container asks the questions. What is secret never passes through this script.
pair_collector() {
    local name=$1 folder=$CONFIG_DIR/$1 rooms result=0
    require_installation
    [[ -t 3 ]] || fail "run this in a terminal, because it asks for something secret."
    only_one_at_a_time
    find_docker
    require_settled
    use_installed
    [[ $'\n'$(compose --profile "$name" config --services)$'\n' == *$'\n'"$name"$'\n'* ]] ||
        fail "the running server is too old for this. Run first: deploy/server.sh install"
    start_services db
    rooms=$(query --tuples-only --no-align --command="
        SELECT coalesce(json_agg(name ORDER BY name), '[]') FROM hcr.rooms") ||
        fail "the database does not answer."
    if ! sudo test -e "$folder"; then
        # shellcheck disable=SC2218 # a false alarm of version 0.11
        sudo install -d -m 0700 -o "$(user_of "$name")" -g "$(user_of "$name")" "$folder"
    fi
    # Only this container may write in the folder.
    compose run --rm --no-deps --volume "$folder:/run/$name" --env HCR_ROOMS="$rooms" \
        "$name" python -m "$(module_of "$name")" --pair <&3 || result=$?
    # Somebody who stops in the middle can still have a pairing that works, the old or the new one.
    if paired_files_work "$name" 2>/dev/null; then
        touch "$ROOT/data/$name-paired"
        start_paired_collector "$name" --force-recreate ||
            fail "the pairing is saved, but the collector does not run, see above."
    else
        stop_paired_collector "$name"
        sudo rmdir "$folder" 2>/dev/null || true # stays if there is something in it
        ((result != 0)) || result=1
    fi
    if ((result != 0)); then
        if is_paired "$name"; then
            fail "not finished. The collector runs with what was saved last."
        fi
        fail "the pairing is not finished."
    fi
    echo "The collector is running. The first values are in the web app in about a minute."
}

# Also possible after `uninstall`, which keeps the pairing.
unpair_collector() {
    [[ $(uname) == Linux ]] || fail "this works only on Linux."
    only_one_at_a_time
    find_docker
    if ! remove_paired_collector "$1"; then echo "There is no pairing with the $(device_of "$1")."; fi
}

remove_paired_collectors() {
    local name
    for name in "${PAIRED_COLLECTORS[@]}"; do remove_paired_collector "$name" || true; done
}

# Return whether there was something to remove.
remove_paired_collector() {
    local folder=$CONFIG_DIR/$1 known_as
    stop_paired_collector "$1"
    if ! sudo test -e "$folder"; then return 1; fi
    known_as=$(sudo find "$folder" -name '*.key' -printf '%f\n' | sed 's/\.key$//')
    sudo rm -rf "${folder:?}"
    echo "The collector for the $(device_of "$1") and its key are removed."
    if [[ -n $known_as ]]; then say_what_the_device_keeps "$1" "$known_as"; fi
}

say_what_the_device_keeps() {
    case $1 in
    bosch)
        echo "The controller still knows this client. Remove it in the Bosch app too, under"
        echo "Management > Mobile devices: $2"
        ;;
    ikea)
        echo "The gateway still knows this name: $2"
        echo "Nobody can use it without the deleted key. We know no way to remove only this name. The"
        echo "gateway forgets it after a reset, which also removes your lights, and probably when it"
        echo "was not used for about 6 weeks."
        ;;
    esac
}
