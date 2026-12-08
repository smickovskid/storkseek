import { en } from './en';
import type { Dict } from './types';

export type { Dict } from './types';

/** URL segment / dictionary key. NOT the hreflang value - see `hreflang` in each dict. */
export const LOCALES = ['en'] as const;
export type Locale = (typeof LOCALES)[number];

export const dict: Record<Locale, Dict> = { en };

const prefix = (lang: Locale) => (lang === 'en' ? '' : `/${lang}`);

/** getStaticPaths param: `undefined` collapses the segment, so en stays unprefixed. */
export const langParam = (lang: Locale) => (lang === 'en' ? undefined : lang);

/** Locale-independent path -> real path. */
export const localePath = (lang: Locale, bare: string) => prefix(lang) + bare;

/** Absolute URL, for canonical tags and JSON-LD. */
export const abs = (lang: Locale, bare: string, site: URL) =>
  new URL(localePath(lang, bare), site).href;

/** Rewrites `{base}` in dictionary html so internal links follow the reader's locale. */
export const withBase = (html: string, lang: Locale) => html.replaceAll('{base}', prefix(lang));

/** Static paths for one page per locale. */
export const localePaths = () =>
  LOCALES.map((lang) => ({ params: { lang: langParam(lang) }, props: { lang } }));
