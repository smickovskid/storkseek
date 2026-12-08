import { For } from "solid-js";
import s from "./Facts.module.css";
import { Icon, type IconName } from "./Icon";

/** Icon + value cells divided by vertical rules, as in the status bar. Each cell has a fixed
 *  width (`ch`, for its longest usual value) so icons line up from one session to the next. */
export function Facts(props: { items: [IconName, string, string, number][] }) {
  return (
    <ul class={s.facts}>
      <For each={props.items}>
        {([icon, value, title, ch]) => (
          <li title={title} style={{ width: `calc(${ch}ch + 46px)` }}>
            <Icon name={icon} />
            <span>{value}</span>
          </li>
        )}
      </For>
    </ul>
  );
}
