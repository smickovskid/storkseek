// Test builders (imported by *.test.ts only).
import type { NetEvent, TabRow } from "../lib/types";

export const tab = (o: Partial<TabRow> = {}): TabRow => ({
  id: "t1",
  session: "aaaaaaaa",
  goal: "",
  agent: "",
  url: "https://a.test/",
  title: "A",
  idle: 0,
  busy: false,
  live: false,
  closes_in: 600,
  failed: 0,
  errors: 0,
  doc: 200,
  doc_bad: false,
  ...o,
});

export const req = (o: Partial<NetEvent> = {}): NetEvent => ({
  ts: 1000,
  method: "GET",
  status: 200,
  type: "document",
  url: "https://a.test/",
  ...o,
});
