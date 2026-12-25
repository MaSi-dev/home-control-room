import { useId, useLayoutEffect, useMemo, useState } from "preact/hooks";
import type { History, HumidityLimits, Reading } from "../api/types.ts";
import { useLanguage } from "../i18n/index.ts";
import {
  bandPath,
  linePath,
  moveSlot,
  type Place,
  place,
  type Quantity,
  quietSide,
  samples,
  segments,
  slotStart,
  summary,
  timeline,
  valueScale,
} from "../lib/chart.ts";
import type { Format, Measure } from "../lib/format.ts";
import { type Tick, timeTicks } from "../lib/time.ts";

interface ChartProps {
  history: History;
  quantity: Quantity;
  /** The value of now. `null` if nobody knows it. */
  latest: Reading | null;
  /** Only for humidity. */
  limits?: HumidityLimits;
  /** While another range loads, the old chart stays, but paler. */
  waiting: boolean;
}

const RULES = {
  temperature: { minSpan: 4 },
  humidity: { minSpan: 20, floor: 0, ceiling: 100 },
};

export function Chart({ history, quantity, latest, limits, waiting }: ChartProps) {
  const { t, format } = useLanguage();
  const heading = useId();
  const [frame, size] = useSize();
  const [slot, setSlot] = useState<number | null>(null);

  const line = useMemo(() => timeline(history), [history]);
  const all = useMemo(() => samples(history, quantity), [history, quantity]);
  const parts = useMemo(() => segments(all), [all]);
  const total = useMemo(() => summary(all), [all]);
  const name = t.room[quantity];
  const show = format[quantity];

  const last = all.at(-1);
  // A new history can be shorter than the place where the finger was.
  const active = slot !== null && slot < line.slots ? slot : null;
  const sample = active === null ? last : all.find((one) => one.slot === active);

  const { width, em } = size;
  const height = Math.max(190, em * 12.5);
  const left = em * 2.4;
  const bottom = height - em * 1.7;
  const top = em * 0.6;
  const right = width - em * 0.4;
  const scale = valueScale(all, {
    ...RULES[quantity],
    // With space for the texts over and under the two lines.
    include: limits ? [limits.open_above + 3, limits.close_below - 3] : [],
  });
  const y = place(scale.min, scale.max, bottom, top);
  // A step is drawn at its middle, because its value is the average of the whole step.
  const x = place(-0.5, line.slots - 0.5, left, right);
  const xTime = place(line.from, line.to, left, right);
  const ticks = timeTicks(history.range, line.from, line.to, (right - left) / (em * 3.6));

  const labelPart = (em * 10) / (right - left);
  // With very large text there is no space in the chart. Then the limits stand under it.
  const labelsFit = labelPart < 0.8;
  const mark = (value: number, text: string, above: boolean): Mark => ({
    value,
    text,
    above,
    // The text is about 3 % of humidity high.
    side: quietSide(all, line.slots, value + (above ? 1.5 : -1.5), labelPart),
  });
  const marks = limits
    ? [
        mark(limits.open_above, t.chart.limitOpen(format.limit(limits.open_above)), true),
        mark(limits.close_below, t.chart.limitClose(format.limit(limits.close_below)), false),
      ]
    : [];

  function slotAt(clientX: number, element: Element): number {
    const inside = clientX - element.getBoundingClientRect().left;
    const part = (inside - left) / (right - left);
    return Math.max(0, Math.min(line.slots - 1, Math.floor(part * line.slots)));
  }

  function onKeyDown(event: KeyboardEvent) {
    const from = active ?? last?.slot ?? 0;
    const page = Math.round(line.slots / 12);
    const moves: Record<string, () => number | null> = {
      ArrowLeft: () => moveSlot(all, from, -1),
      ArrowDown: () => moveSlot(all, from, -1),
      ArrowRight: () => moveSlot(all, from, 1),
      ArrowUp: () => moveSlot(all, from, 1),
      PageDown: () => moveSlot(all, from, -1, page),
      PageUp: () => moveSlot(all, from, 1, page),
      Home: () => all[0]?.slot ?? null,
      End: () => last?.slot ?? null,
      Escape: () => null,
    };
    const move = moves[event.key];
    if (!move) return;
    event.preventDefault();
    setSlot(move());
  }

  // Every point of the chart is the average of a step. Only the latest reading is "now".
  const now = active === null && latest ? latest[quantity] : null;
  const slotShown = active ?? last?.slot;
  let when = "";
  if (now !== null) when = t.chart.now;
  else if (slotShown !== undefined) {
    const step = stepText(format, line.step, slotStart(line, slotShown));
    when = sample ? t.chart.averageIn(step) : step;
  }
  const value = now ?? sample?.average;
  const valueText = value === undefined ? t.chart.noReading : show(value).text;

  return (
    <section class={`panel chart ${quantity}`} aria-labelledby={heading}>
      <div class="chart-head">
        <div>
          <h2 id={heading}>{name}</h2>
          <p class="chart-when">{when}</p>
        </div>
        <div class="chart-value">
          {value === undefined ? <span>{valueText}</span> : <Value measure={show(value)} />}
          <p>
            {
              now !== null
                ? total && t.chart.averageOf(show(total.average).text)
                : sample
                  ? t.chart.fromTo(show(sample.min).text, show(sample.max).text)
                  : "\u00a0" /* A space keeps the height, so the page does not jump. */
            }
          </p>
        </div>
      </div>

      {all.length === 0 ? (
        <p class="chart-empty">{t.chart.empty}</p>
      ) : (
        <>
          {total && (
            <p class="sr-only">
              {t.chart.summary(
                name,
                show(total.average).text,
                show(total.min).text,
                show(total.max).text,
              )}
              {limits && ` ${t.chart.limitOpen(format.limit(limits.open_above))}.`}
            </p>
          )}
          <div
            ref={frame}
            class={`plot ${waiting ? "waiting" : ""}`}
            role="slider"
            tabIndex={0}
            aria-label={t.chart.explore(name)}
            aria-valuemin={0}
            aria-valuemax={line.slots - 1}
            aria-valuenow={active ?? last?.slot ?? 0}
            aria-valuetext={`${when}: ${valueText}`}
            onKeyDown={onKeyDown}
            onBlur={() => setSlot(null)}
            onPointerDown={(event) => setSlot(slotAt(event.clientX, event.currentTarget))}
            onPointerMove={(event) => setSlot(slotAt(event.clientX, event.currentTarget))}
            // A finger has no "leave": the value stays readable until the next touch elsewhere.
            onPointerLeave={(event) => event.pointerType === "mouse" && setSlot(null)}
          >
            {width > 0 && (
              <svg width={width} height={height} aria-hidden="true" focusable="false">
                {scale.ticks.map((value) => (
                  <g key={value}>
                    <line class="grid" x1={left} x2={right} y1={y(value)} y2={y(value)} />
                    <text
                      class="tick"
                      x={left - em * 0.5}
                      y={y(value) + em * 0.27}
                      text-anchor="end"
                    >
                      {format.axisNumber(value)}
                    </text>
                  </g>
                ))}
                {ticks.map((tick) => (
                  <TimeTick
                    key={tick.at}
                    tick={tick}
                    x={xTime(tick.at)}
                    labelX={xTime(Math.min(tick.labelAt, line.to))}
                    left={left}
                    right={right}
                    top={top}
                    bottom={bottom}
                    em={em}
                    text={tickText(format, tick, (right - left) / 7 > em * 3.4)}
                  />
                ))}
                {parts.map((part) => (
                  <path key={part[0]?.slot} class="band" d={bandPath(part, x, y)} />
                ))}
                {marks.map((mark) => (
                  <Limit
                    key={mark.value}
                    mark={mark}
                    named={labelsFit}
                    left={left}
                    right={right}
                    em={em}
                    y={y}
                  />
                ))}
                {parts.map((part) =>
                  part.length === 1 && part[0] ? (
                    <circle
                      key={part[0].slot}
                      class="dot"
                      cx={x(part[0].slot)}
                      cy={y(part[0].average)}
                      r="1.5"
                    />
                  ) : (
                    <path key={part[0]?.slot} class="line" d={linePath(part, x, y)} />
                  ),
                )}
                {active !== null && (
                  <line class="cursor" x1={x(active)} x2={x(active)} y1={top} y2={bottom} />
                )}
                {sample && (
                  <circle class="dot ring" cx={x(sample.slot)} cy={y(sample.average)} r="4.5" />
                )}
              </svg>
            )}
          </div>
          <ul class="legend">
            <li>
              <span class="key-line" />
              {t.chart.average}
            </li>
            <li>
              <span class="key-band" />
              {t.chart.spread}
            </li>
            {!labelsFit &&
              marks.map((mark) => (
                <li key={mark.value}>
                  <span class="key-limit" />
                  {mark.text}
                </li>
              ))}
          </ul>
        </>
      )}
    </section>
  );
}

