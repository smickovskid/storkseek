// Locale-INVARIANT branding and structured-data identity. Prose lives in src/i18n/en.ts.
export const site = {
  name: 'Storkseek',
  repo: 'https://github.com/smickovskid/storkseek',
  // public/install.sh; it needs the ghcr.io image to be public.
  install: 'curl -fsSL https://storkseek.com/install.sh | sh',
  // Keys are the slugs of the client pages in src/i18n/en.ts.
  connect: {
    'claude-code': [
      'claude mcp add --transport http storkseek http://localhost:8931/mcp',
      'claude mcp login storkseek',
    ],
    codex: ['codex mcp add storkseek --url http://localhost:8931/mcp'],
    openclaw: [
      'openclaw mcp add storkseek --url http://localhost:8931/mcp --transport streamable-http --auth oauth',
      'openclaw mcp login storkseek',
    ],
    opencode: [
      'opencode mcp add storkseek --url http://localhost:8931/mcp',
      'opencode mcp auth storkseek',
    ],
  } as Record<string, readonly string[]>,
  creator: { name: 'Damjan Smickovski', url: 'https://damjan-smickovski.dev' },
  // 1200x630 PNG for social cards.
  ogImage: '/og-image.png',
} as const;
