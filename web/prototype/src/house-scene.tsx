import type { ComponentChildren } from "preact";
import type { DayTime } from "./demo.ts";
import { land, type Point, scatter } from "./shapes.ts";
import type { HomeView, RoomView } from "./view.ts";

/*
 * Our own drawing: a house on a hill that is cut open, so each window is a real room. Everything in
 * it says something: the sky is the time, mist is humid air, dashed is unknown, and a flag is an
 * open ticket. `--at` and `--s` in home.css say where the house stands and how large it is.
 */
const WIDTH = 3400;
const HEIGHT = 640;
const HOUSE_X = 2300;
const HOUSE_WIDTH = 420;
const FLOOR = 566;
const GAP = 8;
const CELL_WIDTH = 124;
const CELL_HEIGHT = 88;

const FAR: Point[] = [
  [0, 470],
  [520, 438],
  [1000, 486],
  [1480, 424],
  [1900, 476],
  [2180, 452],
  [2560, 414],
  [2960, 470],
  [3400, 436],
];
const NEAR: Point[] = [
  [0, 530],
  [620, 500],
  [1240, 548],
  [1820, 498],
  [2160, 532],
  [2620, 520],
  [3020, 494],
  [3400, 528],
];
const FRONT: Point[] = [
  [0, 604],
  [900, 584],
  [1700, 600],
  [2060, 566],
  [2300, 556],
  [2540, 566],
  [2860, 594],
  [3400, 580],
];

/** The sky, the hills and the ground. The weather belongs to the rooms, so it is optional. */
function Valley(props: {
  time: DayTime;
  mist?: boolean;
  /** Where the stars begin, so that none stands behind the menu. */
  stars: number;
  children: ComponentChildren;
}) {
  const { time, mist = false, stars, children } = props;
  return (
    <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} aria-hidden="true" focusable="false">
      <Paints />
      {time === "night" && <Stars from={stars} />}
      <g class={`light ${time}`}>
        <circle class="glow" r="120" fill="url(#glow)" />
        {time === "night" ? (
          <path class="moon" d="M14 -30A32 32 0 1 0 30 14 26 26 0 0 1 14 -30Z" />
        ) : (
          <circle class="sun" r="32" />
        )}
      </g>
      <path class="land far" d={land(FAR, HEIGHT)} />
      {mist && (
        <g class="mist slow">
          <ellipse cx="1700" cy="470" rx="620" ry="52" fill="url(#mist)" />
          <ellipse cx="2560" cy="456" rx="560" ry="54" fill="url(#mist)" />
        </g>
      )}
      <path class="land near" d={land(NEAR, HEIGHT)} />
      {mist && (
        <g class="mist">
          <ellipse cx="1900" cy="548" rx="420" ry="40" fill="url(#mist)" />
          <ellipse cx="2800" cy="548" rx="440" ry="42" fill="url(#mist)" />
        </g>
      )}
      {/* The hill goes far down, because a large screen shows more of it. */}
      <path class="land front" d={land(FRONT, HEIGHT + 400)} />
      {children}
    </svg>
  );
}

function Paints() {
  return (
    <defs>
      <radialGradient id="mist">
        <stop class="mist-inside" offset="0" />
        <stop class="mist-inside soft" offset="0.55" />
        <stop class="mist-outside" offset="1" />
      </radialGradient>
      <radialGradient id="glow">
        <stop class="glow-inside" offset="0" />
        <stop class="glow-outside" offset="1" />
      </radialGradient>
      <pattern
        id="unknown"
        width="9"
        height="9"
        patternUnits="userSpaceOnUse"
        patternTransform="rotate(45)"
      >
        <path class="hatch" d="M0 0v9" />
      </pattern>
    </defs>
  );
}

function Stars({ from }: { from: number }) {
  return (
    <g class="stars">
      {Array.from({ length: 70 }, (_, index) => {
        const x = Math.round(scatter(index + 3) * WIDTH);
        const y = Math.round(from + scatter(index + 211) * (430 - from));
        return <circle key={index} cx={x} cy={y} r={1 + scatter(index + 97) * 1.2} />;
      })}
    </g>
  );
}

export function HouseScene({ home }: { home: HomeView }) {
  const { lost, open, chosen } = home;
  // A room keeps its place in the house in every language. The list is sorted by name.
  const rooms = home.rooms.toSorted((a, b) => a.room.id - b.room.id);
  const humid = rooms.some((one) => one.humid);
  return (
    <div class={`scene ${lost ? "sketch" : ""}`} aria-hidden="true">
      <Valley time={chosen.time} mist={humid} stars={275}>
        <House
          rooms={rooms}
          flag={open.length > 0}
          night={chosen.time === "night" || chosen.time === "sunset"}
        />
      </Valley>
    </div>
  );
}

