import { useState } from "preact/hooks";
import { ApiError } from "../api/client.ts";
import type { Page, Ticket, TicketState } from "../api/types.ts";
import { useLanguage } from "../i18n/index.ts";
import { createNewest } from "../lib/newest.ts";
import { usePolling } from "../lib/poll.ts";
import { roomName } from "../lib/rooms.ts";
import { href, replaceRoute, TICKET_STATES } from "../lib/router.ts";
import { loadAgain } from "../lib/tickets.ts";
import { REFRESH } from "../state/rooms.ts";
import { api } from "../state/session.ts";
import { Choices, useAction } from "../ui/form.tsx";
import { LoadError, Loading, Notice, PageTitle } from "../ui/page.tsx";
import { TicketTags } from "../ui/ticket.tsx";

export function TicketsPage({ state }: { state: TicketState }) {
  const { t } = useLanguage();
  return (
    <div class="narrow">
      <header class="page-head">
        <PageTitle name={t.tickets.title}>{t.tickets.title}</PageTitle>
      </header>
      <Choices
        legend={t.tickets.which}
        hideLegend
        look="row"
        value={state}
        choices={TICKET_STATES.map((value) => ({ value, label: t.tickets.states[value] }))}
        onValue={(value) => replaceRoute({ page: "tickets", state: value })}
      />
      <TicketList key={state} state={state} />
    </div>
  );
}

function TicketList({ state }: { state: TicketState }) {
  const { t } = useLanguage();
  const [page, setPage] = useState<Page<Ticket> | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [added, setAdded] = useState(0);
  const action = useAction();
  const [startRequest] = useState(createNewest);

  async function load() {
    if (action.busy) return; // it adds a page to the list as it is
    const isNewest = startRequest();
    try {
      const fresh = await loadAgain((before) => api.tickets(state, before), page);
      if (!isNewest()) return;
      setPage(fresh);
      setError(null);
    } catch (reason) {
      if (!isNewest()) return;
      setError(reason instanceof ApiError ? reason : new ApiError("unexpected"));
    }
  }
  usePolling(load, REFRESH);

  async function loadMore() {
    await action.run(async () => {
      startRequest();
      const older = await api.tickets(state, page?.next ?? null);
      setPage((shown) => ({ ...older, items: [...(shown?.items ?? []), ...older.items] }));
      setAdded(older.items.length);
    });
  }

  if (!page) return error ? <LoadError error={error} onRetry={load} /> : <Loading />;
  return (
    <>
      {error && <LoadError error={error} onRetry={load} />}
      {page.items.length === 0 ? (
        <Notice title={t.tickets.empty[state]} text={t.tickets.emptyText} />
      ) : (
        <ul class="list tickets">
          {page.items.map((ticket) => (
            <Row key={ticket.id} ticket={ticket} />
          ))}
        </ul>
      )}
      {action.error && <LoadError error={action.error} onRetry={loadMore} />}
      <p class="sr-only" role="status">
        {added > 0 && t.tickets.loaded(added)}
      </p>
      {page.next !== null && (
        <button type="button" class="button wide" aria-disabled={action.busy} onClick={loadMore}>
          {action.busy ? t.loading : t.tickets.more}
        </button>
      )}
    </>
  );
}

function Row({ ticket }: { ticket: Ticket }) {
  const { t, format } = useLanguage();
  const { reopened_at, closed_at } = ticket;
  const times = [
    t.tickets.openedAt(format.dateTime(Date.parse(ticket.opened_at))),
    ...(reopened_at ? [t.tickets.reopenedAt(format.dateTime(Date.parse(reopened_at)))] : []),
    closed_at
      ? t.tickets.closedAt(format.dateTime(Date.parse(closed_at)))
      : t.tickets.dueAt(format.dateTime(Date.parse(ticket.due_at))),
  ];
  return (
    <li>
      <div class="list-main">
        <h2>
          {/* The link covers the whole row, but a screen reader reads only its text. */}
          <a href={href({ page: "ticket", id: ticket.id })}>
            {t.tickets.subject(roomName(ticket.room.name, t.roomNames))}
            <span class="quiet"> {ticket.number}</span>
          </a>
        </h2>
        <p>
          <TicketTags ticket={ticket} />
        </p>
        <p class="quiet">
          {times.map((text) => (
            <span key={text}>{text}</span>
          ))}
          <span>
            {t.tickets.assigneeLabel}: {ticket.assignee?.display_name ?? t.tickets.nobody}
          </span>
        </p>
      </div>
    </li>
  );
}
