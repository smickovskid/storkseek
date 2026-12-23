import { onSettled, Show } from "solid-js";
import { Icon } from "../ui/Icon";
import { AlarmBar } from "./AlarmBar";
import s from "./Dashboard.module.css";
import { FocusBar, TabControls } from "./FocusBar";
import { Header } from "./Header";
import { Inspector } from "./Inspector";
import { LiveView } from "./LiveView";
import { Sidebar } from "./Sidebar";
import { StatusBar } from "./StatusBar";
import { dash, endTakeover, focus, focusedTab } from "./state";
import { setVisible, useStream } from "./stream";
import { TabState } from "./TabCard";
import { ToolCalls } from "./ToolCalls";

export function Dashboard() {
  useStream();
  onSettled(() => {
    const visibility = () => setVisible(!document.hidden);
    const hash = () => focus(location.hash.slice(1) || null);
    const leave = () => endTakeover(); // keepalive release: the tab goes back to automation
    document.addEventListener("visibilitychange", visibility);
    addEventListener("hashchange", hash);
    addEventListener("pagehide", leave);
    return () => {
      document.removeEventListener("visibilitychange", visibility);
      removeEventListener("hashchange", hash);
      removeEventListener("pagehide", leave);
    };
  });
  return (
    <>
      <Header />
      <AlarmBar />
      <main class={s.main}>
        <Sidebar />
        <section id="focus" class={[s.focus, { [s.noInspector]: !dash.inspector }]}>
          <div class={s.panel}>
            <FocusBar />
            <div class={s.stage}>
              <section class={s.card} aria-label="Tool calls">
                <h2 class={s.cardHead}>Tool calls</h2>
                <ToolCalls />
              </section>
              <section id="screen" class={[s.card, s.screen]} aria-label="Screen">
                <div class={s.cardHead}>
                  <span class={s.addr}>
                    <Show when={focusedTab()?.url} fallback={<span>about:blank</span>}>
                      {(u) => (
                        <>
                          <Show when={u().startsWith("https:")}>
                            <Icon name="lock" />
                          </Show>
                          <span>{u()}</span>
                        </>
                      )}
                    </Show>
                  </span>
                  <TabControls />
                </div>
                <div class={s.screenBody}>
                  <LiveView />
                  <Show when={focusedTab()}>{(t) => <TabState tab={t()} class={s.badge} />}</Show>
                </div>
              </section>
            </div>
          </div>
          <Inspector class={s.inspectorPart} />
        </section>
      </main>
      <StatusBar />
    </>
  );
}
