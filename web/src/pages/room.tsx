import { useEffect, useState } from "preact/hooks";
import { ApiError } from "../api/client.ts";
import type {
  Climate,
  Heating,
  HeatingStatus,
  History,
  HistoryRange,
  Light,
  MouldRisk,
  Reading,
  Room,
} from "../api/types.ts";
import { useLanguage } from "../i18n/index.ts";
import { type Summary, tableRows } from "../lib/chart.ts";
import { useNow } from "../lib/clock.ts";
import type { Measure } from "../lib/format.ts";
import { usePolling } from "../lib/poll.ts";
import {
  hasOnlyHeating,
  heatingStatusOf,
  isFresh,
  isTooHumid,
  lightStatusOf,
  mouldRiskOf,
  onlyLightOf,
  roomName,
  signalOf,
  statusOf,
} from "../lib/rooms.ts";
import { href, RANGES, replaceRoute } from "../lib/router.ts";
import { useStore } from "../lib/store.ts";
import {
  isOld,
  knownHistory,
  type LoadedHistory,
  loadHistory,
  REFRESH,
  roomsState,
  serverNow,
} from "../state/rooms.ts";
import { Chart } from "../ui/chart.tsx";
import { Choices } from "../ui/form.tsx";
import { BackIcon, TicketIcon } from "../ui/icons.tsx";
import { LoadError, Loading, PageTitle } from "../ui/page.tsx";
import { Age, Battery, LightState, Mould, SensorStatus } from "../ui/status.tsx";
import { LimitsDialog } from "./limits.tsx";

/** The smallest step of a chart. Asking more often would show nothing new. */
const CHART_REFRESH = 5 * 60_000;

export function RoomPage(props: { id: number; range: HistoryRange; admin: boolean }) {
  const { id, range, admin } = props;
  const { t, format } = useLanguage();
  const state = useStore(roomsState);
  const clock = useNow();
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
  const now = serverNow(state, Math.max(clock, state.receivedAt));
  const old = isOld(state, clock);
  const { latest, climate, heating } = room;
  const status = statusOf(room, now);
  const onlyHeating = hasOnlyHeating(room);
  const onlyLights = onlyLightOf(room) !== null;
  let help = t.statusHelp[status];
  if (onlyHeating) help = t.heating.only;
  if (onlyLights) help = t.lights.only;
  return (
    <>
      {back}
      <header class="page-head">
        <PageTitle name={t.room.title}>{name}</PageTitle>
        {!onlyHeating && !onlyLights && <SensorStatus status={status} old={old} />}
      </header>
      {help && !old && <p class={`explain ${status}`}>{help}</p>}
      {room.open_ticket && (
        <a class="open-ticket" href={href({ page: "ticket", id: room.open_ticket.id })}>
          <TicketIcon />
          {t.tickets.link(room.open_ticket.number)}
        </a>
      )}
      {latest && (
        <>
          <Charts id={id} range={range} current={!old && isFresh(latest, now) ? latest : null} />
          <dl class="facts">
            <div>
              <dt>{t.room.lastReading}</dt>
              <dd>
                <Age reading={latest} now={now} />
              </dd>
            </div>
            {climate.dew_point !== null && (
              <div>
                <dt>{t.room.dewPoint}</dt>
                <dd>
                  {format.temperature(climate.dew_point).text}
                  <small>{t.room.dewPointNote}</small>
                </dd>
              </div>
            )}
            {climate.absolute_humidity !== null && (
              <div>
                <dt>{t.room.absoluteHumidity}</dt>
                <dd>
                  {format.waterInAir(climate.absolute_humidity)}
                  <small>{t.room.absoluteHumidityNote}</small>
                </dd>
              </div>
            )}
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
          <MouldPanel
            risk={old ? null : mouldRiskOf(room, now)}
            climate={climate}
            current={!old && status === "ok"}
            humidNow={room.open_ticket !== null || isTooHumid(room, now)}
          />
        </>
      )}
      {heating && (
        <HeatingPanel heating={heating} status={heatingStatusOf(room, now)} old={old} now={now} />
      )}
      {room.lights.length > 0 && <LightsPanel lights={room.lights} old={old} now={now} />}
      <Limits room={room} name={name} admin={admin} />
    </>
  );
}

