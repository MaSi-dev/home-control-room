import { mouldRiskOf } from "../../src/lib/rooms.ts";
import { Value } from "../../src/ui/chart.tsx";
import { DropIcon, LightOnIcon, SilentIcon } from "../../src/ui/icons.tsx";
import { Age, Mould } from "../../src/ui/status.tsx";
import { HouseScene } from "./house-scene.tsx";
import { FlagIcon, HeatingIcon } from "./icons.tsx";
import { Brand, dueTime, Legend, Menu } from "./shared.tsx";
import { type HomeView, type RoomView, useHome } from "./view.ts";

/** Direction A: a house in a valley, and below it a card for each room in the colour of its walls. */
export function HouseHome() {
  const home = useHome();
  return (
    <div class="house-home">
      <header class="hero">
        <HouseScene home={home} />
        <div class="hero-bar">
          <Brand home={home} />
          <Menu home={home} />
        </div>
        <div class="hero-text">
          <h1>{home.verdict}</h1>
          <p>{home.summary}</p>
        </div>
      </header>
      <main class="house-main">
        <Legend home={home} sign="flag" />
        {home.ticket && <TicketCard home={home} />}
        <ul class="cards">
          {home.rooms.map((one) => (
            <RoomCard key={one.room.id} view={one} home={home} />
          ))}
        </ul>
        <Devices home={home} />
      </main>
    </div>
  );
}

function RoomCard({ view, home }: { view: RoomView; home: HomeView }) {
  const { room, name, humid, unknown } = view;
  const { t, own, format, now } = home;
  const { latest } = room;
  if (!latest) return null;
  const temperature = format.temperature(latest.temperature);
  return (
    <li class={`card tint-${room.id} ${humid ? "humid" : ""} ${unknown ? "unknown" : ""}`}>
      <h2>
        <a href={`#/rooms/${room.id}`}>{name}</a>
      </h2>
      <p class="card-temperature">
        <span class="sr-only">{t.room.temperature}: </span>
        <Value measure={temperature} />
      </p>
      <div class="card-humidity">
        <Ring humidity={latest.humidity} limit={room.limits.open_above} unknown={unknown} />
        <p>
          <strong>{format.percent(latest.humidity)}</strong>
          <span>{t.room.humidity}</span>
        </p>
      </div>
      <p class="card-state">
        {humid ? (
          <strong class="alert">
            <DropIcon />
            {t.room.tooHumid}
          </strong>
        ) : unknown ? (
          <strong class="stale">
            <SilentIcon />
            {home.lost ? own.last : t.status[room.status]}
          </strong>
        ) : (
          <Mould risk={mouldRiskOf(room, now)} />
        )}
      </p>
      {humid && (
        <p class="card-state">
          <Mould risk={mouldRiskOf(room, now)} />
        </p>
      )}
      {unknown && (
        <p class="card-age">
          {t.room.lastReading}: <Age reading={latest} now={now} />
        </p>
      )}
    </li>
  );
}

/** How humid it is, as a part of the ring. The small mark is the limit of this room. */
function Ring(props: { humidity: number; limit: number; unknown: boolean }) {
  const { humidity, limit, unknown } = props;
  return (
    <svg class="ring" viewBox="0 0 56 56" aria-hidden="true" focusable="false">
      <g transform="rotate(-90 28 28)">
        <circle class="ring-track" cx="28" cy="28" r="23" />
        {!unknown && (
          <circle
            class="ring-value"
            cx="28"
            cy="28"
            r="23"
            pathLength="100"
            stroke-dasharray={`${humidity} 100`}
          />
        )}
        <path class="ring-limit" d="M46 28h10" transform={`rotate(${limit * 3.6} 28 28)`} />
      </g>
      <path
        class="ring-drop"
        d="M28 18c4.6 5.4 7 9.2 7 12.6a7 7 0 0 1-14 0c0-3.4 2.4-7.2 7-12.6Z"
      />
    </svg>
  );
}

function TicketCard({ home }: { home: HomeView }) {
  const { t, format, ticket, rooms, now } = home;
  if (!ticket) return null;
  const room = rooms.find((one) => one.room.id === ticket.room.id);
  const opened = Date.parse(ticket.opened_at);
  return (
    <section class="ticket-card">
      <FlagIcon />
      <div>
        <h2>
          <a href={`#/tickets/${ticket.id}`}>{t.tickets.link(ticket.number)}</a>
        </h2>
        <p>{t.tickets.subject(room?.name ?? "")}</p>
        <dl>
          <div>
            <dt>{t.tickets.due}</dt>
            <dd>{dueTime(home, ticket)}</dd>
          </div>
          <div>
            <dt>{t.tickets.priorityLabel}</dt>
            <dd>{t.tickets.priority[ticket.priority]}</dd>
          </div>
          <div>
            <dt>{t.tickets.statusLabel}</dt>
            <dd>{t.tickets.status[ticket.status]}</dd>
          </div>
          <div>
            <dt>{t.tickets.opened}</dt>
            <dd>{format.age(now - opened)}</dd>
          </div>
        </dl>
      </div>
    </section>
  );
}

/** Heating and lights, without anything to press. */
function Devices({ home }: { home: HomeView }) {
  const { t, own, heating, lights, lost } = home;
  return (
    <section class="devices">
      <div>
        <HeatingIcon />
        <h2>{t.heating.title}</h2>
        <p>{lost ? own.oldState : heating.reports}</p>
        <p>{lost ? t.lights.last(heating.valves) : heating.valves}</p>
        <p class="read-only">{own.readOnly}</p>
      </div>
      <div>
        <LightOnIcon />
        <h2>{t.lights.title}</h2>
        <p>{lost ? own.oldState : lights.on}</p>
        {lost && <p>{t.lights.last(lights.on)}</p>}
        {!lost && lights.away && <p>{lights.away}</p>}
        <p class="read-only">{own.readOnly}</p>
      </div>
    </section>
  );
}
