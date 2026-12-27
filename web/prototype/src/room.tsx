import { useMemo, useState } from "preact/hooks";
import type { Climate, History, HistoryRange, MouldRisk } from "../../src/api/types.ts";
import { useLanguage } from "../../src/i18n/index.ts";
import { type Summary, tableRows } from "../../src/lib/chart.ts";
import type { Measure } from "../../src/lib/format.ts";
import { mouldRiskOf, signalOf } from "../../src/lib/rooms.ts";
import { RANGES, replaceRoute } from "../../src/lib/router.ts";
import { Chart } from "../../src/ui/chart.tsx";
import { Choices } from "../../src/ui/form.tsx";
import { CheckIcon, DropIcon, SilentIcon } from "../../src/ui/icons.tsx";
import { Notice, PageTitle } from "../../src/ui/page.tsx";
import { LightState, Mould } from "../../src/ui/status.tsx";
import { historyOf } from "./demo.ts";
import { RoomScene } from "./house-scene.tsx";
import { Back, LostNote, TicketCard } from "./shared.tsx";
import { type HomeView, type RoomView, useHome } from "./view.ts";

export function RoomPage({ id, range }: { id: number; range: HistoryRange }) {
  const home = useHome();
  const { t } = home;
  const view = home.rooms.find((one) => one.room.id === id);
  const back = <Back link="#/">{t.room.back}</Back>;
  if (!view) {
    return (
      <>
        {back}
        <PageTitle name={t.room.title}>{t.room.unknown}</PageTitle>
        <Notice title={t.room.unknownText} />
      </>
    );
  }
  const { room, unknown } = view;
  const ticket = home.open.find((one) => one.room.id === id);
  return (
    <>
      {back}
      <LostNote home={home} />
      <div class="split three">
        <div class="stack">
          <RoomHead view={view} home={home} />
          {ticket && <TicketCard ticket={ticket} home={home} title={(link) => <h2>{link}</h2>} />}
          {unknown && !home.lost && <p class="explain">{t.statusHelp[room.status]}</p>}
          <Charts view={view} range={range} home={home} />
        </div>
        <div class="stack">
          <MouldPanel
            risk={home.lost ? null : mouldRiskOf(room, home.now)}
            climate={room.climate}
            humidNow={view.humid || view.hasTicket}
          />
          <Facts view={view} home={home} />
        </div>
        <div class="stack">
          <Heating view={view} home={home} />
          <Lights view={view} home={home} />
          <section class="panel">
            <h2>{t.limits.title}</h2>
            <p>
              {t.limits.text(
                home.format.limit(room.limits.open_above),
                home.format.limit(room.limits.close_below),
                t.limits.minutes(room.limits.minutes),
              )}
            </p>
          </section>
        </div>
      </div>
    </>
  );
}

function RoomHead({ view, home }: { view: RoomView; home: HomeView }) {
  const { room, name, humid, unknown, humidity, temperature, last, age } = view;
  const { t, own, chosen } = home;
  const night = chosen.time === "night" || chosen.time === "sunset";
  return (
    <header class={`room-head tint-${room.id} ${humid ? "humid" : ""} ${unknown ? "unknown" : ""}`}>
      <PageTitle name={t.room.title}>{name}</PageTitle>
      <p class="room-state">
        {humid ? <DropIcon /> : unknown ? <SilentIcon /> : <CheckIcon />}
        {humid ? t.room.tooHumid : unknown ? own.noValue : own.fine}
      </p>
      <RoomScene view={view} night={night} />
      {unknown ? (
        <p class="room-last">
          {own.lastAt(last)}
          <span>{age}</span>
        </p>
      ) : (
        <dl>
          <div>
            <dt>{t.room.humidity}</dt>
            <dd>{humidity}</dd>
          </div>
          <div>
            <dt>{t.room.temperature}</dt>
            <dd>{temperature}</dd>
          </div>
        </dl>
      )}
    </header>
  );
}

