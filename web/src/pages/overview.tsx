import type { Room } from "../api/types.ts";
import { useLanguage } from "../i18n/index.ts";
import { useNow } from "../lib/clock.ts";
import {
  hasOnlyHeating,
  heatingStatusOf,
  type Issue,
  isFresh,
  issuesOf,
  isTooHumid,
  lightStatusOf,
  mouldRiskOf,
  onlyLightOf,
  roomName,
  statusOf,
} from "../lib/rooms.ts";
import { href } from "../lib/router.ts";
import { useStore } from "../lib/store.ts";
import { isOld, roomsState, serverNow } from "../state/rooms.ts";
import { Value } from "../ui/chart.tsx";
import { DropIcon, TicketIcon } from "../ui/icons.tsx";
import { Notice, PageTitle } from "../ui/page.tsx";
import { Age, Battery, HumidityScale, Mould, SensorStatus } from "../ui/status.tsx";

export function Overview() {
  const { t, format } = useLanguage();
  const state = useStore(roomsState);
  const clock = useNow();
  const { rooms } = state;
  // The clock on the screen moves in steps, so it can be behind the last answer.
  const now = serverNow(state, Math.max(clock, state.receivedAt));
  const old = isOld(state, clock);

  if (!rooms) {
    return (
      <>
        <PageTitle name={t.overview.title}>{t.overview.title}</PageTitle>
        {state.problem === null && <EmptyBoard />}
      </>
    );
  }

  const named = rooms
    .map((room) => ({ room, name: roomName(room.name, t.roomNames), issues: issuesOf(room, now) }))
    .sort((a, b) => a.name.localeCompare(b.name, format.locale));
  const troubled = named.filter((one) => one.issues.length > 0);
  const first = troubled[0];

  let verdict = t.overview.allFine;
  if (rooms.length === 0) verdict = t.overview.title;
  else if (old) verdict = t.overview.notCurrent;
  else if (troubled.length > 1) verdict = t.overview.attention(troubled.length);
  else if (first) verdict = t.overview.oneIssue(first.name, t.issues[first.issues[0] as Issue]);
  // An estimate is no reason for an alarm, and a new sensor has none yet. But then nobody knows
  // that all rooms are fine. The same is true for a heating or a light that reports nothing.
  else if (
    rooms.some(
      (room) =>
        mouldRiskOf(room, now) !== "low" ||
        heatingStatusOf(room, now) === "silent" ||
        room.lights.some((light) => lightStatusOf(light, now) === "silent"),
    )
  ) {
    verdict = t.overview.notUrgent;
  }

  return (
    <>
      <header class="page-head">
        <PageTitle name={t.overview.title}>{verdict}</PageTitle>
        {rooms.length > 0 && (
          <p class="page-note">
            {t.overview.rooms(rooms.length)}, {t.overview.asOf(format.time(state.serverTime))}
          </p>
        )}
      </header>
      {/* Reads a change of the headline to people who cannot see it. */}
      <p class="sr-only" role="status">
        {verdict}
      </p>
      {rooms.length === 0 ? (
        <Notice title={t.overview.empty} text={t.overview.emptyText} />
      ) : (
        <ul class="board">
          {named.map(({ room, name }) => (
            <RoomPlate key={room.id} room={room} name={name} old={old} now={now} />
          ))}
        </ul>
      )}
    </>
  );
}

function RoomPlate({
  room,
  name,
  old,
  now,
}: {
  room: Room;
  name: string;
  old: boolean;
  now: number;
}) {
  const { t, format } = useLanguage();
  const { latest } = room;
  // The heating has its place on the page of the room. Here it only fills an empty plate.
  const heating = hasOnlyHeating(room) ? room.heating : null;
  const light = onlyLightOf(room);
  const tooHumid = !old && isTooHumid(room, now);
  const faded = old || !isFresh(heating ?? light ?? latest, now);
  const status = statusOf(room, now);
  return (
    <li class={`plate ${tooHumid ? "humid" : ""} ${faded ? "faded" : ""}`}>
      <div class="plate-head">
        <h2>
          {/* The link covers the whole plate, but a screen reader reads only the name. */}
          <a href={href({ page: "room", id: room.id, range: "24h" })}>{name}</a>
        </h2>
        {!heating && !light && <SensorStatus status={status} old={old} />}
      </div>
      {latest ? (
        <>
          <dl class="readings">
            <div class="reading temperature">
              <dt>{t.room.temperature}</dt>
              <dd>
                <Value measure={format.temperature(latest.temperature)} />
              </dd>
            </div>
            <div class="reading humidity">
              <dt>
                {tooHumid ? (
                  <strong class="too-humid">
                    <DropIcon />
                    {t.room.tooHumid}
                  </strong>
                ) : (
                  t.room.humidity
                )}
              </dt>
              <dd>
                <Value measure={format.humidity(latest.humidity)} />
                <HumidityScale
                  humidity={latest.humidity}
                  limit={room.limits.open_above}
                  over={tooHumid}
                />
              </dd>
            </div>
          </dl>
          {!old && status === "ok" && (
            <p class="plate-mould">
              <Mould risk={mouldRiskOf(room, now)} />
            </p>
          )}
          <p class="plate-foot">
            <Age reading={latest} now={now} />
            <Battery level={latest.battery} />
          </p>
        </>
      ) : heating ? (
        <>
          <dl class="readings">
            <div class="reading temperature">
              <dt>{t.heating.temperature}</dt>
              <dd>
                <Value measure={format.temperature(heating.temperature)} />
              </dd>
            </div>
          </dl>
          <p class="plate-empty">{t.heating.only}</p>
          <p class="plate-foot">
            <Age reading={heating} now={now} />
          </p>
        </>
      ) : light ? (
        <>
          <p class="plate-empty">{t.lights.only}</p>
          <p class="plate-foot">
            <Age reading={light} now={now} />
          </p>
        </>
      ) : (
        <p class="plate-empty">{t.statusHelp.no_data}</p>
      )}
      {room.open_ticket && (
        <a class="plate-ticket" href={href({ page: "ticket", id: room.open_ticket.id })}>
          <TicketIcon />
          {t.tickets.link(room.open_ticket.number)}
        </a>
      )}
    </li>
  );
}

function EmptyBoard() {
  const { t } = useLanguage();
  return (
    <>
      <p class="sr-only" role="status">
        {t.loading}
      </p>
      <div class="board waiting" aria-hidden="true">
        {[1, 2, 3].map((number) => (
          <div class="plate" key={number}>
            <span class="blank short" />
            <span class="blank tall" />
            <span class="blank" />
          </div>
        ))}
      </div>
    </>
  );
}
