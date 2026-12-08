// storkseek.com/compose.yml, which install.sh downloads: the repository's compose.yml, read at build
// time, so the file people install is always the one in the repo.
import { readFileSync } from 'node:fs';

export const GET = () =>
  new Response(readFileSync('../compose.yml', 'utf8'), { headers: { 'Content-Type': 'text/yaml' } });
