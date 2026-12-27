import { land, line, type Point, scatter } from "./shapes.ts";
import type { HomeView } from "./view.ts";

/*
 * Our own drawing. Each ridge is a wide strip that is not made smaller on a phone: a phone shows
 * the middle of it, a computer all of it.
 */
const WIDTH = 1600;
const HEIGHT = 96;

/** The height of a ridge at `x`. Each index gives another line, always the same one. */
function crestAt(index: number, x: number): number {
  const wave =
    Math.sin(x / (150 + index * 17) + index * 2.1) * 0.5 +
    Math.sin(x / (67 + index * 9) + index * 4.7) * 0.3 +
    Math.sin(x / 31 + index * 1.3) * 0.09;
  return 50 - wave * 38;
}

function crest(index: number): Point[] {
  return Array.from({ length: 81 }, (_, step) => [
    step * 20,
    Number(crestAt(index, step * 20).toFixed(1)),
  ]);
}

export function RidgeSky({ home }: { home: HomeView }) {
  const { time, lost } = home;
  return (
    <div class="sky-picture" aria-hidden="true">
      {!lost && time === "night" && (
        <svg
          class="sky-stars"
          viewBox="0 0 1600 420"
          preserveAspectRatio="xMidYMid slice"
          aria-hidden="true"
        >
          {Array.from({ length: 110 }, (_, index) => (
            <circle
              key={index}
              class={index % 9 === 0 ? "blink" : ""}
              cx={Math.round(scatter(index + 41) * 1600)}
              cy={Math.round(scatter(index + 7) * 400)}
              r={0.8 + scatter(index + 19) * 1.3}
            />
          ))}
        </svg>
      )}
      {!lost && (
        <svg class={`sky-light ${time}`} viewBox="-120 -120 240 240" aria-hidden="true">
          <circle class="halo wide" r="112" />
          <circle class="halo" r="82" />
          {time === "night" ? (
            <>
              <circle class="disc" r="50" />
              <path
                class="moon-sea"
                d="M-22-24a11 11 0 1 0 .1 0ZM14 6a15 13 0 1 0 .1 0ZM12-32a6 6 0 1 0 .1 0Z"
              />
            </>
          ) : (
            <circle class="disc" r="50" />
          )}
        </svg>
      )}
    </div>
  );
}

export function Crest(props: {
  index: number;
  beacon?: boolean;
  mist?: boolean;
  unknown?: boolean;
  lit?: boolean;
}) {
  const { index, beacon = false, mist = false, unknown = false, lit = false } = props;
  const points = crest(index);
  const lower = points.map(([x, y]): Point => [x, y + 9 + Math.sin(x / 47 + index) * 5]);
  // Where no trees are: they stand in groups 300 apart.
  const hut = 640 + index * 47 - (index > 4 ? 300 : 0) + 170;
  return (
    <svg
      class="crest"
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      preserveAspectRatio="none"
      aria-hidden="true"
      focusable="false"
    >
      {unknown ? (
        <>
          <path class="crest-land" d={land(points, HEIGHT + 1)} />
          {[0, 9].map((down) => (
            <path
              key={down}
              class="contour"
              d={line(points.map(([x, y]): Point => [x, y + down]))}
            />
          ))}
        </>
      ) : (
        <>
          <Trees index={index} />
          {index % 2 === 1 && <Hut x={hut} y={crestAt(index, hut)} lit={lit} />}
          <path class="crest-land" d={land(points, HEIGHT + 1)} />
          <path
            class="crest-light"
            d={`${line(points)}${line(lower.toReversed()).replace("M", "L")}Z`}
          />
        </>
      )}
      {beacon && <Beacon x={912} y={crestAt(index, 912)} />}
      {mist && (
        <g>
          <defs>
            <radialGradient id="ridge-mist">
              <stop class="mist-inside" offset="0" />
              <stop class="mist-inside soft" offset="0.5" />
              <stop class="mist-outside" offset="1" />
            </radialGradient>
          </defs>
          <g class="mist">
            <ellipse cx="520" cy="62" rx="420" ry="30" fill="url(#ridge-mist)" />
            <ellipse cx="1180" cy="54" rx="470" ry="34" fill="url(#ridge-mist)" />
          </g>
          <g class="mist slow">
            <ellipse cx="830" cy="74" rx="400" ry="28" fill="url(#ridge-mist)" />
            <ellipse cx="140" cy="80" rx="360" ry="26" fill="url(#ridge-mist)" />
            <ellipse cx="1500" cy="84" rx="330" ry="26" fill="url(#ridge-mist)" />
          </g>
        </g>
      )}
    </svg>
  );
}

function Trees({ index }: { index: number }) {
  const count = 26;
  const size = 0.7 + Math.min(index, 4) * 0.1;
  return (
    <g class="crest-trees">
      {Array.from({ length: count }, (_, number) => {
        const group = Math.floor(number / 5);
        const x = 40 + group * 300 + index * 47 + scatter(number + index * 31) * 120;
        const y = crestAt(index, x) + 2;
        const tall = (11 + scatter(number * 3 + index) * 8) * size;
        return <ellipse key={number} cx={x} cy={y - tall * 0.7} rx={tall * 0.42} ry={tall} />;
      })}
    </g>
  );
}

function Hut({ x, y, lit }: { x: number; y: number; lit: boolean }) {
  return (
    <g class="hut" transform={`translate(${x} ${y})`}>
      <path d="M-15 6v-17h30V6ZM-19-10 0-24l19 14Z" />
      <path class={lit ? "hut-window lit" : "hut-window"} d="M-4-8h8v8h-8Z" />
    </g>
  );
}

/** A signal tower, as people once used on mountains to pass on a warning. */
function Beacon({ x, y }: { x: number; y: number }) {
  return (
    <g class="beacon" transform={`translate(${x} ${y + 4})`}>
      <circle class="beacon-glow" cy="-50" r="30" />
      <path class="beacon-tower" d="M-10 4-6-40H6L10 4ZM-11-42h22v4h-22Z" />
      <path
        class="beacon-fire"
        d="M0-66c8 9 9 14 9 17A9 7 0 0 1-9-49c0-4 4-6 5-11 2 2 3 3 4 5 1-4 0-7 0-11Z"
      />
    </g>
  );
}
