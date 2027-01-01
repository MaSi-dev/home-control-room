import type { TargetedSubmitEvent } from "preact";
import { useState } from "preact/hooks";
import type {
  Priority,
  TicketEntry,
  TicketState,
  TicketStatus,
  TicketWithHistory,
} from "../../src/api/types.ts";
import { fieldName, valueText } from "../../src/lib/changes.ts";
import { roomName } from "../../src/lib/rooms.ts";
import { href, replaceRoute, TICKET_STATES } from "../../src/lib/router.ts";
import { useStore } from "../../src/lib/store.ts";
import { PRIORITIES, STATUSES } from "../../src/lib/tickets.ts";
import {
  Choices,
  checkText,
  Form,
  Select,
  SubmitButton,
  TextArea,
  useAction,
} from "../../src/ui/form.tsx";
import { CheckIcon, WarningIcon } from "../../src/ui/icons.tsx";
import { Notice, PageTitle } from "../../src/ui/page.tsx";
import { TicketTags } from "../../src/ui/ticket.tsx";
import {
  type Change,
  changeTicket,
  comment,
  desk,
  ME,
  PEOPLE,
  reopen,
  TARGET_HOURS,
} from "./desk.ts";
import { Back, LostNote } from "./shared.tsx";
import { type HomeView, useHome } from "./view.ts";

export function TicketsPage({ state }: { state: TicketState }) {
  const home = useHome();
  const { t } = home;
  const { tickets } = useStore(desk);
  const shown = tickets.filter(
    (one) => state === "all" || (one.status === "closed") === (state === "closed"),
  );
  return (
    <div class="narrow stack">
      <PageTitle name={t.tickets.title}>{t.tickets.title}</PageTitle>
      <LostNote home={home} />
      <Choices
        legend={t.tickets.which}
        hideLegend
        look="row"
        value={state}
        choices={TICKET_STATES.map((value) => ({ value, label: t.tickets.states[value] }))}
        onValue={(value) => replaceRoute({ page: "tickets", state: value })}
      />
      {shown.length === 0 ? (
        <Notice title={t.tickets.empty[state]} text={t.tickets.emptyText} />
      ) : (
        <ul class="ticket-list">
          {shown.map((ticket) => (
            <Row key={ticket.id} ticket={ticket} home={home} />
          ))}
        </ul>
      )}
    </div>
  );
}

function Row({ ticket, home }: { ticket: TicketWithHistory; home: HomeView }) {
  const { t, clock } = home;
  const { closed_at } = ticket;
  return (
    <li class={`tint-${ticket.room.id}`}>
      <h2>
        <a href={href({ page: "ticket", id: ticket.id })}>
          {t.tickets.subject(roomName(ticket.room.name, t.roomNames))}
        </a>
      </h2>
      <p class="tags">
        <TicketTags ticket={ticket} />
      </p>
      <Target ticket={ticket} home={home} />
      <p class="quiet times">
        <span>{ticket.number}</span>
        <span>{t.tickets.openedAt(clock(ticket.opened_at))}</span>
        {closed_at && <span>{t.tickets.closedAt(clock(closed_at))}</span>}
      </p>
    </li>
  );
}

/** How much of the time is used, always in words too. For a closed ticket: was it in time? */
function Target({ ticket, home }: { ticket: TicketWithHistory; home: HomeView }) {
  const { t, own, now, clock, left } = home;
  const { closed_at } = ticket;
  const due = Date.parse(ticket.due_at);
  if (closed_at) {
    const met = Date.parse(closed_at) <= due;
    return (
      <p class={`verdict ${met ? "" : "missed"}`}>
        {met ? <CheckIcon /> : <WarningIcon />}
        {met ? own.met : own.missed}
      </p>
    );
  }
  const start = Date.parse(ticket.reopened_at ?? ticket.opened_at);
  const used = Math.min(1, (now - start) / (due - start));
  return (
    <div class="target">
      <p>
        <strong>{t.tickets.dueAt(clock(ticket.due_at))}</strong>
        <span>{left(ticket)}</span>
      </p>
      <svg aria-hidden="true" focusable="false">
        <rect class="target-track" width="100%" height="8" rx="4" />
        <rect class="target-used" width={`${Math.max(2, used * 100)}%`} height="8" rx="4" />
      </svg>
    </div>
  );
}

