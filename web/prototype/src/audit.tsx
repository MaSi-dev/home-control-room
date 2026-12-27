import type { AuditEntry } from "../../src/api/types.ts";
import { fieldName, valueText } from "../../src/lib/changes.ts";
import { useStore } from "../../src/lib/store.ts";
import { startOfDay } from "../../src/lib/time.ts";
import { PageTitle } from "../../src/ui/page.tsx";
import { desk, PEOPLE } from "./desk.ts";
import { LostNote } from "./shared.tsx";
import { type HomeView, useHome } from "./view.ts";

export function AuditPage() {
  const home = useHome();
  const { t, format } = home;
  const { audit } = useStore(desk);
  const days = new Map<number, AuditEntry[]>();
  for (const entry of audit) {
    const day = startOfDay(Date.parse(entry.time));
    days.set(day, [...(days.get(day) ?? []), entry]);
  }
  return (
    <div class="narrow stack">
      <header class="page-head">
        <PageTitle name={t.audit.title}>{t.audit.title}</PageTitle>
        <p class="quiet">{t.audit.intro}</p>
      </header>
      <LostNote home={home} />
      {[...days].map(([day, entries]) => (
        <section class="log" key={day}>
          <h2>{format.longDay(day)}</h2>
          <ol>
            {entries.map((entry) => (
              <Entry key={entry.id} entry={entry} home={home} />
            ))}
          </ol>
        </section>
      ))}
      <p class="quiet">{t.audit.end}</p>
    </div>
  );
}

function Entry({ entry, home }: { entry: AuditEntry; home: HomeView }) {
  const { t, format } = home;
  const { actor, action, target, details, time } = entry;
  const { number, changes, ...rest } = details;
  const text = t.audit.actions[action as keyof typeof t.audit.actions] ?? action;
  const [kind, id] = target?.split(":") ?? [];
  const room = home.rooms.find((one) => kind === "room" && String(one.room.id) === id);
  const person = PEOPLE.find((one) => kind === "user" && String(one.id) === id);
  const name = number ?? room?.name ?? (person?.id === actor?.id ? null : person?.display_name);
  const lines = Object.entries({ ...rest, ...(changes as Record<string, unknown>) }).map(
    ([key, value]) => `${fieldName(t, key)}: ${valueText(t, format, key, value)}`,
  );
  return (
    <li>
      <time dateTime={time}>{format.time(Date.parse(time))}</time>
      <div>
        <p>
          {/* Nobody is logged in at a failed login, so there is no name to show. */}
          {(actor || action !== "login.failed") && (
            <strong>{actor?.display_name ?? t.audit.system} </strong>
          )}
          {text}
          {kind === "ticket" ? (
            <>
              : <a href={`#/tickets/${id}`}>{String(number)}</a>
            </>
          ) : (
            name && `: ${name}`
          )}
        </p>
        {lines.length > 0 && <p class="quiet">{lines.join(", ")}</p>}
      </div>
    </li>
  );
}
