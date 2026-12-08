// Files pane grouping: the focused tab's session, other open sessions, earlier sessions.
import type { FileEntry, TabRow } from "./types";

export interface FileGroup {
  title: string;
  files: FileEntry[];
}

/** Non-empty groups only, in display order. */
export function groupFiles(
  files: FileEntry[],
  tabs: TabRow[],
  focused: string | null,
): FileGroup[] {
  const mine = tabs.find((t) => t.id === focused)?.session ?? null;
  const open = new Set(tabs.map((t) => t.session));
  const groups: FileGroup[] = [
    ...(mine
      ? [{ title: `session ${mine} (focused tab)`, files: files.filter((f) => f.session === mine) }]
      : []),
    {
      title: "other open sessions",
      files: files.filter((f) => f.session && f.session !== mine && open.has(f.session)),
    },
    { title: "earlier sessions", files: files.filter((f) => !f.session || !open.has(f.session)) },
  ];
  return groups.filter((g) => g.files.length);
}
