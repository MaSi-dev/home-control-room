# Home Control Room

A control room for a home, on a Raspberry Pi 5. It watches the rooms, opens a ticket when something is
wrong, and shows everything in a web app for the phone. It handles these events like an IT department
does: with the ITIL practices for incidents, target times and an audit log. Everything runs at home,
without a cloud account.

| Overview | Room | Heating and lights | Ticket |
|---|---|---|---|
| ![Overview of the rooms. The bathroom is too humid and has a ticket](docs/screenshots/overview.png) | ![Charts of temperature and humidity in the bathroom](docs/screenshots/room.png) | ![Values of the heating and the state of three lights, as text](docs/screenshots/devices.png) | ![A ticket with its status, priority and target time](docs/screenshots/ticket.png) |

The pictures show invented data. You can [try all of this](#try-it-without-a-pi) on your own computer with
one command, without a Pi.

## What it does

- **Reads sensors and devices:** temperature and humidity from Bluetooth sensors, heating values from a
  Bosch controller, and lights from an IKEA gateway. It can only read the devices, and tests prove it.
- **Opens and closes tickets by itself** if a room stays too humid. People handle them in the web app, with
  priorities, target times and comments. Every change is in the audit log.
- **Estimates the risk of mould** for each room, says how, and gives advice about airing.
- **Notices what is wrong with its own data:** silent sensors, imitated ones, old values and a wrong clock.
- **Is made for the whole family:** several users with two roles, in English and German, on phones and
  computers, with [HTTPS](#open-the-web-app) in the home network only.

Planned is an AI adviser. It will only suggest: a person approves, and a separate service with fixed limits
acts.

## How it works

```mermaid
flowchart LR
    subgraph devices [Devices at home]
        govee[Govee sensors]
        bosch[Bosch controller]
        ikea[IKEA gateway]
    end
    subgraph pi [Raspberry Pi 5]
        collectors[Collectors<br>read-only]
        mqtt[MQTT broker<br>Mosquitto]
        worker[Worker<br>rules and tickets]
        db[(PostgreSQL<br>readings, tickets,<br>audit log)]
        api[Web API<br>FastAPI]
        caddy[Caddy<br>HTTPS]
    end
    phone[Web app<br>on phones and computers]
    ai[AI adviser]
    approval[Approval<br>by a person]
    action[Action service<br>fixed limits]

    govee -- Bluetooth --> collectors
    bosch -- TLS --> collectors
    ikea -- DTLS --> collectors
    collectors --> mqtt --> worker --> db
    db <--> api <--> caddy <--> phone
    db -.-> ai -.-> approval -.-> action

    classDef planned stroke-dasharray: 5 5
    class ai,approval,action planned
```

Dashed parts are planned and do not exist yet.

| Part | Made with |
|---|---|
| Collectors, worker, API | Python 3.13, FastAPI, psycopg |
| Web app | TypeScript, Preact and Vite: about 40 KB of code, installable |
| Operation | Docker Compose, systemd, one script to install, update, save and restore |
| Tests | pytest, Playwright with Chromium, WebKit and Firefox, and complete installations on throwaway Debian systems in GitHub Actions |

**How it is made:** a human Product Owner decides and accepts. AI agents plan, write and review the code in
small pull requests, by [fixed rules](AGENTS.md). The reasons for each larger choice are in the
[decision records](docs/decisions).

**Status:** built and tested with simulated data. What was tested, what is open and what comes next is in
[docs/status.md](docs/status.md) and the [roadmap](docs/roadmap.md).

## Try it without a Pi

You need [uv](https://docs.astral.sh/uv/getting-started/installation/). It installs
Python 3.13 if it is missing.

```sh
uv sync
uv run govee-collector --simulate
```

The first lines appear after 60 seconds, or earlier with `--interval 5`. Press Ctrl+C to stop.

With [Docker](https://docs.docker.com/get-started/get-docker/) you can also try the whole
server with invented sensors, an invented history of 30 days and two invented users, on Linux
or a Mac:

```sh
deploy/server.sh demo
deploy/server.sh demo-logins  # shows the address and the passwords again
deploy/server.sh demo-stop    # removes it again, with its data
```

It prints the address, http://127.0.0.1:8081, and the logins. Use Chrome, Edge or Firefox:
Safari [does not keep the login](#web-app-on-the-server) there. The bedroom is suspicious, because
the demo also [imitates its sensor](#imitated-sensors). The bathroom has an open
[ticket](#humidity-tickets), because it is too humid after a shower. The heating values come from an
invented [Bosch controller](#heating-with-a-bosch-controller), and the lights from an invented
[IKEA gateway](#lights-from-an-ikea-gateway).

## Read real sensors

1. On a Raspberry Pi with Bluetooth turned on, install uv 0.14.0 or newer, clone this repository and
   install the collector:

   ```sh
   uv sync --locked --no-dev
   ```

2. Find the names and Bluetooth addresses of your sensors:

   ```sh
   bluetoothctl --timeout 20 scan le | grep GVH5075
   ```

   Each line contains the address and then the name, for example
   `Device 00:00:5E:00:53:01 GVH5075_AB12`. **Only you should see this output.** Do not post it, and
   do not give it to an AI. Our own programs never print names or addresses. If a name appears with
   two addresses, somebody else may be using it. Take the batteries out of your sensor and wait a
   minute: an address that still appears is not yours.

3. Create your private config file and enter the name, room and address of each sensor:

   ```sh
   install -m 600 config.example.yaml config.local.yaml    # only you can read it
   nano config.local.yaml
   uv run --no-dev govee-collector --check-config
   ```

   ```yaml
   govee:
     sensors:
       "GVH5075_AB12":
         room: bedroom
         address: "00:00:5E:00:53:01"
   ```

   The addresses of the example do not work. A sensor is matched by the end of its name, so
   `"AB12"` works too. The room appears in the output and in the database, so it must not contain a
   sensor name or an address. Git ignores `config.local.yaml`. Never commit real sensor names or addresses.

4. Start the collector:

   ```sh
   uv run --no-dev govee-collector
   ```

   Press Ctrl+C to stop. To run it all the time, [install the service](#run-as-a-service).

Real sensors need Linux with BlueZ, as on the Pi. The collector uses active Bluetooth
scanning. It never connects to or pairs with a sensor.

### Check the reception

Add `--debug` to see every 60 seconds how many new advertisements each room received.
The messages contain no sensor names or addresses:

```text
DEBUG bedroom: 28 new advertisements in 60 s, last one 1.4 s ago
DEBUG bathroom: 0 new advertisements in 60 s, last one 95.0 s ago
```

If you take the batteries out of a sensor, its count must drop to 0 and the seconds must
keep growing. At most one more line is printed for its room, for the minute in which it
stopped.

### Imitated sensors

Somebody nearby could imitate a sensor. So data counts only if its name **and** its address fit to
your config file. Readings that jump too far from those of the last 10 minutes are rejected too,
because an address can also be imitated. In both cases, the log shows one warning for the room, and
the web app calls the room suspicious until 10 minutes after the last rejected reading.

If you move a sensor to a very different place, such as the balcony, its readings may be rejected
for about 10 minutes. Then the new values are accepted. If you replace a sensor, enter its new name
and address.

This makes an imitation harder, but not impossible: false values close to the real ones are not
noticed, and an imitator can stop the readings of a room. The log then shows a warning. See
[decision 0005](docs/decisions/0005-imitated-sensors.md).

To see it with invented sensors: `uv run govee-collector --simulate-attack --interval 5`

### Known limits

- In the first 60 seconds after the start, the first signal of each sensor is skipped. It
  could be a leftover from before the start.
- If Linux passes on an old reading together with other new manufacturer data of the same
  sensor, the reading counts as new. This could hide that a sensor stopped sending
  readings. It should not happen with BlueZ 5.82: according to its source code, it clears
  the old data first with our settings. This is not confirmed with real sensors yet. A
  sensor without power sends nothing, so it is noticed.
- If Bluetooth fails, the collector ends with an error and does not repair itself. The
  [service](#run-as-a-service) starts it again.

## Run as a service

The service starts when the Pi starts, and 10 seconds after each error, without a limit. It
needs Debian 13 or Raspberry Pi OS based on it, with Python 3.13 from the system.

### Install

1. **Stop the collector that you started by hand**, with Ctrl+C. Two collectors at the same
   time would print everything twice and could disturb each other's Bluetooth scan.
2. Follow steps 1 to 3 of [Read real sensors](#read-real-sensors).
3. Install and start the service. Run the script as your normal user, without `sudo`. It
   asks for your password if a step needs it:

   ```sh
   deploy/govee-service.sh install
   ```

The script copies your `config.local.yaml` only once. After that, the service uses the copy:

```sh
sudo nano /etc/home-control-room/config.local.yaml
sudo systemctl restart govee-collector
```

If the config file is wrong, the service stops and does not try again until you restart it.

### Everyday commands

| Task | Command |
|---|---|
| Is it running? | `systemctl status govee-collector` |
| Readings and warnings, live | `sudo journalctl --namespace=govee-collector -f` |
| Only today | `sudo journalctl --namespace=govee-collector --since today` |
| Also starts, stops and restarts | `sudo journalctl --namespace=+govee-collector -u govee-collector` |
| Stop until the next start of the Pi | `sudo systemctl stop govee-collector` |
| Start again | `sudo systemctl start govee-collector` |
| Stop, and do not start with the Pi | `sudo systemctl disable --now govee-collector` |

Stop the service before you start a collector by hand, for example with `--debug`.

### Update

```sh
git pull
deploy/govee-service.sh install
```

The new version is built next to the running one, and checks your config file. If the build or
the check fails, the old version keeps running. The script then waits until the new version scans for sensors, and checks for 15 seconds that it
keeps running.

#### Update from a version without addresses

Since the protection against [imitated sensors](#imitated-sensors), each sensor needs its address in
the config file. The update stops with a message until you have done this:

1. Save the old file, in case you want to return to the version before:

   ```sh
   sudo cp -p /etc/home-control-room/config.local.yaml /etc/home-control-room/config.old.yaml
   ```

2. Find the addresses as in step 2 of [Read real sensors](#read-real-sensors).
3. Change each line such as `"GVH5075_AB12": bedroom` to these three. The spaces matter:

   ```yaml
       "GVH5075_AB12":
         room: bedroom
         address: "00:00:5E:00:53:01"
   ```

   ```sh
   sudo nano /etc/home-control-room/config.local.yaml
   ```

4. Install the update at once, because the old version cannot start with the new file:

   ```sh
   deploy/govee-service.sh install
   ```

### Return to the previous version

If an update causes problems:

```sh
deploy/govee-service.sh rollback
```

This returns to the program, service file, D-Bus rules and log limits of the version before.
It does not change your config file. Only the last version that worked is kept. If the newer
version worked too, the same command brings it back.

If your config file does not fit to the previous version, the script changes nothing and says so. To
return to a version without addresses, first restore the old file:

```sh
sudo cp -p /etc/home-control-room/config.old.yaml /etc/home-control-room/config.local.yaml
```

### Uninstall

```sh
deploy/govee-service.sh uninstall
```

This removes the service, both versions, its user, its D-Bus rules and **its log with the
readings**. Your config file stays, and only the administrator can read it. To delete it too:

```sh
sudo rm -r /etc/home-control-room
```

### When Bluetooth fails

The collector asks BlueZ every 10 seconds whether it is still scanning. It ends with an
error, and the service starts it again, if:

- the Bluetooth service stopped, restarted or does not answer,
- the scan ended, for example because Bluetooth was turned off,
- no Bluetooth device at all sent data for 15 minutes. BlueZ 5.82 has a known error
  ([#807](https://github.com/bluez/bluez/issues/807)) where a scan seems to run but finds
  nothing.

After a restart of Bluetooth, new readings arrive after about 80 seconds. The collector never
starts a Bluetooth service that you stopped.

### Permissions

The service has its own user, `govee-collector`, without a password or login. It has no
administrator rights and no network access. It sees no files in `/home` and can write only
temporary files of its own.
It uses the Python of the system, not one from uv.

The local connection to BlueZ still works. It uses D-Bus, a message service inside the Pi.
Debian allows every user to use all functions of BlueZ, also connecting and pairing.
[Our rules](deploy/govee-collector.dbus.conf) allow this user only:

| Function | Needed to |
|---|---|
| `Hello`, `AddMatch`, `RemoveMatch` of D-Bus | log in and choose which signals to receive |
| `GetManagedObjects` | read the list of adapters and received devices |
| `SetDiscoveryFilter`, `StartDiscovery`, `StopDiscovery` | start and stop an active scan |
| Signals from BlueZ and D-Bus | receive the data of the sensors. It cannot send signals |

So even a faulty collector cannot connect or pair.

If the [server](#server) is installed, the collector sends its readings there through another
local connection, a file in `/var/lib/home-control-room/mqtt/` that only this user can use.

| Place | Content |
|---|---|
| `/opt/home-control-room/` | the current and the previous version |
| `/etc/home-control-room/config.local.yaml` | your config file |
| `/etc/home-control-room/mqtt.env`, `mqtt_password` | the connection to the server, if it is installed |
| `/etc/systemd/system/govee-collector.service` | the service |
| `/etc/dbus-1/system.d/govee-collector.conf` | the D-Bus rules |
| `/etc/systemd/journald@govee-collector.conf` | the log limits |

### How long readings are kept

The service has its own log, apart from the log of the system. A new log file starts each
day, and files older than 7 days are deleted, so readings are kept for up to 8 days. The log
is limited to about 50 MB: systemd deletes old files, but never the one it is writing to. These limits do not affect other services.

## Server

The server stores the readings. It runs in containers:

| Container | Task |
|---|---|
| `mqtt` | the broker: takes the readings from the collector and keeps them until they are stored |
| `worker` | writes them to the database, opens and closes [tickets](#humidity-tickets), and deletes old readings |
| `caddy` | takes the connections of the browsers with HTTPS and passes them on to `api` |
| `api` | logins, the web API and the [web app](#web-app-on-the-server) |
| `bosch` | reads the thermostats of a [Bosch controller](#heating-with-a-bosch-controller). It exists only after you have paired it |
| `ikea` | reads the lights of an [IKEA gateway](#lights-from-an-ikea-gateway). It exists only after you have paired it |
| `db` | the database, PostgreSQL |
| `migrate` | brings the tables up to date after an update, then ends |

Only port 443 is open, for the web app, and it answers only addresses of home networks. The database,
the broker and the API cannot be reached from other computers. Nothing needs an account, a cloud or a
change of your router. The collector works without the server and sends what it has kept in memory as
soon as the server is back.

### Install

You need about 1.5 GB of space and Docker from Debian:

```sh
sudo apt install docker.io docker-compose
deploy/server.sh install
```

Run the script as your normal user, without `sudo`. It asks for your password if a step needs
it. It creates random passwords in the folder `secrets/`, which Git ignores, starts everything
and connects the [collector service](#run-as-a-service). You can install the two in any order.
If your collector is from a version before the server, update it first.

Each container has a memory limit. Raspberry Pi OS may ignore these limits. This shows
`memory` if they work:

```sh
grep -o memory /sys/fs/cgroup/cgroup.controllers
```

If not, add `cgroup_enable=memory` to the end of the only line in `/boot/firmware/cmdline.txt`
and restart the Pi. The server also runs without the limits.

### Open the web app

1. Create the first user, an admin. The command asks for a name and a password of at least 12
   characters. There is no default password:

   ```sh
   deploy/server.sh create-admin
   ```

2. Turn on the [firewall](#firewall).
3. Install the certificate of your Pi on each phone and computer, once. The guide is for everyone at
   home: [English](docs/guides/phone.en.md), [Deutsch](docs/guides/phone.de.md).
4. Open the address that `install` has shown, for example `https://raspberrypi.local`.

The address is the name of the Pi in the home network and works in Safari, Chrome, Edge and Firefox. If
your devices do not find names with `.local`, enter the name that your router gives the Pi in `.env`, for
example `HCR_HOSTNAME=raspberrypi.home.arpa`. Then run `deploy/server.sh replace-authority`, because the
certificate is only valid for one name. An IP address does not work.

### Firewall

The firewall keeps every other device away that is not in your home network, also with IPv6, and
protects programs outside of the containers. **Work through this in the right order, or you lock
yourself out.**

1. Find your own home network. It is the first word of this line, and usually ends with `.0/24`:

   ```sh
   ip -4 route show scope link | grep -E "eth0|wlan0"
   ```

2. Replace `YOUR_NETWORK` in these commands. SSH comes first:

   ```sh
   sudo apt install ufw
   sudo ufw allow from YOUR_NETWORK to any port 22 proto tcp
   sudo ufw allow from YOUR_NETWORK to any port 443 proto tcp
   sudo ufw default deny incoming
   sudo ufw default allow outgoing
   sudo ufw show added
   ```

   `show added` must show the rule for port 22 with your network. Nothing is blocked yet.

3. **Check that this rule fits your computer.** Your connection can use IPv6 or another network, and
   then it would be blocked. So keep it open, and make a second one from your computer with IPv4:

   ```sh
   ssh -4 USER@PI
   echo $SSH_CONNECTION
   ```

   The first address in the answer is the one of your computer. It must be in your network: if that ends
   with `.0/24`, the first three numbers must be the same. **If they are different, or if `ssh -4` does not
   work, do not go on.** First correct the rule, or connect a screen and a keyboard to the Pi.

4. Turn the firewall on in the first connection:

   ```sh
   sudo ufw enable
   ```

5. Keep both connections open and make a third one with `ssh -4 USER@PI`. If it does not work, turn the
   firewall off again: `sudo ufw disable` in an open connection, or with a screen and a keyboard.
6. **Only if the third connection works, delete old rules.** An older rule, for example `OpenSSH`, can still
   let every device in, also with IPv6. Look for lines other than your two with `YOUR_NETWORK`:

   ```sh
   sudo ufw status numbered
   ```

   Such a rule often has two lines, one of them with `(v6)`. This deletes both. Write the rule as in
   the first column:

   ```sh
   sudo ufw delete allow OpenSSH
   ```

   If ufw does not find it, use the number in the brackets: `sudo ufw delete NUMBER`. Then show the list again
   before you delete the next one, because all numbers have changed. Never delete the two rules with
   `YOUR_NETWORK`. At the end, make one more new connection with `ssh -4 USER@PI`, and only then close the others.
7. `sudo ufw status verbose` must show `Default: deny (incoming)` and only your two rules, without `(v6)`.

- The rules are for IPv4. With only `ssh`, your computer may try IPv6 first and wait a while.
- The name `raspberrypi.local` keeps working, because ufw lets these questions (mDNS) through.
- If your router gives you **another network** later, SSH stops too. Then use a screen and a keyboard on
  the Pi, or change the rules before.
- **Docker opens its ports past ufw.** That is why no container of this server has a port: `caddy` uses the
  network of the Pi directly, so ufw decides. Do not add `ports:` to `compose.yaml`.
- Do not forward a port to the Pi in your router. The web app is made for the home network only.

### Everyday commands

| Task | Command |
|---|---|
| Is it running, and how many readings are stored? | `deploy/server.sh status` |
| Messages of the worker, live | `sudo docker logs -f home-control-room-worker-1` |
| Save the database in `data/backups/` | `deploy/server.sh backup` |
| Go back to a [backup](#backup-and-restore) | `deploy/server.sh restore data/backups/FILE` |
| [Update](#update-the-server) | `git pull`, then `deploy/server.sh install` |
| Use changed settings from `.env` | `deploy/server.sh install` |
| Give a user a temporary password | `deploy/server.sh reset-password USERNAME` |
| Get the certificate for a new device | `deploy/server.sh certificate` |
| [Save, restore or replace](#certificate) the key of the certificate | `deploy/server.sh backup-authority`, `restore-authority FILE`, `replace-authority` |

### Backup and restore

A **backup** contains all readings, heating values and states of lights, room names, limits, tickets with
their comments, users and the audit log. Passwords are only in it as hashes. Sessions,
[known browsers](#web-app-on-the-server), network addresses, the key of the [certificate](#certificate) and
the pairings with a Bosch controller or an IKEA gateway are not in it. Copy it to another place, because the
SD card can fail. Old backups are not deleted.

**Keep backups as safe as the Pi itself.** Whoever can read one sees all data. Whoever can change one
can change the data, for example add an admin, and you would not notice it after a restore. But a backup
can never run commands, because it contains only data.

A **restore** replaces all data, also the tickets, the users with their passwords and the audit log.
Everyone must log in again. On a new Pi, run `install` first.

- The backup goes into a second database. Then all programs run with it, but closed: nobody can open the
  web app, and new readings wait. Only if everything works does the backup become the active data. If
  something fails before, the script returns to the old data and starts the programs again.
- After this moment, nothing is undone any more. The web app opens, and the old data is deleted.
- For this, the Pi needs space for both databases and a copy of the backup. The script checks this first.
- If the Pi loses power during a restore, run `deploy/server.sh install`. It continues with the old data,
  or with the backup if it was already the active data. It says which one.

### Certificate

At the first installation, the Pi creates its own certificate authority. Its **certificate** goes to your
devices and is no secret. Its **key** stays in `/var/lib/home-control-room/authorities`, where only root and
the container of `caddy` can read it. With this key, somebody in your network could pretend to be your Pi, but
no other website: the certificate is valid only for the name of the Pi. It ends after 10 years. The
certificates that `caddy` makes with it last some hours or days. They are only in memory, and `caddy` makes
new ones after each start. Your devices do not notice this.

- **Save the key,** so that your devices do not need a new certificate after a broken SD card. The command
  asks for a password and encrypts the file with it. Keep the file and the password at two different places:

  ```sh
  deploy/server.sh backup-authority
  ```

- **On a new Pi** with the same name, run `install` and then `deploy/server.sh restore-authority FILE`.
- **Replace it** if somebody else may have the key, or if the Pi gets another name:
  `deploy/server.sh replace-authority`. Afterwards no device can open the web app until it has the new
  certificate. **Remove the old one from all devices,** because the stolen key works as long as they trust it.
- **If something fails** or the Pi loses power, the old one normally stays in use. Run
  `deploy/server.sh install`. If the new one was already final, it says that your devices need its
  certificate. `deploy/server.sh certificate` always shows the right one.

Browsers remember for a year that this name needs HTTPS. So a warning cannot be clicked away, and other
pages of this Pi at `http://raspberrypi.local`, if you have any, open only with HTTPS too. To forget this,
delete the website data of this name in the browser. The reasons are in
[decision 0010](docs/decisions/0010-https.md).

### Update the server

```sh
git pull
deploy/server.sh install
```

The script builds the new version while the old one runs. If the update changes the tables of the
database, it first saves them in `data/backups/before-update-DATE.tar.gz`. The new version also starts
closed, and opens only if everything works. If the update fails, the script says what happened:

- **If the tables are still the same,** the old version runs again, with all data and its old settings.
- **If the tables were already changed,** the old version cannot use them. The server stays stopped, and
  readings wait in the broker. Solve the problem and run `install` again, or go back to the old version.
- **If only one of the last steps failed,** for example opening the web app, the new version is already
  final and nothing is undone. No data is lost. Solve the problem and run `install` again.

If the Pi loses power during an update, run `deploy/server.sh install` again. Until then, the programs
can stay stopped, or the web app closed.

To **go back to an older version**, also some time after an update, restore the backup from before the
update with the older version. After a failed update, the script prints these commands with the right
names, also after several failed updates. If `.env` has changed since the last version that ran, it also
prints how to get the old settings back:

```sh
git switch --detach OLD_VERSION
deploy/server.sh restore data/backups/before-update-DATE.tar.gz
```

This installs the older version and its data. **Everything after the backup is lost:** readings, changes
of tickets, users and limits, new passwords, and entries of the audit log. To keep a copy of it, run
`deploy/server.sh backup` first, before `git switch`. Only the newer version can read this copy. Later,
`git switch BRANCH` and `deploy/server.sh install` update again.

**From a version with the port 8080:** `install` creates the certificate authority and shows the new
address. The port 8080 and the SSH tunnel are gone. `HCR_HTTP_PORT` in `.env` has no effect any more.
Continue with the steps 2 to 4 of [Open the web app](#open-the-web-app).

This works with every version since `docs/decisions/0009-backup-and-update.md` exists. Backups from before
that, which end with `.dump`, need the version that made them. The reasons are in
[decision 0009](docs/decisions/0009-backup-and-update.md).

### Web app on the server

Admins add all other users in the web app. If no admin knows the password any more, use
`deploy/server.sh reset-password USERNAME`.

A browser in which you have logged in before has its own limit: after 10 wrong passwords, it must wait
for up to 15 minutes. Nobody else can lock it. In a new browser, logins are refused for up to 15 minutes
after 5 wrong passwords for the same user from one device, or 20 for all users together from one device.
After 50 wrong passwords for the same user from all devices together, nobody can log in as this user in a
new browser for that time. People who are logged in are not affected. The reasons are in
[decision 0007](docs/decisions/0007-login-limit.md).

The [demo](#try-it-without-a-pi) has no HTTPS and is only open on the computer where it runs, at
<http://127.0.0.1:8081>. Browsers other than Safari accept secure cookies there. To open a demo that runs on
the Pi, use `ssh -L 8081:127.0.0.1:8081 USER@PI`.

### Humidity tickets

If the average humidity of a room is above 65 % over 30 minutes, the server opens a ticket. If all
readings are below 60 % for 30 minutes, the server closes it. A room has at most one open ticket. A
sensor that is silent never opens or closes one.

An ordinary shower of 10 minutes can already open a ticket. It closes half an hour after the room is
dry again. If you do not want this, give the bathroom a longer time, for example 60 minutes.

- **Handle a ticket:** everyone can change its status, priority and assignee, and write comments. The
  priority sets the target time: 4 hours for critical, 8 for high, 24 for medium and 72 for low.
- **Close it yourself:** if the room stays too humid, a new ticket opens only after 12 hours, or
  earlier if the humidity was below 60 % in between.
- **Reopen it:** a closed ticket can be opened again with a reason, if the room has no other open
  ticket. The target time then counts from the reopening.
- **Change the limits:** admins open the room and choose "Change limits". Each room has its own.
- Every change is in the history of the ticket and in the audit log. The audit log does not
  contain the text of comments and reasons.

There are no messages to your phone, so you have to look into the web app. The exact rules are in
[api.md](docs/api.md#when-tickets-open-and-close), and the reasons in the decisions
[0006](docs/decisions/0006-humidity-tickets.md) and [0008](docs/decisions/0008-ticket-rules.md).

### Mould risk

The web app shows a mould risk for each room: low, medium or high. **It is an estimate**, because nobody
measures the temperature of the wall. The server looks at the last 24 hours and assumes a cold
corner, as in a newer building when it is 5 °C outside. In a room with 20 °C, the risk is medium from about
53 % humidity on, and high from about 60 %. It is also high if the corner was damp for 12 of these hours,
and medium from 6 hours on, even if the average is low.

In summer and in well insulated buildings the real risk is usually lower, and in old buildings with cold
walls it can be higher. The page of the room explains this and gives advice. It never says that airing
helps right now, because the server does not know the air outside. The page also shows the dew point and
the absolute humidity.

A new sensor needs readings from 12 hours first. A silent or suspicious sensor has no estimate. The risk
opens no tickets. The formulas and sources are in [decision 0011](docs/decisions/0011-mould-risk.md).

### Heating with a Bosch controller

If you have a Bosch Smart Home Controller, the web app can also show what its thermostats report: the
temperature, the target temperature and how far the valve is open. **It only reads.** It cannot change your
heating. Without a controller, you need nothing from this section.

Before you start:

- Read the [terms of Bosch](https://github.com/BoschSmartHome/bosch-shc-api-docs#terms-and-conditions).
  They allow only private use, and contain a clause about apps.
- You need the system password that you chose in the Bosch app, the IP address of the controller, and its
  label with the ID. In your router, set that the controller always gets the same address.
- The key that this creates could also change devices, because Bosch has no key that can only read. Only our
  program limits itself. So nobody else may get this key.

Then, on the Pi:

1. Update the server: `deploy/server.sh install`
2. Start the pairing in a terminal, and go to the controller:

   ```sh
   deploy/server.sh pair-bosch
   ```

3. Enter the address. Press the button on the controller when the program says so: briefly on a Controller
   II, or until the lights flash on the first controller. Then press Enter at once.
4. Compare the ID with the label of your controller. Only answer `y` if they are the same.
5. Type the system password. You cannot see it, and it is not saved.
6. Choose a name for each room. Use the same name as for its humidity sensor, so that the web app shows both
   together. A minus sign leaves a room out.

If the program says that this may be a wrong controller, nothing was sent. Do not try to go around this
check. The controller could be somebody else's, or it could have a certificate that we do not know yet.

| Task | Command |
|---|---|
| Choose the rooms again, or change the address | `deploy/server.sh pair-bosch`, and keep the pairing |
| Is it running? | `deploy/server.sh status` |
| Messages of this program, without values | `sudo docker logs -f home-control-room-bosch-1` |
| Stop it and delete the key | `deploy/server.sh unpair-bosch` |

If you make a new pairing and stop before you have chosen the rooms, no values are collected until you run
the command again. A room that only has heating and gets another name, or is left out, is shown as silent
for 7 days. Then it disappears from the overview.

After `unpair-bosch`, **also remove the client in the Bosch app**, under Management > Mobile devices. The
command shows its name, which starts with `oss_home_control_room_`. Do the same at once if somebody else may
have the key. Values that are already stored stay until they are too old. `uninstall --delete-data` removes
the pairing too, and `uninstall` alone keeps it.

An update also brings a new version of this program. If it does not run, the update still works, and the
script says what is wrong. The rest of the server does not need it.

The key and the address are in `/etc/home-control-room/bosch/`. Only the administrator and this container can
read them. They are not in a backup of the database, so on a new Pi, pair again.

The heating never opens a ticket and does not change the mould risk. The thermostat is close to the
radiator, so it can show another temperature than the sensor. The reasons are in
[decision 0012](docs/decisions/0012-bosch.md).

### Lights from an IKEA gateway

If you have the old IKEA TRADFRI gateway, the web app can also show for each light whether it is on, its
brightness and whether the gateway can reach it. **It only reads.** It cannot switch a light. Without a
gateway, you need nothing from this section. The newer hub DIRIGERA works in another way and is not supported.

Before you start:

- **This data shows habits:** when somebody is at home, awake or away. All users of the web app see the current
  state, so ask everybody who lives with you. You can leave lights out.
- You need the IP address of the gateway and the security code on the label under it. In your router, set that
  the gateway always gets the same address.
- The key that this creates could also switch lights, because the gateway has no key that can only read. Only our
  program limits itself. So nobody else may get this key.

Then, on the Pi:

1. Update the server: `deploy/server.sh install`
2. Start the pairing in a terminal:

   ```sh
   deploy/server.sh pair-ikea
   ```

3. Enter the address.
4. Type the security code. You cannot see it. It is used once and not saved.
5. Choose a room and a name for each light. Use the same names of rooms as for the sensors, so that the web app
   shows everything of a room together. A minus sign as the room leaves a light out.

   The number next to each name tells two lights apart that have the same name in the IKEA app. To find out which
   one is which, stop with Ctrl+C, rename one in the app for a moment, and run the command again. Then
   keep the pairing.

If the gateway does not accept the code, check it: upper and lower case matter. If there is no answer, check the
address, and restart the gateway.

| Task | Command |
|---|---|
| Choose the lights again, or change the address | `deploy/server.sh pair-ikea`, and keep the pairing |
| Is it running? | `deploy/server.sh status` |
| Messages of this program, without names and states | `sudo docker logs -f home-control-room-ikea-1` |
| Stop it and delete the key | `deploy/server.sh unpair-ikea` |

The program asks the gateway once a minute, so a change appears after about a minute. "Not reachable" often means that
a light has no power, for example because of a wall switch. The gateway then still remembers the last state, but
the web app does not show it as if it were true.

The gateway is said to forget a key that was not used for about 6 weeks. If the web app shows only old states,
look at the messages of the program. If they say so, run `pair-ikea` again and do not keep the pairing.
After a new pairing, no new states arrive until you have chosen all lights again. Until then, the web app shows the
last states, with their time. The names from before are only suggestions. Check each one, because a gateway that
was reset can give its numbers to other lights. A room that only had lights and gets another name, or is left
out, is still shown for 7 days.

`unpair-ikea` deletes our key, but **our name stays in the gateway.** Nobody can use it without the key. We know
no way to remove only this name. If somebody else may have the key, only a reset of the gateway helps for sure, and
this removes your lights from it too. States that are already stored stay until they are too old.
`uninstall --delete-data` removes the pairing too, and `uninstall` alone keeps it.

An update also brings a new version of this program. If it does not run, the update still works, and the
script says what is wrong. The rest of the server does not need it.

The key and the address are in `/etc/home-control-room/ikea/`. Only the administrator and this container can read
them. They are not in a backup of the database, so on a new Pi, pair again. The states of the lights are in the
database and its backups, but never in a ticket or a log.

This was never tested with a real gateway until now. The reasons for all this are in
[decision 0013](docs/decisions/0013-ikea.md).

### How long data is kept

| Data | Kept |
|---|---|
| Readings and heating values in the database | 365 days. Change `READINGS_RETENTION_DAYS` in `.env`, at least 31 |
| States of lights in the database | as long as readings. There is only a new row when something changes, or after a pause |
| Readings that wait in the broker while the database is down | until they are stored, up to 50 000. That is 3 days for 10 sensors, 2 with the heating of 7 rooms, or 30 hours with 10 lights as well |
| Readings that wait in the collector while the broker is down | up to 6000. That is 10 hours for 10 sensors |
| Sessions of the web app | 7 days without use, 30 days at most |
| Known browsers, without a name or address | 180 days after the last login, 20 for each user |
| Network addresses of failed logins | about 15 minutes |
| Tickets, their comments, users and the audit log | for ever. Users can be set to inactive |
| Log of each container, without readings | the last 15 MB |
| Backups | until you delete them |

With 10 sensors, a year of readings needs about 500 MB, and the heating of 7 rooms about 370 MB. 10 lights
that change 20 times a day need about 10 MB. Old readings are deleted once a day, but only if the clock of
the Pi was not set during the last hour. Otherwise a wrong clock could delete all of them. A room also keeps
them as long as its humidity could not be checked. The log of the worker then says so once a day.

### Uninstall

```sh
deploy/server.sh uninstall                  # keeps the readings, passwords and the certificate
deploy/server.sh uninstall --delete-data    # deletes them too, but not your backups
```

Afterwards, remove the certificate from your devices, as in the [guide](docs/guides/phone.en.md), and
the rule of the firewall: `sudo ufw delete allow from YOUR_NETWORK to any port 443 proto tcp`

The collector keeps running and only prints its readings again.

## Output

One JSON line per sensor every 60 seconds on stdout:

```json
{"time": "2030-01-01T00:00:58Z", "room": "bedroom", "temperature": 20.5, "humidity": 14.9, "battery": 100, "rssi": -61}
```

| Field | Meaning |
|---|---|
| `time` | When the reading was received, in UTC |
| `temperature` | °C |
| `humidity` | % relative humidity |
| `battery` | % |
| `rssi` | Signal strength in dBm |

A sensor with stable values still prints a line every 60 seconds. There is no line only
if no valid advertisement arrived since the last one.

Messages go to stderr:

- A sensor is silent for 10 minutes, or was never seen within 10 minutes after the
  start. This is logged once per silent period, and again when the sensor is back.
- A sensor sends invalid data or reports an error, and again after 10 minutes without
  invalid data.
- Another device uses the name of a sensor, or its readings jump too far. This is logged once, and
  again only after 10 minutes without it. The log never contains the rejected values.
- With `--debug`: the reception per room, see above.
- With a [server](#server): when the connection to it is lost or works again.

## Web app

The web app in [web/](web) shows the rooms and the tickets, and admins manage users in it. It is in English and
German, works on phones and computers, and can be installed. Why it is built this way is in
[decision 0003](docs/decisions/0003-web-app.md).

You need Node.js 24.24.0 or newer, and Google Chrome for the browser tests.

```sh
cd web
npm ci --ignore-scripts
npm run dev
```

This starts the app with invented rooms, tickets and users. The backend is not needed: a mock in
[web/mock/](web/mock) follows [docs/api.md](docs/api.md). Log in as `alex` (admin), `sam`
(resident) or `kim` (with a temporary password). The passwords are in
[web/mock/api.ts](web/mock/api.ts) and work only there.

| Task | Command |
|---|---|
| All checks, like in GitHub Actions | `npm run check` |
| Unit tests | `npm test` |
| Build to `web/dist` | `npm run build` |
| Show the build with invented data and the real security policy | `npm run preview` |
| Browser tests of the build | `npm run test:e2e` |
| The same with the browser of the iPhone, or with Firefox | `npm run test:webkit`, `npm run test:firefox` |
| Correct the formatting | `npm run format` |
| Draw the icons again | `npm run icons` |
| Take the pictures of this README again, after a build | `npm run screenshots` |

The tests with WebKit and Firefox first need `npx playwright install webkit firefox`, about 600 MB on the disk.

The basic browser tests also run against the real backend. They change nothing there, except that
they log in and out, and leave no files behind, because these would contain the password and the
session. With the [demo](#try-it-without-a-pi):

```sh
../deploy/server.sh demo
HCR_BASE_URL=http://127.0.0.1:8081 HCR_USERNAME=alex \
    HCR_PASSWORD=$(<../secrets/demo/demo_admin_password) npm run test:e2e
```

## Development

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest
```

This repository is public, and everything that was pushed once stays public. Turn on the search
for private data before each push, once per clone:

```sh
git config core.hooksPath .githooks
```

It finds typical patterns only, so still look at your changes yourself. Passwords in tests must
contain the word `invented`, and invented readings use the years from 2029 to 2039.

Some tests need `dbus-daemon` and are skipped without it. On a Mac, set `DBUS_DAEMON` to its
path. They use a private D-Bus and a fake BlueZ service, never real Bluetooth.

The tests of the database need an empty PostgreSQL 18 and are skipped without it. They create
databases and a role there, so never use the database of your server:

```sh
docker run --rm -d --name hcr-test-db -p 127.0.0.1:55432:5432 \
  -e POSTGRES_HOST_AUTH_METHOD=trust postgres:18-alpine
TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:55432/postgres uv run pytest
docker stop hcr-test-db
```

After a change of the web API, renew its description. A test fails if you forget it:

```sh
uv run python -m home_control_room.server.api.openapi
```

GitHub Actions runs the same checks for every pull request. It also installs, updates and
uninstalls the [collector service](tests/deploy/test_service.sh) and the
[server](tests/deploy/test_server.sh), lets [updates and restores](tests/deploy/test_update.sh)
fail, tries the [firewall and the certificate](tests/deploy/test_https.sh) from invented networks, and
opens the web app of the real server in the [browsers of the phones](tests/deploy/test_browsers.sh), on
throwaway Debian 13 systems. Never run these tests directly on your Pi. On another computer
with Docker, this script creates such a system and removes it again. It needs a privileged container:

```sh
tests/deploy/in_throwaway_system.sh test_server.sh
tests/deploy/in_throwaway_system.sh test_update.sh updates
tests/deploy/in_throwaway_system.sh test_update.sh restores
tests/deploy/in_throwaway_system.sh test_update.sh interruptions
tests/deploy/in_throwaway_system.sh test_update.sh old-port
tests/deploy/in_throwaway_system.sh test_https.sh network
tests/deploy/in_throwaway_system.sh test_https.sh authority
tests/deploy/in_throwaway_system.sh test_browsers.sh
tests/deploy/in_throwaway_system.sh test_bosch.sh
tests/deploy/in_throwaway_system.sh test_ikea.sh
```

[test_bosch.sh](tests/deploy/test_bosch.sh) pairs the server with an invented Bosch controller, which the
demo and the other tests use too. [test_ikea.sh](tests/deploy/test_ikea.sh) does the same with an invented
IKEA gateway.

A new table in the database needs a decision: is its content part of a backup? Add it to one of the two
lists in [backup.py](src/home_control_room/server/backup.py), with the number of its migration. A test
fails until you have done this. A new right of a program, or a new column that it can read, needs a
statement in [self_test.py](src/home_control_room/server/self_test.py).
