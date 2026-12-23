import { For } from "solid-js";
import b from "../ui/Button.module.css";
import { Icon } from "../ui/Icon";
import { Logo } from "../ui/Logo";
import { ThemeToggle } from "../ui/ThemeToggle";
import s from "./Header.module.css";

const PAGES = [
  ["/dashboard", "play", "Live"],
  ["/dashboard/history", "history", "History"],
  ["/dashboard/settings", "gear", "Settings"],
] as const;

/** Logo, the page links, then an account menu at the right: a native popover (light dismiss, Esc and
 *  focus return built in). */
export function Header() {
  return (
    <header class={s.header}>
      <h1 class={s.brand}>
        <Logo />
        Storkseek
      </h1>
      <nav class={s.nav} aria-label="Pages">
        <For each={PAGES}>
          {([href, icon, name]) => (
            <a href={href} aria-current={location.pathname === href ? "page" : undefined}>
              <Icon name={icon} />
              {name}
            </a>
          )}
        </For>
      </nav>
      <button type="button" class={s.avatar} popovertarget="account-menu" aria-label="Account">
        <Icon name="person" />
      </button>
      <div id="account-menu" popover class={s.menu}>
        <ThemeToggle />
        <a class={[b.btn, b.invisible]} href="/logout">
          <Icon name="sign-out" />
          Log out
        </a>
      </div>
    </header>
  );
}
