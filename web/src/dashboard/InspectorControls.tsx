import type { JSX } from "@solidjs/web";
import { Counter } from "../ui/Label";
import ps from "./Pane.module.css";

export function PaneTab(p: {
  selected: boolean;
  onClick: () => void;
  count: number;
  bad?: number;
  children: JSX.Element;
}) {
  return (
    <button
      type="button"
      class={[ps.tab, { [ps.on]: p.selected }]}
      aria-pressed={p.selected ? "true" : "false"}
      onClick={p.onClick}
    >
      {p.children}
      <Counter value={p.count} tone={p.bad ? "danger" : undefined} />
    </button>
  );
}

export function NetworkFilters(p: {
  query: string;
  showStatic: boolean;
  size?: number;
  setQuery: (s: string) => void;
  setShowStatic: (v: boolean) => void;
}) {
  return (
    <>
      <input
        type="search"
        placeholder="Filter URL"
        aria-label="Filter URL"
        size={p.size}
        value={p.query}
        onInput={(e) => p.setQuery(e.currentTarget.value)}
      />
      <label>
        <input
          type="checkbox"
          checked={p.showStatic}
          onChange={(e) => p.setShowStatic(e.currentTarget.checked)}
        />{" "}
        Show static
      </label>
    </>
  );
}
