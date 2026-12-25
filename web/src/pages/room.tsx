import { useEffect, useState } from "preact/hooks";
import { ApiError } from "../api/client.ts";
import type { History, HistoryRange } from "../api/types.ts";
import { useLanguage } from "../i18n/index.ts";
import { type Summary, tableRows } from "../lib/chart.ts";
import { useNow } from "../lib/clock.ts";
import type { Measure } from "../lib/format.ts";
import { usePolling } from "../lib/poll.ts";
import { roomName, signalOf } from "../lib/rooms.ts";
import { RANGES, replaceRoute } from "../lib/router.ts";
import { useStore } from "../lib/store.ts";
import { isOld, knownHistory, loadHistory, roomsState, serverNow } from "../state/rooms.ts";
import { Chart } from "../ui/chart.tsx";
import { Choices } from "../ui/form.tsx";
import { BackIcon } from "../ui/icons.tsx";
import { LoadError, Loading, PageTitle } from "../ui/page.tsx";
import { Age, Battery, SensorStatus } from "../ui/status.tsx";

/** The smallest step of a chart. Asking more often would show nothing new. */
const CHART_REFRESH = 5 * 60_000;

export function RoomPage({ id, range }: { id: number; range: HistoryRange }) {
  const { t, format } = useLanguage();
  const state = useStore(roomsState);
  const now = useNow();
  const room = state.rooms?.find((one) => one.id === id);

  const back = (
    <a class="back" href="#/">
      <BackIcon />
      {t.room.back}
    </a>
  );
  if (!room) {
    return (
      <>
        {back}
        <PageTitle name={t.nav.overview}>{state.rooms ? t.room.unknown : t.nav.overview}</PageTitle>
        {state.rooms ? (
          <p class="page-note">{t.room.unknownText}</p>
        ) : (
          !state.problem && <Loading />
        )}
      </>
    );
  }

  const name = roomName(room.name, t.roomNames);
  const old = isOld(state, now);
  const { latest } = room;
  const help = t.statusHelp[room.status];
  return (
    <>
      {back}
      <header class="page-head">
        <PageTitle name={name}>{name}</PageTitle>
        <SensorStatus room={room} old={old} />
      </header>
      {help && !old && <p class={`explain ${room.status}`}>{help}</p>}
      {latest && (
        <>
          <Charts key={id} id={id} range={range} />
          <dl class="facts">
            <div>
              <dt>{t.room.lastReading}</dt>
              <dd>
                <Age reading={latest} now={serverNow(state, Math.max(now, state.receivedAt))} />
              </dd>
            </div>
            <div>
              <dt>{t.room.battery}</dt>
              <dd>
                <Battery level={latest.battery} named />
              </dd>
            </div>
            <div>
              <dt>{t.room.signal}</dt>
              <dd>
                {t.room.signals[signalOf(latest.rssi)]}{" "}
                <span class="quiet">({format.axisNumber(latest.rssi)} dBm)</span>
              </dd>
            </div>
          </dl>
        </>
      )}
    </>
  );
}

function Charts({ id, range }: { id: number; range: HistoryRange }) {
  const { t } = useLanguage();
  const state = useStore(roomsState);
  const [shown, setShown] = useState<History | null>(() => knownHistory(id, range));
  const [error, setError] = useState<ApiError | null>(null);
  const [table, setTable] = useState(false);

  async function load() {
    try {
      const history = await loadHistory(id, range);
      // The answer can be for a range that is not chosen any more.
      if (wanted.current === range) {
        setShown(history);
        setError(null);
      }
    } catch (reason) {
      if (wanted.current === range) {
        setError(reason instanceof ApiError ? reason : new ApiError("unexpected"));
      }
    }
  }
  const [wanted] = useState({ current: range });
  wanted.current = range;

  useEffect(() => {
    setError(null);
    const known = knownHistory(id, range);
    if (known) setShown(known);
  }, [id, range]);
  usePolling(load, CHART_REFRESH, range);

  const limits = state.rooms?.find((room) => room.id === id)?.limits;
  const waiting = shown?.range !== range;
  return (
    <>
      <Choices
        legend={t.chart.range}
        hideLegend
        look="row"
        value={range}
        choices={RANGES.map((value) => ({ value, label: t.chart.ranges[value] }))}
        onValue={(value) => replaceRoute({ page: "room", id, range: value })}
      />
      {error && waiting ? (
        <LoadError error={error} onRetry={load} />
      ) : shown ? (
        <>
          <div class="charts" aria-busy={waiting}>
            <Chart history={shown} quantity="temperature" waiting={waiting} />
            <Chart
              history={shown}
              quantity="humidity"
              waiting={waiting}
              {...(limits && { limits })}
            />
          </div>
          {shown.points.length > 0 && (
            <details class="panel" onToggle={(event) => setTable(event.currentTarget.open)}>
              <summary>{t.chart.table}</summary>
              {/* Only when it is open, because it is long. */}
              {table && <HistoryTable history={shown} />}
            </details>
          )}
        </>
      ) : (
        <Loading />
      )}
    </>
  );
}

function HistoryTable({ history }: { history: History }) {
  const { t, format } = useLanguage();
  const hours = history.range === "24h";
  const caption = hours ? t.chart.tableCaption.hours : t.chart.tableCaption.days;
  const cells = (value: Summary, show: (value: number) => Measure) => (
    <td>
      {show(value.average).text}
      <small>{t.chart.fromTo(show(value.min).value, show(value.max).value)}</small>
    </td>
  );
  return (
    <table>
      <caption>{caption}</caption>
      <thead>
        <tr>
          <th scope="col">{hours ? t.chart.time : t.chart.day}</th>
          <th scope="col">{t.room.temperature}</th>
          <th scope="col">{t.room.humidity}</th>
        </tr>
      </thead>
      <tbody>
        {tableRows(history).map((row) => (
          <tr key={row.start}>
            <th scope="row">{hours ? format.time(row.start) : format.day(row.start)}</th>
            {cells(row.temperature, format.temperature)}
            {cells(row.humidity, format.humidity)}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
