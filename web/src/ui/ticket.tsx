import type { Ticket, TicketStatus } from "../api/types.ts";
import { useLanguage } from "../i18n/index.ts";
import { CheckIcon, WarningIcon } from "./icons.tsx";

/** Always a word, never only a colour. */
export function TicketTags({ ticket }: { ticket: Ticket }) {
  const { t } = useLanguage();
  const { status, priority } = ticket;
  const urgent = status !== "closed" && (priority === "critical" || priority === "high");
  return (
    <>
      <StatusTag status={status} />
      <span class={`tag ${urgent ? "urgent" : ""}`}>
        {t.tickets.priorityOf(t.tickets.priority[priority])}
      </span>
      {ticket.overdue && (
        <span class="overdue">
          <WarningIcon />
          {t.tickets.overdue}
        </span>
      )}
    </>
  );
}

function StatusTag({ status }: { status: TicketStatus }) {
  const { t } = useLanguage();
  return (
    <span class={`tag state ${status}`}>
      {status === "closed" && <CheckIcon />}
      <span class="sr-only">{t.tickets.statusLabel}: </span>
      {t.tickets.status[status]}
    </span>
  );
}
