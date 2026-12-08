import { LogPane } from "./ConsolePane";
import { Empty } from "./Empty";
import { dash } from "./state";

/** Dialogs, tab events, lifecycle lines and the results of this window's actions. */
export function EventsPane(props: { hidden: boolean }) {
  return (
    <LogPane
      lines={dash.ev}
      hidden={props.hidden}
      empty={<Empty art="events">No events yet.</Empty>}
    />
  );
}