interface MouldProps {
  risk: MouldRisk | null;
  climate: Climate;
  /** Whether there are readings that say something about now. */
  current: boolean;
  /** Whether this page also says that the room is too humid. */
  humidNow: boolean;
}

/** The risk, how it is estimated, and what helps. Nobody knows here whether airing does. */
function MouldPanel({ risk, climate, current, humidNow }: MouldProps) {
  const { t, format } = useLanguage();
  const { surface_humidity: surface, known_hours: known, damp_hours: damp } = climate;
  return (
    <section class="panel mould-panel">
      <h2>
        <Mould risk={risk} />
      </h2>
      {risk && surface !== null && known !== null ? (
        <>
          <p>{t.mould.surface(format.percent(surface))}</p>
          {damp ? <p>{t.mould.damp(damp, known)}</p> : null}
          {/* Missing hours are not dry hours. But no risk is higher than a high one. */}
          {known < 24 && risk !== "high" && <p>{t.mould.missing(known)}</p>}
        </>
      ) : (
        <p>{current && known !== null ? t.mould.notEnough(known) : t.mould.notCurrent}</p>
      )}
      <p class="quiet">{t.mould.estimate}</p>
      {/* "Nothing to do" would contradict a ticket. */}
      {risk === "low" && <p>{humidNow ? t.mould.advice.humidNow : t.mould.advice.nothing}</p>}
      {(risk === "medium" || risk === "high") && (
        <>
          <h3>{t.mould.advice.title}</h3>
          <ul>
            {risk === "high" && <li>{t.mould.advice.look}</li>}
            {risk === "high" && <li>{t.mould.advice.expert}</li>}
            <li>{t.mould.advice.laundry}</li>
            <li>{t.mould.advice.furniture}</li>
            <li>{t.mould.advice.heating}</li>
            <li>{t.mould.advice.shower}</li>
          </ul>
          <h3>{t.mould.advice.airingTitle}</h3>
          <p>{t.mould.advice.airing}</p>
        </>
      )}
    </section>
  );
}

interface HeatingProps {
  heating: Heating;
  status: HeatingStatus | null;
  /** Whether the whole page is old, because the server does not answer. */
  old: boolean;
  now: number;
}

/** Only text: this app cannot change the heating, so nothing here may look like a control. */
function HeatingPanel({ heating, status, old, now }: HeatingProps) {
  const { t, format } = useLanguage();
  const target = heating.target_temperature;
  const valve = heating.valve_position;
  return (
    <section class="panel heating-panel">
      <h2>{t.heating.title}</h2>
      {status === "silent" && !old && <p class="explain silent">{t.heating.silent}</p>}
      <dl class="facts">
        <div>
          <dt>{t.heating.temperature}</dt>
          <dd>{format.temperature(heating.temperature).text}</dd>
        </div>
        <div>
          <dt>{t.heating.target}</dt>
          <dd>{target === null ? t.heating.unknown : format.temperature(target).text}</dd>
        </div>
        <div>
          <dt>{t.heating.valve}</dt>
          <dd>
            {valve === null
              ? t.heating.unknown
              : valve === 0
                ? t.heating.valveClosed
                : t.heating.valveOpen(format.percent(valve))}
          </dd>
        </div>
        <div>
          <dt>{t.heating.lastMessage}</dt>
          <dd>
            <Age reading={heating} now={now} />
          </dd>
        </div>
      </dl>
      <p class="quiet">{t.heating.note}</p>
    </section>
  );
}

interface LightsProps {
  lights: Light[];
  old: boolean;
  now: number;
}

