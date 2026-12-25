import type { Reading, Room } from "../api/types.ts";
import { useLanguage } from "../i18n/index.ts";
import { isTooHumid, LOW_BATTERY } from "../lib/rooms.ts";
import { BatteryIcon, CheckIcon, NoDataIcon, SilentIcon, WarningIcon } from "./icons.tsx";

/** Always a sign and a word, never only a colour. */
export function SensorStatus({ room, old }: { room: Room; old: boolean }) {
  const { t } = useLanguage();
  if (old && room.status === "ok") {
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
  }[room.status];
  return (
    <span
      class={`status ${{ ok: "good", silent: "alert", suspicious: "alert", no_data: "off" }[room.status]}`}
    >
      <Sign />
      {t.status[room.status]}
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
export function Age({ reading, now }: { reading: Reading; now: number }) {
  const { t, format } = useLanguage();
  const age = now - Date.parse(reading.measured_at);
  return (
    <time dateTime={reading.measured_at} title={format.dateTime(Date.parse(reading.measured_at))}>
      {age < 60_000 ? t.room.justNow : format.age(age)}
    </time>
  );
}

/** A scale from 0 to 100 % with the humidity as a pointer. The area over the limit is marked. */
export function HumidityScale({ room }: { room: Room }) {
  if (!room.latest) return null;
  const { humidity } = room.latest;
  const limit = room.limits.open_above;
  return (
    <svg class={`scale ${isTooHumid(room) ? "over" : ""}`} aria-hidden="true" focusable="false">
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
