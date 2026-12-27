# 0007: Limits for failed logins

Date: 2026-12-26. Status: proposed by a developer, open for the Product Owner.

The Product Owner ordered: "20 wrong passwords must not lock out everyone. Slow down attackers without
letting one device block the others." The idea is from OWASP,
[Slow Down Online Guessing Attacks with Device Cookies](https://owasp.org/www-community/Slow_Down_Online_Guessing_Attacks_with_Device_Cookies).
The exact limits are in [api.md](../api.md#limits-for-failed-logins).

After a login, the browser gets a second cookie. It says only: "this user has logged in here before".
Such a known browser has its own counter. All others share the old ones.

| Decision | Why | Not chosen |
|---|---|---|
| A known browser has its own counter, 10 in 15 minutes | Nobody else can lock it, and it locks nobody else | Higher limits for everyone, which also help the attacker |
| The cookie gives no rights | A stolen one gives only 10 more tries in 15 minutes | Skip the limit or the password for known browsers |
| It stays after a logout, for 180 days after the last login | The login after a logout is when it is needed | Delete it with the session |
| One browser can be known for several users, each with an own counter | A shared tablet works for the whole family | Only the last user |
| A new own password forgets all other browsers and gives this one a new token. A reset and becoming inactive forget all | A lost browser, or a copy of its cookie, does not keep its counter | Wait until it expires |
| A new role keeps the known browsers | The password is the same, and nothing was lost | Forget them |
| At most 20 for each user, the oldest is forgotten | The table cannot grow for ever | No limit |
| To change the own password, the session has a counter of its own | Others cannot block it, and deleting the other cookie gives no new tries | The counter of the browser |
| A forgotten browser stays in the table, marked as forgotten, until its cookie is valid for nobody | Otherwise a copy of its cookie would become known again, if another user of the browser keeps the cookie valid | Delete the row |
| A blocked attempt is refused before it waits for a password check, and is counted after waiting | It takes nobody's place, and many requests at once still get no extra tries | Only one of the two checks |
| Of the 14 places for password checks (2 at a time, 12 wait, before it was 8), one address gets 6, all unknown browsers 10 and one known browser 2 for logins and 2 for changing the password | A flood always leaves places for known browsers. A family can still log in at the same moment. It is counted in memory, because there is one API process | A queue for each address |
| Unknown users and all kinds of cookies cause the same questions to the database and one password check | The answer and its time say nothing about them | Stop early |

## Known limits

- **An attack can still lock out new browsers** for as long as it lasts: all of them at the same address,
  and with many addresses in the home network those of one user name. Known browsers are never affected.
- In the demo, all browsers have the same address, because it has no proxy that passes on the real ones
  ([0010](0010-https.md)). So there, 20 wrong passwords still lock every new browser.
- After this update, and after a restore, each browser is new until its next login.
- After a reset, a user has no known browser. During an attack, the login with the temporary password
  must wait.
- Private windows and deleted cookies make a browser new at each login. Many such logins also push out
  the oldest known browsers of this user.
- Whoever has a stolen cookie can find out whether it still works, because it allows 10 tries and
  not 5. With a stolen session as well, 10 more are possible when changing the password. They can
  also use up the counter of this browser. A new password ends both.
- After a new password in a shared browser, its other users are new there until their next login.
- Someone with an account can make many known browsers of their own and take all places with the right
  password. Others then get 503 while this lasts. New browsers at the same address are already refused
  if one device floods the server like this. The audit log shows these logins.
- The server listens only on IPv4 ([0010](0010-https.md)). With IPv6, a device can use very many addresses
  with the same first 64 bits. They would count as one, so all devices of a home would share this limit.
