#!/bin/sh
# Opens the web app like a phone: with the right name, and with a certificate from our authority.
SSL_CERT_FILE=/authority/root.crt exec wget -q -T 5 -O /dev/null "https://$HCR_HOSTNAME/manifest.webmanifest"
