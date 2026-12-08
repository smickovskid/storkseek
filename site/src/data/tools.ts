// Tool groups for the homepage. Names are checked against the server source at build time:
// a tool added to or removed from app.py without updating this list fails the build.
import { readFileSync } from 'node:fs';

export const groups: { name: string; tools: [string, string][] }[] = [
  {
    name: 'Navigate',
    tools: [
      ['browse', 'Open a URL and return its text and numbered elements'],
      ['search', 'Search DuckDuckGo, Google, Bing or Brave'],
      ['back', 'Go back in the tab history'],
      ['forward', 'Go forward in the tab history'],
      ['reload', 'Reload the page'],
      ['wait_for', 'Wait for text, a selector or a number of seconds'],
    ],
  },
  {
    name: 'Read',
    tools: [
      ['snapshot', 'Visible text and numbered elements, paged'],
      ['markdown', 'Article content as Markdown (Reader View)'],
      ['find', 'Find text or elements on the page'],
      ['links', 'Link URLs with their text'],
      ['screenshot', 'PNG of the viewport, full page or one element'],
    ],
  },
  {
    name: 'Act',
    tools: [
      ['click', 'Click an element by its ref'],
      ['type', 'Type into an input with human-like key delays'],
      ['fill_form', 'Fill several fields at once'],
      ['select_option', 'Pick options in a <select>'],
      ['hover', 'Move the mouse over an element'],
      ['press', 'Press a key such as Enter or Escape'],
      ['scroll', 'Scroll with the mouse wheel'],
      ['mouse', 'Click or drag at screen coordinates'],
      ['set_viewport', 'Resize the viewport, for example to 390x844'],
      ['evaluate', 'Run JavaScript in the page'],
    ],
  },
  {
    name: 'Files',
    tools: [
      ['download', 'Download a file through the browser and get a signed link with its SHA-256'],
      ['files', 'List downloaded files with fresh links'],
      ['put_file', 'Send a file to the server for upload'],
      ['upload', 'Attach files to a file input'],
    ],
  },
  {
    name: 'Tabs',
    tools: [
      ['tabs', 'List every open tab with its agent, goal and URL'],
      ['tab_new', 'Open a tab for a parallel agent'],
      ['tab_close', 'Close a tab and free its memory'],
    ],
  },
  {
    name: 'Debug',
    tools: [
      ['console', 'Console messages and page errors'],
      ['network', 'Responses the tab has seen'],
      ['network_body', 'Headers and body of one response'],
      ['dialogs', 'Dialogs the page opened and what was decided'],
      ['cookies', 'Cookies of the shared profile, without values'],
    ],
  },
  {
    name: 'Ops',
    tools: [
      ['live_view', 'VNC link for a person to take over the tab'],
      ['status', 'Browser state, tabs, memory and versions'],
    ],
  },
];

// Relative to the working directory (site/), not import.meta.url: the build bundles this
// module elsewhere before running it.
const src = readFileSync('../src/storkseek/app.py', 'utf8');
const inSource = [
  ...src.matchAll(/^@tool\((?:name="(\w+)", )?annotations=\w+\)\s*\nasync def (\w+)/gm),
].map((m) => m[1] ?? m[2]);
const listed = groups.flatMap((g) => g.tools.map(([n]) => n));
const missing = inSource.filter((n) => !listed.includes(n));
const extra = listed.filter((n) => !inSource.includes(n));
if (missing.length || extra.length) {
  throw new Error(`tools.ts out of sync with app.py: missing ${missing}, extra ${extra}`);
}

