// Guards the four ways the theme actually rots:
//   1. a token added to one block but not the other,
//   2. a raw colour creeping back into the stylesheet outside the token blocks,
//   3. the head script losing `is:inline` (which silently reintroduces the flash),
//   4. the storage key drifting between its two copies.
// Run: npm run check:theme
import { readFileSync } from 'node:fs';

const read = (p) => readFileSync(new URL(p, import.meta.url), 'utf8');
const css = read('../src/styles/app.css');
const base = read('../src/layouts/Base.astro');
const theme = read('../src/scripts/theme.js');
const errs = [];

const block = (sel) => {
  const i = css.indexOf(sel + ' {');
  return i < 0 ? null : css.slice(i, css.indexOf('}', i));
};
const props = (b) => new Set([...b.matchAll(/(?<![\w-])(--[\w-]+)\s*:/g)].map((m) => m[1]));

const light = block(':root');
const dark = block(':root[data-theme="dark"]');
if (!light) errs.push('missing :root token block');
if (!dark) errs.push('missing :root[data-theme="dark"] token block');

if (light && dark) {
  const [l, d] = [props(light), props(dark)];
  for (const p of l) if (!d.has(p)) errs.push(`${p} has no dark override`);
  for (const p of d) if (!l.has(p)) errs.push(`${p} is dark-only (no light default)`);
  if (!/color-scheme:\s*light/.test(light)) errs.push(':root is missing color-scheme: light');
  if (!/color-scheme:\s*dark/.test(dark)) errs.push('dark block is missing color-scheme: dark');
}

const rest = css.replace(light ?? '', '').replace(dark ?? '', '');
for (const line of rest.split('\n')) {
  for (const m of line.matchAll(/#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)/g)) {
    errs.push(`raw colour ${m[0]} outside token blocks: ${line.trim()}`);
  }
}

const head = base.slice(0, base.indexOf('</head>'));
if (!/<script is:inline>/.test(head)) {
  errs.push('Base.astro: no is:inline script in <head> (theme will flash)');
}
if (!/dataset\.theme/.test(head)) errs.push('Base.astro: head script does not set data-theme');

const keyOf = (s) => (s.match(/['"]([\w-]*storkseek-theme[\w-]*)['"]/) || [])[1];
if (!keyOf(head) || keyOf(head) !== keyOf(theme)) {
  errs.push(`storage key mismatch: head=${keyOf(head)} theme.js=${keyOf(theme)}`);
}

if (errs.length) {
  console.error('theme check failed:\n' + errs.map((e) => '  - ' + e).join('\n'));
  process.exit(1);
}
console.log('theme check ok');
