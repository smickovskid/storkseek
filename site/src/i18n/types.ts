// `en` is declared `as const`, which makes every string a literal type. Widen turns those
// literals back into plain `string` while keeping the object keys and which properties are
// optional. Annotating another locale's dictionary as `: Dict` then makes a missing, misspelt,
// extra or wrongly-shaped key a compile error under `astro check`.
//
// Lives in its own file so a locale file can import the type without importing `index.ts`,
// which imports the locale files back.
export type Widen<T> = T extends undefined
  ? undefined
  : T extends string
    ? string
    : T extends number
      ? number
      : T extends boolean
        ? boolean
        : { [K in keyof T]: Widen<T[K]> };

/**
 * A prose block: a heading plus EITHER an ordered list of steps or a self-contained html
 * fragment (which must carry its own <p> or <ul> - it is rendered as top-level block content).
 *
 * Declared explicitly rather than inferred: under `as const` each entry would narrow to its
 * own variant, and the union has no common `html`/`steps` property to read in a template.
 */
export interface Section {
  h2: string;
  html?: string;
  steps?: string[];
  /** Render the per-client connect tabs after the html. */
  clientTabs?: boolean;
}

export interface Faq {
  q: string;
  a: string;
  link?: { href: string; label: string };
}

/** Identity helpers: they pin the element type so `as const` cannot narrow these arrays. */
export const sections = (s: Section[]) => s;
export const faqList = (f: Faq[]) => f;

export type Dict = Widen<typeof import('./en').en>;