function Charts(props: { view: RoomView; range: HistoryRange; home: HomeView }) {
  const { view, range, home } = props;
  const { t, own, chosen } = home;
  const { room, unknown } = view;
  const [table, setTable] = useState(false);
  const history = useMemo(() => historyOf(room.id, range, chosen), [room.id, range, chosen]);
  const latest = unknown ? null : room.latest;
  return (
    // Without a fresh reading, home.css hides the large number that the chart shows for its end.
    <div class={`stack ${unknown ? "past" : ""}`}>
      <Choices
        legend={t.chart.range}
        hideLegend
        look="row"
        value={range}
        choices={RANGES.map((value) => ({ value, label: t.chart.ranges[value] }))}
        onValue={(value) => replaceRoute({ page: "room", id: room.id, range: value })}
      />
      {unknown && <p class="quiet">{own.whileFresh}</p>}
      <Chart
        history={history}
        quantity="humidity"
        latest={latest}
        limits={room.limits}
        waiting={false}
      />
      <Chart history={history} quantity="temperature" latest={latest} waiting={false} />
      <details class="panel" onToggle={(event) => setTable(event.currentTarget.open)}>
        <summary>{t.chart.table}</summary>
        {table && <HistoryTable history={history} />}
      </details>
    </div>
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
    // With large text only the table moves sideways, and for that the keyboard must reach it.
    // biome-ignore lint/a11y/noNoninteractiveTabindex: see above
    <section class="table" tabIndex={0} aria-label={caption}>
      <table>
        <caption>{caption}</caption>
        <thead>
          <tr>
            <th scope="col">{hours ? t.chart.time : t.chart.day}</th>
            <th scope="col">{t.room.humidity}</th>
            <th scope="col">{t.room.temperature}</th>
          </tr>
        </thead>
        <tbody>
          {tableRows(history).map((row) => (
            <tr key={row.start}>
              <th scope="row">
                {hours ? format.weekdayAndTime(row.start) : format.day(row.start)}
              </th>
              {cells(row.humidity, format.humidity)}
              {cells(row.temperature, format.temperature)}
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

/** The texts and their order come from the real app. */
function MouldPanel(props: { risk: MouldRisk | null; climate: Climate; humidNow: boolean }) {
  const { risk, climate, humidNow } = props;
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
        </>
      ) : (
        <p>{t.mould.notCurrent}</p>
      )}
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
      <p class="quiet">{t.mould.estimate}</p>
    </section>
  );
}

function Facts({ view, home }: { view: RoomView; home: HomeView }) {
  const { t, own, format, lost } = home;
  const { room, unknown, last, age } = view;
  const { latest, climate } = room;
  if (!latest) return null;
  const { dew_point: dew, absolute_humidity: water } = climate;
  return (
    <section class="panel">
      <h2>{lost ? t.statusOld : t.status[room.status]}</h2>
      <dl class="facts">
        <div>
          <dt>{t.room.lastReading}</dt>
          <dd>{unknown ? `${last}, ${age}` : t.room.justNow}</dd>
        </div>
        {!unknown && dew !== null && (
          <div>
            <dt>{t.room.dewPoint}</dt>
            <dd>
              {format.temperature(dew).text}
              <small>{t.room.dewPointNote}</small>
            </dd>
          </div>
        )}
        {!unknown && water !== null && (
          <div>
            <dt>{t.room.absoluteHumidity}</dt>
            <dd>
              {format.waterInAir(water)}
              <small>{t.room.absoluteHumidityNote}</small>
            </dd>
          </div>
        )}
        {/* This helps to find out why a sensor is silent, so it stays, with its time. */}
        <div>
          <dt>{unknown ? own.batteryThen : t.room.battery}</dt>
          <dd>{format.percent(latest.battery)}</dd>
        </div>
        {!unknown && (
          <div>
            <dt>{t.room.signal}</dt>
            <dd>{t.room.signals[signalOf(latest.rssi)]}</dd>
          </div>
        )}
      </dl>
    </section>
  );
}

/** Only text: this app cannot change the heating, so nothing here may look like a control. */
function Heating({ view, home }: { view: RoomView; home: HomeView }) {
  const { t, own, format, lost, clock } = home;
  const { heating } = view.room;
  if (!heating) return null;
  const { target_temperature: target, valve_position: valve } = heating;
  let position = t.heating.valveClosed;
  if (valve === null) position = t.heating.unknown;
  else if (valve > 0) position = t.heating.valveOpen(format.percent(valve));
  const facts = [
    [t.heating.temperature, format.temperature(heating.temperature).text],
    [t.heating.target, target === null ? t.heating.unknown : format.temperature(target).text],
    [t.heating.valve, position],
  ];
  return (
    <section class="panel">
      <h2>{t.heating.title}</h2>
      <dl class="facts">
        {facts.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd class={lost ? "none" : ""}>{lost ? own.noValue : value}</dd>
          </div>
        ))}
        <div>
          <dt>{t.heating.lastMessage}</dt>
          <dd>{lost ? clock(heating.measured_at) : t.room.justNow}</dd>
        </div>
      </dl>
      <p class="quiet">{t.heating.note}</p>
    </section>
  );
}

/** Only text here too: this app cannot switch a light. */
function Lights({ view, home }: { view: RoomView; home: HomeView }) {
  const { t, own, lost, clock } = home;
  const { lights } = view.room;
  const [one] = lights;
  if (!one) return null;
  return (
    <section class="panel">
      <h2>{t.lights.title}</h2>
      <dl class="facts">
        {lights.map((light) => (
          <div key={light.name}>
            <dt>{light.name}</dt>
            <dd class={lost ? "none" : ""}>
              {lost ? own.noValue : <LightState light={light} old={false} />}
            </dd>
          </div>
        ))}
        <div>
          <dt>{t.heating.lastMessage}</dt>
          <dd>{lost ? clock(one.measured_at) : t.room.justNow}</dd>
        </div>
      </dl>
      <p class="quiet">{t.lights.note}</p>
    </section>
  );
}
