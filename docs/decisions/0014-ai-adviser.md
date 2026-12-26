# 0014: AI adviser, human approval and action service

Date: 2026-12-26. Status: **proposed by the lead developer. Nothing of it is built.** It needs the
decisions of the Product Owner at the end.

The rule in [AGENTS.md](../../AGENTS.md) stays: the AI only suggests. Only the action service
controls devices, after human approval and within fixed limits.

## The idea in one picture

```mermaid
flowchart LR
    T[Ticket or a question] --> C[Context builder<br/>fixed rules choose the data]
    C --> A[AI adviser<br/>no tools, no device keys]
    A -->|text and one action<br/>from a fixed list| V[Checker<br/>fixed limits]
    V -->|not valid: thrown away| L[(Audit log)]
    V --> P[Proposal in the web app]
    P -->|a person approves<br/>exactly this| S[Action service<br/>checks everything again]
    P -->|rejected or expired| L
    S -->|the only one with device keys| D[Heating, lights]
    S --> L
    E[Emergency stop] --> S
```

Each box is a program of its own with its own rights in the database. So a mistake or an attack in
the adviser cannot reach a device.

| Program | May read | May write | Keys and network |
|---|---|---|---|
| Context builder and checker | the data listed below | proposals | none |
| Adviser | only the prepared context | only its answer | the key of the AI service, and only this one address |
| Backend | proposals | approvals | none |
| Action service | approvals | results | device keys, only the addresses of the devices |

## Which model

| | Local model on the Pi 5 with 4 GB | Cloud model |
|---|---|---|
| Privacy | Best: nothing leaves the home | The context leaves the home. With the API of Anthropic it is normally deleted [within 30 days][retention], longer if a request looks like abuse. The terms must be read again before building |
| Cost | No fee, only power | For 3 suggestions a day with about 3000 tokens in and 1500 out: about 0.10 USD a month with Claude Haiku 5.5, 2 USD with Sonnet 5.6, 4 USD with Opus 5.6 (list prices of December 2026). Needs an account |
| Memory | A model with 1 to 1.5 billion parameters needs [1.4 to 1.9 GB][pi], one with 3 billion 3 GB or more. Our server needs about 0.4 GB, and the system and Docker need their share | Almost none |
| Speed | [About 10 tokens a second][pi] with 1 to 1.5 billion parameters, 5 with 3 billion. A short answer takes about half a minute, and the processor is busy | A few seconds |
| Quality | Weak: simple summaries, unreliable with numbers and probably with German. **Not measured by us** | Good in both languages. Can still be wrong |
| Without internet | Works | No suggestions. Everything else keeps working |

**Suggestion: a cloud model, switched off by default, with the small context below.** A 3 billion
model does not fit next to the server, and the smaller ones are too weak for advice that people
should trust. The adviser is optional: tickets, limits and airing advice come from fixed rules and
work without it. The interface is the same for both, so a local model can replace the cloud model
later. Before the choice is final, both are compared with 30 invented tickets in both languages.

Not chosen: a second, bigger computer at home (cost and power), and letting the model call tools by
itself (it would then need rights).

## Which data the AI may see

A list of what is allowed, not of what is forbidden. A fixed program builds the context; the model
cannot ask for more.

| Allowed | Never |
|---|---|
| Rooms as a type with a number: "bathroom 1" | Names of people, users and the home |
| Temperature, humidity and mould risk as averages of 30 minutes, at most 24 hours, times relative to now ("2 hours ago") | Exact times, longer histories, anything that shows when people are away or asleep |
| Limits, priority, status and age of the ticket | Comments, reasons and all other text that people wrote |
| Target temperature, valve position, light on or off, only if the ticket is about them | Addresses, serial numbers, names of devices, keys, network details |
| The list of allowed actions with their limits | Camera pictures, audit log, logins |

Even this data can show habits. So an admin has to switch the adviser on, sees the exact context
of each request in the web app, and can switch it off for single rooms.

## Protection against prompt injection

Prompt injection means that text in the data gives orders to the model. [OWASP][owasp] says that
labels in a prompt are no safe border, and that rules must be enforced outside of the model. We
assume that every answer can be manipulated:

1. **No foreign text in the context.** Only numbers, and words from our own fixed lists. If comments
   are ever added, this record must be changed first.
2. **The model has no tools and no keys.** Its container reaches only the AI service.
3. **A fixed form for the answer:** a short text and at most one action from the list, with numbers
   within limits. Everything else is thrown away by normal program code, not by another model.
