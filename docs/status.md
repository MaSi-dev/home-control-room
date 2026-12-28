# Status

As of 2026-12-28. The parts A to G are merged into `develop`, with **simulated data only**. Nothing was tested
on a real Pi, with real sensors or with real devices yet. **Nothing of it is in `main`**: the Product Owner
accepts it after the test on the Pi.

## What is in `develop`

| Part | Pull request | What it brings |
|---|---|---|
| A Review of all of `develop` | [#12](https://github.com/MaSi-dev/home-control-room/pull/12), [#13](https://github.com/MaSi-dev/home-control-room/pull/13), [#11](https://github.com/MaSi-dev/home-control-room/pull/11) | Separate database roles, safe backup, restore, update and way back, and a limit for logins. Nobody else can lock out a browser in which you have logged in before, see [0007](decisions/0007-login-limit.md) |
| B HTTPS at home | [#16](https://github.com/MaSi-dev/home-control-room/pull/16) | Caddy with its own certificate authority, only for the home network |
| C Ticket rules | [#14](https://github.com/MaSi-dev/home-control-room/pull/14) | Average over 30 minutes, a pause after a closing, reopening with a reason |
| D Mould risk | [#15](https://github.com/MaSi-dev/home-control-room/pull/15) | An estimate for each room, with advice about airing |
| E Bosch heating | [#17](https://github.com/MaSi-dev/home-control-room/pull/17) | Temperature, target temperature and valve, read-only |
| F IKEA lights | [#18](https://github.com/MaSi-dev/home-control-room/pull/18) | On or off, brightness and reachable, read-only |
| G AI adviser | [#23](https://github.com/MaSi-dev/home-control-room/pull/23) | A design, no code |
| Tabs of the web app | [#21](https://github.com/MaSi-dev/home-control-room/pull/21), [#25](https://github.com/MaSi-dev/home-control-room/pull/25) | A message between two tabs could come too late, and then hide why a login failed. Found through tests that failed once |

## Reviews

GPT-6.3 Astra reviewed the parts and accepted all of them, without open high or medium findings, except for
these two:

- **[#16](https://github.com/MaSi-dev/home-control-room/pull/16), HTTPS:** a safety filter of OpenAI stopped the check of the last fixes. There was a separate
  security review without critical, high or medium findings, and the Product Owner decided to merge it.
- **[#22](https://github.com/MaSi-dev/home-control-room/pull/22), three small improvements of HTTPS:** the same filter stopped this review, so it is **not merged**.
  It waits for a decision of the Product Owner.

For [#13](https://github.com/MaSi-dev/home-control-room/pull/13), Astra checked correctness and reliability. The filter stopped the security part.

## Try the demo

You need Docker. This starts everything with invented data and prints the address and the logins:

```sh
deploy/server.sh demo
```

Open http://127.0.0.1:8081 in Chrome, Edge or Firefox, **not in Safari**. `deploy/server.sh demo-stop`
removes it again. What to look at: the ticket of the bathroom, the suspicious bedroom, the risk of mould, the
heating and the lights, and as admin the users, the limits of a room and the log.

## New installation on the Pi

Nothing is installed on the Pi yet. Do this in order. The [README](../README.md) explains each step.
**Mac** means a terminal on your computer, **Pi** the SSH connection to the Pi.

1. **Pi:** Raspberry Pi OS (64-bit) based on Debian 13. Install [uv](https://docs.astral.sh/uv/) 0.14.0 or newer,
   and the packages:

   ```sh
   sudo apt update && sudo apt install git docker.io docker-compose ufw
   ```

2. **Pi:** get the code. It is only in `develop`:

   ```sh
   git clone --branch develop https://github.com/MaSi-dev/home-control-room.git
   cd home-control-room
   uv sync --locked --no-dev
   ```

3. **Pi:** find the [names and addresses of the sensors](../README.md#read-real-sensors), and enter them with the
   rooms in `config.local.yaml`. Never show them to anyone, also not to an AI. Then:

   ```sh
   uv run --no-dev govee-collector --check-config
   deploy/govee-service.sh install
   sudo journalctl --namespace=govee-collector -f
   ```

   Each sensor must show a reading within about 2 minutes.
4. **Pi:** the server and the first user:

   ```sh
   deploy/server.sh install
   deploy/server.sh create-admin
   deploy/server.sh status
   ```

5. **Pi and Mac:** the [firewall](../README.md#firewall), in exactly this order, or SSH is blocked. Keep two
   connections open until the end of this step. If `sudo ufw status numbered` shows an old rule for SSH, for
   example `OpenSSH`, it also lets you in if your new rule is wrong. So the test counts only without it:
   - **Pi:** compare the network in your new rule once more with the first address of `echo $SSH_CONNECTION`.
   - **Pi:** delete the old rule, for example with `sudo ufw delete allow OpenSSH`.
   - **Mac:** make a new connection with `ssh -4 USER@PI`. If it does not work, run `sudo ufw disable` in an open
     connection, and correct the rule. Close the other connections only when a new one works.
6. **Pi:** `deploy/server.sh certificate`. Then install the certificate on each phone and computer:
   [English](guides/phone.en.md), [Deutsch](guides/phone.de.md). Open the address that `install` has shown.
7. **Pi:** save the key of the certificate and the first data. Both commands show the name of the file:

   ```sh
   deploy/server.sh backup-authority
   deploy/server.sh backup
   ```

   **Mac:** copy both files to your computer with `scp`, before you go on.

   **Pi:** then try a restore once, now while the server is new. **A restore replaces everything. All readings and
   changes after the backup are lost,** here those of a few minutes. Later, do this only if you need it:

   ```sh
   deploy/server.sh restore data/backups/FILE
   ```

8. **Pi:** check that readings return by themselves after
   - `sudo systemctl restart bluetooth`, within about 2 minutes
   - `sudo reboot`
   - taking the batteries out of a sensor, waiting for the warning after 10 minutes, and putting them back in
9. **Pi:** `free -m` shows how much memory is left.
10. Let it run for some days. **Look for rooms that are wrongly suspicious**, for example after a shower or
    with an open window, and for tickets that open too often.
11. Only then, one after the other: [Bosch](../README.md#heating-with-a-bosch-controller) and
    [IKEA](../README.md#lights-from-an-ikea-gateway). Read the terms of Bosch before.

## Not tested

- A real Pi, its SD card and Raspberry Pi OS. The tests use Debian 13, also with an ARM processor.
- A real power failure. The tests kill the programs at many different moments.
- Real iPhones and Android phones, and Safari on a Mac with the certificate installed. The tests use the
  browser engines WebKit, Firefox and Chromium at the size of a phone.
- A real Bosch controller. Its certificate may not pass our strict check. Then nothing is sent, and we must
  decide again.
- A real IKEA gateway.
- A real screen reader.
- **The security of #13 has no complete independent review**, see [above](#reviews). Our own tests cover damaged
  backups, rights of files and links in folders.

## Known limits

Each [decision record](decisions) lists its own. The most important ones:

- An ordinary shower of 10 minutes opens a ticket. The limits of each room can be changed.
- In three rare cases after the clock was set, the highest humidity of a ticket can be wrong. The Product Owner
  accepted this, see [0008](decisions/0008-ticket-rules.md).
- After the clock of the Pi was wrong, for example after a power failure without network, the check of each
  room begins again. A ticket can then come too early, or up to an hour and a half late. A battery for the
  clock of the Pi 5 makes this rare.
- The risk of mould is an estimate. In summer and in well insulated buildings it is too high.
- After an update that failed and had changed tables, the server stays stopped until somebody decides.
- The keys for Bosch and IKEA could also change devices if somebody steals them, because both have no key that
  can only read.
- The states of lights show habits, such as when nobody is at home.
- The roadmap still asks to check [two things](roadmap.md#to-check-with-the-real-sensors) with real sensors.

## Decisions for the Product Owner

1. [#22](https://github.com/MaSi-dev/home-control-room/pull/22): merge it without the review of Astra, as [#16](https://github.com/MaSi-dev/home-control-room/pull/16)?
2. Accept each part, after the test on the Pi, and then merge `develop` into `main`.
3. Accept the [decisions](decisions). New are 0007 to 0014.
4. AI adviser ([0014](decisions/0014-ai-adviser.md)): which AI service and account, a monthly limit for the
   costs, whether only admins approve a change of the heating, and whether a medium mould risk also forbids to
   lower it.
5. Access from outside the home is still open.

Not started, as ordered: camera, trip mode, phone alerts, switching any device, and AI code.
