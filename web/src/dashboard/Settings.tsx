import { createMemo, createSignal, For, onSettled, Show } from "solid-js";
import { getJson, saveSettings } from "../lib/api";
import type { Setting } from "../lib/types";
import { Button } from "../ui/Button";
import b from "../ui/Button.module.css";
import { Icon } from "../ui/Icon";
import { Header } from "./Header";
import s from "./Settings.module.css";

/** Server limits the owner may tune (app.py SETTINGS), one box per group. Saves only what changed;
 *  the browser's own number input checks each range before the form submits. Each label has a "?"
 *  whose tooltip (hover or keyboard focus) says what the setting does; the input is described by
 *  the same text, so screen readers read it on focus. */
export function Settings() {
  const [rows, setRows] = createSignal<Setting[]>([]);
  const [draft, setDraft] = createSignal<Record<string, number>>({});
  const [note, setNote] = createSignal("");
  const [busy, setBusy] = createSignal(false);
  onSettled(() => {
    getJson<Setting[]>("/dashboard/settings.json").then(setRows, (e: Error) =>
      setNote(`Could not load the settings: ${e.message}`),
    );
  });
  const groups = createMemo(() => [...new Set(rows().map((r) => r.group))]);
  const changed = createMemo(() =>
    Object.entries(draft()).filter(([k, v]) => rows().find((r) => r.key === k)?.value !== v),
  );
  const save = async (e: SubmitEvent) => {
    e.preventDefault();
    setBusy(true);
    const r = await saveSettings(Object.fromEntries(changed()));
    setBusy(false);
    if (r.rows) {
      setRows(r.rows);
      setDraft({});
      setNote("Saved. Each applies from the next tool call or cleanup pass (every 15 s).");
    } else setNote(`Not saved: ${r.error}`);
  };
  return (
    <>
      <Header />
      <main class={s.main}>
        <form class={s.form} onSubmit={save}>
          <For each={groups()}>
            {(g) => (
              <fieldset class={s.group}>
                <legend class={s.legend}>{g}</legend>
                <For each={rows().filter((r) => r.group === g)}>
                  {(r) => (
                    <div class={s.row}>
                      <span class={s.label}>
                        <label for={`setting-${r.key}`}>{r.label}</label>
                        <span class={s.help}>
                          <button
                            type="button"
                            aria-label={`What ${r.label.toLowerCase()} does`}
                            aria-describedby={`help-${r.key}`}
                          >
                            <Icon name="question" />
                          </button>
                          <span role="tooltip" id={`help-${r.key}`} class={[s.tip, b.tooltip]}>
                            {r.help}
                          </span>
                        </span>
                      </span>
                      <span class={s.input}>
                        <input
                          type={r.toggle ? "checkbox" : "number"}
                          id={`setting-${r.key}`}
                          aria-describedby={`help-${r.key}`}
                          name={r.key}
                          required={!r.toggle}
                          min={r.min}
                          max={r.max}
                          step={1}
                          value={draft()[r.key] ?? r.value}
                          checked={r.toggle && (draft()[r.key] ?? r.value) === 1}
                          onInput={(e) => {
                            const box = e.currentTarget;
                            const v = r.toggle ? Number(box.checked) : box.valueAsNumber;
                            setDraft((d) => ({ ...d, [r.key]: v }));
                          }}
                        />
                        <span>{r.unit}</span>
                      </span>
                      <span class={s.hint}>
                        {r.toggle
                          ? `default ${r.default ? "on" : "off"}`
                          : `default ${r.default}, ${r.min} to ${r.max}`}
                      </span>
                    </div>
                  )}
                </For>
              </fieldset>
            )}
          </For>
          <div class={s.foot}>
            <p class={s.note} role="status">
              {note()}
            </p>
            <Show when={rows().length}>
              <Button
                type="button"
                onClick={() => setDraft(Object.fromEntries(rows().map((r) => [r.key, r.default])))}
              >
                Use defaults
              </Button>
              <Button variant="primary" type="submit" disabled={busy() || !changed().length}>
                Save
              </Button>
            </Show>
          </div>
        </form>
      </main>
    </>
  );
}