/** For the login: the shutters are closed, because nobody may see the home before the login. */
export function ClosedHouse({ time }: { time: DayTime }) {
  const height = CELL_HEIGHT + 2 * GAP;
  return (
    <div class="scene" aria-hidden="true">
      <Valley time={time} stars={0}>
        <g class="house" transform={`translate(${HOUSE_X - HOUSE_WIDTH / 2} ${FLOOR - height})`}>
          <path class="roof" d={`M-26 0 34-72h${HOUSE_WIDTH - 68}l60 72Z`} />
          <rect class="wall" x="0" y="0" width={HOUSE_WIDTH} height={height} />
          {[34, 106, 276, 348].map((x) => (
            <g key={x} class="shutter" transform={`translate(${x} 26)`}>
              <rect width="38" height="46" rx="3" />
              <path d="M19 4v38M6 14h8M6 23h8M6 32h8M24 14h8M24 23h8M24 32h8" />
            </g>
          ))}
          <path class="door" d={`M186 ${height}V38a24 24 0 0 1 48 0v${height - 38}Z`} />
          <circle class="wall" cx="224" cy="70" r="3" />
          <rect class="step" x="-12" y={height - 2} width={HOUSE_WIDTH + 24} height="7" rx="2" />
        </g>
      </Valley>
    </div>
  );
}

function House({ rooms, flag, night }: { rooms: RoomView[]; flag: boolean; night: boolean }) {
  const rows = rooms.length <= 3 ? 1 : Math.ceil(rooms.length / 4) > 2 ? 3 : 2;
  const columns = Math.max(1, Math.ceil(rooms.length / rows));
  const cell = (HOUSE_WIDTH - GAP * (columns + 1)) / columns;
  const height = rows * (CELL_HEIGHT + GAP) + GAP;
  return (
    <g class="house" transform={`translate(${HOUSE_X - HOUSE_WIDTH / 2} ${FLOOR - height})`}>
      {flag && (
        <g class="flag">
          <path class="flag-pole" d="M330-60v-76" />
          <path class="flag-cloth" d="M330-136h58l-13 18 13 18h-58Z" />
        </g>
      )}
      <path class="roof" d={`M-26 0 34-72h${HOUSE_WIDTH - 68}l60 72Z`} />
      <rect class="wall" x="0" y="0" width={HOUSE_WIDTH} height={height} />
      {rooms.map((one, index) => (
        <Cell
          key={one.room.id}
          view={one}
          night={night}
          width={cell}
          x={GAP + (index % columns) * (cell + GAP)}
          y={GAP + Math.floor(index / columns) * (CELL_HEIGHT + GAP)}
        />
      ))}
      <rect class="step" x="-12" y={height - 2} width={HOUSE_WIDTH + 24} height="7" rx="2" />
    </g>
  );
}

/** The same room, large, on its own page. */
export function RoomScene({ view, night }: { view: RoomView; night: boolean }) {
  return (
    <svg
      class={`room-scene ${view.unknown ? "unknown" : ""}`}
      viewBox={`0 0 ${CELL_WIDTH} ${CELL_HEIGHT}`}
      aria-hidden="true"
      focusable="false"
    >
      <Paints />
      <Cell view={view} night={night} width={CELL_WIDTH} x={0} y={0} />
    </svg>
  );
}

function Cell(props: { view: RoomView; x: number; y: number; width: number; night: boolean }) {
  const { view, x, y, width, night } = props;
  const { room, unknown, humid, lit, hasTicket } = view;
  const drawing = FURNITURE[room.name] ?? FURNITURE.other;
  return (
    <g class={`cell ${night ? (lit ? "lit" : "dark") : ""}`} transform={`translate(${x} ${y})`}>
      {unknown ? (
        <>
          <rect class="cell-unknown" width={width} height={CELL_HEIGHT} rx="4" />
          <rect width={width} height={CELL_HEIGHT} rx="4" fill="url(#unknown)" />
        </>
      ) : (
        <>
          <rect class={`cell-paint tint-${room.id}`} width={width} height={CELL_HEIGHT} rx="4" />
          <g transform={`translate(${(width - CELL_WIDTH) / 2} 0)`}>{drawing}</g>
        </>
      )}
      {humid && (
        // An inner svg cuts off the steam at the walls: only this room is humid.
        <svg width={width} height={CELL_HEIGHT} aria-hidden="true">
          <g class="steam">
            <ellipse cx={width * 0.35} cy="30" rx="66" ry="26" fill="url(#mist)" />
            <ellipse cx={width * 0.72} cy="50" rx="62" ry="28" fill="url(#mist)" />
            <ellipse cx={width * 0.2} cy="70" rx="58" ry="22" fill="url(#mist)" />
          </g>
        </svg>
      )}
      {hasTicket && (
        <rect class="cell-ticket" x="-2" y="-2" width={width + 4} height={CELL_HEIGHT + 4} rx="6" />
      )}
    </g>
  );
}

