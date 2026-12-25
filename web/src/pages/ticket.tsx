import type { TargetedSubmitEvent } from "preact";
import { useState } from "preact/hooks";
import { ApiError } from "../api/client.ts";
import type {
  Person,
  Priority,
  SessionUser,
  TicketChangeRequest,
  TicketEntry,
  TicketStatus,
  TicketWithHistory,
} from "../api/types.ts";
import { useLanguage } from "../i18n/index.ts";
import { fieldName, valueText } from "../lib/changes.ts";
import { usePolling } from "../lib/poll.ts";
import { roomName } from "../lib/rooms.ts";
import { href } from "../lib/router.ts";
import { PRIORITIES, STATUSES } from "../lib/tickets.ts";
import { loadRooms, REFRESH } from "../state/rooms.ts";
import { api } from "../state/session.ts";
import { checkText, Form, Select, SubmitButton, TextArea, useAction } from "../ui/form.tsx";
import { BackIcon } from "../ui/icons.tsx";
import { LoadError, Loading, PageTitle } from "../ui/page.tsx";
import { TicketTags } from "../ui/ticket.tsx";

export function TicketPage({ id, me }: { id: number; me: SessionUser }) {
  const { t } = useLanguage();
  const [ticket, setTicket] = useState<TicketWithHistory | null>(null);
  const [people, setPeople] = useState<Person[]>([]);
  const [error, setError] = useState<ApiError | null>(null);

  /** A slow answer must not bring back an older state. */
  function show(next: TicketWithHistory) {
    setTicket((shown) => (shown && shown.version > next.version ? shown : next));
    setError(null);
  }

  async function load() {
    try {
      const [next, list] = await Promise.all([api.ticket(id), api.people()]);
      show(next);
      setPeople(list.items);
    } catch (reason) {
      setError(reason instanceof ApiError ? reason : new ApiError("unexpected"));
    }
  }
  usePolling(load, REFRESH);

  const back = (
    <a class="back" href={href({ page: "tickets", state: "open" })}>
      <BackIcon />
      {t.tickets.back}
    </a>
  );
  if (!ticket) {
    const missing = error?.code === "not_found";
    return (
      <>
        {back}
        <PageTitle name={t.tickets.title}>
          {missing ? t.tickets.unknown : t.tickets.title}
        </PageTitle>
        {missing ? (
          <p class="page-note">{t.room.unknownText}</p>
        ) : error ? (
          <LoadError error={error} onRetry={load} />
        ) : (
          <Loading />
        )}
      </>
    );
  }

  const subject = t.tickets.subject(roomName(ticket.room.name, t.roomNames));
  return (
    <div class="narrow ticket">
      {back}
      <header class="page-head">
        <PageTitle name={`${ticket.number} ${subject}`}>{subject}</PageTitle>
        <p class="page-note">{ticket.number}</p>
      </header>
      {error && <LoadError error={error} onRetry={load} />}
      <Facts ticket={ticket} />
      <Handling
        ticket={ticket}
        people={people}
        me={me}
        onTicket={(next) => {
          show(next);
          void loadRooms(); // they name the open ticket too
        }}
      />
      <section class="panel" aria-labelledby="history">
        <h2 id="history">{t.tickets.history}</h2>
        <ol class="history">
          {ticket.history.map((entry) => (
            <Entry key={entry.id} entry={entry} />
          ))}
        </ol>
        <CommentForm id={id} onTicket={show} />
      </section>
    </div>
  );
}

function Facts({ ticket }: { ticket: TicketWithHistory }) {
  const { t, format } = useLanguage();
  const { details, closed_at } = ticket;
  const time = (value: string) => (
    <time dateTime={value}>{format.dateTime(Date.parse(value))}</time>
  );
  return (
    <>
      <p class="tags">
        <TicketTags ticket={ticket} />
      </p>
      <dl class="facts">
        <div>
          <dt>{t.tickets.opened}</dt>
          <dd>{time(ticket.opened_at)}</dd>
        </div>
        <div>
          <dt>{t.tickets.due}</dt>
          <dd>{time(ticket.due_at)}</dd>
        </div>
        {closed_at && (
          <div>
            <dt>{t.tickets.closed}</dt>
            <dd>{time(closed_at)}</dd>
          </div>
        )}
        <div>
          <dt>{t.tickets.highest}</dt>
          <dd>{format.limit(details.highest_humidity)}</dd>
        </div>
        <div class="wide">
          <dt>{t.tickets.limits}</dt>
          <dd>
            {t.tickets.limitsText(
              format.limit(details.open_above),
              format.limit(details.close_below),
              t.limits.minutes(details.minutes),
            )}
          </dd>
        </div>
      </dl>
      <a class="button" href={href({ page: "room", id: ticket.room.id, range: "24h" })}>
        {t.tickets.toRoom}
      </a>
    </>
  );
}

/** What the person has chosen, but not saved. `version` is the ticket that they saw then. */
interface Draft {
  version: number;
  status?: TicketStatus;
  priority?: Priority;
  assignee_id?: number | null;
}

interface HandlingProps {
  ticket: TicketWithHistory;
  people: Person[];
  me: SessionUser;
  onTicket: (ticket: TicketWithHistory) => void;
}