4. **The text is shown as plain text,** marked as AI, without links or pictures.
5. **The approval page is built from the checked action, not from the text of the AI.** It shows
   "Set living room 1 from 21.0 to 19.0 °C for 3 hours", old and new value, and the risk class.
6. **The person approves this action and nothing else.** The approval belongs to a hash of the exact
   action. Any change needs a new approval.
7. **At most 10 requests an hour and a monthly limit for the costs.**

## Actions and their limits

A list in the code. A new action needs a decision record. The limits are checked twice: before the
proposal is shown, and again by the action service with the current state of the device.

| Action | Fixed limits | Risk | Who approves | Expires after |
|---|---|---|---|---|
| Change the target temperature of a room | 16 to 23 °C, at most 2 °C at once, ends by itself after at most 12 hours, one change per room and hour | medium | admin | 15 minutes |
| Switch a light on or off | only lights that an admin has released, 10 changes an hour | low | admin or resident | 5 minutes |
| Create or change a ticket | only priority and assignee | low | admin or resident | 24 hours |
| Everything else: locks, alarm, camera, sockets, cooker, boiler | **not possible**, the program has no code for it | | | |

- The heating never goes below 16 °C, so an error cannot cause mould or frost.
- An approval works once. It needs a login with a password in the last 15 minutes. Nobody can
  approve in advance or "always".
- The action service refuses if the state changed since the proposal, the data is older than 10
  minutes, the room is `suspicious`, or the emergency stop is on.
- After the action, it reads the state of the device again. If this does not fit, it goes back to
  the old value once, stops, and opens a ticket.

## Emergency stop

- A button for **every** user in the web app, and `deploy/server.sh stop-actions` on the Pi.
- It works at once: all open approvals become invalid, and the action service refuses everything.
  The stop is saved, so it is still on after a restart. It does not change devices.
- Only an admin can end it, with a password and a reason.
- If the action service cannot read the state of the stop, it acts as if the stop were on. The normal
  controls of the devices always keep working without us.

## Audit log

Each step is one entry that cannot be changed: context sent (with its hash, the model and its
version), answer, result of the check, who approved or rejected and when, old and new value, result,
stop on and off. The full context and the answer are kept for 90 days in a table of their own, the
audit log keeps the hashes. All entries of one proposal have the same number and belong to a ticket.

## How this maps to ITIL

| ITIL practice | Here |
|---|---|
| Incident management | The ticket. The adviser may explain it and suggest a next step. Closing stays with rules and people |
| Problem management | A later step: "the third ticket in this bathroom this month" as a fixed rule, with a text by the AI |
| Change enablement | A proposal is a request for change. Its approval, time and result are recorded. **Standard change:** none at first. After good experience, the Product Owner can define one, for example a light. **Normal change:** everything in the list above. **Emergency change:** only by hand at the device, written down afterwards |
| Risk management | The risk class of each action, fixed limits, and a review of the list twice a year. The table below is the beginning of a risk register |
| Service configuration management | The released devices with their limits, seen as configuration items |
| Continual improvement | A monthly count: suggestions, approved, rejected, went back, wrong |

| Risk | Probability | Damage | What we do |
|---|---|---|---|
| The model gives wrong advice | high | low | Marked as AI, fixed rules decide about tickets, a person approves |
| Manipulated answer | low | medium | No foreign text, no tools, fixed form, limits, exact approval |
| People approve without reading | medium | medium | Few proposals, clear page, limits also apply to approved actions |
| Context reveals habits | medium | medium | Averages, relative times, off by default |
| Device ends in a wrong state | low | medium | Check after the action, back to the old value, ends by itself |
| Stolen login of an admin | low | high | Password again before an approval, fixed limits, emergency stop |

## Steps, if accepted

Each is a small pull request, first with a simulator:

1. Proposals, approvals, expiry, emergency stop and audit log, with invented proposals and **without**
   AI or devices.
2. The adviser with a simulated model, then the comparison of the models with invented tickets.
3. The action service for one light, simulated, then with a real one.
4. The heating.

## Decisions for the Product Owner

1. Cloud model, local model, or no AI? A cloud model needs an account and a monthly limit for costs.
2. Is the list of data that may leave the home acceptable?
3. Are the limits right, above all 16 to 23 °C, and may residents approve lights?
4. Is it right that no change happens without an approval at first?

[retention]: https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data
[pi]: https://stratospherelinuxips.readthedocs.io/en/develop/immune/research_rpi_llm_performance.html
[owasp]: https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html
