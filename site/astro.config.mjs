// @ts-check
import { defineConfig } from 'astro/config';
import sitemap from '@astrojs/sitemap';

// Production URL - drives canonical tags, OpenGraph URLs and the sitemap.
export const SITE = 'https://storkseek.com';

export default defineConfig({
  site: SITE,
  i18n: {
    defaultLocale: 'en',
    // One locale today. Adding one = a dictionary in src/i18n/ plus an entry here and in
    // the sitemap map below; the [...lang] page tree already emits /<locale>/ prefixes.
    locales: ['en'],
    routing: { prefixDefaultLocale: false },
  },
  integrations: [sitemap({ i18n: { defaultLocale: 'en', locales: { en: 'en' } } })],
  build: {
    // /install/ -> /install/index.html; the CloudFront function maps directory URLs onto it.
    format: 'directory',
  },
});