export function TicketPage({ id }: { id: number }) {
  const home = useHome();
  const { t, own, format, clock } = home;
  const { tickets } = useStore(desk);
  const [saved, setSaved] = useState(false);
  const ticket = tickets.find((one) => one.id === id);
  const back = <Back link="#/tickets">{t.tickets.back}</Back>;
  if (!ticket) {
    return (
      <>
        {back}
        <PageTitle name={t.tickets.title}>{t.tickets.unknown}</PageTitle>
        <Notice title={t.room.unknownText} />
      </>
    );
  }
  const { details, reopened_at, closed_at, room, priority } = ticket;
  const facts = [
    [t.tickets.opened, clock(ticket.opened_at)],
    reopened_at && [t.tickets.reopened, clock(reopened_at)],
    closed_at && [t.tickets.closed, clock(closed_at)],
    closed_at && [t.tickets.due, clock(ticket.due_at)],
    [t.tickets.highest, format.limit(details.highest_humidity)],
    [t.tickets.assigneeLabel, ticket.assignee?.display_name ?? t.tickets.nobody],
  ].filter((fact) => Array.isArray(fact));
  return (
    <>
      {back}
      <LostNote home={home} />
      <div class="split">
        <div class="stack">
          <header class="page-head">
            <PageTitle name={t.tickets.one}>
              {t.tickets.subject(roomName(room.name, t.roomNames))}
            </PageTitle>
            <p class="quiet">{ticket.number}</p>
            <p class="tags">
              <TicketTags ticket={ticket} />
            </p>
          </header>
          <section class="panel">
            <Target ticket={ticket} home={home} />
            <p class="quiet">{own.rule(t.tickets.priority[priority], TARGET_HOURS[priority])}</p>
            <dl class="facts">
              {facts.map(([label, value]) => (
                <div key={label}>
                  <dt>{label}</dt>
                  <dd>{value}</dd>
                </div>
              ))}
            </dl>
            <p class="quiet">
              {t.tickets.limitsText(
                format.limit(details.open_above),
                format.limit(details.close_below),
                t.limits.minutes(details.minutes),
              )}
            </p>
            <a class="button" href={href({ page: "room", id: room.id, range: "24h" })}>
              {t.tickets.toRoom}
            </a>
          </section>
          {ticket.status === "closed" ? (
            <Reopen ticket={ticket} home={home} />
          ) : (
            <Handling
              key={ticket.version}
              ticket={ticket}
              home={home}
              saved={saved}
              onSaved={setSaved}
            />
          )}
        </div>
        <section class="panel">
          <h2>{t.tickets.history}</h2>
          <ol class="history">
            {ticket.history.map((entry) => (
              <Entry key={entry.id} entry={entry} home={home} />
            ))}
          </ol>
          <CommentForm id={ticket.id} home={home} />
        </section>
      </div>
    </>
  );
}

interface HandlingProps {
  ticket: TicketWithHistory;
  home: HomeView;
  /** The form starts again after each change, so this has to live longer than the form. */
  saved: boolean;
  onSaved: (saved: boolean) => void;
}

