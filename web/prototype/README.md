# Living home: prototype of a new look

Two directions for the home screen. This is only a prototype: the real app does not use anything
from this folder. All rooms, readings and tickets are invented.

It uses the stack of the web app (Preact, TypeScript, Vite), its types, its texts and its rules for
"too humid" and "no fresh data". It is served with the same security policy.

## Open it

You need Node.js 24.24.0 or newer, as for the web app.

```sh
cd web
npm ci --ignore-scripts
node prototype/serve.ts
```

Then open <http://localhost:4180>. The dark bar at the top chooses the direction, the time of day, the
state of the home and the language. It is not part of the design. `?bar=off` hides it.

## Check it

`serve.ts` builds the prototype first. After that:

| What                                                                        | Command                                                           |
| --------------------------------------------------------------------------- | ----------------------------------------------------------------- |
| Accessibility, contrast on the picture, width, touch targets, other servers | `node prototype/check.ts house`, `node prototype/check.ts ridges` |
| Pictures of all states                                                      | `node prototype/shoot.ts prototype/shots`                         |

## Fonts

All fonts have the SIL Open Font License and are in [fonts/](fonts), with their licences: Imbue and
Figtree for direction A, Instrument Serif and Instrument Sans for direction B. After the choice, only
two of them stay.
