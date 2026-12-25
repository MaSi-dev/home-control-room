# Home Control Room: rules for people and agents

## Project

A Raspberry Pi 5 (4 GB, 64-bit Raspberry Pi OS) monitors an apartment and handles
events with ITIL practices.

```text
collectors > MQTT > rule-based event engine > ITSM core > AI adviser
           > human approval > action service
```

PostgreSQL stores data and an audit log.

**Stack:** Python 3.13, FastAPI, a mobile-first TypeScript web app with several
users, Docker Compose.

**Languages:** the UI is in English and German. Code, docs and commits are in English.

The order of work is in [docs/roadmap.md](docs/roadmap.md).

## Rules

### Privacy and secrets

- This repository is public. Never commit secrets, sensor addresses, real readings,
  camera images, or details about the home, travel or any employer.
- Real settings go in `config.local.yaml`, which Git ignores. Commit
  `config.example.yaml` with fake values only.

### Safety

- The AI only suggests. Only the action service controls devices, after human
  approval and within fixed limits.
- Bluetooth sensors: active scanning is allowed. Connecting and pairing are not.

### Development

- Everything must also run with simulated data, without a Pi.
- Keep pull requests small and include tests.
- Ask the Product Owner before adding large dependencies.
- No agent merges, pushes, or runs commands on the Pi without the Product Owner's
  approval.

## Roles

| Role | Who | Responsibility |
|---|---|---|
| Product Owner (PO) | Human | Approves user stories. The only person who accepts and merges work. |
| PO assistant | GPT-6.3 Astra | Drafts user stories and acceptance criteria for the PO to approve. |
| Lead developer | Claude Opus 5.6 | Architecture, roadmap, planning and coordination. |
| Developers | Claude Opus 5.6 | One component each, on their own branch and worktree. |
| Reviewer and security | GPT-6.3 Astra | Checks tests, correctness and security. Reports findings by severity. Never edits code. |

## Definition of done

1. The acceptance criteria are met.
2. The tests pass.
3. There are no open high-severity findings.
4. The Product Owner has accepted the work.