/** Each drawing fills a room of 124 x 88. Classes: `a` is dark, `b` is light, `c` is between. */
const FURNITURE: Record<string, ComponentChildren> = {
  bathroom: (
    <>
      <path class="s" d="M20 54V17h15v6" />
      <path class="a" d="M28 23h14l3 5H25Z" />
      <path class="b" d="M13 58h64v9a15 15 0 0 1-15 15H28a15 15 0 0 1-15-15Z" />
      <rect class="a" x="9" y="53" width="72" height="6" rx="3" />
      <path class="a" d="M26 82h5v5h-5ZM59 82h5v5h-5Z" />
      <circle class="b" cx="103" cy="31" r="12" />
      <path class="a" d="M90 56h26v4a9 9 0 0 1-9 9h-8a9 9 0 0 1-9-9Z" />
      <path class="c" d="M100 69h6v18h-6Z" />
    </>
  ),
  bedroom: (
    <>
      <rect class="b" x="44" y="14" width="28" height="20" rx="2" />
      <path class="c" d="m46 32 8-10 6 7 4-4 6 7Z" />
      <rect class="a" x="9" y="40" width="7" height="47" rx="3" />
      <rect class="b" x="14" y="62" width="76" height="17" rx="5" />
      <rect class="b" x="19" y="53" width="23" height="12" rx="6" />
      <path class="c" d="M44 63a7 7 0 0 1 7-7h32a8 8 0 0 1 8 8v15H44Z" />
      <path class="a" d="M14 78h78v5H14ZM88 78h5v9h-5Z" />
      <rect class="a" x="99" y="66" width="18" height="21" rx="2" />
      <path class="s" d="M108 66v-9" />
      <path class="b" d="m102 57 3-11h6l3 11Z" />
    </>
  ),
  hallway: (
    <>
      <rect class="a" x="12" y="20" width="36" height="67" rx="3" />
      <rect class="c" x="18" y="27" width="24" height="20" rx="2" />
      <circle class="b" cx="42" cy="56" r="2" />
      <rect class="a" x="60" y="20" width="54" height="4" rx="2" />
      <path class="c" d="M66 24h9l5 34H61Z" />
      <path class="b" d="M88 24h8l5 26H83Z" />
      <path class="s" d="M108 24v7" />
      <rect class="a" x="60" y="69" width="54" height="5" rx="2" />
      <path class="a" d="M63 74h4v13h-4ZM107 74h4v13h-4Z" />
      <path class="b" d="M73 87v-6h5l7 6ZM90 87v-6h5l7 6Z" />
    </>
  ),
  kitchen: (
    <>
      <path class="c" d="M22 0h20v12l9 9H13l9-9Z" />
      <rect class="b" x="8" y="53" width="76" height="34" rx="2" />
      <path class="s" d="M33 58v26M59 58v26" />
      <rect class="a" x="4" y="49" width="84" height="5" rx="2" />
      <path class="a" d="M21 36h22v13H21ZM17 39h30v3H17ZM29 32h6v4h-6Z" />
      <path class="c" d="M64 36h13l-3 13h-7Z" />
      <rect class="b" x="96" y="20" width="24" height="67" rx="4" />
      <path class="s" d="M96 44h24M101 30v8M101 50v12" />
    </>
  ),
  living_room: (
    <>
      <rect class="b" x="24" y="13" width="17" height="21" rx="2" />
      <rect class="b" x="47" y="18" width="21" height="14" rx="2" />
      <path class="a" d="M14 55a9 9 0 0 1 9-9h42a9 9 0 0 1 9 9v14H14Z" />
      <rect class="a" x="8" y="58" width="72" height="22" rx="8" />
      <rect class="c" x="18" y="58" width="25" height="13" rx="4" />
      <rect class="c" x="45" y="58" width="25" height="13" rx="4" />
      <path class="a" d="M16 80h4v7h-4ZM68 80h4v7h-4Z" />
      <path class="s" d="M95 87V34M89 87h12" />
      <path class="b" d="M88 38 92 22h8l4 16Z" />
      <path class="c" d="M108 72h12l-2 15h-8Z" />
      <path class="s" d="M114 72c0-10-5-13-6-19M114 70c0-9 4-12 6-17" />
    </>
  ),
  utility_room: (
    <>
      <rect class="b" x="9" y="43" width="38" height="44" rx="4" />
      <path class="s" d="M9 53h38M14 48h8" />
      <circle class="a" cx="28" cy="70" r="12" />
      <circle class="c" cx="28" cy="70" r="7" />
      <path class="a" d="M58 27h56v4H58ZM58 56h56v4H58Z" />
      <path class="c" d="M63 14h18v13H63ZM62 42h24l-2 14H64Z" />
      <path class="b" d="M88 12h9v15h-9ZM100 17h9v10h-9ZM92 44h16v12H92Z" />
      <path class="s" d="M68 60v14" />
      <path class="a" d="M61 74h14l3 13H58Z" />
    </>
  ),
  other: (
    <>
      <path class="a" d="M62 24h50v4H62ZM62 50h50v4H62Z" />
      <path class="c" d="M68 10h10v14H68ZM81 14h8v10h-8ZM94 38h12v12H94Z" />
      <path class="a" d="M16 38h6v24h26v6H22v19h-6ZM42 68h6v19h-6Z" />
    </>
  ),
};
