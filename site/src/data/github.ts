// Star count for the header button, read from the GitHub API at build time so visitors'
// browsers never call GitHub (no third-party request, nothing to consent to). The count is as
// fresh as the last deploy. A private repo, rate limit or network error gives null and the
// button renders without a number.
import { site } from './site';

const slug = new URL(site.repo).pathname.slice(1);

async function fetchStars(): Promise<number | null> {
  try {
    const r = await fetch(`https://api.github.com/repos/${slug}`, {
      headers: process.env.GITHUB_TOKEN ? { authorization: `Bearer ${process.env.GITHUB_TOKEN}` } : {},
    });
    if (!r.ok) return null;
    return (await r.json()).stargazers_count ?? null;
  } catch {
    return null;
  }
}

export const stars = await fetchStars();

/** 950 -> "950", 1234 -> "1.2k", 99512 -> "99.5k". */
export const formatStars = (n: number) =>
  n < 1000 ? String(n) : `${(n / 1000).toFixed(1).replace(/\.0$/, '')}k`;
