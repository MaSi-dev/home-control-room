import type { ComponentChildren } from "preact";
import { land, line, type Point, scatter } from "./shapes.ts";
import type { HomeView, RoomView } from "./view.ts";

/*
 * Our own drawing: a wide valley, and a house that is cut open. Each window of the house is a real
 * room. The page only shows a part of the valley: `--at` in house.css says where the house stands.
 */
const WIDTH = 3400;
const HEIGHT = 640;
const HOUSE_X = 2300;
const HOUSE_WIDTH = 420;
const FLOOR = 566;
const GAP = 8;
const CELL_HEIGHT = 88;

const FAR: Point[] = [
  [0, 392],
  [240, 340],
  [520, 398],
  [800, 318],
  [1090, 384],
  [1360, 306],
  [1640, 376],
  [1880, 322],
  [2120, 372],
  [2440, 292],
  [2720, 362],
  [3020, 312],
  [3400, 372],
];
const MIDDLE: Point[] = [
  [0, 452],
  [300, 408],
  [620, 470],
  [960, 398],
  [1290, 462],
  [1600, 392],
  [1900, 452],
  [2250, 404],
  [2620, 452],
  [2920, 392],
  [3400, 446],
];
const NEAR: Point[] = [
  [0, 512],
  [350, 474],
  [760, 528],
  [1150, 462],
  [1500, 520],
  [1840, 476],
  [2200, 508],
  [2600, 488],
  [3000, 520],
  [3400, 480],
];
const FRONT: Point[] = [
  [0, 596],
  [500, 566],
  [1000, 604],
  [1500, 578],
  [1850, 588],
  [2080, 560],
  [2300, 556],
  [2520, 560],
  [2800, 590],
  [3400, 572],
];

const TREES: [x: number, y: number, size: number][] = [
  [1010, 604, 0.9],
  [1190, 594, 1.25],
  [1262, 596, 0.8],
  [1420, 586, 1],
  [1560, 584, 1.35],
  [1640, 588, 0.85],
  [1890, 586, 1.1],
  [2040, 572, 0.8],
  [2562, 570, 1.15],
  [2632, 578, 0.75],
  [2810, 592, 1.3],
  [2950, 588, 0.9],
  [3110, 584, 1.2],
];

export function HouseScene({ home }: { home: HomeView }) {
  const { lost, ticket, time } = home;
  // A room keeps its place in the house in every language. The cards are sorted by name.
  const rooms = home.rooms.toSorted((a, b) => a.room.id - b.room.id);
  const humid = rooms.some((one) => one.humid);
  return (
    <div class={`scene ${lost ? "sketch" : ""}`} aria-hidden="true">
      <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} aria-hidden="true" focusable="false">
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

        {time === "night" && !lost && <Stars />}
        {!lost && (
          <g class={`light ${time}`}>
            <circle class="glow" r="150" fill="url(#glow)" />
            {time === "night" ? (
              <path class="moon" d="M14 -30A32 32 0 1 0 30 14 26 26 0 0 1 14 -30Z" />
            ) : (
              <circle class="sun" r="34" />
            )}
          </g>
        )}
        {(time === "morning" || time === "midday") && !lost && !humid && <Birds />}

        <path class="land far" d={land(FAR, HEIGHT)} />
        <path class="land middle" d={land(MIDDLE, HEIGHT)} />
        <Orchard />
        <path class="land near" d={land(NEAR, HEIGHT)} />
        <Fields />
        {humid && (
          <g class="mist slow">
            <ellipse cx="1500" cy="446" rx="620" ry="62" fill="url(#mist)" />
            <ellipse cx="2560" cy="410" rx="620" ry="70" fill="url(#mist)" />
            <ellipse cx="2060" cy="470" rx="380" ry="62" fill="url(#mist)" />
          </g>
        )}
        <path class="land front" d={land(FRONT, HEIGHT + 4)} />
        <path
          class="path"
          d="M2286 562c-6 14 34 18 22 34s-66 18-60 48h62c-2-24 46-30 54-50 6-16-36-18-40-32Z"
        />
        {TREES.map(([x, y, size]) => (
          <Tree key={x} x={x} y={y} size={size} />
        ))}
        <House rooms={rooms} flag={ticket !== null} night={time === "night" || time === "sunset"} />
        {humid && (
          <>
            <g class="mist">
              <ellipse cx="1240" cy="556" rx="560" ry="54" fill="url(#mist)" />
              <ellipse cx="1860" cy="556" rx="330" ry="50" fill="url(#mist)" />
              <ellipse cx="2950" cy="552" rx="440" ry="56" fill="url(#mist)" />
            </g>
            <g class="mist slow">
              <ellipse cx="1720" cy="598" rx="520" ry="42" fill="url(#mist)" />
              <ellipse cx="2420" cy="602" rx="420" ry="34" fill="url(#mist)" />
            </g>
          </>
        )}
      </svg>
    </div>
  );
}

