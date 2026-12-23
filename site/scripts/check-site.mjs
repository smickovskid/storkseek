import { readFileSync, existsSync } from 'node:fs';

const SITE = 'https://storkseek.com';
const PAGES = [
  '', 'install', 'benchmark', 'faq', 'privacy', 'terms', 'contact',
  'clients/claude-code', 'clients/codex', 'clients/openclaw', 'clients/opencode', 'vs/playwright-mcp', 'vs/firecrawl',
];
const errs = [];
const byName = (a, b) => a.localeCompare(b);
const distFile = (slug) => {
  if (slug === '404') return 'dist/404.html';
  return `dist/${slug ? slug + '/' : ''}index.html`;
};
const websiteId = process.env.PUBLIC_UMAMI_WEBSITE_ID?.trim();
const trackerAttrs = [
  'src="https://analytics.iconslice.com/script.js"', `data-website-id="${websiteId}"`,
  'data-domains="storkseek.com"', 'data-do-not-track="true"',
  'data-exclude-search="true"', 'data-exclude-hash="true"',
];

for (const slug of [...PAGES, '404']) {
  const file = distFile(slug);
  if (!existsSync(file)) {
    errs.push(`missing ${file}`);
    continue;
  }
  const h = readFileSync(file, 'utf8');
  if (/googletagmanager|google-analytics|Google Analytics|gtag\(|data-consent|storkseek-consent|consent\.txt|Cookie settings/i.test(h)) {
    errs.push(`${file}: legacy analytics or consent UI`);
  }
  const trackers = (h.match(/<script\b[^>]*>/g) ?? []).filter(tag => /analytics\.iconslice\.com|data-website-id/.test(tag));
  const expected = websiteId && slug !== '404' ? 1 : 0;
  if (trackers.length !== expected) errs.push(`${file}: expected ${expected} Umami scripts, found ${trackers.length}`);
  for (const tag of trackers) {
    if (!/\sdefer(?:\s|>)/.test(tag) || !trackerAttrs.every(attr => tag.includes(' ' + attr))) {
      errs.push(`${file}: incorrect Umami script attributes`);
    }
  }
  const events = (h.match(/<[^<>]+>/g) ?? []).filter((tag) => /\sdata-umami-event=/.test(tag));
  if (events.length !== (slug === '' ? 1 : 0) || events.some(tag =>
    !tag.startsWith('<button ') || !tag.includes('data-umami-event="install-command-copy-click"') ||
    !/data-copy="[^"]*storkseek\.com\/install\.sh[^"]*"/.test(tag))) {
    errs.push(`${file}: unexpected install click tracking`);
  }
  if (slug === '404') {
    if (!h.includes('noindex')) errs.push('404.html: no noindex');
    continue;
  }
  const self = `${SITE}/${slug ? slug + '/' : ''}`;
  if (!h.includes(`rel="canonical" href="${self}"`)) errs.push(`${file}: self-canonical ${self}`);
  for (const page of ['privacy', 'terms']) {
    if (!h.includes('href="/' + page + '/"')) errs.push(file + ': missing link to ' + page);
  }
}

if (existsSync('dist/consent.txt')) errs.push('obsolete dist/consent.txt');

const sm = readFileSync('dist/sitemap-0.xml', 'utf8');
const locs = [...sm.matchAll(/<loc>([^<]+)<\/loc>/g)].map((m) => m[1]).sort(byName);
const want = PAGES.map((p) => `${SITE}/${p ? p + '/' : ''}`).sort(byName);
if (locs.join() !== want.join()) errs.push(`sitemap lists ${locs.join(', ')}`);

for (const f of ['robots.txt', 'llms.txt', 'og-image.png', 'favicon.ico', 'install.sh', 'uninstall.sh']) {
  if (!existsSync(`dist/${f}`)) errs.push(`missing dist/${f}`);
}

// install.sh downloads this; it must be the repository's compose.yml byte for byte.
if (!existsSync('dist/compose.yml') || readFileSync('dist/compose.yml', 'utf8') !== readFileSync('../compose.yml', 'utf8')) {
  errs.push('dist/compose.yml differs from ../compose.yml');
}

if (errs.length) {
  console.error(`site check failed (${errs.length}):\n` + errs.map((e) => '  - ' + e).join('\n'));
  process.exit(1);
}
console.log(`site check ok - ${PAGES.length} pages, canonicals, sitemap, Umami ${websiteId ? 'enabled' : 'disabled'}`);
