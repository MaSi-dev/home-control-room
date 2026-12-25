# 0003: Web app

Date: 2026-12-25. Status: proposed by a developer, open for the Product Owner.

Preact, Vite and our own charts were already chosen in [0002](0002-web-api.md).

| Decision | Why | Not chosen |
|---|---|---|
| The page is in the address after `#` | The backend only has to serve `/`. A login never loses the page | Normal paths, which need a rule in the backend |
| Preact is the only runtime dependency | Small, and little to update | A router, a library for state, translation or charts |
| Texts in two typed dictionaries | A missing translation is an error in the type check | JSON files |
| No web fonts, only the font of the device | Nothing to load, and no other server | A font of our own |
| The service worker stores only the files of the app, never answers of `/api` | A lost phone has no readings on it | Showing old values offline |
| The page itself comes from the network first, and an open app loads a new version by itself. If someone is typing, it asks first | Nobody stays on an old version | Waiting until all windows are closed |
| Only language and appearance are stored on the device | Nothing private is left behind | Remembering the user |
| The mock is a small server in Node.js, used for development and tests | It cannot get into the app by accident. Cookies, headers and the policy are real | A mock inside of the browser |
| Tests use the installed Chrome | No download of browsers | The browsers of Playwright |

## Design

The colours come from real control rooms: a quiet sea green, because people look at it for
hours. Strong colours are only for things that need a look. The rooms are plates on one board,
always in the same order, so that a room is always found at the same place.

## Limits

- The charts show the time zone of the device, not the one of the home.
- The browser tests use only Chrome. Safari on an iPhone must be tried by hand.
- Installing and working offline need HTTPS, see [0002](0002-web-api.md#open-https-in-the-home-network).
