import { useEffect, useState } from "preact/hooks";
import { ApiError } from "../api/client.ts";
import type { AuditEntry } from "../api/types.ts";
import { useLanguage } from "../i18n/index.ts";
import { fieldName, valueText } from "../lib/changes.ts";
import { roomName } from "../lib/rooms.ts";
import { useStore } from "../lib/store.ts";
import { startOfDay } from "../lib/time.ts";
import { roomsState } from "../state/rooms.ts";
import { api } from "../state/session.ts";
import { useAction } from "../ui/form.tsx";
import { LoadError, Loading, Notice, PageTitle } from "../ui/page.tsx";

export function AuditPage() {
  const { t, format } = useLanguage();
  const [entries, setEntries] = useState<AuditEntry[]>([]);
  const [next, setNext] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [added, setAdded] = useState(0);
  const [names, setNames] = useState(new Map<string, string>());
  const action = useAction();
  const { rooms } = useStore(roomsState);

  async function load() {
    await action.run(async () => {
      const page = await api.auditLog(next);
      setEntries((before) => [...before, ...page.items]);
      setNext(page.next);
      if (loaded) setAdded(page.items.length);
      setLoaded(true);
    });
  }

  async function loadNames() {
    try {
      const { items } = await api.users();
      setNames(new Map(items.map((user) => [`user:${user.id}`, user.display_name])));
    } catch (error) {
      // Then the log shows numbers instead of names.
      if (!(error instanceof ApiError)) throw error;
    }
  }

  // Only once, when the page opens.
  useEffect(() => {
    void load();
    void loadNames();
  }, []);

  function targetName({ target, details }: AuditEntry): string {
    if (!target) return "";
    const [kind = "", id = ""] = target.split(":");
    if (kind === "user") return names.get(target) ?? t.audit.user(id);
    if (kind === "ticket") return String(details.number ?? t.audit.ticket(id));
    if (kind !== "room") return target;
    const room = rooms?.find((one) => String(one.id) === id);
    return room ? roomName(room.name, t.roomNames) : t.audit.room(id);
  }

  const days = new Map<number, AuditEntry[]>();
  for (const entry of entries) {
    const day = startOfDay(Date.parse(entry.time));
    const group = days.get(day);
    if (group) group.push(entry);
    else days.set(day, [entry]);
  }

  return (
    <div class="narrow">
      <header class="page-head">
        <PageTitle name={t.audit.title}>{t.audit.title}</PageTitle>
        <p class="page-note">{t.audit.intro}</p>
      </header>
      {[...days].map(([day, group]) => (
        <section class="log" key={day}>
          <h2>{format.longDay(day)}</h2>
          <ol>
            {group.map((entry) => (
              <Entry key={entry.id} entry={entry} target={targetName(entry)} />
            ))}
          </ol>
        </section>
      ))}
      {!loaded && action.busy && <Loading />}
      {loaded && entries.length === 0 && <Notice title={t.audit.empty} />}
      {action.error && <LoadError error={action.error} onRetry={load} />}
      <p class="sr-only" role="status">
        {added > 0 && t.audit.loaded(added)}
      </p>
      {loaded &&
        entries.length > 0 &&
        (next === null ? (
          <p class="quiet end">{t.audit.end}</p>
        ) : (
          <button type="button" class="button wide" aria-disabled={action.busy} onClick={load}>
            {action.busy ? t.loading : t.audit.more}
          </button>
        ))}
    </div>
  );
}

function Entry({ entry, target }: { entry: AuditEntry; target: string }) {
  const { t, format } = useLanguage();
  const { actor, action } = entry;
  const known = Object.hasOwn(t.audit.actions, action);
  const text = known ? t.audit.actions[action as keyof typeof t.audit.actions] : action;
  const own = actor !== null && entry.target === `user:${actor.id}`;
  const details = flatDetails(entry.details).map(
    ([key, value]) => `${fieldName(t, key)}: ${valueText(t, format, key, value)}`,
  );
  return (
    <li>
      <time dateTime={entry.time}>{format.time(Date.parse(entry.time))}</time>
      <div>
        <p>
          {/* Nobody is logged in at a failed login, so there is no name to show. */}
          {(actor || action !== "login.failed") && (
            <strong>{actor?.display_name ?? t.audit.system} </strong>
          )}
          {text}
          {target && !own && `: ${target}`}
        </p>
        {details.length > 0 && <p class="quiet">{details.join(", ")}</p>}
      </div>
    </li>
  );
}

/**
 * A change has its fields one level deeper: `{"username": "sam", "changes": {"role": [..]}}`.
 * The number of a ticket already stands behind the action.
 */
function flatDetails(details: AuditEntry["details"]): [string, unknown][] {
  const { number: _, ...rest } = details;
  return Object.entries(rest).flatMap(([key, value]) =>
    key === "changes" && typeof value === "object" && value !== null && !Array.isArray(value)
      ? Object.entries(value)
      : [[key, value] as [string, unknown]],
  );
}
