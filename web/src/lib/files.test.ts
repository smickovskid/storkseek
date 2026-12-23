// @vitest-environment node
import { expect, test } from "vitest";
import { tab } from "../testing/fixtures";
import { groupFiles } from "./files";
import type { FileEntry } from "./types";

const f = (name: string, session: string): FileEntry => ({
  name,
  session,
  size: 1,
  expires_in: 60,
  mtime: 0,
});
const files = [f("mine", "s1"), f("other", "s2"), f("gone", "s9"), f("orphan", "")];
const tabs = [tab({ id: "t1", session: "s1" }), tab({ id: "t2", session: "s2" })];
const shape = (g: ReturnType<typeof groupFiles>) =>
  g.map((x) => [x.title, x.files.map((y) => y.name)]);

test("focused tab's session first, then other open sessions, then earlier ones", () => {
  expect(shape(groupFiles(files, tabs, "t1"))).toEqual([
    ["session s1 (focused tab)", ["mine"]],
    ["other open sessions", ["other"]],
    ["earlier sessions", ["gone", "orphan"]],
  ]);
});

test("without a focused tab every open session counts as other", () => {
  expect(shape(groupFiles(files, tabs, null))).toEqual([
    ["other open sessions", ["mine", "other"]],
    ["earlier sessions", ["gone", "orphan"]],
  ]);
  expect(shape(groupFiles(files, tabs, "t404"))[0][0]).toBe("other open sessions");
});

test("empty groups are left out", () => {
  expect(groupFiles([], tabs, "t1")).toEqual([]);
  expect(shape(groupFiles([f("mine", "s1")], tabs, "t1"))).toEqual([
    ["session s1 (focused tab)", ["mine"]],
  ]);
});