function Stars() {
  return (
    <g class="stars">
      {Array.from({ length: 90 }, (_, index) => {
        const x = Math.round(scatter(index + 3) * WIDTH);
        const y = Math.round(scatter(index + 211) * 290);
        const size = 1 + scatter(index + 97) * 1.5;
        return <circle key={index} class={index % 7 === 0 ? "blink" : ""} cx={x} cy={y} r={size} />;
      })}
    </g>
  );
}

function Birds() {
  return (
    <g class="birds">
      <path d="M1880 268q10-11 19 0 10-11 19 0M1942 242q8-9 15 0 8-9 15 0M1846 232q7-8 13 0 7-8 13 0" />
    </g>
  );
}

/** Rows of small trees on the hill behind. */
function Orchard() {
  return (
    <g class="orchard">
      {Array.from({ length: 21 }, (_, index) => {
        const row = index % 3;
        const x = 1500 + Math.floor(index / 3) * 34 + row * 12;
        return (
          <circle key={index} cx={x} cy={420 + row * 18 + Math.abs(x - 1610) * 0.1} r={7 + row} />
        );
      })}
      {Array.from({ length: 15 }, (_, index) => {
        const row = index % 3;
        const x = 2880 + Math.floor(index / 3) * 36 + row * 12;
        return (
          <circle key={index} cx={x} cy={420 + row * 18 + Math.abs(x - 2940) * 0.1} r={7 + row} />
        );
      })}
    </g>
  );
}

/** Furrows that follow the hill. */
function Fields() {
  const rows = [0, 1, 2, 3];
  return (
    <g class="fields">
      {rows.map((row) => (
        <path
          key={row}
          d={line([
            [960 - row * 20, 512 + row * 15],
            [1150, 480 + row * 17],
            [1330 + row * 14, 514 + row * 14],
          ])}
        />
      ))}
      {rows.map((row) => (
        <path
          key={row}
          d={line([
            [2560 + row * 14, 502 + row * 13],
            [2700, 506 + row * 14],
            [2900 - row * 16, 520 + row * 12],
          ])}
        />
      ))}
    </g>
  );
}

function Tree({ x, y, size }: { x: number; y: number; size: number }) {
  return (
    <g class="tree" transform={`translate(${x} ${y}) scale(${size})`}>
      <path class="trunk" d="M0 2V-34M0-16l9-10" />
      <path
        class="crown"
        d="M0-88c14 0 21 9 21 19 9 3 13 10 13 18 0 13-13 21-34 21s-34-8-34-21c0-8 4-15 13-18 0-10 7-19 21-19Z"
      />
      <path class="crown-light" d="M-3-82c8-3 17 2 18 12 7 2 11 7 12 13-14-6-29-8-30-25Z" />
    </g>
  );
}

function House({ rooms, flag, night }: { rooms: RoomView[]; flag: boolean; night: boolean }) {
  const rows = rooms.length <= 3 ? 1 : Math.ceil(rooms.length / 4) > 2 ? 3 : 2;
  const columns = Math.max(1, Math.ceil(rooms.length / rows));
  const cell = (HOUSE_WIDTH - GAP * (columns + 1)) / columns;
  const height = rows * (CELL_HEIGHT + GAP) + GAP;
  const middle = HOUSE_WIDTH / 2;
  return (
    <g class="house" transform={`translate(${HOUSE_X - middle} ${FLOOR - height})`}>
      <path class="chimney" d="M232 0v-104h30V0ZM227-110h40v9h-40Z" />
      {flag && (
        <g class="flag">
          <path class="flag-pole" d="M330-30v-112" />
          <g class="flag-cloth">
            <path d="M330-140h70v15a9 9 0 0 0 0 18v15h-70Z" />
            <path class="flag-line" d="M382-134v38" />
            <path class="flag-text" d="M343-124h24M343-113h28M343-102h16" />
          </g>
        </g>
      )}
      <path class="roof" d={`M-26 0 34-72h${HOUSE_WIDTH - 68}l60 72Z`} />
      <path class="roof-light" d="M34-72h352l8 10H26ZM10-44h400M-8-22h436" />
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

function Cell(props: { view: RoomView; x: number; y: number; width: number; night: boolean }) {
  const { view, x, y, width, night } = props;
  const { room, unknown, humid, lit, ticket } = view;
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
          <g transform={`translate(${(width - 124) / 2} 0)`}>{drawing}</g>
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
      {ticket && (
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
