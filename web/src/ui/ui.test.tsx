import { createSignal, flush } from "solid-js";
import { afterEach, expect, test, vi } from "vitest";
import { required } from "../testing/required";
import { mount, text } from "../testing/testing";
import { ConfirmButton } from "./ConfirmButton";
import { ConfirmDialog } from "./ConfirmDialog";
import { ThemeToggle } from "./ThemeToggle";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

test("ConfirmButton: first click arms, second within 4 s confirms, then it is disarmed", () => {
  vi.useFakeTimers();
  const done = vi.fn();
  const { el, dispose } = mount(() => <ConfirmButton label="Close tab" onConfirm={done} />);
  const b = required(el.querySelector("button"));
  b.click();
  flush();
  expect([text(b), done.mock.calls.length]).toEqual(["Click again to confirm", 0]);
  b.click();
  flush();
  expect([text(b), done.mock.calls.length]).toEqual(["Close tab", 1]);
  b.click();
  flush();
  vi.advanceTimersByTime(4000);
  flush();
  expect(text(b)).toBe("Close tab"); // 4 s passed: disarmed
  b.click();
  flush();
  expect(done).toHaveBeenCalledTimes(1); // that click only armed it again
  dispose();
});

test("ConfirmButton: a change of resetKey disarms; disabled is passed through", () => {
  const [key, setKey] = createSignal("t1");
  const { el, dispose } = mount(() => (
    <ConfirmButton
      label="Close tab"
      onConfirm={() => {}}
      resetKey={key()}
      disabled={key() === "none"}
    />
  ));
  const b = required(el.querySelector("button"));
  b.click();
  flush();
  setKey("t2");
  flush();
  expect(text(b)).toBe("Close tab");
  setKey("none");
  flush();
  expect(b.disabled).toBe(true);
  dispose();
});

test("ThemeToggle: label names the other theme, a click switches and saves, system changes apply while nothing is saved", () => {
  let change: ((e: { matches: boolean }) => void) | undefined;
  vi.stubGlobal("matchMedia", () => ({
    addEventListener: (_: string, f: typeof change) => {
      change = f;
    },
    removeEventListener: () => {},
  }));
  localStorage.clear();
  document.documentElement.dataset.colorMode = "dark";
  const { el, dispose } = mount(() => <ThemeToggle />);
  const b = required(el.querySelector("button"));
  expect(text(b)).toBe("Light mode");
  required(change)({ matches: true });
  flush();
  expect([document.documentElement.dataset.colorMode, text(b)]).toEqual(["light", "Dark mode"]);
  b.click();
  flush();
  expect([
    document.documentElement.dataset.colorMode,
    localStorage.getItem("theme"),
    text(b),
  ]).toEqual(["dark", "dark", "Light mode"]);
  required(change)({ matches: true });
  flush();
  expect(document.documentElement.dataset.colorMode).toBe("dark"); // saved choice wins
  dispose();
});

test("ConfirmDialog: opens modal; decline, x and Esc-close only close; confirm closes and confirms", () => {
  const [open, setOpen] = createSignal(false);
  const log: string[] = [];
  const { el, dispose } = mount(() => (
    <ConfirmDialog
      open={open()}
      title="Kill the browser?"
      confirmLabel="Kill browser"
      onConfirm={() => log.push("confirm")}
      onClose={() => {
        log.push("close");
        setOpen(false);
      }}
    >
      Tabs are lost.
    </ConfirmDialog>
  ));
  const d = required(el.querySelector("dialog"));
  const button = (name: string) =>
    required(
      [...d.querySelectorAll("button")].find(
        (b) => text(b) === name || b.getAttribute("aria-label") === name,
      ),
    );
  expect([d.open, d.getAttribute("aria-label")]).toEqual([false, "Kill the browser?"]);
  for (const how of ["Cancel", "Close"]) {
    setOpen(true);
    flush();
    expect(d.open).toBe(true);
    button(how).click();
    flush();
    expect(d.open).toBe(false);
  }
  setOpen(true);
  flush();
  d.close();
  flush(); // what Esc does
  expect(log).toEqual(["close", "close", "close"]);
  setOpen(true);
  flush();
  button("Kill browser").click();
  flush();
  expect([d.open, log.slice(3).sort()]).toEqual([false, ["close", "confirm"]]); // a browser queues "close": order not pinned
  dispose();
});
