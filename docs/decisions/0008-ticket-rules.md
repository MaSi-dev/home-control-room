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
| Whether the room was dry since the closing is read from the stored readings. Only a correction of the clock stores the answer | Right after an interruption too, and nothing can contradict it | Always store a mark |
| The room remembers when a person last closed or reopened a ticket. A closing by the system deletes this | The order counts. With a wrong clock, an older closing can have a later time | Look for the latest time in the history |
| The room also remembers the end of the pause. If the clock is set forward, both times move with it. If it is set back, the pause ends 12 hours later at most | The 12 hours neither disappear nor get longer than from then on | Only trust the times |
| When the clock was set, the worker first looks whether the room was dry since the closing. If it was, the pause is over and stays over | Afterwards, the times of the closing and of the readings do not fit together any more | Look again later. A closing that moved would then be later than the dry readings |
| If a stored reading has a later time than a closing, it is from before it | This happens after the clock was set back. Dry readings from before the closing must not end the pause | Compare only the times |
| After the clock was set back, up to about one hour of old readings has the same times as the new ones. They open and close no ticket | Humid readings from before the closing would open a ticket in a dry room | Use the mixed readings |
| If the clock is set back to before the first reading that counts for a ticket, its highest humidity counts from then on. `opened_at` stays | Otherwise no new value would count until the wrong time comes | Change `opened_at`. It is in the history |
| Two moments count when the readings with a wrong time are marked, see [0006](0006-humidity-tickets.md). Readings are right from the first moment on in which the clock could be trusted. What a person did is right until the marking itself, which can work much later | A closing or a reopening in between keeps its time, and all readings since the first moment count for the pause, the average and the highest humidity | One moment for everything. Real dry readings or a real closing would be lost |
| After the clock was set, these times are corrected before the next reading is stored | Afterwards nobody can tell old and new readings with the same times apart | Together with the check of the rooms |
| The highest humidity from the opening stays, also if its readings are marked as wrong later. Later values count only while their readings are not marked | The humidity was real, only its time was wrong, and it is the reason for the ticket | Set it back |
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
- The worker must run to notice that the clock was set. If the computer starts with a clock that is
  behind, a person closes a ticket, and the clock is set forward while the worker does not run, the
  pause can end too early. The same is true if the computer starts again between the closing and the
  correction of the clock.
- If the clock is set back while the worker does not run, it notices this only after an hour, from the
  times that are then in the future. Until then, the highest humidity of an open ticket can be too low,
  and old readings of the same times can still count for the average.
  If a person closed the ticket with the wrong clock, and this time comes before a late marking, only
  dry readings from after it end the pause.
- If the times cannot be corrected at once, for example because a room is locked, the worker tries again
  each minute and stores readings in the meantime. Such a dry reading or high value can be lost.
- After the clock was set back, a room with old readings of the same times needs new ones for its next
  ticket. So this can open up to about an hour and a half later.
- If the clock is set back, the room was more humid before the ticket than since its opening, and these
  times come again, new values count for the highest humidity only after them. Nobody could tell the
  two apart. This lasts one hour at most.
- If a ticket stays open for longer than the readings are kept, a high value from the deleted readings
  is lost, except those that opened it.
- With a longer time after a change of the limits, the average can include a time in which there already
  was a ticket.
