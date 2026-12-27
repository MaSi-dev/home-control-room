#!/bin/bash
# Tests the web app of the real server with HTTPS in the browsers of the phones: WebKit (iPhone),
# Chromium and Firefox (Android), at the size of a phone. The browsers get our certificate
# authority, as in docs/guides/, and refuse the server without it.
# Like test_server.sh, it needs a throwaway Debian 13 system and must NEVER run on the real Pi.

set -euo pipefail

# shellcheck source=tests/deploy/helpers.sh
source "$(dirname "${BASH_SOURCE[0]}")/helpers.sh"

# With all browsers, for the @playwright/test of web/package.json.
VERSION=1.66.1
IMAGE=mcr.microsoft.com/playwright:v$VERSION-noble@sha256:6e51ecafc37cbc4a35e851b5610767561f89e7f0de7d2e91032b74a24f854199
PASSWORD="invented admin word"

expect "the image has the right version" \
    grep -qF "\"@playwright/test\": \"$VERSION\"" "$REPO/web/package.json"

echo "== Install"
in_docker pull --quiet "$IMAGE" >/dev/null & # it is large
git clone --quiet "$REPO" "$CHECKOUT"
expect "install the server" quietly script install
expect "create a user" quietly python3 "$REPO/tests/support/terminal.py" alex Alex "$PASSWORD" \
    "$PASSWORD" -- "$CHECKOUT/deploy/server.sh" create-admin
# The kitchen was too humid for 30 minutes, so it gets a ticket. The worker looks once a minute.
query "INSERT INTO rooms (name, humidity_checked_until) VALUES ('kitchen', '2000-01-01')"
for minute in {31..1}; do
    reading kitchen "$minute" 20.5 71.5
    reading bedroom "$minute"
done | publish
expect "there are readings" wait_for 20 stored bedroom 31
has_ticket() { [[ $(query "SELECT count(*) FROM tickets") == 1 ]]; }
expect "there is a ticket" wait_for 90 has_ticket
quietly script certificate
wait || failed "the image with the browsers"

echo "== Browsers"
# With an IPv6 address too, although the server has none. Otherwise some programs ask the DNS server.
in_docker run --detach --name browsers --network host --ipc host \
    --add-host "$ADDRESS=127.0.0.1" --add-host "$ADDRESS=::1" \
    --volume "$CHECKOUT/data/certificate/home-control-room.crt:/root.crt:ro" \
    --volume "$REPO/web:/web:ro" --env CI=yes --env HCR_CHROMIUM=yes \
    --env "HCR_BASE_URL=https://$ADDRESS" --env HCR_USERNAME=alex --env "HCR_PASSWORD=$PASSWORD" \
    "$IMAGE" sleep infinity >/dev/null
in_browsers() { in_docker exec --workdir /tests browsers "$@"; }
# shellcheck disable=SC2016 # the variables are those of the container
in_docker exec browsers bash -euc '
    mkdir /tests
    cd /web
    cp -R mock package.json package-lock.json playwright.config.ts src tests tsconfig.json /tests
    cd /tests
    npm ci --ignore-scripts --no-audit --no-fund &
    packages=$!
    apt-get update && apt-get install --yes --no-install-recommends libnss3-tools
    wait "$packages"' >"$(output)" 2>&1 || { cat "$(output)" && failed "prepare the browsers"; }

run_tests() { in_browsers npx playwright test --reporter=line --workers=2 "$@"; }
PHONES=(--project=phone --project=phone-webkit --project=phone-firefox)
refused_by_all() {
    quietly run_tests "${PHONES[@]}" --grep "accepts the certificate" 2>/dev/null
    # WebKit does not always say why. That the certificate is the reason, the tests below show.
    grep -qE "^ +3 failed" "$(output)" && ! grep -q " passed" "$(output)" &&
        [[ $(grep -c "Error: page.goto: " "$(output)") == 3 ]]
}
expect "without our certificate, every browser refuses the server" refused_by_all

# shellcheck disable=SC2016
in_browsers bash -euc '
    cp /root.crt /usr/local/share/ca-certificates/home-control-room.crt
    update-ca-certificates                                # for WebKit
    mkdir -p ~/.pki/nssdb                                 # for Chromium
    certutil -d "sql:$HOME/.pki/nssdb" -N --empty-password
    certutil -d "sql:$HOME/.pki/nssdb" -A -t C,, -n home-control-room -i /root.crt
    echo "{\"policies\": {\"Certificates\": {\"Install\": [\"/root.crt\"]}}}" >/firefox.json' >/dev/null
in_browsers env PLAYWRIGHT_FIREFOX_POLICIES_JSON=/firefox.json NODE_EXTRA_CA_CERTS=/root.crt \
    npx playwright test --reporter=list --workers=3 "${PHONES[@]}" ||
    failed "the web app in the browsers"
passed "the web app works in WebKit, Chromium and Firefox"
echo "All tests of the browsers passed in $SECONDS seconds."