function Handling({ ticket, people, me, onTicket }: HandlingProps) {
  const { t, format } = useLanguage();
  const [draft, setDraft] = useState<Draft | null>(null);
  const [message, setMessage] = useState<"saved" | "nothing" | null>(null);
  const [conflict, setConflict] = useState(false);
  const action = useAction();
  const closed = ticket.status === "closed";
  const assignee = ticket.assignee?.id ?? null;
  const chosen = {
    status: ticket.status,
    priority: ticket.priority,
    assignee_id: assignee,
    ...draft,
  };

  /** Only the fields that are different from the ticket. */
  function changes(): Omit<TicketChangeRequest, "version"> {
    return {
      ...(chosen.status !== ticket.status && { status: chosen.status }),
      ...(chosen.priority !== ticket.priority && { priority: chosen.priority }),
      ...(chosen.assignee_id !== assignee && { assignee_id: chosen.assignee_id }),
    };
  }
  const changed = Object.keys(changes()).length > 0;

  function choose(change: Partial<Draft>) {
    setDraft({ version: ticket.version, ...draft, ...change });
    setMessage(null);
  }

  async function save(event: TargetedSubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    if (action.busy) return;
    setConflict(false);
    setMessage(null);
    if (!draft || !changed) {
      setDraft(null);
      setMessage("nothing");
      return;
    }
    await action.run(async () => {
      try {
        const next = await api.changeTicket(ticket.id, { version: draft.version, ...changes() });
        // What the person chose while this was on its way is not saved yet.
        setDraft((now) => (now && now !== draft ? { ...now, version: next.version } : null));
        setMessage("saved");
        onTicket(next);
        // The form is gone now, and the focus with it.
        if (next.status === "closed") document.querySelector("h1")?.focus();
      } catch (error) {
        if (!(error instanceof ApiError) || error.code !== "conflict") throw error;
        // The person sees the new state first. What they chose stays, until they save again.
        const fresh = await api.ticket(ticket.id);
        onTicket(fresh);
        setDraft((now) => ({ ...now, version: fresh.version }));
        setConflict(true);
      }
    });
  }

  // A person who is not active any more can stay the assignee.
  const known = [...people];
  if (ticket.assignee && !people.some((one) => one.id === assignee)) known.push(ticket.assignee);
  const persons = known
    .toSorted((a, b) => a.display_name.localeCompare(b.display_name, format.locale))
    .map(({ id, display_name }) => ({
      value: String(id),
      label: id === me.id ? t.tickets.you(display_name) : display_name,
    }));

  return (
    <section class="panel" aria-labelledby="handle">
      <h2 id="handle">{t.tickets.handle}</h2>
      <div role="alert">
        {conflict && (
          <p class="explain silent">{closed ? t.tickets.conflictClosed : t.tickets.conflict}</p>
        )}
      </div>
      {closed ? (
        <p class="quiet">{t.tickets.closedNote}</p>
      ) : (
        <form class="form" onSubmit={save} data-unsaved={changed || undefined}>
          <div class="handling">
            <Select
              label={t.tickets.statusLabel}
              value={chosen.status}
              onValue={(status) => choose({ status: status as TicketStatus })}
              options={STATUSES.map((value) => ({ value, label: t.tickets.status[value] }))}
            />
            <Select
              label={t.tickets.priorityLabel}
              value={chosen.priority}
              onValue={(priority) => choose({ priority: priority as Priority })}
              options={PRIORITIES.map((value) => ({ value, label: t.tickets.priority[value] }))}
            />
            <Select
              label={t.tickets.assigneeLabel}
              value={String(chosen.assignee_id ?? "")}
              onValue={(id) => choose({ assignee_id: id ? Number(id) : null })}
              options={[{ value: "", label: t.tickets.nobody }, ...persons]}
              error={action.error?.fields.assignee_id && t.tickets.unavailableAssignee}
            />
          </div>
          {chosen.status === "closed" && <p class="hint">{t.tickets.closeHint}</p>}
          <div role="alert">{action.message && <p class="form-error">{action.message}</p>}</div>
          <SubmitButton busy={action.busy} busyText={t.saving}>
            {t.save}
          </SubmitButton>
        </form>
      )}
      <p class="toast" role="status">
        {message && <span>{message === "saved" ? t.tickets.saved : t.tickets.nothing}</span>}
      </p>
    </section>
  );
}

function CommentForm(props: { id: number; onTicket: (ticket: TicketWithHistory) => void }) {
  const { t } = useLanguage();
  const [text, setText] = useState("");
  const [sent, setSent] = useState(false);
  const action = useAction();
  return (
    <>
      <Form
        action={action}
        check={() => checkText(t, "text", text.trim())}
        send={async () => {
          props.onTicket(await api.comment(props.id, { text: text.trim() }));
          // What the person typed while this was on its way must not disappear.
          setText((now) => (now === text ? "" : now));
        }}
        onDone={() => setSent(true)}
      >
        {(errors) => (
          <>
            <TextArea
              label={t.tickets.commentLabel}
              name="text"
              value={text}
              onValue={(value) => {
                setText(value);
                setSent(false);
              }}
              error={errors.text}
            />
            <SubmitButton busy={action.busy} busyText={t.saving}>
              {t.tickets.send}
            </SubmitButton>
          </>
        )}
      </Form>
      <p class="toast" role="status">
        {sent && <span>{t.tickets.sent}</span>}
      </p>
    </>
  );
}

function Entry({ entry }: { entry: TicketEntry }) {
  const { t, format } = useLanguage();
  const changes = Object.entries(entry.changes).map(
    ([key, value]) => `${fieldName(t, key)}: ${valueText(t, format, key, value)}`,
  );
  return (
    <li>
      <p>
        <strong>{entry.actor?.display_name ?? t.audit.system}</strong>{" "}
        {t.tickets.entries[entry.kind]}
      </p>
      <p class="quiet">
        <time dateTime={entry.time}>{format.dateTime(Date.parse(entry.time))}</time>
      </p>
      {changes.map((change) => (
        <p key={change}>{change}</p>
      ))}
      {entry.text !== null && <p class="comment">{entry.text}</p>}
    </li>
  );
}
