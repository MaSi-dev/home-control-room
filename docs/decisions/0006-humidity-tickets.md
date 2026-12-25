# 0006: Humidity tickets

Date: 2026-12-25. Status: proposed by a developer, open for the Product Owner.

The Product Owner ordered: one ticket per room, opened above 65 % for 30 minutes, closed below 60 %
for 30 minutes, with limits per room. The exact rules are in
[api.md](../api.md#when-tickets-open-and-close). These choices came up while building.

| Decision | Why | Not chosen |
|---|---|---|
| The worker checks the stored readings once a minute | One program, and it uses the times of the readings | A check for each message, or another container |
| Each room remembers until which reading it was checked, and new readings are checked in order | The result after an interruption is the same as without one | Look only at the last 30 minutes |
| A gap of 10 minutes ends a series, as for a silent sensor | Nobody knows what happened in the gap | Assume that nothing changed |
| A ticket that a person closed stays closed, and only later readings count | Otherwise a new one would open a minute later | A pause for some hours |
| The system closes a ticket in every status, also "on hold" | The order says so, and it is the simplest rule | Ask the assignee |
| The database allows one open ticket per room, and one lock per room | Also true with two workers or a mistake in the program | A rule only in the program |
| The history and the audit log are separate | Everyone sees the history, only admins the log. It has no comments | One table for both |
| The history can only grow, as the audit log | Nobody can change what somebody wrote | Editing comments |
| A change needs the `version` that the person saw | Two people do not overwrite each other | The last one wins |
| The highest humidity and the limits at the opening are stored in the ticket | Readings are deleted after a year, and limits change | Calculate them each time |
| The target time is calculated from the opening and the priority | It cannot contradict them | Store it |
| The time until which a room was checked is stored only every 5 minutes, or with a ticket | Fewer writes to the SD card. A second check of the same readings changes nothing | Each minute |
| Existing rooms start with the moment of the update | The old readings would create many tickets that nobody needs | Check the past |

## Known limits

- A room that stays between the two limits keeps its ticket open. This follows from the order.
- A single reading at or under the limit starts the 30 minutes again. So a room whose humidity moves
  around 65 % may get no ticket.
- While a sensor is silent or suspicious, its ticket stays as it is, also for days.
- Lower limits do not open a ticket for readings that were already checked. The next reading does,
  if the series is long enough.
- Readings that arrive late, from a time that was already checked, open no ticket. This can only
  happen if the collector sends old readings after newer ones.
- If a check fails for a room, for example because of a lock, the log of the worker shows it, and the
  next check a minute later tries again.
- The list and the history show the day and the time, but not the year.
- Nobody gets a message about a new or overdue ticket.

## Open for the Product Owner

1. Are the target times right: 4, 8, 24 and 72 hours, and `medium` for each new ticket?
2. After a person closes a ticket and the room stays humid, a new one opens after another 30 minutes.
   Is this too often?
3. Tickets, comments and their history are never deleted. Should they be deleted some day?
4. A closed ticket cannot be opened again. Is a comment enough?
