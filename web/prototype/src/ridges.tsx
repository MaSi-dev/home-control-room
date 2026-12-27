import { mouldRiskOf } from "../../src/lib/rooms.ts";
import { Value } from "../../src/ui/chart.tsx";
import { DropIcon, LightOnIcon, SilentIcon } from "../../src/ui/icons.tsx";
import { Age, HumidityScale, Mould } from "../../src/ui/status.tsx";
import { FlagIcon, HeatingIcon } from "./icons.tsx";
import { Crest, RidgeSky } from "./ridges-scene.tsx";
import { Brand, dueTime, Legend, Menu } from "./shared.tsx";
import { type HomeView, type RoomView, useHome } from "./view.ts";

/** Direction B: the page is one mountain landscape, and each room is a ridge in it. */
export function RidgesHome() {
  const home = useHome();
  const { t, own, heating, lights, lost } = home;
  return (
    <div class="ridges-home">
      <header class="sky">
        <RidgeSky home={home} />
        <div class="sky-bar">
          <Brand home={home} />
          <Menu home={home} />
        </div>
        <div class="sky-text">
          <h1>{home.verdict}</h1>
          <p>{home.summary}</p>
          <Legend home={home} sign="beacon" />
        </div>
      </header>
      <main>
        <ul class="range">
          {home.rooms.map((one, index) => (
            <Ridge key={one.room.id} view={one} home={home} index={index} />
          ))}
        </ul>
        <section class="valley">
          <Crest index={home.rooms.length} unknown={lost} />
          <div class="valley-text">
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
          </div>
        </section>
      </main>
    </div>
  );
}

function Ridge({ view, home, index }: { view: RoomView; home: HomeView; index: number }) {
  const { room, name, humid, unknown, ticket, lit } = view;
  const { t, own, format, now, time } = home;
  const { latest } = room;
  if (!latest) return null;
  const evening = time === "sunset" || time === "night";
  return (
    <li class={`ridge ridge-${index + 1} ${humid ? "humid" : ""} ${unknown ? "unknown" : ""}`}>
      <Crest
        index={index}
        beacon={ticket !== null}
        mist={humid}
        unknown={unknown}
        lit={evening && lit}
      />
      <div class="ridge-text">
        <h2>
          <a href={`#/rooms/${room.id}`}>{name}</a>
        </h2>
        <dl class="ridge-values">
          <div>
            <dt>{t.room.humidity}</dt>
            <dd>
              <Value measure={format.humidity(latest.humidity)} />
            </dd>
          </div>
          <div>
            <dt>{t.room.temperature}</dt>
            <dd>
              <Value measure={format.temperature(latest.temperature)} />
            </dd>
          </div>
        </dl>
        <div class="ridge-scale">
          <HumidityScale humidity={latest.humidity} limit={room.limits.open_above} over={humid} />
        </div>
        <p class="ridge-state">
          {humid && (
            <strong class="alert">
              <DropIcon />
              {t.room.tooHumid}
            </strong>
          )}
          {unknown ? (
            <strong class="stale">
              <SilentIcon />
              {home.lost ? own.last : t.status[room.status]}
            </strong>
          ) : (
            <Mould risk={mouldRiskOf(room, now)} />
          )}
        </p>
        <p class="ridge-age">
          <Age reading={latest} now={now} />
        </p>
        {ticket && (
          <a class="ridge-ticket" href={`#/tickets/${ticket.id}`}>
            <FlagIcon />
            <span>
              <strong>{t.tickets.link(ticket.number)}</strong>
              {t.tickets.dueAt(dueTime(home, ticket))}
            </span>
          </a>
        )}
      </div>
    </li>
  );
}
