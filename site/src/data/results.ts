// Summary of the published benchmark runs for the home page.
// Method and every page: /benchmark/.
import data from './benchmark.json';

export type Summary = { perRun: number[][]; mean: number; min: number; max: number; ci: number[] };

/** Tool ids in display order. */
export const toolOrder = ['curl', 'builtin', 'playwright', 'devtools', 'playwright_headed', 'storkseek'];
export const providers = [
  ['claude', 'Claude Code'],
  ['codex', 'Codex'],
  ['opencode-deepseek', 'opencode + DeepSeek V4.1 Flash'],
  ['opencode-kimi', 'opencode + Kimi K3.1 Pro'],
  ['opencode-glm', 'opencode + GLM-5.3-Flash'],
  ['pi-deepseek', 'pi + DeepSeek V4.1 Flash'],
] as const;

const names: Record<string, string> = {
  curl: 'curl',
  playwright: 'Playwright MCP',
  playwright_headed: 'Playwright MCP, headed',
  devtools: 'Chrome DevTools MCP',
  storkseek: 'Storkseek',
};
/** Display name; the built-in web tool depends on the agent. Codex web search is OpenAI-hosted. */
export const name = (tool: string, provider = 'claude') => {
  if (tool !== 'builtin') return names[tool] ?? tool;
  if (provider === 'codex') return "Codex web search · runs on OpenAI's servers";
  if (provider.startsWith('opencode')) return 'opencode webfetch';
  return 'WebFetch';
};

export const pct = (x: number) => Math.round(Math.max(0, Math.min(1, x)) * 100);

const llm = data.llm as Record<string, Record<string, Summary>>;

export const pages = data.pages.length;
/** Runs per agent (the most any agent has), as words: each agent is measured on its own runs. */
export const runCount = Math.max(
  0,
  ...providers.map(([p]) => data.runs.filter((r) => Object.keys(r.perCaller).some((c) => c.startsWith(`${p}/`))).length),
);
export const runs = runCount === 1 ? '1 run' : `${runCount} runs`;

/** Per agent: mean correct per tool over the runs, best first. */
export const agents = providers
  .filter(([p]) => llm[p])
  .map(([p, label]) => ({
    label,
    tools: toolOrder
      .filter((t) => llm[p][t])
      .map((t) => ({ id: t, name: name(t, p), mean: pct(llm[p][t].mean) }))
      .sort((a, b) => b.mean - a.mean),
  }));

/** The agents with results, as words: "Claude Code", "Claude Code and Codex", "A, B and C". */
const labels = agents.map((a) => a.label);
export const agentNames = labels.length > 1 ? `${labels.slice(0, -1).join(', ')} and ${labels.at(-1)}` : (labels[0] ?? '');

type Scored = Summary & { byCategory: Record<string, Summary> };
const scored = data.llm as Record<string, Record<string, Scored>>;

/** Fills {n}, {runs} and {bench:[<agent>/]<tool>[:<category>]} (% correct; agent defaults to claude) in page copy. */
export const fillBench = (s: string) =>
  s
    .replaceAll('{n}', String(pages))
    .replaceAll('{runs}', runs)
    .replace(/\{bench:(?:(\w+)\/)?(\w+)(?::(\w+))?\}/g, (m, agent: string | undefined, tool: string, cat?: string) => {
      const row = scored[agent ?? 'claude']?.[tool];
      const r = cat ? row?.byCategory[cat] : row;
      return r ? String(pct(r.mean)) : m;
    });
