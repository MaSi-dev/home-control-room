import { CheckIcon, DropIcon, SilentIcon } from "../../src/ui/icons.tsx";
import { PageTitle } from "../../src/ui/page.tsx";
import { HouseScene } from "./house-scene.tsx";
import { Brand, Legend, Menu, TicketCard } from "./shared.tsx";
import { type HomeView, type RoomView, useHome } from "./view.ts";

/** An open ticket or one sentence, the house, and then one line for each room. */
export function HomePage() {
  const home = useHome();
  const { t, own, open, rooms, verdict, summary } = home;
  const [first, ...others] = open;
  return (
    <div class="home">
      <header class={`hero ${first ? "with-ticket" : ""} ${rooms.length > 3 ? "tall" : ""}`}>
        <HouseScene home={home} />
        <div class="hero-bar">
          <Brand home={home} />
          <Menu home={home} current="overview" />
        </div>
        <div class="hero-text">
          {first ? (
            <TicketCard
              ticket={first}
              home={home}
              title={(link) => <PageTitle name={t.nav.overview}>{link}</PageTitle>}
            />
          ) : (
            <>
              <PageTitle name={t.nav.overview}>{verdict}</PageTitle>
              <p>{summary}</p>
            </>
          )}
        </div>
      </header>
      <main class="home-main" id="content">
        <ul class="rooms">
          {rooms.map((one) => (
            <RoomLine key={one.room.id} view={one} home={home} />
          ))}
        </ul>
        {others.length > 0 && (
          <a class="button wide" href="#/tickets">
            {own.moreTickets(others.length)}
          </a>
        )}
        <section class="more">
          <h2>{own.more}</h2>
          <ul>
            {rooms.map((one) => (
              <MoreOf key={one.room.id} view={one} home={home} />
            ))}
          </ul>
          <p class="quiet">{own.readOnly}</p>
        </section>
        <Legend home={home} />
      </main>
    </div>
  );
}

/** Name, humidity and a status in words. Without a fresh reading there is no number at all. */
function RoomLine({ view, home }: { view: RoomView; home: HomeView }) {
  const { room, name, humid, unknown, humidity, last } = view;
  const { t, own } = home;
  return (
    <li class={`room tint-${room.id} ${humid ? "humid" : ""} ${unknown ? "unknown" : ""}`}>
      <h2>
        <a href={`#/rooms/${room.id}`}>{name}</a>
      </h2>
      <p class="room-state">
        {humid ? <DropIcon /> : unknown ? <SilentIcon /> : <CheckIcon />}
        {humid ? t.room.tooHumid : unknown ? own.lastAt(last) : own.fine}
      </p>
      {humidity === null ? (
        <p class="room-value none">{own.noValue}</p>
      ) : (
        <p class="room-value">
          <strong>{humidity}</strong>
          <span>{t.room.humidity}</span>
        </p>
      )}
    </li>
  );
}

function MoreOf({ view, home }: { view: RoomView; home: HomeView }) {
  const { t, own } = home;
  const { name, temperature, mould, heating, lights } = view;
  const facts = [
    [t.room.temperature, temperature],
    [t.mould.risk("").replace(/:\s*$/, ""), mould],
    [t.heating.title, heating],
    [t.lights.title, lights],
  ] as const;
  return (
    <li>
      <h3>{name}</h3>
      <dl>
        {facts.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd class={value === null ? "none" : ""}>{value ?? own.noValue}</dd>
          </div>
        ))}
      </dl>
    </li>
  );
}
