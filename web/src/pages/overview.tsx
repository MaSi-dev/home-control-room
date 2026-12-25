import type { Room } from "../api/types.ts";
import { useLanguage } from "../i18n/index.ts";
import { useNow } from "../lib/clock.ts";
import { type Issue, issuesOf, isTooHumid, roomName } from "../lib/rooms.ts";
import { href } from "../lib/router.ts";
import { useStore } from "../lib/store.ts";
import { isOld, roomsState, serverNow } from "../state/rooms.ts";
import { Value } from "../ui/chart.tsx";
import { DropIcon } from "../ui/icons.tsx";
import { Notice, PageTitle } from "../ui/page.tsx";
import { Age, Battery, HumidityScale, SensorStatus } from "../ui/status.tsx";

export function Overview() {
  const { t, format } = useLanguage();
  const state = useStore(roomsState);
  const now = useNow();
  const { rooms } = state;
  const old = isOld(state, now);

  if (!rooms) {
    return (
      <>
        <PageTitle name={t.overview.title}>{t.overview.title}</PageTitle>
        {state.problem === null && <EmptyBoard />}
      </>
    );
  }

  const named = rooms
    .map((room) => ({ room, name: roomName(room.name, t.roomNames), issues: issuesOf(room) }))
    .sort((a, b) => a.name.localeCompare(b.name, format.locale));
  const troubled = named.filter((one) => one.issues.length > 0);
  const first = troubled[0];

  let verdict = t.overview.allFine;
  if (rooms.length === 0) verdict = t.overview.title;
  else if (old) verdict = t.overview.notCurrent;
  else if (troubled.length > 1) verdict = t.overview.attention(troubled.length);
  else if (first) verdict = t.overview.oneIssue(first.name, t.issues[first.issues[0] as Issue]);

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
            <RoomPlate
              key={room.id}
              room={room}
              name={name}
              old={old}
              now={serverNow(state, Math.max(now, state.receivedAt))}
            />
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
  const tooHumid = isTooHumid(room);
  const faded = old || room.status === "silent" || room.status === "no_data";
  return (
    <li class={`plate ${tooHumid && !old ? "humid" : ""} ${faded ? "faded" : ""}`}>
      <div class="plate-head">
        <h2>
          {/* The link covers the whole plate, but a screen reader reads only the name. */}
          <a href={href({ page: "room", id: room.id, range: "24h" })}>{name}</a>
        </h2>
        <SensorStatus room={room} old={old} />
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
                <HumidityScale room={room} />
              </dd>
            </div>
          </dl>
          <p class="plate-foot">
            <Age reading={latest} now={now} />
            <Battery level={latest.battery} />
          </p>
        </>
      ) : (
        <p class="plate-empty">{t.statusHelp.no_data}</p>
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