export function Value({ measure }: { measure: Measure }) {
  return (
    <span class="value">
      {measure.value}
      <span class="unit">{measure.unit}</span>
    </span>
  );
}

function TimeTick(props: {
  tick: Tick;
  x: number;
  labelX: number;
  left: number;
  right: number;
  top: number;
  bottom: number;
  em: number;
  text: string;
}) {
  const { tick, x, labelX, left, right, em } = props;
  // A label that would be cut off is left out. Its grid line stays.
  const half = (props.text.length * em * 0.42) / 2;
  const fits = labelX - half >= left - em && labelX + half <= right + em * 0.4;
  return (
    <g>
      <line class={`grid ${tick.kind}`} x1={x} x2={x} y1={props.top} y2={props.bottom} />
      {fits && (
        <text
          class={`tick ${tick.kind}`}
          x={labelX}
          y={props.bottom + em * 1.25}
          text-anchor="middle"
        >
          {props.text}
        </text>
      )}
    </g>
  );
}

interface Mark {
  value: number;
  text: string;
  side: "start" | "end";
  above: boolean;
}

function Limit(props: {
  mark: Mark;
  named: boolean;
  left: number;
  right: number;
  em: number;
  y: Place;
}) {
  const { mark, left, right, em, y } = props;
  const at = y(mark.value);
  return (
    <g>
      <line class="limit" x1={left} x2={right} y1={at} y2={at} />
      {props.named && (
        <text
          class="limit-label"
          x={mark.side === "start" ? left + 6 : right - 6}
          y={mark.above ? at - em * 0.4 : at + em * 0.95}
          text-anchor={mark.side}
        >
          {mark.text}
        </text>
      )}
    </g>
  );
}

function tickText(format: Format, tick: Tick, wide: boolean): string {
  if (tick.kind === "time") return format.clock(tick.at);
  if (tick.kind === "date") return format.shortDate(tick.at);
  return wide ? format.weekdayAndDay(tick.at) : format.weekday(tick.at);
}

/** For example "Sat 15 Jun, 14:00 – 14:30". A step never needs a second date. */
function stepText(format: Format, step: number, start: number): string {
  return `${format.dateTime(start)} – ${format.time(start + step)}`;
}

/** The width of the element and the size of the text, both in pixels. */
function useSize() {
  // Not a ref: the element is missing while there are no readings, and appears later.
  const [node, setNode] = useState<HTMLDivElement | null>(null);
  const [size, setSize] = useState({ width: 0, em: 16 });
  useLayoutEffect(() => {
    if (!node) return;
    const update = () => {
      const em = Number.parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
      setSize({ width: node.clientWidth, em });
    };
    update();
    const observer = new ResizeObserver(update);
    observer.observe(node);
    return () => observer.disconnect();
  }, [node]);
  return [setNode, size] as const;
}
