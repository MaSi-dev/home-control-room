# 0008: Average, pause and reopening of tickets

Date: 2026-12-26. Status: ordered by the Product Owner. The details are proposed by the lead developer.

This replaces some points of [0006](0006-humidity-tickets.md). The exact rules are in
[api.md](../api.md#when-tickets-open-and-close).

## Ordered

1. A ticket opens when the average humidity over 30 minutes is above the limit of the room, with enough
   readings. One reading below the limit does not prevent it. The rule for closing stays.
2. After a person closed a ticket, a new one opens only if the humidity was below the closing limit in
   between, or after 12 hours.
3. A closed ticket can be reopened with a reason.
4. The target times stay 4, 8, 24 and 72 hours, and `medium` for a new ticket. Old tickets are never
   deleted.

## Details

| Decision | Why | Not chosen |
|---|---|---|
| The plain average of the readings | Easy to understand and to check. The collector sends one per minute | An average weighted by time |
| Enough readings: no 10 minutes without one, and one in at least half of the minutes | 10 minutes is also when a sensor counts as silent | A fixed number of readings |
| The sum of the last `minutes` moves along, with exact decimal numbers | A long backlog stays fast, and an average of exactly 65 % is not above it | Add everything up for each reading |
| Whether the room was dry since the closing is read from the stored readings | Right after an interruption too, and nothing can contradict it | Store a mark |
| The room remembers when a person last closed or reopened a ticket. A closing by the system deletes this | The order counts. With a wrong clock, an older closing can have a later time | Look for the latest time in the history |
| After the clock was set, the check of all rooms begins again: the pause is over, and only new readings count. An open ticket keeps its highest humidity. The same happens to a room with wrong times when they are marked an hour later, see [0006](0006-humidity-tickets.md) | One simple rule. It is rare, and every room still gets its tickets and closes them | Correct each time. This was tried, and had more and more special cases |
| After the first dry reading, the average begins again with it | Otherwise the humid time before would open a ticket as soon as somebody opens the window | All readings after the closing |
| Dry means below the current limit for closing | As for all rules, the current limits count | The limits in the ticket |
| The pause ends when the system closed a later ticket | Then the room was dry for 30 minutes | Always look at the last person |
| A reopened ticket is `in_progress` | Someone is taking care of it again | `new`, or the status before |
| The target time counts from the reopening | Otherwise each reopened ticket would be overdue at once | From the first opening |
| The highest humidity is calculated while the ticket is open, and stored once when it is closed. This is also in the audit log | Nothing in a ticket changes without an entry, and the worker writes less | A stored value that grows |
| The ticket remembers the first reading that counted for its opening | The closing uses the same readings as the opening, and none from before a closing by a person | Calculate it again from the limits |
| After a lost answer, the web app looks into the history for the own entry | The person sees that it worked, and no comment is there twice | "Someone else was faster" |
| Only readings after the reopening close the ticket | Otherwise the next dry reading would close it at once | All readings |
| A reopening locks the room first, as the check does | The two cannot make two open tickets, or wait for each other | Only the rule in the database |
| The reason is in the history, but not in the audit log | The same as for comments | Both |

## What this means for a shower

From the [simulated days](../../tests/server/test_simulated_days.py): 10 minutes of shower with up to
90 %, in a room with usually 55 %.

| Afterwards | Ticket opens | Ticket closes |
|---|---|---|
| window wide open for 15 minutes | 12 minutes after the beginning of the shower | after about 45 minutes |
| door open | 12 minutes | after about 1 hour and 35 minutes |
| nothing | 12 minutes | after about 3 and a half hours |

So an ordinary shower opens a ticket. A shower of 5 minutes with a wide open window does not. With a
time of 60 minutes for the bathroom, the ten minutes with a wide open window do not either.

## Known limits

- After a person closed a ticket, one dry reading is enough to end the pause. If the room is humid again
  right after it, a new ticket opens about 21 minutes later.
- A ticket can open while the room is already getting dry, because only the average counts. It can then
  close less than 30 minutes later.
- After a silence of the sensor or a pause that ended with a dry reading, the first ticket needs 21
  minutes with readings and not 30.
- A sensor that sends only every third minute never opens a ticket, but it can close one.
- If a person closes or reopens a ticket while the worker is stopped, readings from before that open and
  close nothing any more.
- After the clock was set, a ticket can open too early, because the pause is over, or up to about an hour
  and a half late. An open ticket can also close that late.
- After the clock was set back, old and new readings of the next hour have the same times. A high value
  from this time can be missing in the highest humidity of a ticket.
- If the check cannot begin again at once, for example because the database is busy, the worker tries it
  each minute and remembers the highest humidity until then. If the worker is stopped in this minute, it
  forgets it.
- **The highest humidity of a ticket can be wrong in three rare cases.** The Product Owner accepted them on
  2026-12-27. In all three, the clock of the Pi was set, and the correction after it could not run at once,
  because the database was busy. Only this one number is wrong, in the ticket and in the audit log. The
  readings are right, and the ticket opens and closes as it should.
  - **Too low:** a reading that arrives more than 60 seconds late in this time is forgotten.
  - **Of a reading that was not stored:** if two readings of a room have the same time, the database keeps only
    the first one. The worker can still count the second one.
  - **From after the closing:** a reading with a time up to a minute in the future can count, although the
    ticket closes before this time.
- After the clock was set back, an old high reading can also count if its time is exactly the one from which
  the counting begins again.
- If the old readings with a wrong time cannot be marked at once, for example because the database is busy,
  a few of them can count in the first 5 minutes after this hour. The worker tries it again each minute.
- If a ticket stays open for longer than the readings are kept, a high value from the deleted readings
  is lost, except those that opened it.
- With a longer time after a change of the limits, the average can include a time in which there already
  was a ticket.