/** Only text here too: this app cannot switch a light. */
function LightsPanel({ lights, old, now }: LightsProps) {
  const { t, format } = useLanguage();
  const sorted = lights.toSorted((a, b) => a.name.localeCompare(b.name, format.locale));
  const isSilent = (light: Light) => lightStatusOf(light, now) === "silent";
  return (
    <section class="panel lights-panel">
      <h2>{t.lights.title}</h2>
      {!old && lights.some(isSilent) && <p class="explain silent">{t.lights.silent}</p>}
      <dl class="facts">
        {sorted.map((light) => (
          <div key={light.name}>
            <dt>{light.name}</dt>
            <dd>
              <LightState light={light} old={old || isSilent(light)} />
              <small>
                <Age reading={light} now={now} />
              </small>
            </dd>
          </div>
        ))}
      </dl>
      <p class="quiet">{t.lights.note}</p>
    </section>
  );
}

/** Everybody can read the limits, and admins can change them. */
function Limits({ room, name, admin }: { room: Room; name: string; admin: boolean }) {
  const { t, format } = useLanguage();
  const [open, setOpen] = useState(false);
  const [saved, setSaved] = useState(false);
  const { open_above, close_below, minutes } = room.limits;
  return (
    <section class="panel limits">
      <h2>{t.limits.title}</h2>
      <p>
        {t.limits.text(
          format.limit(open_above),
          format.limit(close_below),
          t.limits.minutes(minutes),
        )}
      </p>
      {admin && (
        <button type="button" class="button" onClick={() => setOpen(true)}>
          {t.limits.change}
        </button>
      )}
      <p class="toast" role="status">
        {saved && <span>{t.limits.saved}</span>}
      </p>
      {open && (
        <LimitsDialog
          room={room}
          name={name}
          onClose={() => setOpen(false)}
          onDone={() => {
            setOpen(false);
            setSaved(true);
          }}
        />
      )}
    </section>
  );
}

interface ChartsProps {
  id: number;
  range: HistoryRange;
  /** The latest reading, only while it says something about now. */
  current: Reading | null;
}

function Charts({ id, range, current }: ChartsProps) {
  const { t, format } = useLanguage();
  const state = useStore(roomsState);
  const [shown, setShown] = useState<LoadedHistory | null>(() => knownHistory(id, range));
  const [error, setError] = useState<ApiError | null>(null);
  const [table, setTable] = useState(false);

  async function load() {
    try {
      const loaded = await loadHistory(id, range);
      // The answer can be for a range that is not chosen any more.
      if (wanted.current === range) {
        setShown(loaded);
        setError(null);
      }
      return CHART_REFRESH;
    } catch (reason) {
      if (wanted.current === range) {
        setError(reason instanceof ApiError ? reason : new ApiError("unexpected"));
      }
      // Sooner than usual, so that the chart recovers together with the rooms.
      return REFRESH;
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
  const waiting = shown?.history.range !== range;
  // Next to an old chart, "now" would be misleading.
  const latest = error ? null : current;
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
          {error && (
            <LoadError error={error} onRetry={load}>
              {t.connection.asOf(format.dateTime(shown.at))}
            </LoadError>
          )}
          <div class="charts" aria-busy={waiting}>
            <Chart
              history={shown.history}
              quantity="temperature"
              latest={latest}
              waiting={waiting}
            />
            <Chart
              history={shown.history}
              quantity="humidity"
              latest={latest}
              waiting={waiting}
              {...(limits && { limits })}
            />
          </div>
          {shown.history.points.length > 0 && (
            <details class="panel" onToggle={(event) => setTable(event.currentTarget.open)}>
              <summary>{t.chart.table}</summary>
              {/* Only when it is open, because it is long. */}
              {table && <HistoryTable history={shown.history} />}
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
    // With large text the table is wider than a phone. Then only the table moves sideways, and
    // for that the keyboard must reach it.
    // biome-ignore lint/a11y/noNoninteractiveTabindex: see above
    <section class="table" tabIndex={0} aria-label={caption}>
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
              <th scope="row">
                {hours ? format.weekdayAndTime(row.start) : format.day(row.start)}
              </th>
              {cells(row.temperature, format.temperature)}
              {cells(row.humidity, format.humidity)}
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