function Handling({ ticket, home, saved, onSaved }: HandlingProps) {
  const { t } = home;
  const { status, priority, assignee } = ticket;
  const [draft, setDraft] = useState<Change>({ status, priority, assignee });
  const [nothing, setNothing] = useState(false);
  const action = useAction();

  function set(change: Partial<Change>) {
    setDraft({ ...draft, ...change });
    setNothing(false);
    onSaved(false);
  }

  async function save(event: TargetedSubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const same =
      draft.status === status && draft.priority === priority && draft.assignee?.id === assignee?.id;
    setNothing(same);
    onSaved(false);
    if (same) return action.clear();
    await action.run(async () => {
      await changeTicket(ticket, draft);
      onSaved(true);
      // The button is gone now, and the focus with it.
      requestAnimationFrame(() => document.querySelector("h1")?.focus({ preventScroll: true }));
    });
  }

  return (
    <section class="panel">
      <h2>{t.tickets.handle}</h2>
      <form class="form" onSubmit={save}>
        <div class="handling">
          <Select
            label={t.tickets.statusLabel}
            value={draft.status}
            onValue={(value) => set({ status: value as TicketStatus })}
            options={STATUSES.map((value) => ({ value, label: t.tickets.status[value] }))}
          />
          <Select
            label={t.tickets.priorityLabel}
            value={draft.priority}
            onValue={(value) => set({ priority: value as Priority })}
            options={PRIORITIES.map((value) => ({ value, label: t.tickets.priority[value] }))}
          />
          <Select
            label={t.tickets.assigneeLabel}
            value={String(draft.assignee?.id ?? "")}
            onValue={(id) => set({ assignee: PEOPLE.find((one) => String(one.id) === id) ?? null })}
            options={[
              { value: "", label: t.tickets.nobody },
              ...PEOPLE.map(({ id, display_name }) => ({
                value: String(id),
                label: id === ME.id ? t.tickets.you(display_name) : display_name,
              })),
            ]}
          />
        </div>
        {draft.status === "closed" && <p class="hint">{t.tickets.closeHint}</p>}
        <div role="alert">{action.message && <p class="form-error">{action.message}</p>}</div>
        <SubmitButton busy={action.busy} busyText={t.saving}>
          {t.save}
        </SubmitButton>
      </form>
      <p class="toast" role="status">
        {saved && t.tickets.saved}
        {nothing && t.tickets.nothing}
      </p>
    </section>
  );
}

function Reopen({ ticket, home }: { ticket: TicketWithHistory; home: HomeView }) {
  const { t } = home;
  const [asking, setAsking] = useState(false);
  const [reason, setReason] = useState("");
  const action = useAction();
  return (
    <section class="panel">
      <h2>{t.tickets.handle}</h2>
      <p>{asking ? t.tickets.reopenText : t.tickets.closedNote}</p>
      {asking ? (
        <Form
          action={action}
          check={() => checkText(t, "reason", reason.trim())}
          send={() => reopen(ticket, reason.trim())}
          onDone={() => document.querySelector("h1")?.focus({ preventScroll: true })}
        >
          {(errors) => (
            <>
              <TextArea
                label={t.tickets.reason}
                name="reason"
                value={reason}
                onValue={setReason}
                error={errors.reason}
              />
              <SubmitButton busy={action.busy} busyText={t.saving}>
                {t.tickets.reopenSubmit}
              </SubmitButton>
            </>
          )}
        </Form>
      ) : (
        <button
          type="button"
          class="button"
          onClick={() => {
            setAsking(true);
            requestAnimationFrame(() => document.querySelector("textarea")?.focus());
          }}
        >
          {t.tickets.reopen}
        </button>
      )}
    </section>
  );
}

function Entry({ entry, home }: { entry: TicketEntry; home: HomeView }) {
  const { t, own, format, clock } = home;
  const { actor, kind, time, changes, text } = entry;
  return (
    <li>
      <p>
        <strong>{actor?.display_name ?? t.audit.system}</strong> {t.tickets.entries[kind]}
      </p>
      <p class="quiet">
        <time dateTime={time}>{clock(time)}</time>
      </p>
      {Object.entries(changes).map(([key, value]) => (
        <p key={key}>
          {fieldName(t, key)}: {valueText(t, format, key, value)}
        </p>
      ))}
      {text !== null && <p class="comment">{own.typed[text] ?? text}</p>}
    </li>
  );
}

function CommentForm({ id, home }: { id: number; home: HomeView }) {
  const { t } = home;
  const [text, setText] = useState("");
  const [sent, setSent] = useState(false);
  const action = useAction();
  return (
    <>
      <Form
        action={action}
        check={() => checkText(t, "text", text.trim())}
        send={() => comment(id, text.trim())}
        onDone={() => {
          setText("");
          setSent(true);
        }}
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
        {sent && t.tickets.sent}
      </p>
    </>
  );
}
