# Living home: prototype of a new look

A clickable prototype: a house on a hill that shows the state of the home. This is only a prototype:
the real app does not use anything from this folder. All rooms, people, readings and tickets are
invented, and changes only live in the open tab.

It uses the stack of the web app (Preact, TypeScript, Vite), its types, its texts, its charts and
forms, and its rules for "too humid" and "no fresh data". It is served with the same security policy.

## Open it

You need Node.js 24.24.0 or newer, as for the web app.

```sh
cd web
npm ci --ignore-scripts
node prototype/serve.ts
```

Then open <http://localhost:4180>. The dark controls choose the time of day, the state of the home, the
number of rooms and the language. On a phone they are behind the button "Demo". They are not part of
the design, and `?bar=off` hides them. The login is `alex` with `example-password`.

## Rules of the design

- **The first screen of a phone** (390 px) shows name, humidity and a status in words for all three
  rooms, also with the address bar of Safari (390 x 664).
- **An open ticket comes first**, with room, reason and target time. The whole card is one link.
- **Everything in the picture says something:** the sky is the time of day, a yellow room has a lamp
  on, mist is a room that is too humid, a dashed room has no fresh data, and the flag is an open
  ticket. The page says the same in words.
- **No fresh data, no value:** the page says "No current value" and the time of the last reading.
  The charts end there. Only the battery keeps its last level, with a label that says so, because it
  helps to find out why a sensor is silent.
- **A colour says which room it is**, never how good or bad something is.
- **Heating and lights are display only.** Before the login, the picture shows no state of the home.

## Check it

`serve.ts` builds the prototype first. After that:

| What                                                                               | Command                                   |
| ---------------------------------------------------------------------------------- | ----------------------------------------- |
| Accessibility, contrast, widths, touch targets, the rules above, clicks, in Chrome | `node prototype/check.ts`                 |
| The same in WebKit, the engine of Safari (`npx playwright install webkit` first)   | `node prototype/check.ts webkit`          |
| Pictures of all pages and states, `ENGINE=webkit` for the engine of Safari         | `node prototype/shoot.ts prototype/shots` |

## Fonts

Imbue and Figtree, both with the SIL Open Font License. They are in [fonts/](fonts), with their
licences.
