import type { Light, MouldRisk, Reading, RoomStatus } from "../api/types.ts";
import { useLanguage } from "../i18n/index.ts";
import { LOW_BATTERY } from "../lib/rooms.ts";
import {
  BatteryIcon,
  CheckIcon,
  LevelIcon,
  LightOffIcon,
  LightOnIcon,
  LightUnknownIcon,
  NoDataIcon,
  SilentIcon,
  WarningIcon,
} from "./icons.tsx";

/** Always a sign and a word, never only a colour. */
export function SensorStatus({ status, old }: { status: RoomStatus; old: boolean }) {
  const { t } = useLanguage();
  if (old && status === "ok") {
    return (
      <span class="status off">
        <NoDataIcon />
        {t.statusOld}
      </span>
    );
  }
  const Sign = {
    ok: CheckIcon,
    silent: SilentIcon,
    suspicious: WarningIcon,
    no_data: NoDataIcon,
  }[status];
  return (
    <span
      class={`status ${{ ok: "good", silent: "alert", suspicious: "alert", no_data: "off" }[status]}`}
    >
      <Sign />
      {t.status[status]}
    </span>
  );
}

/** Calmer than the status of the sensor, because it is only an estimate. */
export function Mould({ risk }: { risk: MouldRisk | null }) {
  const { t } = useLanguage();
  return (
    <span class={`mould ${risk ?? "unknown"}`}>
      {risk ? (
        <LevelIcon level={({ low: 1, medium: 2, high: 3 } as const)[risk]} />
      ) : (
        <NoDataIcon />
      )}
      {t.mould.risk(risk ? t.mould.levels[risk] : t.mould.unknown)}
    </span>
  );
}

/** `old`: nobody knows whether this is still so. Then it must not look like the state of now. */
export function LightState({ light, old }: { light: Light; old: boolean }) {
  const { t, format } = useLanguage();
  const { on, brightness } = light;
  let state = t.lights.off;
  if (on === null) state = t.lights.notReachable;
  else if (on) state = brightness ? t.lights.onWith(format.percent(brightness)) : t.lights.on;
  let Sign = on ? LightOnIcon : LightOffIcon;
  if (old || on === null) Sign = LightUnknownIcon;
  return (
    <span class={`light-state ${old ? "old" : ""}`}>
      <Sign />
      {old ? t.lights.last(state) : state}
    </span>
  );
}

/** `named`: the word "Battery" already stands beside it. */
export function Battery({ level, named = false }: { level: number; named?: boolean }) {
  const { t, format } = useLanguage();
  const low = level <= LOW_BATTERY;
  return (
    <span class={`battery ${low ? "low" : ""}`}>
      <BatteryIcon level={level} />
      {!named && (low ? t.room.batteryLow : <span class="sr-only">{t.room.battery}</span>)}{" "}
      {format.percent(level)}
      {named && low && ` (${t.room.low})`}
    </span>
  );
}

/** How long ago the reading was made, by the clock of the server. */
export function Age(props: { reading: Pick<Reading, "measured_at">; now: number }) {
  const { reading, now } = props;
  const { t, format } = useLanguage();
  const age = now - Date.parse(reading.measured_at);
  return (
    <time dateTime={reading.measured_at} title={format.dateTime(Date.parse(reading.measured_at))}>
      {age < 60_000 ? t.room.justNow : format.age(age)}
    </time>
  );
}

/** A scale from 0 to 100 % with the humidity as a pointer. The area over the limit is marked. */
export function HumidityScale(props: { humidity: number; limit: number; over: boolean }) {
  const { humidity, limit, over } = props;
  return (
    <svg class={`scale ${over ? "over" : ""}`} aria-hidden="true" focusable="false">
      <rect class="scale-track" x="0" y="11" width="100%" height="4" rx="2" />
      <rect class="scale-over" x={`${limit}%`} y="11" width={`${100 - limit}%`} height="4" rx="2" />
      <line class="scale-limit" x1={`${limit}%`} x2={`${limit}%`} y1="8" y2="18" />
      {/* An inner svg can stand at a percentage, a path cannot. */}
      <svg
        x={`${Math.max(2, Math.min(98, humidity))}%`}
        y="0"
        overflow="visible"
        aria-hidden="true"
      >
        <path class="scale-pointer" d="M0 10.5-5.5 1.5h11Z" />
      </svg>
    </svg>
  );
}
