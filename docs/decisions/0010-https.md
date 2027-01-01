# 0010: HTTPS at home

Date: 2026-12-26. Status: proposed by a developer, open for the Product Owner.

Phones, Safari and installing the web app need HTTPS. The Product Owner wants a server that needs no
account and no cloud, and that only the home network can reach. How to use it is in the
[README](../../README.md#open-the-web-app), and the guide for phones is
[here](../guides/phone.en.md) ([Deutsch](../guides/phone.de.md)).

| Decision | Why | Not chosen |
|---|---|---|
| Caddy in front of the API, with our own certificate authority | It renews its certificates by itself, and the settings are about 60 lines | nginx with scripts for the certificates, TLS in the API, a public certificate, which needs a domain and an account |
| `openssl` makes the certificate authority, not Caddy | Caddy cannot limit its authority to one name. `openssl` is already on the Pi | The authority of Caddy, valid for every website |
| The authority is valid only for the name of our Pi (critical name constraints, no IP addresses, one level of authorities below it) | A stolen key cannot imitate a bank on your phone | Trusting that nobody steals it |
| It lasts 10 years, the server certificates 12 hours | Nobody wants to visit all devices each year. A stolen server certificate soon becomes useless | Short, with a new installation on all devices |
| What Caddy makes with the authority is only in memory | Caddy writes a key and its certificate one after the other. After a power failure in between, they do not fit, and it never starts again. Now each start makes new ones, also without a person. Devices only know the authority, so they do not notice | Deleting the files with `install`, or a script that checks them |
| If it is not certain which authority the devices know, for example because a file cannot be read, the script stops, deletes none and makes none | A wrong guess means a visit to each device | Taking the one that is there |
| Its key is on the Pi, readable only by root and the container of Caddy, never in a backup of the database. `backup-authority` saves it in a file with a password, and opens this file once before it says "Saved" | Without a backup, a broken SD card means a visit to each device. In the normal backup, it would be in more places than needed | No backup, or one without a password |
| Each certificate authority has a folder of its own, and the installed version names the one that it uses. The others are deleted only after the new version is final, see [0009](0009-backup-and-update.md) | At any moment, one link says which one is right. The one that the devices know is never moved, so an error or a power loss cannot lose it | Exchanging two folders. If the way back failed too, the script deleted the wrong one |
| The API listens on a Unix socket, in a volume that only Caddy shares. It has no TCP port | The API believes only this way what the address of a client is. No other program can pretend to be the proxy | A port at `127.0.0.1`, which all programs of the Pi reach |
| Caddy replaces `X-Forwarded-For`, and the API refuses to guess if there is not exactly one | A client cannot choose its own address and so avoid the limit for logins | Adding to the list of the client |
| Caddy uses the network of the Pi directly (`network_mode: host`) | The firewall `ufw` decides about it, and Caddy sees the real addresses | A published port. Docker opens it past `ufw`, and even one at `127.0.0.1` could be reached by neighbours with Docker 26 (tried) |
| Only port 443, only IPv4, only TLS 1.2 and newer, no HTTP/3 | Less that can be open by mistake. Many homes give each device an IPv6 address that the internet can reach | Port 80 with a redirect |
| Caddy ends connections from addresses that are not private, and those for other names | It also holds if someone forgets the firewall or forwards a port | Only the firewall |
| `HCR_HOSTNAME` in `.env`, at first the name of the Pi with `.local` | Phones find it without a change of the router. An update needs no answers | An IP address, which can change |
| HSTS for one year, without subdomains and without the list of the browsers | Nobody can click a warning away | A shorter time, with warnings that people learn to ignore |
| The demo stays at `http://127.0.0.1:8081`, without Caddy | It must run on a Mac and in CI without a certificate, and only its own computer reaches it | A second certificate authority for invented data |
| No SSH tunnel any more | The certificate is only for one name, and a tunnel would be a second way to maintain | Keeping the port 8080 at `127.0.0.1` |

## Caddy as a new dependency

Version 2.11.9 from 2026-11-05, the official image, pinned by its digest. Licence Apache-2.0, actively
maintained. On 2026-12-24, all published vulnerabilities were fixed in this version. Most of them concern
functions that we do not use, such as FastCGI and the file server.

It runs as a user of its own, with a read-only file system, without its admin interface, and does not
contact other servers. It has one permission, to open port 443. Caddy gets it from its own program file, so
this container is the only one without `no-new-privileges`. The image has no other file with such a right.
Its log contains no requests, only errors, without addresses and paths.

## What was tried

- **Name constraints.** With our certificate authority installed, certificates for our name were accepted
  and forged ones for `bank.example` and an IP address were refused by openssl, curl, macOS 27, Chromium 161,
  Firefox 162 and WebKit 27.2 (these three on Linux). [test_https.sh](../../tests/deploy/test_https.sh)
  repeats this with openssl.
- **Firewall.** The same test runs the commands of the README and then looks from two invented networks.
  From the home network, only the ports 22 and 443 are open, from the internet none. The private addresses of
  the containers cannot be reached either.
- **Browsers.** [test_browsers.sh](../../tests/deploy/test_browsers.sh) opens the web app of the real server
  in WebKit, Chromium and Firefox at the size of a phone. Without our certificate, all three refuse it. No
  test ignores a wrong certificate. Service worker, start without a connection and, in Chromium, the
  conditions for an installation work.
- **Safari** needed one change: it does not give a button the focus after a tap. So a closed dialog could
  not give it back.

## Memory

Measured on 2026-12-26 on a virtual Debian 13 arm64 machine with 4 GB. The limit is 128 MB.

| Situation | Highest use |
|---|---|
| Idle | 15 MB |
| 10 clients at once, 2700 requests each second | 20 MB |
| 200 clients at once | 35 MB |
| 1000 open connections | 64 MB |
| 1000 connections that each send 15 KB of a request and stop | 97 MB |
| 60 uploads of 20 MB at the same moment | 19 MB, measured on 2026-12-27 in the automatic test. Before Caddy had a limit for uploads: more than 128 MB, so Linux ended it and Docker started it again |

## Known limits

- **A device in the home network can disturb the web app,** for example with very many connections or
  uploads. The memory limit protects the rest of the Pi.
- **One device cannot lock out another one by wrong passwords,** except for one case: 50 wrong passwords for
  the same user from several addresses lock this user for up to 15 minutes in every new browser. The user name
  then has a limit of its own, or many devices together could guess without an end. Sessions and browsers in
  which this user has logged in before keep working, see [0007](0007-login-limit.md).
- Devices behind a second router share one address, and so also the limit for logins.
- **Whoever installs the certificate trusts the key on the Pi.** Somebody with root rights there can read
  the passwords that are typed into the web app, with or without this key.
- After `replace-authority`, no device opens the web app until it has the new certificate, and because of
  HSTS the warning cannot be skipped. The old certificate must be removed by hand from each device.
- HSTS counts for the whole name. Other programs of this Pi at `http://NAME` open only with HTTPS in browsers
  that know the web app, up to a year after an uninstall. Deleting the website data ends this.
- The certificate contains the name of the Pi. Choose a name that says nothing about you.
- **A serious bug in Caddy could expose the key of the certificate authority,** because Caddy reads it to
  make its own certificates. Then somebody in the home network could pretend to be the web app, but no other
  website, because the certificate is only valid for our name. `replace-authority` ends this. Optional later:
  give Caddy only an intermediate key that is valid for a short time, and keep the root key away from it.
- `ufw` must be set up by hand. The rules contain the network, so they must change with it.
- Android finds names with `.local` only with updates since November 2021. Others need a name from the router.
- **Not tried:** real iPhones and Android phones, Safari on a Mac with an installed certificate, and
  Raspberry Pi OS itself.
