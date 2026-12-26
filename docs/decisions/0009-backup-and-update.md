# 0009: Backup, update and the way back

Date: 2026-12-26. Status: proposed by a developer, open for the Product Owner.

A review found that a restore could lose data: `pg_restore` ran any SQL that was in the file, a backup
without the audit log or without the rights of the programs was accepted, and the old data was deleted
before the programs ran with the new one. An update that failed left half an installation.

The commands are in the [README](../../README.md#backup-and-restore).

| Decision | Why | Not chosen |
|---|---|---|
| A format of our own: a compressed tar file with a manifest and the data of each table as text | It contains no SQL, so a file cannot run commands. About 400 lines with the standard library | `pg_dump` and `pg_restore`, whose files are programs |
| The tables come from our migrations. All names come from there too, never from the file | A backup cannot leave out a table, a right or a trigger | Trusting the file |
| All tables are read from one snapshot, and the manifest has the number of rows and a SHA-256 for each | The programs go on working during a backup. Damaged files are noticed | Stopping the programs |
| Two lists in `backup.py` say which tables are saved. A table in neither list is an error | A new table cannot be forgotten silently | Saving everything, or a list of exceptions |
| A restore fills a second database. The old one gets another name and is deleted only after all programs run | Every error and interruption leaves at least one complete copy | Replacing it at once |
| Before the programs start, each one tries its real statements with its own login, and leaves nothing behind | "The database answers" does not show a missing right | Only the health check |
| The worker starts last | The broker forgets a reading as soon as the worker has stored it, also if we then return to the old data | All at the same time |
| All missing migrations run in one transaction | A failed update changes nothing | One transaction for each |
| An update that changes tables makes a backup first, while the programs are stopped | This is the way back, and nothing is missing in it | Asking the user to think of it |
| `data/installed/` keeps the settings of the last version that ran, and its image keeps the tag `installed` | A failed update can return to it without Git and without a build | Building the old version again |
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
- If a restore fails only after the worker has started, the readings that it stored in these seconds are
  lost, because they are only in the database that is thrown away. The log of the collector still has them.
- A failed update returns to the old settings, but `.env` keeps the new ones, so that you can correct
  them. If you must go back to the old version, the script also prints how to get the old ones.
- An update or restore needs some seconds to a few minutes without the web app. Readings wait.
- An interrupted restore can leave a database with a name like `hcr_replaced_20300101_120000`. It has the
  data from before, and the next successful `install` or `restore` deletes it.
- Only versions since this decision can be restored this way.
