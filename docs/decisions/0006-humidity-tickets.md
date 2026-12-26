# 0006: Humidity tickets

Date: 2026-12-25. Status: partly replaced by [0008](0008-ticket-rules.md), see the points that are
marked with (replaced).

The Product Owner ordered: one ticket per room, opened above 65 % for 30 minutes (replaced), closed
below 60 % for 30 minutes, with limits per room. The exact rules are in
[api.md](../api.md#when-tickets-open-and-close). These choices came up while building.

| Decision | Why | Not chosen |
|---|---|---|
| The worker checks the stored readings once a minute | One program, and it uses the times of the readings | A check for each message, or another container |
| Each room remembers until which reading it was checked, and new readings are checked in order | The result after an interruption is the same as without one, and no reading is checked twice | Look only at the last 30 minutes |
| This time is stored after each check with new readings, one small change per room and minute | Otherwise changed limits or late readings could change what was already decided | Store it only every 5 minutes |
| The worker checks one room at a time, and takes new messages in between | A room that is locked delays them by 0.2 seconds at most | A second thread |
| After the clock was set back, the check waits. When the clock was not set for an hour, the worker marks all readings from the future as wrong and goes on | At first, nobody can know which time is wrong. After a start without network, it is often the new one, and is soon corrected | A fixed limit in minutes, or deleting the readings |
| The same happens to readings that are more than 5 minutes ahead, also if the clock was never set back | The worker stores them while it does not trust the clock, see [0001](0001-storage.md). They must not open a ticket when their time really comes | Refusing them, which could lose right readings |
| All of them are marked in one transaction, before any room is checked. For 50 000 readings, this takes 0.2 seconds on the test machine | After an interruption, the rest could become the past and open a ticket | Small steps |
| "From the future" means later than the first moment in which the clock was not set for an hour. This moment stays the same if the marking fails, or if the database is down then, and works only later. The worker remembers what it has stored since, and does not mark it | Otherwise the time of some wrong readings comes before the next try, and they look real | The time of each try |
| The pause, the reopening and the start of an open ticket are corrected together with the marking, see [0008](0008-ticket-rules.md) | They are compared with the readings, so both must fit together at any time | Two steps |
| They are marked in the first round in which the clock can be trusted, before new messages are stored. If this fails, the worker tries again after a second, and stores readings in the meantime | Until then, the app shows such a reading as the current one when its time comes | With the next check, up to a minute later |
| Marked readings are never shown or counted, also not in the charts. Only a real reading with the same time replaces a marked one: its time must not be in the future, and its values must be different | A wrong value must not look like the current one, or hide a real one. The same values are only the same message again, which the broker may send at any time | Showing them with a mark, or replacing them with every message |
| A room with old readings that were not checked keeps them | Deleting could remove a series before it opened a ticket | Delete them anyway |
| (replaced) The highest humidity is read again once, when the ticket opens and when it closes | It includes older parts of the series and late readings | Read all readings of the ticket each minute |
| A gap of 10 minutes ends a series, as for a silent sensor | Nobody knows what happened in the gap | Assume that nothing changed |
| (replaced) A ticket that a person closed stays closed, and only later readings count | Otherwise a new one would open a minute later | A pause for some hours |
| The system closes a ticket in every status, also "on hold" | The order says so, and it is the simplest rule | Ask the assignee |
| The database allows one open ticket per room, and one lock per room | Also true with two workers or a mistake in the program | A rule only in the program |
| The history and the audit log are separate | Everyone sees the history, only admins the log. It has no comments | One table for both |
| The history can only grow, as the audit log | Nobody can change what somebody wrote | Editing comments |
| A change needs the `version` that the person saw | Two people do not overwrite each other | The last one wins |
| The highest humidity and the limits at the opening are stored in the ticket | Readings are deleted after a year, and limits change | Calculate them each time |
| (replaced) The target time is calculated from the opening and the priority | It cannot contradict them | Store it |
| All rooms start with the moment of the update, also those that become known later. The database keeps it as a default value, so it is also in a backup | The old readings would create many tickets that nobody needs | Check the past |
| All connections to the database use UTC | In another time zone, a series of 30 minutes would count as 90 or none when summer time begins or ends | Convert each time |

## Known limits

- A room that stays between the two limits keeps its ticket open. This follows from the order.
- (replaced) A single reading at or under the limit starts the 30 minutes again. So a room whose
  humidity moves around 65 % may get no ticket.
- While a sensor is silent or suspicious, its ticket stays as it is, also for days.
- Lower limits do not open a ticket for readings that were already checked. The next reading does,
  if the series is long enough.
- Readings that arrive late, from a time that was already checked, open no ticket. This can only
  happen if the collector sends old readings after newer ones.
- **After the clock was set back, tickets can pause for about an hour**, and longer if the worker is
  started again in this time. If the clock was too slow for more than an hour, for example without
  network, the readings from after that time are marked as wrong, although they are right. They count
  for no ticket and are in no chart. They stay in the database, with the mark.
- **Wrong readings can open a ticket if the worker does not run long enough.** They are marked after
  the worker has run for an hour with a steady clock. If it stops before, and starts again only when
  the time of these readings is over, they look like normal ones. The same is true for readings that
  are less than an hour ahead when the clock is corrected.
- A wrong reading can be shown as the current one for a moment. This can only happen if its time falls
  exactly between the end of the hour and the marking. Normally this is about a second, and longer only
  if the database is locked or the worker does not run at that moment.
- Wrong messages that were never stored before, for example because the database was down, look real
  if they arrive only when their time is over.
- If a real reading has the same time and the same values as a marked one, it counts as the same message
  and stays marked.
- After the clock was set back, a warning about a suspicious sensor from the wrong time can hide new
  warnings, for up to an hour.
- Tickets from a time in which the clock was wrong keep their wrong times. If such a ticket is still
  open when the clock is right again, it is closed with the time of its opening.
- A late peak from the time before the last `minutes` before the opening is not included in the
  highest humidity. While the ticket is open, a late peak is not visible yet.
- In the list of assignees, two people with the same name look the same. Only the audit log tells them
  apart. Give them different names.
- If a check fails for a room, for example because of a lock, the log of the worker shows it, and the
  next check a minute later tries again.
- The list and the history show the day and the time, but not the year.
- Nobody gets a message about a new or overdue ticket.

## Open for the Product Owner

All four are decided in [0008](0008-ticket-rules.md).

1. Are the target times right: 4, 8, 24 and 72 hours, and `medium` for each new ticket?
2. After a person closes a ticket and the room stays humid, a new one opens after another 30 minutes.
   Is this too often?
3. Tickets, comments and their history are never deleted. Should they be deleted some day?
4. A closed ticket cannot be opened again. Is a comment enough?
