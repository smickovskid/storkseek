// Checks the built output (run after `npm run build`): every page is there with a
// self-canonical, the sitemap lists exactly those pages, and no page loads anything from
// Google before consent (the GA loader may only appear inside the inline consent script).
import { readFileSync, existsSync } from 'node:fs';

const SITE = 'https://storkseek.com';
const PAGES = [
  '', 'install', 'benchmark', 'faq', 'privacy', 'terms', 'contact',
  'clients/claude-code', 'clients/codex', 'clients/openclaw', 'vs/playwright-mcp', 'vs/firecrawl',
];
const errs = [];

for (const slug of PAGES) {
  const file = `dist/${slug ? slug + '/' : ''}index.html`;
  if (!existsSync(file)) {
    errs.push(`missing ${file}`);
    continue;
  }
  const h = readFileSync(file, 'utf8');
  if (!h.includes('data-consent-choice=') || !h.includes('data-consent-open')) {
    errs.push(file + ': missing first-visit cookie banner or settings button');
  }
  const self = `${SITE}/${slug ? slug + '/' : ''}`;
  if (!h.includes(`rel="canonical" href="${self}"`)) errs.push(`${file}: self-canonical ${self}`);
  for (const page of ['privacy', 'terms']) {
    if (!h.includes('href="/' + page + '/"')) errs.push(file + ': missing link to ' + page);
  }
  if (/<script[^>]+src="https:\/\/www\.googletagmanager\.com/.test(h)) {
    errs.push(`${file}: Google tag loaded before consent`);
  }
}

if (!readFileSync('dist/404.html', 'utf8').includes('noindex')) errs.push('404.html: no noindex');

const sm = readFileSync('dist/sitemap-0.xml', 'utf8');
const locs = [...sm.matchAll(/<loc>([^<]+)<\/loc>/g)].map((m) => m[1]).sort();
const want = PAGES.map((p) => `${SITE}/${p ? p + '/' : ''}`).sort();
if (locs.join() !== want.join()) errs.push(`sitemap lists ${locs.join(', ')}`);

for (const f of ['robots.txt', 'llms.txt', 'consent.txt', 'og-image.png', 'favicon.ico', 'install.sh', 'uninstall.sh']) {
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
console.log(`site check ok - ${PAGES.length} pages, canonicals, sitemap, no pre-consent tag`);
