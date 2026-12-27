# 0014: AI adviser, human approval and action service

Date: 2026-12-27. Status: **design with the [decisions of the Product Owner](#decisions-of-the-product-owner).
Nothing of it is built,** and building it needs a new order.

The rule in [AGENTS.md](../../AGENTS.md) stays: the AI only suggests. Only the action service
controls devices, after human approval and within fixed limits.

## The idea in one picture

```mermaid
flowchart LR
    T[Ticket or a question<br/>from a fixed list] --> C[Context builder<br/>fixed rules choose the data]
    C --> A[AI adviser<br/>no tools, no device keys]
    A -->|text and one action<br/>from a fixed list| V[Checker<br/>fixed limits]
    V -->|not valid: thrown away| L[(Audit log)]
    V --> P[Proposal in the web app]
    P -->|a person approves<br/>exactly this| S[Action service<br/>checks everything again]
    P -->|rejected or expired| L
    S -->|the only one with device keys| D[Heating]
    S --> L
    E[Emergency stop] --> S
```

Each box is a program of its own, with its own role in the database and its own rights. So a mistake
or an attack in the adviser cannot reach a device. This needs separate roles for all programs, not
one shared role as in [0004](0004-backend.md).

**Without the adviser, everything else works as before.** It is off after the installation. No other
program waits for it, and tickets, limits and airing advice never need it.

| Program | May read | May write | Keys and network |
|---|---|---|---|
| Context builder | only the data listed below, and which rooms are excluded | the context | none |
| Checker | the answer of the adviser, released devices, limits, the stored target temperature, and the readings and room status for the [mould risk](#mould-risk-and-lowering-the-heating). It never gives any of this to the adviser | requests and proposals, audit log | none |
| Adviser | only the prepared context | only its answer | the key of the AI service, and only this one address |
| Backend | proposals and results | approvals, emergency stop, audit log | none |
| Action service | proposals, approvals, limits, the stop, the readings and room status, also for the mould risk, status and `version` of the ticket, whether the approver is still active and has the role | executions and results, audit log, through one fixed function in the database: a comment, a new ticket, or a new priority | device keys, only the addresses of the devices |

No program can change a proposal or an approval after it was saved. Database rights and triggers
enforce this, as for the audit log.

## Which model

| | Local model on the Pi 5 with 4 GB | Cloud model |
|---|---|---|
| Privacy | Best: nothing leaves the home | The context leaves the home. With the API of Anthropic it is normally deleted [within 30 days][retention], longer if a request looks like abuse. The terms must be read again before building |
| Cost | No fee, only power | For 3 suggestions a day with about 3000 tokens in and 1500 out: about 0.10 USD a month with Claude Haiku 5.5, 2 USD with Sonnet 5.6, 4 USD with Opus 5.6 (list prices of December 2026). Needs an account |
| Memory | In [one test on a Pi 5][pi], models with 1 to 1.7 billion parameters used 1.4 to 5.3 GB, and models with 3 billion 3.0 to 4.7 GB, depending on model and settings. Our server used about 0.4 GB at its peak in our test, and the system and Docker need their share | Almost none |
| Speed | In the same test about 10 tokens a second with 1 to 1.5 billion parameters, 5 with 3 billion. A short answer takes about half a minute, and the processor is busy | Usually a few seconds |
| Quality | **Not measured.** We expect simple summaries, and mistakes with numbers and in German | **Not measured.** We expect good texts in both languages. Can still be wrong |
| Without internet | Works | No suggestions. Everything else keeps working |

**Decision: a cloud model behind an interface that can be replaced, off by default.** We expect that
the local models that fit next to the server are too weak for advice that people should trust. This
is an assumption: before the first real use, a local and a cloud model are compared with 30 invented
tickets in both languages.

The interface is one function: the context below goes in, an answer in the fixed form comes out. There
is one small adapter for each model, and one that is simulated for tests. The rest of the system does
not know which one is used. Every adapter gets only the finished context, so another model never
sees more. If the model is off, slow, wrong or gone, the web app says that there is no suggestion.

Not chosen: a second, bigger computer at home (cost and power), and letting the model call tools by
itself (it would then need rights).

## Which data the AI may see

A list of what is allowed, not of what is forbidden. A fixed program builds the context; the model
cannot ask for more. People choose a question from a fixed list, such as "Why did this ticket open?"
or "What can I do now?". There is no free text field.

**This is all that may leave the home:**

| Allowed | In which form |
|---|---|
| Room | A neutral letter: room A, B, C. The letters are mixed again for each request, and the server translates them back |
| Temperature and humidity | For each room two averages: of the last 30 minutes and of the last 24 hours. No list of values and no time of day |
| Mould risk | low, medium, high or unknown |
| Ticket | Its type, such as "humidity", and for how many hours it has been open |

With it goes a fixed instruction from our code: the chosen question, the language of the answer and the
form of the answer. It is the same text for every home and contains no data.

**Never:** names, accounts, addresses, addresses of sensors, light states, presence, travel dates,
photos, or free text from users. Also nothing else that is not in the table, for example the name or
type of a room, times, comments, target temperatures, valves, priorities, assignees, serial numbers,
keys, the audit log and logins. A test compares the names of all fields with this table, so a new field
needs a change of this record.

This has two consequences:

- The model does not know the target temperature. So it can only suggest a **difference**, such as "1 °C
  less for 3 hours in room A". Our own program calculates the new value and checks it.
- The model knows nothing about lights, so it cannot suggest anything for them.

**What remains:** the AI service sees when a request arrives and from which internet connection, and a
high humidity can mean that somebody has just had a shower. So the adviser asks only when a person
presses a button, never by itself. An admin has to switch it on, sees the exact context of each request
in the web app, and can exclude single rooms.

## Protection against prompt injection

Prompt injection means that text in the data gives orders to the model. [OWASP][owasp] says that
labels in a prompt are no safe border, and that rules must be enforced outside of the model. We
assume that every answer can be manipulated:

1. **No foreign text in the context.** Only numbers, and words from our own fixed lists.
2. **The model has no tools and no keys.** Its container reaches only the AI service.
3. **A fixed form for the answer:** a text of at most 600 characters and at most one action from the
   list, with numbers within limits. Everything else is thrown away by normal program code, not by
   another model.
4. **The text is shown as plain text everywhere,** also in logs and lists for admins, marked as AI,
   without links or pictures. It is never part of a later context.
5. **The approval page is built from the checked action, not from the text of the AI.** It shows "Set
   living room 1 from 21.0 to 19.0 °C for 3 hours, then back to 21.0 °C", and the risk class.
6. **The person approves this action and nothing else,** see below.
7. **At most 10 requests an hour and a monthly limit for the costs.**

## Actions and their limits

A list in the code. A new action needs a decision record. The limits are checked twice: before the
proposal is shown, and again by the action service with the current state of the device.

| Action | Fixed limits | Risk | Who approves | Expires after |
|---|---|---|---|---|
| Change the target temperature of a room | 17 to 22 °C, at most 2 °C up or down for each action, always with an end after 1 to 12 hours, then back to the old value. One change per room at the same time. **Only if the device itself ends the change.** Lower only with a low [mould risk](#mould-risk-and-lowering-the-heating) | medium | admin | 15 minutes |
| Change the priority of a ticket | only an open ticket, and only if it still has the `version` of the proposal | low | admin or resident | 24 hours |
| Everything else: lights, locks, alarm, camera, sockets, cooker, boiler | **not possible**, the program has no code for it | | | |

The action service calculates with the real old value, which it reads from the device. It accepts an
action only if the old **and** the new value are between 17 and 22 °C and the difference is at most
2 °C. While a change is running, there is no second one for this room, so several small steps can never
add up to more than 2 °C.

A target of 17 °C does **not** promise that a room stays that warm or free of mould: a window can be
open or the heating can fail. The [mould guide of the German Environment Agency][uba] explains why
cool rooms are at risk. So the page shows the mould risk next to the action.

### Mould risk and lowering the heating

**If the mould risk of the room is high, unknown or based on old data, lowering the heating is not allowed,
even with an approval.** The same is true for medium. This last part is our own, more careful choice.

- **The risk comes from our own data, never from the answer of the AI.** Fixed rules calculate it from the
  stored readings. The form of the answer has no field for it, and an answer with more fields is thrown
  away. If the text of the AI says something about the risk, that changes nothing.
- **Old data** means that the latest accepted reading of the room is 10 minutes old or older. Then the risk
  counts as unknown. It is also unknown if the sensor is `silent` or `suspicious`, if there are too few
  readings, or if it cannot be read or calculated.
- **It is checked twice.** The checker makes no proposal for a lower target if this rule forbids it. The action
  service calculates the risk again itself, directly before it sends, because it can have changed since the
  approval. If the rule then forbids it, nothing is sent, the approval is used up, and people see the reason.
- **Lower** means below the target that the device has at this moment. Going back early from a higher target
  is lowering too. When the device itself ends a higher target, it only goes back to what people had set
  before, so this rule does not stop it.
- If the risk rises while a lower target is running, people get a notice, and going back early is offered. A
  higher target does not depend on the mould risk.

### One approval, one action

A proposal is saved once and never changed: number, device, action, old and new value, reason, room
status, ticket and its version, time of expiry. An approval belongs to the number and the hash of all
this, and to one person who has typed the password in the last 15 minutes. Nobody can approve in
advance or "always".

The action service takes these steps:

1. **Claim.** In one transaction, with one lock for the room (a room can have several thermostats) or
   for the ticket: the approval was not used and is not expired (time of the database), the approver is
   still active and still has the role, the stop is off, no other change is running in this room, the
   data is younger than 10 minutes and the room is not `suspicious`, the ticket is unchanged. It then
   saves "started". A second worker finds the approval used.
2. **Compare.** It reads the device. If it does not have the old value of the proposal, somebody else
   changed it: stop, nothing is sent.
3. **Send once.** Directly before sending, it takes the lock of the emergency stop, checks that the
   stop is off, the approval has not expired and the claim is still valid. For a lower target, it also
   calculates the [mould risk](#mould-risk-and-lowering-the-heating) from the readings of this moment. If
   everything is right, it saves "sending", sends with a short time limit, and only then gives the lock
   back. It never sends again by itself.
4. **Check.** It reads the device again and saves the result: done, failed, or **unknown**, for example
   after a power failure in between. Unknown is never repeated. It is shown to people, and new actions
   for this room wait until a person has looked at it.

**Going back** is first of all the job of the device: a temporary change of the heating is only offered
if the device ends it by itself, also when our server is off or the stop is on. If the simulator and
the real device cannot do this, the action is not built. Going back early, or after an error, is an
action under the same rules: only if the device still has exactly the value that we set, the stop is
off, and the old value is within the limits. If a person changed the thermostat in the meantime, their
setting stays. If going back is not possible, people get a notice.

A failure becomes a comment on the open ticket of the room, or a ticket of a new kind "device" if
there is none. The rule "one open ticket per room" of [0006](0006-humidity-tickets.md) is then one
per room and kind.

## Emergency stop

- A button for **every** user in the web app, and `deploy/server.sh stop-actions` on the Pi.
- Sending needs the lock of the stop. So pressing the button waits for a command that is being sent at
  this moment, a few seconds at most, and after the confirmation nothing is sent any more, also not for
  approvals that were already claimed. The page shows the result of that last command.
- In the same step, all proposals, approvals and claims that were not sent yet become invalid for ever.
  So nothing old is sent after an admin ends the stop. Going back is stopped too, except what the
  device does by itself. The stop does not change devices, and their normal controls always keep
  working without us.
- Only an admin can end it, with a password and a reason.
- It is on after the installation, **after each restore of a backup**, and if its state cannot be read.
  A restore also makes all proposals and approvals invalid, so an old one never comes back.

## Audit log

Each step is one entry that cannot be changed: request with the hash of the context, the model and its
version, result of the check, who approved or rejected and when, claim, old and new value, result,
going back, stop on and off. All entries of one proposal have the same number and belong to a ticket.

The full context and the answer are in a table of their own for 30 days, for admins only. Backups do
not contain this table, so it really ends after this time. The audit log keeps only hashes.

## How this maps to ITIL

| ITIL practice | Here |
|---|---|
| Incident management | The ticket. The adviser may explain it and suggest a next step or a priority. These are normal work on an incident, not a change, but they still need a click because the AI suggested them. Closing stays with rules and people |
| Problem management | A later step: "the third ticket in this bathroom this month", as a fixed rule with a fixed text of our own. The AI hears nothing about it |
| Change enablement | A proposal for a device is a request for change, with risk, approval, time and result. All of them are **normal changes**: each one is assessed and approved. ITIL also has **standard changes**, which are approved in advance. We do not use them, because AGENTS.md asks for a human approval each time. An **emergency change** is done by hand at the device and written down afterwards |
| Risk management | The risk class of each action, fixed limits, and a review of the list twice a year. The table below is the beginning of a risk register |
| Service configuration management | The released devices with their limits, seen as configuration items |
| Continual improvement | A monthly count: suggestions, approved, rejected, went back, wrong |

| Risk | Probability | Damage | What we do |
|---|---|---|---|
| The model gives wrong advice | high | low | Marked as AI, fixed rules decide about tickets, a person approves |
| An action happens twice, or after a stop | low | medium | One claim with a lock, sent once, unknown results are not repeated |
| Manipulated answer | low | medium | No foreign text, no tools, fixed form, limits, exact approval |
| People approve without reading | medium | medium | Few proposals, clear page, limits also apply to approved actions |
| Context reveals habits | medium | medium | Averages, relative times, off by default |
| Device ends in a wrong state | low | medium | Check after the action, back to the old value, ends by itself |
| Stolen login of an admin | low | high | Password again before an approval, fixed limits, emergency stop |

## Steps, if it is built one day

Each is a small pull request, first with a simulator:

1. Proposals, approvals, expiry, emergency stop and audit log, with invented proposals and **without**
   AI or devices. Tests for two workers, a crash at each step, a stop at each step, a restored backup, and
   a person who loses the role in between.
2. The adviser with a simulated model, and the test that only the allowed fields leave the home. Then the
   comparison of the models with invented tickets.
3. The action service with a simulated heating, with a test for each limit. For the mould risk, these tests
   belong to it, each one for the checker and for the action service:
   - With a high, medium or unknown risk, a lower target is refused, also with a valid approval.
   - With a latest reading that is 10 minutes old, a silent or suspicious sensor, too few readings, or an
     error in the calculation, it is refused too.
   - The risk is low at the approval and high directly before the action: nothing is sent.
   - The latest reading becomes too old between the approval and the action: nothing is sent.
   - The answer of the AI says that the risk is low, in its text or in an extra field, but our data says
     high: refused.
   - With a low risk and new data, a lower target is possible. A higher one is possible with every risk.
4. The real heating.

## Decisions of the Product Owner

From 2026-12-27:

1. A cloud model behind an interface that can be replaced, off by default. The system works fully
   without it.
2. The AI may receive only a neutral room label, temperature, humidity, mould risk, and the type and
   duration of a ticket. It never receives names, accounts, addresses, addresses of sensors, light states,
   presence, travel dates, photos or free text from users.
3. The AI only suggests. A person approves every action. The action service checks the limits itself: 17
   to 22 °C, at most 2 °C for each action, with an end, then back to the old value.
4. If the mould risk is high, unknown or based on old data, lowering the heating is not allowed, even with
   an approval. The checker reads the risk from our own data, never from the answer of the AI, and the action
   service checks it again directly before the action.
5. For now this is only a design, without code.

To decide before it is built: which AI service and account, the monthly limit for its costs, and
whether it is right that only admins approve a change of the heating, and that a medium mould risk also
forbids a lower target.

[retention]: https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data
[pi]: https://stratospherelinuxips.readthedocs.io/en/develop/immune/research_rpi_llm_performance.html
[uba]: https://www.umweltbundesamt.de/system/files/medien/4031/publikationen/240513_uba_fb_schimmelleitfaden_0.pdf
[owasp]: https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html
