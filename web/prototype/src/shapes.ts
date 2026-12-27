export type Point = readonly [x: number, y: number];

/** A soft line through the middle of each pair of points. */
export function line(points: readonly Point[]): string {
  const [first = [0, 0]] = points;
  let path = `M${first[0]} ${first[1]}`;
  for (let index = 1; index < points.length - 1; index++) {
    const [x, y] = points[index] as Point;
    const [nextX, nextY] = points[index + 1] as Point;
    path += `Q${x} ${y} ${(x + nextX) / 2} ${(y + nextY) / 2}`;
  }
  const last = points.at(-1) ?? first;
  return `${path}L${last[0]} ${last[1]}`;
}

/** The same line, filled down to `bottom`. */
export function land(points: readonly Point[], bottom: number): string {
  const first = points[0]?.[0] ?? 0;
  return `${line(points)}V${bottom}H${first}Z`;
}

/** Looks random, but the same number always gives the same value, from 0 to 1. */
export function scatter(seed: number): number {
  const value = Math.sin(seed * 127.1 + 311.7) * 43758.5453;
  return value - Math.floor(value);
}
