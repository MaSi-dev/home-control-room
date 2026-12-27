# 0009: Backup, update and the way back

Date: 2026-12-26. Status: proposed by a developer, open for the Product Owner.

A review found that a restore could lose data: `pg_restore` ran any SQL that was in the file, a backup
without the audit log or without the rights of the programs was accepted, and the old data was deleted
before the programs ran with the new one. An update that failed left half an installation.

A second review found cases in which the web app was open too early, a message was wrong, or a
strange file was accepted.

The commands are in the [README](../../README.md#backup-and-restore).

## An update or restore is one transaction

1. **Prepare:** copy the backup into a private file, build the new version, download the images
   of the other programs, and check space and port.
2. **Start closed:** the proxy stops before anything changes, and nobody else can reach the API. The
   worker connects but leaves all readings in the broker. So nothing that somebody enters or measures can
   get lost.
3. **Check:** each program tries its rights. At the end, all containers must still be the ones that were
   started, without a restart in between, and healthy. The proxy starts for a moment in a container without
   a network, with its real settings and certificate, and opens the web app from inside. After that, the
   containers are checked once more, because a program can stop while the proxy is tried.
4. **Commit:** the link `data/installed` changes to the new version, which is one step. Before it, every
   error and interruption leads back. After it, nothing is undone. The exception is an update that
   already changed the tables: then the server stays stopped until the user decides.
5. **Open:** start the proxy and let the worker store readings.
6. **Clean up:** delete the replaced database, the old version and a replaced certificate authority.

After an interruption, the next `install` or `restore` compares the link with the file
`data/restoring`, which says what the restore was doing. So it knows which data is right, and says it.

## Decisions

| Decision | Why | Not chosen |
|---|---|---|
| A format of our own: a compressed tar file with a manifest and the data of each table as text | It contains no SQL, so a file cannot run commands. It needs only the standard library | `pg_dump` and `pg_restore`, whose files are programs |
| The tables come from our migrations. All names come from there too, never from the file | A backup cannot leave out a table, a right or a trigger | Trusting the file |
| We read the few tar headers ourselves, and accept only the files that must be there | `tarfile` follows headers of any size, and ignores a second backup behind the first one | Trusting `tarfile` |
| All tables are read from one snapshot, and the manifest has the number of rows and a SHA-256 for each | The programs go on working during a backup. Damaged files are noticed | Stopping the programs |
| Two lists in `backup.py` say which tables are saved, and since which version they exist. Another table or a missing one is an error | A new table cannot be forgotten silently, and a damaged database does not look saved | Saving everything, or a list of exceptions |
| A restore fills a second database. The old one gets another name and is deleted only after the commit | Every error and interruption leaves at least one complete copy | Replacing it at once |
| Before the programs start, each one tries its real statements with its own login, and leaves nothing behind | "The database answers" does not show a missing right | Only the health check |
| The worker has a closed mode | The broker forgets a reading as soon as the worker has confirmed it, also if we then return to the old data | Starting the worker without a check, or losing the readings |
| The proxy is tried before the commit | An error after it is not undone, and the web app would stay closed. `caddy validate` would not notice a certificate that cannot be used, or a socket without access | Only `caddy validate` |
| Each version names its certificate authority, so both become final in the same step | Nothing must be brought back, also if Docker fails or the power is lost. See [0010](0010-https.md) | Exchanging two folders, and back after an error |
| All missing migrations run in one transaction | A failed update changes nothing | One transaction for each |
| An update that changes tables makes a backup first, while the programs are stopped | This is the way back, and nothing is missing in it | Asking the user to think of it |
| Each version has a folder in `data/versions/` with its settings, and an image with the same name | A failed update can return to it without Git and without a build, and one link says which version is right | Building the old version again, or one folder that is replaced in several steps |
| The folder of the installed version says which backup leads back to it | After two failed updates, the newest backup belongs to neither of the versions that ran | The newest backup |
| The way back to older tables is a restore with the older version | One way for everything, which the tests cover | Migrations backwards, which nobody tests |
| No signature | The key would be on the same Pi. Whoever can change files there can also use the key | A signature that only looks safe |

## Memory

The limits in `compose.yaml` stay as they are. Measured on 2026-12-26 on a virtual Debian 13 arm64
machine with 4 GB, with invented readings of 6 rooms for one year (3.15 million), under heavy load:

| Container | Highest use | Limit |
|---|---|---|
| `db` | 125 MB | 384 MB |
| `api` | 190 MB | 320 MB |
| `worker` | 28 MB | 128 MB |
| `mqtt`, with 21 000 waiting messages | 23 MB | 96 MB |

The whole server needed about 370 MB.

The same year of readings, on this machine without other load:

| Step | Time | Highest use, limit 128 MB |
|---|---|---|
| Save | 5 s | 38 MB |
| Read the file again and check it | 1 s | 31 MB |
| Load into the second database | 40 s | 36 MB |

The file had 11 MB and each database 383 MB. Real readings are less regular than invented ones, so a real
file is larger. While it loads, the database fills its limit with files that it can give back at any time.
A Pi with an SD card is slower.

## Known limits

- Whoever can change a backup can change the data, for example add an admin. Backups must be kept as safe
  as the Pi.
- After an update that changed the tables, going back loses everything since the backup.
- A failed update returns to the old settings, but `.env` keeps the new ones, so that you can correct
  them. If you must go back to the old version, the script also prints how to get the old ones.
- An update or restore needs some seconds to a few minutes without the web app. Readings wait.
- An interrupted restore can leave a database with a name like `hcr_replaced_20300101_120000`. The next
  `install` either makes it the active data again, or says that it is old and deletes it at the end.
- The check cannot open port 443, because the devices could already come in there. If another program
  takes this port in the last seconds, the web app stays closed until the next `install`.
- Only versions since this decision can be restored this way.
- A backup needs exactly the tables, columns and types that our migrations make. If somebody changes them by
  hand, `backup` stops and says so, and an update that needs a backup too. It does not notice other changes, for
  example of a rule for the values. Then a restore can fail, and the data from before stays.
- If the file `data/restoring` cannot be read, or its checksum is wrong, nobody knows which data is the right
  one. Then the script stops and deletes nothing, until the file is repaired.
- An older version of the script can read the first line of `data/restoring`, but does not check the second
  one, which is the checksum.
- The script notes its temporary files in `data/unfinished` and deletes only these. If a file of somebody else
  has this name, it stays, and the script asks to move it. If it is killed in the moment
  between creating and noting one, an empty file stays.
