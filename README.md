# Storkseek

Self-hosted stealth browser MCP server for AI agents, built on [Camoufox](https://github.com/daijro/camoufox).

![The Storkseek dashboard: agent sessions, their tabs and every tool call](site/src/assets/dashboard.png)

One Camoufox browser runs in Docker and is shared by the agents you connect, each MCP session in its own
tab. Agents search, read pages, click, fill forms and download files; a dashboard shows every session,
tab and tool call, and a live view lets a person solve a CAPTCHA in the agent's tab.

## Install

Needs Docker with Compose v2. Installs to `~/storkseek` and starts the server on port 8931:

```sh
curl -fsSL https://storkseek.com/install.sh | sh
```

Or with Compose: save [`compose.yml`](compose.yml) and run `docker compose up -d` next to it. With no
password set, the first start makes one: `docker compose logs storkseek | grep "login made"`.

To stay on one [release](https://github.com/smickovskid/storkseek/releases) instead of
`latest`, put its version in `.env` next to `compose.yml`:

```sh
STORKSEEK_VERSION=1.0.0
```

Then run the installer again, or save the current `compose.yml` and run
`docker compose pull && docker compose up -d`: a `compose.yml` from before 1.0.0 ignores this setting.
To update later, change the version or remove the line, and do the same.

Verify that an image was built by this repository:

```sh
gh attestation verify oci://ghcr.io/smickovskid/storkseek-mcp:1.0.0 --repo smickovskid/storkseek
```

Settings (`PUBLIC_URL`, `DASH_USER`, `DASH_PASSWORD`, `MCP_TOKEN`, `ALLOWED_HOSTS`, `STORKSEEK_VERSION`) and uninstalling:
[storkseek.com/install](https://storkseek.com/install/).

## Connect a client

The MCP endpoint is `http://localhost:8931/mcp` (streamable HTTP, OAuth login with the dashboard user).

- [Claude Code](https://storkseek.com/clients/claude-code/): `claude mcp add --transport http storkseek http://localhost:8931/mcp`, then `claude mcp login storkseek`.
- [Codex](https://storkseek.com/clients/codex/): `codex mcp add storkseek --url http://localhost:8931/mcp` (logs in as it adds).
- [OpenClaw](https://storkseek.com/clients/openclaw/): `openclaw mcp add storkseek --url http://localhost:8931/mcp --transport streamable-http --auth oauth`, then `openclaw mcp login storkseek`.
- [OpenCode](https://storkseek.com/clients/opencode/): `opencode mcp add storkseek --url http://localhost:8931/mcp`, then `opencode mcp auth storkseek`.

Any other client that speaks MCP streamable HTTP with OAuth works the same way.

For a client that cannot do the OAuth login, set a token in `.env` next to `compose.yml`:

```sh
MCP_TOKEN=<output of openssl rand -hex 32>
```

Run `docker compose up -d`, then have the client send the header `Authorization: Bearer <token>`.
The token gives full use of the browser: keep it secret, and use HTTPS when connecting from another machine.

## Upgrading from an image older than 1.0.0

For `back`, `forward` and `reload`, replace `old_name(tab)` → `page_navigation(tab, action=old_name)`.
Update client prompts and tool allowlists before upgrading. The combined tool marks all three
actions as non-idempotent, so clients should also avoid automatically retrying a reload.

## Tools

| Group | Tools |
|---|---|
| Navigate | `browse`, `search`, `page_navigation`, `wait_for` |
| Read | `snapshot`, `markdown`, `find`, `links`, `screenshot` |
| Act | `click`, `type`, `fill_form`, `select_option`, `hover`, `press`, `scroll`, `mouse`, `set_viewport`, `evaluate` |
| Files | `download`, `files`, `put_file`, `upload` |
| Tabs | `tabs`, `tab_new`, `tab_close` |
| Debug | `console`, `network`, `network_body`, `dialogs`, `cookies` |
| Ops | `live_view`, `status` |

`search` runs DuckDuckGo, Google, Bing or Brave inside the browser. Downloads come back as signed links,
valid one hour, with SHA-256.

## How it works

- One Camoufox browser and profile, shared: each MCP session gets its own tab; agents running in parallel
  call `tab_new` and pass `tab=<id>`.
- One fingerprint is kept across restarts; timezone and language follow your IP.
- One navigation at a time per site; 429 and 503 start a cooldown that honours `Retry-After`.
- Common challenges (Cloudflare, reCAPTCHA, hCaptcha, Incapsula) are detected and reported to the agent.
  There is no CAPTCHA solver: the agent calls `live_view`, and a person solves it in a live view of the same tab.
- The browser runs on a virtual display in the container, so nothing opens on your desktop.

## Benchmark

Storkseek, curl, the agents' built-in web tools, Playwright MCP and Chrome DevTools MCP on the same web pages, most of them
bot-protected, answered by Claude Code and Codex; results per tool and per site: [storkseek.com/benchmark](https://storkseek.com/benchmark/).

## Why

- When agents read the web with WebFetch, curl and other plain HTTP tools, I kept getting
  inconsistent results.
- A browser MCP fixed that, but its browser windows opened on my screen while I worked, which was
  too distracting.
- I did not want an agent using my own browser either, where my private cookies, logged-in sessions
  and information live.

Storkseek gives agents a browser of their own: in Docker, off my desktop, and separate from my
personal browser profile.

## License

[MIT](LICENSE)
