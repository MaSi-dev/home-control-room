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
| Tabs tell each other about a login, a logout and a new password, but not whose. Every tab also asks the server who is logged in, with each refresh and when it comes to the front. If it is another person or role, everything is thrown away | All tabs share one cookie. Nobody sees the data of the person before | Only reacting to errors |
| A tab that goes to the background hides everything. Back in front, it shows the page only after the server has said that it is still the same person. Without a connection, it shows only "No connection". The page stays in memory, with open dialogs and typed text, but without typed passwords. The login form becomes completely empty | The browser can put a tab to sleep, and then it misses a login in another tab. Usually the answer comes so fast that nobody sees the difference | Hiding only after a long break, or loading the page again |
| Each such break starts a new period. An answer to a question from an older period never counts, whatever it says. Reading is repeated. After a change, the app says that it does not know whether it was saved | An old answer could bring back the person before. One rule for all requests cannot forget one of them | Checking each kind of answer |
| Only one tab at a time may log in, log out or change its own password. The next one waits, with a Web Lock. Then it asks who is logged in, and does nothing if that is another person now. A login does not need this question, because it ends the session of anyone else | The browser stores the cookie of a late answer before the app can look at it. So the app cannot ignore such an answer, it can only make sure that nobody else has changed the cookie in the meantime | Checking the answer, which is too late |
| The lock ends only with the answer, or when the request is stopped: after 15 seconds, or when the page goes away. A tab that waits longer than that gives up, as without a connection. It never takes the lock away from another tab | A request that was stopped can no longer set a cookie. The browser can keep a page that went away, and then no other tab would ever get the lock | Waiting without a limit |
| While a login of this tab waits or runs, the tab shows nobody, whatever the server or another tab says. Only the answer to the login decides. If it was refused, nobody is logged in, and all tabs show the login form. If there was no clear answer, the tab asks the server, but then shows only the person who wanted to log in | In the meantime, the late answer to another tab can bring back the person before. The one who logs in now must never see their page | Asking the server during the login |
| The titles in the browser name only the kind of page, such as "Room" or "Ticket" | The browser keeps them in its history, also after the logout | The name of the room or the ticket |
| "Now" is only the latest reading, and only while it is younger than 10 minutes. Points of a chart are called averages | An old value must not look current | The last point of the chart as "now" |
| The mock is a small server in Node.js, used for development and tests | It cannot get into the app by accident. Cookies, headers and the policy are real | A mock inside of the browser |
| Tests use the installed Chrome. Only WebKit and Firefox come from Playwright, see [0010](0010-https.md) | Fewer downloads | All browsers of Playwright |

## Design

The colours come from real control rooms: a quiet sea green, because people look at it for
hours. Strong colours are only for things that need a look. The rooms are plates on one board,
always in the same order, so that a room is always found at the same place.

## Limits

- The charts show the time zone of the device, not the one of the home.
- The browser tests use Chrome and, since [0010](0010-https.md), also WebKit, the browser of the iPhone, and
  Firefox. A real iPhone must still be tried by hand.
- After a login, a logout or a new password in another tab, a tab hides everything before it asks the
  server.
- If a browser puts a tab to sleep in the middle of a login, a logout or a new password, the other tabs
  cannot do the same until it wakes up or is closed. They say that there is no connection. Chrome does
  not do this to such a tab, other browsers may.
- If a login never reaches the server, for example without a connection, the person before stays logged in
  in this browser. The tab of the login does not show them, but other tabs do, and so does this one after
  the page was loaded again.
- If the time is over in the same moment in which the answer arrives, the browser may still store the
  cookie. Every tab notices this with the next refresh, after 30 seconds at the latest.
- An admin who leaves the app while typing a temporary password must type it again. The page that shows
  it after saving stays until it is closed.
- After each break the app needs the server before it shows anything. So a phone without a
  connection shows no old values either. A tab that stays in front still does.
- The history of the browser also keeps the addresses. They contain only the numbers of rooms and
  tickets in the database, and those say nothing without a login.
- Installing and working offline need HTTPS. **Solved** by [0010](0010-https.md).
