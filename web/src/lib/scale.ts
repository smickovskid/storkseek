// The timeline's time axis with idle gaps folded (no Solid imports: tested in node).

const FOLD_MS = 30_000; // a gap with no call and no screenshot longer than this is folded
const FOLD_SHARE = 0.06; // a fold's width, as a share of the time shown unfolded

interface Piece {
  a: number; // real time, ms
  b: number;
  x0: number; // position, 0..1
  x1: number;
  fold: boolean;
}

export interface Scale {
  /** Position 0..1 of a real time. */
  x: (t: number) => number;
  /** Real time at a position 0..1. */
  t: (x: number) => number;
  /** Folded idle gaps, for their markers. */
  folds: Piece[];
  /** Times (ms since start) every `step` that fall in the unfolded parts; step fits ~8 across. */
  ticks: (steps: number[]) => number[];
}

/** Linear from start to end, except gaps over FOLD_MS between busy spans ([from, to] of calls,
 *  [at, at] of screenshots), which shrink to a fixed narrow width. */
export function foldScale(start: number, end: number, busy: [number, number][]): Scale {
  const gaps: [number, number][] = [];
  let reach = start;
  for (const [a, b] of [...busy].sort((p, q) => p[0] - q[0])) {
    if (a - reach > FOLD_MS) gaps.push([reach, a]);
    reach = Math.max(reach, b);
  }
  if (end - reach > FOLD_MS) gaps.push([reach, end]);
  const idle = gaps.reduce((n, [a, b]) => n + b - a, 0);
  const shown = Math.max(end - start - idle, 1);
  const foldW = shown * FOLD_SHARE;
  const total = shown + gaps.length * foldW;
  const pieces: Piece[] = [];
  let at = start;
  let d = 0;
  const add = (b: number, w: number, fold: boolean) => {
    pieces.push({ a: at, b, x0: d / total, x1: (d + w) / total, fold });
    at = b;
    d += w;
  };
  for (const [a, b] of gaps) {
    add(a, a - at, false);
    add(b, foldW, true);
  }
  add(end, end - at, false);
  const lerp = (v: number, a0: number, a1: number, b0: number, b1: number) =>
    a1 === a0 ? b0 : b0 + ((v - a0) / (a1 - a0)) * (b1 - b0);
  const at0 = pieces[0];
  return {
    x: (t) => {
      const p = pieces.find((q) => t <= q.b) ?? pieces.at(-1) ?? at0;
      return t < start ? 0 : Math.min(lerp(t, p.a, p.b, p.x0, p.x1), 1);
    },
    t: (x) => {
      const p = pieces.find((q) => x <= q.x1) ?? pieces.at(-1) ?? at0;
      return lerp(x, p.x0, p.x1, p.a, p.b);
    },
    folds: pieces.filter((p) => p.fold),
    ticks: (steps) => {
      const step =
        (steps.find((s) => shown / (s * 1000) <= 8) ?? steps.at(-1) ?? Number.NaN) * 1000;
      const out: number[] = [];
      for (const p of pieces)
        if (!p.fold)
          for (let k = Math.ceil((p.a - at0.a) / step); at0.a + k * step <= p.b; k++)
            out.push(k * step);
      return out;
    },
  };
}
