import { expect, test } from "vitest";
import { foldScale } from "./scale";

const STEPS = [1, 2, 5, 10, 30, 60];

test("no idle gap: linear, ticks across", () => {
  const sc = foldScale(0, 20_000, [[1000, 3000]]);
  expect(sc.folds).toEqual([]);
  expect(sc.x(10_000)).toBe(0.5);
  expect(sc.t(0.25)).toBe(5000);
  expect(sc.ticks(STEPS)).toEqual([0, 5000, 10_000, 15_000, 20_000]);
});

test("a 9 minute idle gap folds to a narrow band; both sides keep their scale", () => {
  const busy: [number, number][] = [
    [0, 10_000],
    [550_000, 560_000],
  ];
  const sc = foldScale(0, 560_000, busy);
  expect(sc.folds.map((f) => [f.a, f.b])).toEqual([[10_000, 550_000]]);
  const [fold] = sc.folds;
  expect(fold.x1 - fold.x0).toBeLessThan(0.06); // 6% of 20 s shown, of 21.2 s total
  expect(sc.x(5000)).toBeCloseTo(5000 / 21_200); // seconds before the gap stay readable
  expect(sc.x(555_000)).toBeCloseTo((10_000 + 1200 + 5000) / 21_200);
  for (const t of [0, 7000, 10_000, 300_000, 550_000, 559_000])
    expect(sc.t(sc.x(t))).toBeCloseTo(t);
  expect(sc.ticks(STEPS)).toEqual([0, 5000, 10_000, 550_000, 555_000, 560_000]); // none in the fold
});

test("the idle tail before an idle close folds too", () => {
  const sc = foldScale(0, 610_000, [[0, 4000]]);
  expect(sc.folds.map((f) => [f.a, f.b])).toEqual([[4000, 610_000]]);
  expect(sc.x(610_000)).toBe(1);
  expect(sc.x(-5)).toBe(0);
});
