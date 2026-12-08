import { createSignal, onSettled } from "solid-js";
import { Button } from "./Button";

// The page's inline script sets data-color-mode before first paint: saved choice, else the system setting.
const root = document.documentElement;
const saved = () => {
  try {
    return localStorage.getItem("theme");
  } catch {
    return null;
  }
};

/** Switches light/dark and saves the choice; follows the system setting while nothing is saved. */
export function ThemeToggle() {
  const [theme, setTheme] = createSignal(root.dataset.colorMode);
  const apply = (t: string) => {
    root.dataset.colorMode = t;
    setTheme(t);
  };
  onSettled(() => {
    const mq = matchMedia("(prefers-color-scheme: light)");
    const follow = (e: MediaQueryListEvent) => {
      if (!saved()) apply(e.matches ? "light" : "dark");
    };
    mq.addEventListener("change", follow);
    return () => mq.removeEventListener("change", follow);
  });
  const toggle = () => {
    const t = theme() === "light" ? "dark" : "light";
    apply(t);
    try {
      localStorage.setItem("theme", t);
    } catch {
      /* private mode: not saved */
    }
  };
  return (
    <Button variant="invisible" icon={theme() === "light" ? "moon" : "sun"} onClick={toggle}>
      {theme() === "light" ? "Dark mode" : "Light mode"}
    </Button>
  );
}
