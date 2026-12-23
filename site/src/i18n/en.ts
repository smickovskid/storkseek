import { site } from '../data/site';
import { sections, faqList } from './types';

// English copy, and the source of truth for the SHAPE of every locale: another locale's
// dictionary is annotated `: Dict` (= Widen<typeof en>), so a missing key is a build error
// under `astro check`.
//
// Only translatable prose lives here. The brand name, repo and image stay in src/data/site.ts.
// `{base}` in any html string is replaced with the locale prefix by withBase() in ./index.ts.
// Shared by the client pages. Facts: detect.py (challenge kinds), app.py live_view and /healthz.
const LIVE_VIEW =
  '<p>Storkseek detects common challenges (Cloudflare, reCAPTCHA, hCaptcha, Incapsula) and tells the agent: the result starts with a <code>challenge:</code> line and a hint. If the page still needs a person, the agent calls <code>live_view</code> and gives you a URL. Open it to get a live view of the tab with mouse and keyboard, solve the CAPTCHA or log in, and the agent carries on in the same tab. Cookies and logins stay in the browser profile for later sessions.</p>';
const TROUBLESHOOTING =
  '<li>Connection refused: check the server with <code>curl http://localhost:8931/healthz</code>, and start it with <code>docker compose up -d</code> in <code>~/storkseek</code>.</li><li>Forgot the login: <code>grep \'^DASH_\' ~/storkseek/.env</code>.</li><li>Connecting from another machine or through a proxy: set <code>PUBLIC_URL</code> (and <code>ALLOWED_HOSTS</code> if needed) in <code>.env</code>. The login only works over <code>PUBLIC_URL</code>.</li>';

export const en = {
  /** <html lang> and <link hreflang>. Must match the sitemap's locales value. */
  html: 'en',
  hreflang: 'en',
  ogLocale: 'en_US',
  /** Shown in the header language dropdown - always in its own language. */
  label: 'English',

  site: {
    tagline: 'Centralized stealth browsing for AI agents',
    description:
      'Open-source, self-hosted MCP server that gives AI agents a stealth Camoufox browser: one shared browser, a tab per agent session, search, and a live view for CAPTCHAs. Runs in Docker.',
  },

  nav: {
    primary: 'Primary',
    footer: 'Footer',
    install: 'Installation',
    tools: 'Tools',
    benchmark: 'Benchmark',
    faq: 'FAQ',
    privacy: 'Privacy',
    terms: 'Terms',
    contact: 'Contact',
    github: 'GitHub',
    language: 'Language',
    darkMode: 'Dark mode',
  },

  copy: { copy: 'Copy', copied: 'Copied' },

  home: {
    title: 'Stealth browser MCP server for AI agents, built on Camoufox',
    h1: 'Stealth browser MCP server for AI agents.',
    lead: 'Connect Claude Code, Codex, OpenClaw or OpenCode over MCP. Manage their browsing from one dashboard.',
    ctaStart: 'Get started',
    featuresHeading: 'Features',
    features: [
      ['Tab per session', 'Each MCP session gets its own tab in one shared Camoufox profile. Parallel agents open more with tab_new.'],
      ['Search', 'search runs DuckDuckGo, Google, Bing or Brave inside the browser.'],
      ['Camoufox', 'Firefox-based, fingerprint-resistant, one fingerprint pinned across restarts.'],
      ['Rate limiting', 'One navigation at a time per site. 429 and 503 start a cooldown that honours Retry-After.'],
      ['Files', 'Downloads come back as signed links, valid 1 hour, with SHA-256. put_file and upload go the other way.'],
      ['Self-hosted', 'Runs in Docker on your machine. Data stays in its volumes. No account.'],
    ],
    dashboardAlt: 'The Storkseek dashboard: agent sessions, their tabs and every tool call',
    toolsHeading: 'Tools',
    toolsGroups: 'Tool groups',
    whyHeading: 'Why Storkseek over native tools?',
    // Each claim links its source; checked 2026-12-07.
    whyHtml: [
      'Agents read the web through tools like curl and Claude Code\'s WebFetch. curl <a href="https://curl.se/docs/faq.html">does not run JavaScript</a> and exits with success on a 403 page. WebFetch <a href="https://code.claude.com/docs/en/tools-reference">does not give your agent the page</a>: a smaller model reads it, answers one question, and leaves out the rest. When a fetch is blocked or comes back empty, the agent can carry on as if it had read the page, and <a href="https://arxiv.org/html/2610.29346v1">cite figures from sources it never opened</a>.',
      'Storkseek gives agents a full browser instead. Pages run their JavaScript, cookies and logins stay in one Camoufox profile, and the agent gets the page text itself. Every tool call is saved with its result, so a blocked or failed fetch shows up in the dashboard.',
    ],
    whyPageHeading: 'Agents get the whole page',
    // Each claim links its source; checked 2026-12-07.
    whyPage: [
      'curl <a href="https://curl.se/docs/faq.html">does not run JavaScript</a> and exits with success on a 403. WebFetch <a href="https://code.claude.com/docs/en/tools-reference">hands the page to a smaller model</a> that answers one question. Either way the agent <a href="https://arxiv.org/html/2610.29346v1">can carry on as if it had read the page</a>.',
      'Storkseek loads every page in a full browser and logs each call, so a failed fetch shows up in the dashboard.',
    ],
    whyDesktopHeading: 'Nothing opens on your desktop',
    // Playwright MCP README (--headless: "headed by default"; --idle-timeout: "never for headed
    // ones"), checked 2026-12-07. Headless vs headed figures: benchmark.json, filled at build.
    whyDesktop: [
      'Playwright MCP does a similar job, but it <a href="https://github.com/microsoft/playwright-mcp/blob/main/README.md">runs a headed browser by default</a>. During research its windows open on your screen, can take keyboard focus from what you are working on, and stay open after the agent is done. Switching it to headless loses much of what gets it past bot protection: on the bot-protected pages of the <a href="{base}/benchmark/">benchmark</a>, Playwright MCP answered {bench:playwright:antibot}% headless against {bench:playwright_headed:antibot}% headed with Claude Code, and {bench:codex/playwright:antibot}% against {bench:codex/playwright_headed:antibot}% with Codex.',
      'Storkseek runs the browser in Docker on a virtual display. Nothing appears on your screen, and the tabs and browser agents leave open are closed for you.',
    ],
    whyReadyHeading: 'Browsing out of the box',
    whyReady: [
      'One command starts the server, the browser and the dashboard. Agents connect and can search, read pages, click, fill forms and download files right away, with no browser to install, no extension and no settings to change.',
    ],
    // browser.py: fingerprint.json pin, geoip=True, warm(), nav_locks, Retry-After cooldown;
    // app.py: dwell() 0.8-1.8 s, humanized typing, clicks and wheel.
    whyStealthHeading: 'Stealthy by default',
    whyStealth: [
      'The browser is <a href="https://github.com/daijro/camoufox">Camoufox</a>, a Firefox build made to resist bot detection. Storkseek is built on it, and the credit for the hard part goes to its authors.',
      'On top of Camoufox, Storkseek keeps one fingerprint across restarts, matches timezone and language to your IP, types, clicks and scrolls like a person with short pauses, opens a site\'s homepage before a deep link, and loads one page at a time per site, backing off when a site answers 429.',
    ],
    resultsHeading: 'Measured against native tools',
    resultsLead:
      '{n} pages, one question each, asked by {agents} with one web tool at a time. Answers checked against what a person\'s browser shows on the same day.',
    resultsMethod: 'Method, every page and every run',
    resultsBars: 'Correct answers, {agent}',
    startHeading: 'Get started',
    steps: {
      run: 'Run the server',
      runNote: 'Needs Docker. Installs to ~/storkseek and starts it on port 8931.',
      connect: 'Connect your agent',
      ask: 'Ask your agent to use it',
      askNote: 'e.g. "search for the Camoufox release notes and summarise them"',
      clientsLabel: 'Client',
      connectNote: 'Sign in on the Storkseek login page with the user and password the installer printed, then press Allow.',
      setupLink: 'Full {client} setup',
    },
  },

  install: {
    title: 'Install Storkseek: browser MCP server for Claude Code, Codex, OpenClaw and OpenCode',
    description:
      'Install Storkseek with one command or Docker Compose, connect Claude Code, Codex, OpenClaw, OpenCode or any MCP client, and configure the public URL, login and allowed hosts.',
    h1: 'Install Storkseek',
    sections: sections([
      {
        h2: 'Requirements',
        html: '<ul><li>Docker with Compose v2: <a href="https://docs.docker.com/desktop/">Docker Desktop</a> on macOS and Windows, <a href="https://docs.docker.com/engine/install/">Docker Engine</a> on Linux.</li><li>About 3 GB of memory for the container (the compose file sets <code>mem_limit: 3g</code> and <code>shm_size: 1gb</code>).</li></ul>',
      },
      {
        h2: 'Install',
        html: '<pre><code>curl -fsSL https://storkseek.com/install.sh | sh</code></pre><p>The script checks that Docker with Compose is running (it does not install Docker or use sudo), saves <code>compose.yml</code> to <code>~/storkseek</code>, writes a random login to <code>~/storkseek/.env</code>, pulls the image, starts it on port 8931 and prints the login. Run it again to update; the login and your other settings stay. To show the login again:</p><pre><code>grep \'^DASH_\' ~/storkseek/.env</code></pre><p><code>STORKSEEK_DIR</code> sets another folder. <a href="/install.sh">Read the script</a> before you run it if you like.</p><p>By hand instead: save the repository\'s <code>compose.yml</code> and run <code>docker compose up -d</code> next to it. With no password set, the first start makes one: <code>docker compose logs storkseek | grep "login made"</code>.</p>',
      },
      {
        h2: 'Uninstall',
        html: '<pre><code>curl -fsSL https://storkseek.com/uninstall.sh | sh</code></pre><p>Asks first, then removes the container, its image and its volumes (browser profile, logins, downloads, call history) and <code>~/storkseek</code>. Docker stays.</p>',
      },
      {
        h2: 'Connect a client',
        html: '<p>The MCP endpoint is <code>http://localhost:8931/mcp</code>: streamable HTTP with an OAuth login, so any MCP client that supports both works. A client without OAuth can send a token instead: set <code>MCP_TOKEN</code> (see Configure) and send the header <code>Authorization: Bearer &lt;token&gt;</code>. Commands for the clients we checked:</p>',
        clientTabs: true,
      },
      {
        h2: 'Configure',
        html: '<p>All settings are optional. Set them in <code>.env</code> next to <code>compose.yml</code>, then run <code>docker compose up -d</code> there to apply them.</p><table><thead><tr><th>Variable</th><th>Default</th><th>What it does</th></tr></thead><tbody><tr><th scope="row"><code>PUBLIC_URL</code></th><td><code>http://localhost:8931</code></td><td>The URL clients connect to. Behind your own HTTPS proxy, set it to the proxy\'s URL and forward the proxy to port 8931.</td></tr><tr><th scope="row"><code>DASH_USER</code></th><td><code>admin</code></td><td>Username for the dashboard and the MCP login.</td></tr><tr><th scope="row"><code>DASH_PASSWORD</code></th><td>Generated on first start</td><td>Password for the dashboard and the MCP login.</td></tr><tr><th scope="row"><code>MCP_TOKEN</code></th><td>Not set</td><td>Token for MCP clients that cannot do the OAuth login. Make one with <code>openssl rand -hex 32</code>. It gives full use of the browser: keep it secret, and use HTTPS from another machine.</td></tr><tr><th scope="row"><code>ALLOWED_HOSTS</code></th><td>Loopback and the host of <code>PUBLIC_URL</code></td><td>Extra Host headers to answer, for example <code>10.0.0.5:*</code>.</td></tr><tr><th scope="row"><code>STORKSEEK_VERSION</code></th><td><code>latest</code></td><td>The image version to run, for example <code>1.0.0</code>. Updates keep this version until you change or remove it.</td></tr></tbody></table>',
      },
      {
        h2: 'Parallel agents',
        html: '<p>Each MCP session has one main tab. Agents that run in parallel inside one session call <code>tab_new</code> first and pass <code>tab=&lt;id&gt;</code> to every call. Tool calls on one tab run one at a time.</p>',
      },
      {
        h2: 'Challenges and the live view',
        html: '<p>When a result starts with a <code>challenge:</code> line, follow its hint. If the page still asks for a human, call <code>live_view</code> and open the URL it returns: you get a live view of the tab with mouse and keyboard.</p>',
      },
    ]),
  },

  faqPage: {
    title: 'Storkseek FAQ: stealth browser MCP server',
    description:
      'Answers about Storkseek: browser MCP servers, stealth browsers, Camoufox, CAPTCHAs, using it from Claude Code, Codex, OpenClaw and OpenCode, the license, and where data lives.',
    h1: 'Storkseek FAQ',
    backLabel: '← Back to Storkseek',
  },

  faqs: faqList([
    {
      q: 'What is Storkseek?',
      a: 'An open-source MCP server that runs one Camoufox browser and shares it between the AI agents you connect, each in its own tab.',
    },
    {
      q: 'What is Camoufox?',
      a: 'A Firefox-based browser built to resist bot fingerprinting. Storkseek pins one fingerprint in its profile volume so the browser looks the same across restarts.',
      link: { href: 'https://camoufox.com/', label: 'camoufox.com' },
    },
    {
      q: 'Does it solve CAPTCHAs?',
      a: 'No. It detects common challenges and tells the agent. A person solves them through the live view, then the agent continues in the same tab.',
    },
    {
      q: 'Is Storkseek free and open source?',
      a: 'Yes. It is MIT-licensed, runs on your own machine in Docker, and needs no account.',
    },
    {
      q: 'What is a browser MCP server?',
      a: 'An MCP server whose tools drive a web browser. The agent calls tools such as browse, search, click and type, and gets the page text back. Storkseek, Playwright MCP and Chrome DevTools MCP are browser MCP servers.',
    },
    {
      q: 'What is a stealth browser?',
      a: 'A browser built so that bot-detection scripts see an ordinary browser rather than an automated one. Camoufox does this inside the Firefox engine, and Storkseek keeps one fingerprint across restarts.',
    },
    {
      q: 'Which MCP clients work?',
      a: 'Any client that supports MCP over streamable HTTP, with an OAuth login or a token you set on the server. Claude Code, Codex, OpenClaw and OpenCode have their own setup pages.',
      link: { href: '/install/', label: 'Connect a client' },
    },
    {
      q: 'Can Claude Code browse the web or search Google?',
      a: 'Its built-in WebFetch hands each page to a smaller model that answers one question, and WebSearch returns result titles and URLs without opening the pages. With Storkseek connected, Claude Code reads whole pages in a browser and searches DuckDuckGo, Google, Bing or Brave.',
      link: { href: '/clients/claude-code/', label: 'Storkseek with Claude Code' },
    },
    {
      q: 'Can Codex use MCP servers?',
      a: 'Yes, including streamable HTTP servers with an OAuth login. codex mcp add storkseek --url http://localhost:8931/mcp adds Storkseek and starts the login.',
      link: { href: '/clients/codex/', label: 'Storkseek with Codex' },
    },
    {
      q: 'Can OpenClaw use a browser?',
      a: 'OpenClaw manages its own Chrome or Chromium browser. It can also use Storkseek over MCP, which gives its agents a Camoufox browser with a pinned fingerprint and a live view for CAPTCHAs.',
      link: { href: '/clients/openclaw/', label: 'Storkseek with OpenClaw' },
    },
    {
      q: 'Is there a better MCP than Playwright for bot-protected sites?',
      a: 'It depends on the agent. On the bot-protected pages of the Storkseek benchmark, Storkseek beat headed Playwright MCP with Claude Code, and headed Playwright MCP beat Storkseek with Codex. Headless Playwright MCP answered almost none of them.',
      link: { href: '/benchmark/', label: 'Benchmark' },
    },
    {
      q: 'Where does my data go?',
      a: 'Nowhere but your machine. The server, the browser profile, downloads and the call history all live in Docker volumes on the host you run it on.',
    },
    {
      q: 'Does the history record what agents type?',
      a: 'No. The history keeps every tool call with its timing and outcome, but not typed text or evaluated code.',
    },
  ]),

  // {bench:<tool>} is filled with that tool's benchmark score; {base} with the locale prefix.
  clientPage: {
    otherClients: 'Other clients',
    install: 'Install Storkseek first',
  },
  clients: [
    {
      slug: 'claude-code',
      name: 'Claude Code',
      title: 'Give Claude Code a stealth browser and web search',
      h1: 'Give Claude Code a stealth browser and web search',
      description:
        'Connect Storkseek to Claude Code with claude mcp add: a Camoufox browser that reads whole pages, searches DuckDuckGo, Google, Bing or Brave, and hands CAPTCHAs to you.',
      sections: sections([
        {
          h2: 'What Claude Code can do with it',
          html: '<p>Claude can search DuckDuckGo, Google, Bing or Brave, open pages and read their full text, click, type, fill forms, download files and work in several tabs at once. Pages load in Camoufox inside Docker, so no browser window opens on your desktop, and every call is listed in the Storkseek dashboard.</p>',
        },
        {
          h2: 'Setup',
          steps: [
            'Start Storkseek (needs Docker): <pre><code>curl -fsSL https://storkseek.com/install.sh | sh</code></pre>Other ways are on the <a href="{base}/install/">install page</a>.',
            'Add it to Claude Code: <pre><code>claude mcp add --transport http storkseek http://localhost:8931/mcp</code></pre>This adds it to the current project only (<code>--scope local</code>, the default). <code>--scope user</code> adds it to every project; <code>--scope project</code> writes it to <code>.mcp.json</code> to share with your team.',
            'Log in: <pre><code>claude mcp login storkseek</code></pre>A browser opens the Storkseek login. Sign in with the dashboard user and password, then press Allow. Inside a session, <code>/mcp</code> does the same. Without a local browser, add <code>--no-browser</code> and paste the redirect URL back.',
          ],
        },
        {
          h2: 'Without a browser login',
          html: '<p>For scripts and machines where nobody can log in. <a href="{base}/install/">Set <code>MCP_TOKEN</code> on the server</a> and run <code>docker compose up -d</code> there, then put the same token in <code>STORKSEEK_TOKEN</code> on the client and run:</p><pre><code>claude mcp add --transport http storkseek http://localhost:8931/mcp --header "Authorization: Bearer $STORKSEEK_TOKEN"</code></pre>',
        },
        {
          h2: 'Check it works',
          html: '<pre><code>claude mcp get storkseek</code></pre><p>The status should read <code>✔ Connected</code>. Then ask Claude, for example:</p><ul><li>"Search for the Camoufox release notes and summarise the latest release."</li><li>"Open news.ycombinator.com and list the top five stories with their links."</li><li>"Compare the pricing pages of three hosting providers, one tab each."</li></ul>',
        },
        {
          h2: 'What WebFetch and WebSearch do not do',
          html: '<p>Claude Code has two built-in web tools. Their limits, from the <a href="https://code.claude.com/docs/en/tools-reference">Claude Code tools reference</a>:</p><ul><li>WebFetch does not give Claude the page. A separate model call reads it and answers a question Claude asks, so anything Claude did not ask about can be left out.</li><li>WebFetch refuses <code>localhost</code> and any hostname without a dot.</li><li>A redirect to another host returns the new URL and no page content.</li><li>WebFetch reuses its copy of a page for 15 minutes.</li><li>WebSearch returns result titles and URLs and does not fetch the result pages. Its search backend is not configurable; the docs say to add an MCP server with a search tool for another provider.</li><li>An interactive session has a limit of 200 WebSearch calls.</li><li>WebSearch is not available on Amazon Bedrock.</li></ul><p>With Storkseek, Claude gets the page text itself from a full browser, and its <code>search</code> tool runs the engine you choose.</p>',
        },
        {
          h2: 'Claude in Chrome, Playwright MCP or Storkseek',
          html: '<div class="table-scroll"><table><thead><tr><td></td><th>Claude in Chrome</th><th>Playwright MCP</th><th>Storkseek</th></tr></thead><tbody><tr><th scope="row">Browser</th><td>Your own Chrome or Edge, signed in as you</td><td>Chrome, Firefox or WebKit, started by the server</td><td>Camoufox (Firefox) in Docker</td></tr><tr><th scope="row">Window</th><td>Visible, in real time</td><td>Headed by default</td><td>None on your desktop</td></tr><tr><th scope="row">Needs</th><td>A direct Anthropic plan; not on Bedrock, Google Cloud or Microsoft Foundry</td><td>Node</td><td>Docker</td></tr><tr><th scope="row">Web search tool</th><td>No</td><td>No</td><td>DuckDuckGo, Google, Bing or Brave</td></tr><tr><th scope="row">CAPTCHAs and logins</th><td>Pauses and asks you</td><td>No hand-off; can attach to your browser</td><td>Live view of the tab for you</td></tr><tr><th scope="row"><a href="{base}/benchmark/">Benchmark</a>, correct answers</th><td>Not tested</td><td>{bench:playwright_headed}% headed, {bench:playwright}% headless</td><td>{bench:storkseek}%</td></tr></tbody></table></div><p>Sources: <a href="https://code.claude.com/docs/en/chrome">Claude in Chrome docs</a>, <a href="https://github.com/microsoft/playwright-mcp/blob/main/README.md">Playwright MCP README</a>. Comparison in detail: <a href="{base}/vs/playwright-mcp/">Storkseek vs Playwright MCP</a>.</p>',
        },
        { h2: 'CAPTCHAs and logins', html: LIVE_VIEW },
        {
          h2: 'Troubleshooting',
          html: '<ul><li><code>claude mcp get storkseek</code> says <code>Needs authentication</code>: run <code>claude mcp login storkseek</code>.</li><li><code>claude -p</code> cannot run the login: log in once from an interactive shell first, or use a token (see "Without a browser login").</li>' + TROUBLESHOOTING + '</ul>',
        },
      ]),
    },
    {
      slug: 'codex',
      name: 'Codex',
      title: 'Use Storkseek with Codex: add a browser MCP server',
      h1: 'Use Storkseek with Codex',
      description:
        'Add Storkseek to Codex with codex mcp add: a Camoufox browser over MCP for the Codex CLI, IDE extension and ChatGPT desktop app, with search and a live view for CAPTCHAs.',
      sections: sections([
        {
          h2: 'What Codex can do with it',
          html: '<p>Codex can search DuckDuckGo, Google, Bing or Brave, open pages and read their full text, click, type, fill forms, download files and work in several tabs at once. The Codex CLI, the IDE extension and the ChatGPT desktop app <a href="https://learn.chatgpt.com/docs/extend/mcp?surface=cli">share one MCP configuration</a>, so one setup covers all three.</p>',
        },
        {
          h2: 'Setup',
          steps: [
            'Start Storkseek (needs Docker): <pre><code>curl -fsSL https://storkseek.com/install.sh | sh</code></pre>Other ways are on the <a href="{base}/install/">install page</a>.',
            'Add it to Codex: <pre><code>codex mcp add storkseek --url http://localhost:8931/mcp</code></pre>Codex sees that Storkseek uses OAuth and starts the login right away. Sign in on the Storkseek page with the dashboard user and password, then press Allow.',
            'To log in again later: <pre><code>codex mcp login storkseek</code></pre>In a terminal without a browser, add <code>--no-browser</code>: open the printed URL anywhere, press Allow, and paste the URL from the browser\'s address bar back into Codex.',
          ],
        },
        {
          h2: 'Or edit config.toml',
          html: '<p><code>codex mcp add</code> writes this to <code>~/.codex/config.toml</code>; you can add it by hand instead and then run <code>codex mcp login storkseek</code>:</p><pre><code>[mcp_servers.storkseek]\nurl = "http://localhost:8931/mcp"</code></pre>',
        },
        {
          h2: 'Without a browser login',
          html: '<p>For scripts and machines where nobody can log in. <a href="{base}/install/">Set <code>MCP_TOKEN</code> on the server</a> and run <code>docker compose up -d</code> there, then put the same token in <code>STORKSEEK_TOKEN</code> on the client and run:</p><pre><code>codex mcp add storkseek --url http://localhost:8931/mcp --bearer-token-env-var STORKSEEK_TOKEN</code></pre>',
        },
        {
          h2: 'Check it works',
          html: '<pre><code>codex mcp list</code></pre><p>The <code>storkseek</code> row should show <code>enabled</code> and <code>OAuth</code>, or <code>Bearer token</code> if you set one. In the Codex TUI, <code>/mcp</code> lists the active servers. Then ask Codex, for example:</p><ul><li>"Use storkseek to search for the Camoufox release notes and summarise the latest release."</li><li>"Open the changelog of the library we depend on and tell me what changed since our version."</li><li>"Compare the pricing pages of three hosting providers, one tab each."</li></ul>',
        },
        { h2: 'CAPTCHAs and logins', html: LIVE_VIEW },
        {
          h2: 'Troubleshooting',
          html: '<ul><li>Storkseek tools fail with 401: run <code>codex mcp login storkseek</code>. With a token instead, check that <code>STORKSEEK_TOKEN</code> matches <code>MCP_TOKEN</code> on the server.</li><li>To remove it: <code>codex mcp remove storkseek</code>.</li>' + TROUBLESHOOTING + '</ul>',
        },
      ]),
    },
    {
      slug: 'openclaw',
      name: 'OpenClaw',
      title: 'A stealth browser for OpenClaw over MCP',
      h1: 'A stealth browser for OpenClaw',
      description:
        'Connect Storkseek to OpenClaw with openclaw mcp add: a Camoufox browser with a pinned fingerprint, a persistent profile and a live view for CAPTCHAs, for when sites block OpenClaw\'s browser.',
      sections: sections([
        {
          h2: 'When OpenClaw\'s browser gets blocked',
          html: '<p>OpenClaw manages its own Chrome or Chromium browser. When the sites your agents need block it or ask for a CAPTCHA, connect Storkseek over MCP instead. Your OpenClaw agents then browse with Camoufox, a Firefox build made to resist bot detection, which Storkseek runs with one fingerprint kept across restarts, cookies and logins in one persistent profile, and a live view where you solve a CAPTCHA yourself. They can also search DuckDuckGo, Google, Bing or Brave, fill forms and download files.</p>',
        },
        {
          h2: 'Setup',
          steps: [
            'Start Storkseek (needs Docker): <pre><code>curl -fsSL https://storkseek.com/install.sh | sh</code></pre>Other ways are on the <a href="{base}/install/">install page</a>.',
            'Add it to OpenClaw: <pre><code>openclaw mcp add storkseek --url http://localhost:8931/mcp --transport streamable-http --auth oauth</code></pre><code>mcp add</code> checks a server before saving it; <code>--auth oauth</code> tells it the server needs a login.',
            'Log in: <pre><code>openclaw mcp login storkseek</code></pre>Open the printed URL, sign in with the dashboard user and password, then press Allow.',
          ],
        },
        {
          h2: 'Without a browser login',
          html: '<p>For scripts and machines where nobody can log in. <a href="{base}/install/">Set <code>MCP_TOKEN</code> on the server</a> and run <code>docker compose up -d</code> there, then put the same token in <code>STORKSEEK_TOKEN</code> on the client and add this to <code>~/.openclaw/openclaw.json</code>, without <code>auth</code>: with <code>auth: "oauth"</code> OpenClaw ignores the header.</p><pre><code>{\n  "mcp": {\n    "servers": {\n      "storkseek": {\n        "url": "http://localhost:8931/mcp",\n        "transport": "streamable-http",\n        "headers": { "Authorization": "Bearer ${STORKSEEK_TOKEN}" }\n      }\n    }\n  }\n}</code></pre>',
        },
        {
          h2: 'Check it works',
          html: '<pre><code>openclaw mcp probe storkseek</code></pre><p>It connects and prints the number of tools Storkseek offers. <code>openclaw mcp doctor storkseek --probe</code> checks the saved definition as well. Then ask your agent, for example:</p><ul><li>"Use storkseek to search for the Camoufox release notes and summarise the latest release."</li><li>"Open my supplier\'s order status page and tell me what changed since yesterday."</li><li>"Compare the pricing pages of three hosting providers, one tab each."</li></ul>',
        },
        { h2: 'CAPTCHAs and logins', html: LIVE_VIEW },
        {
          h2: 'Troubleshooting',
          html: '<ul><li><code>mcp add</code> says <code>authentication refused (401)</code> and <code>Configuration was not saved</code>: add <code>--auth oauth</code>.</li><li>OpenClaw 2026.12 needs Node 24.16 or newer; <code>npm i -g openclaw</code> stops with an error on older Node.</li>' + TROUBLESHOOTING + '</ul>',
        },
      ]),
    },
    {
      slug: 'opencode',
      name: 'OpenCode',
      title: 'Connect OpenCode to the Storkseek browser',
      h1: 'Connect OpenCode to Storkseek',
      description: 'Give OpenCode a Camoufox browser for web research. Connect your Storkseek server over MCP, sign in and check that OpenCode can read a page.',
      sections: sections([
        {
          h2: 'Setup',
          steps: [
            'Start Storkseek using the <a href="{base}/install/">installation guide</a>. Keep the dashboard username and password the installer prints.',
            `From the project where you use OpenCode, add the running server:<pre><code>${site.connect.opencode[0]}</code></pre>For a shared server, replace the localhost URL with its public HTTPS URL ending in <code>/mcp</code>. Add <code>--global</code> to use the connection in every project.`,
            `Start the browser sign-in:<pre><code>${site.connect.opencode[1]}</code></pre>Enter your Storkseek dashboard credentials and press Allow.`,
          ],
        },
        {
          h2: 'Without a browser login',
          html: '<p>For scripts and machines where nobody can log in. <a href="{base}/install/">Set <code>MCP_TOKEN</code> on the server</a> and run <code>docker compose up -d</code> there, then put the same token in <code>STORKSEEK_TOKEN</code> on the client and add this to <code>opencode.json</code>:</p><pre><code>{\n  "mcp": {\n    "servers": {\n      "storkseek": {\n        "type": "remote",\n        "url": "http://localhost:8931/mcp",\n        "oauth": false,\n        "headers": { "Authorization": "Bearer {env:STORKSEEK_TOKEN}" }\n      }\n    }\n  }\n}</code></pre>',
        },
        {
          h2: 'Check the connection',
          html: '<pre><code>opencode mcp list</code></pre><p>Look for <code>storkseek</code> with the status <code>connected</code>. If the list is empty, run the command again. In OpenCode, try “Use Storkseek to open https://example.org and tell me the page heading.”</p>',
        },
        { h2: 'CAPTCHAs and logins', html: LIVE_VIEW },
        {
          h2: 'Troubleshooting',
          html: '<ul><li>If OpenCode shows <code>needs authentication</code>, run <code>opencode mcp auth storkseek</code> from the same project and finish signing in.</li>' + TROUBLESHOOTING + '</ul><p>For more configuration options, see <a href="https://opencode.ai/docs/mcp-servers/">OpenCode’s MCP server documentation</a>.</p>',
        },
      ]),
    },
  ],

  // Comparison pages (/vs/<slug>/). Third-party facts link their source, read 2026-12-08.
  // {bench:<tool>} / {bench:<tool>:<category>} are filled from the benchmark (Claude Code run).
  vs: [
    {
      slug: 'playwright-mcp',
      title: 'Storkseek vs Playwright MCP in Claude Code',
      h1: 'Storkseek vs Playwright MCP',
      description:
        'Storkseek and Playwright MCP side by side in Claude Code: setup, browser engine, fingerprint, shared tabs, headed windows, CAPTCHA hand-off, search, license and benchmark results.',
      sections: sections([
        {
          h2: 'Short answer',
          html: '<p>Playwright MCP starts Chrome, Firefox or WebKit on your machine for one client, headed by default. It suits pages without bot protection, such as your own app in development. Storkseek runs one Camoufox browser in Docker that all your agents share, a tab per session, and is built for reading sites that block automated browsers.</p>',
        },
        {
          h2: 'Add them to Claude Code',
          html: '<p>Playwright MCP, from <a href="https://github.com/microsoft/playwright-mcp/blob/main/README.md">its README</a> (needs Node):</p><pre><code>claude mcp add playwright npx @playwright/mcp@latest</code></pre><p>Storkseek (needs Docker and the <a href="{base}/install/">server running</a>):</p><pre><code>claude mcp add --transport http storkseek http://localhost:8931/mcp\nclaude mcp login storkseek</code></pre><p>More on the <a href="{base}/clients/claude-code/">Claude Code page</a>.</p>',
        },
        {
          h2: 'Comparison',
          html: '<div class="table-scroll"><table><thead><tr><td></td><th>Playwright MCP</th><th>Storkseek</th></tr></thead><tbody><tr><th scope="row">Browser</th><td>Chrome, Firefox, WebKit or Edge</td><td>Camoufox, a Firefox build made to resist bot detection</td></tr><tr><th scope="row">Fingerprint</th><td>Not covered in its README</td><td>One fingerprint, pinned across restarts</td></tr><tr><th scope="row">Several agents</th><td>A persistent profile per workspace, used by one browser at a time; <code>--shared-browser-context</code> shares one context between HTTP clients</td><td>One shared browser and profile, a tab per MCP session</td></tr><tr><th scope="row">Window on your desktop</th><td>Headed by default; <code>--headless</code> to hide it</td><td>None: the browser runs in Docker on a virtual display</td></tr><tr><th scope="row">CAPTCHAs and logins</th><td>No hand-off; <code>--extension</code> attaches to your own Chrome or Edge with its logins</td><td>Detects challenges; you solve them in a live view of the tab</td></tr><tr><th scope="row">Web search</th><td>No; <code>browser_find</code> searches the current page</td><td><code>search</code> runs DuckDuckGo, Google, Bing or Brave</td></tr><tr><th scope="row">License</th><td><a href="https://github.com/microsoft/playwright-mcp/blob/main/LICENSE">Apache-2.0</a></td><td>MIT</td></tr></tbody></table></div><p>Playwright MCP facts are from its <a href="https://github.com/microsoft/playwright-mcp/blob/main/README.md">README</a>.</p>',
        },
        {
          h2: 'Benchmark results',
          html: '<p>Claude Code answered one question on each of {n} web pages with one web tool at a time. Correct answers:</p><div class="table-scroll"><table><thead><tr><th>Tool</th><th>All pages</th><th>Bot-protected</th><th>JS-rendered</th><th>Long</th><th>Plain</th></tr></thead><tbody><tr><th scope="row">Storkseek</th><td>{bench:storkseek}%</td><td>{bench:storkseek:antibot}%</td><td>{bench:storkseek:js}%</td><td>{bench:storkseek:long}%</td><td>{bench:storkseek:plain}%</td></tr><tr><th scope="row">Playwright MCP, headed</th><td>{bench:playwright_headed}%</td><td>{bench:playwright_headed:antibot}%</td><td>{bench:playwright_headed:js}%</td><td>{bench:playwright_headed:long}%</td><td>{bench:playwright_headed:plain}%</td></tr><tr><th scope="row">Playwright MCP, headless</th><td>{bench:playwright}%</td><td>{bench:playwright:antibot}%</td><td>{bench:playwright:js}%</td><td>{bench:playwright:long}%</td><td>{bench:playwright:plain}%</td></tr></tbody></table></div><p>With Codex as the agent the order of the top two flips: headed Playwright MCP {bench:codex/playwright_headed}%, Storkseek {bench:codex/storkseek}% ({bench:codex/playwright_headed:antibot}% and {bench:codex/storkseek:antibot}% on bot-protected pages). Every site: <a href="{base}/benchmark/">benchmark</a>.</p>',
        },
        {
          h2: 'When Playwright MCP is the better choice',
          html: '<ul><li>Pages without bot protection, such as your own app in development: it read every JavaScript-rendered, long and plain page of the benchmark.</li><li>Codex users: headed Playwright MCP scored higher than Storkseek with Codex.</li><li>You want to watch the browser work in a window on your screen.</li><li>You need Chrome, Edge or WebKit specifically, or want the agent to use your own logged-in browser through <code>--extension</code>.</li><li>You do not want to run Docker.</li></ul>',
        },
      ]),
    },
    {
      slug: 'firecrawl',
      title: 'Storkseek vs Firecrawl: a self-hosted alternative for AI agents',
      h1: 'Storkseek vs Firecrawl',
      description:
        'Firecrawl is a hosted API that turns URLs into Markdown; Storkseek is a self-hosted browser your agents drive over MCP. What each one is, license, self-hosting, CAPTCHAs and price.',
      sections: sections([
        {
          h2: 'Two different tools',
          html: '<p><a href="https://docs.firecrawl.dev/introduction">Firecrawl</a> is a hosted API that scrapes, crawls and searches the web and returns Markdown, HTML or structured JSON. Storkseek is a browser: one Camoufox instance in Docker on your machine that your agents drive over MCP, click by click, with a person able to step in.</p><p>Firecrawl is not part of the Storkseek benchmark, so this page compares what the two are, from Firecrawl\'s own docs, not how well they read pages.</p>',
        },
        {
          h2: 'Differences',
          html: '<div class="table-scroll"><table><thead><tr><td></td><th>Firecrawl</th><th>Storkseek</th></tr></thead><tbody><tr><th scope="row">What the agent gets</th><td>An API: any URL as Markdown, HTML or JSON; crawl, map and search endpoints</td><td>A browser over MCP: open, read, click, type, fill forms, download</td></tr><tr><th scope="row">Where it runs</th><td>Firecrawl Cloud, or <a href="https://docs.firecrawl.dev/contributing/self-host">self-hosted with Docker Compose</a></td><td>Your machine, in Docker</td></tr><tr><th scope="row">Self-hosted version</th><td>Without Fire-engine and its anti-bot behaviour, screenshots, page actions, Agent and Browser</td><td>Everything; there is no hosted version</td></tr><tr><th scope="row">License</th><td><a href="https://github.com/firecrawl/firecrawl">AGPL-3.0</a>; SDKs MIT</td><td>MIT</td></tr><tr><th scope="row">Blocked pages and CAPTCHAs</th><td><a href="https://docs.firecrawl.dev/features/enhanced-mode">Enhanced proxies</a> retry a 401, 403 or 429; its cloud Browser has a live view you can click in</td><td>Detects challenges; you solve them in a live view of the same tab</td></tr><tr><th scope="row">MCP server</th><td><a href="https://docs.firecrawl.dev/mcp-server">firecrawl-mcp</a>: search, scrape and parse without a key (rate-limited); crawl, map and agent need an API key</td><td>The server itself; log in once with OAuth</td></tr><tr><th scope="row">Price</th><td><a href="https://www.firecrawl.dev/pricing">Free: 1,000 credits a month; Hobby: $19 a month for 5,000 credits</a> (1 credit = 1 page on a basic scrape)</td><td>Free; you run the machine</td></tr></tbody></table></div><p>Firecrawl facts and prices as published on 2026-12-08.</p>',
        },
        {
          h2: 'When Firecrawl is the better choice',
          html: '<ul><li>Crawling many pages of a site into Markdown or JSON without running a browser yourself.</li><li>You want a hosted service and no machine to look after.</li><li>Your agents only need page content, not to click through forms or logins.</li></ul>',
        },
        {
          h2: 'Using both',
          html: '<p>Both are MCP servers, so one agent can have both: Firecrawl for bulk scraping and crawling of open sites, Storkseek when the agent has to log in, click through a flow, or a person has to solve a CAPTCHA.</p>',
        },
        {
          h2: 'Browserless and Browserbase',
          html: '<p><a href="https://github.com/browserless/browserless">Browserless</a> runs headless Chrome as a service, in its cloud or from the <code>ghcr.io/browserless/chromium</code> Docker image. The open-source image is licensed SSPL-1.0 or under a commercial license, which closed-source commercial use needs, and its README lists detector avoidance and CAPTCHA solving as premium features outside it. Its MCP server needs a Browserless account.</p><p><a href="https://www.browserbase.com/pricing">Browserbase</a> is hosted only; its pricing page says it does not offer on-prem deployment. The free plan has 1 browser hour and no CAPTCHA solving; the Developer plan is $20 a month. Its <a href="https://docs.browserbase.com/integrations/mcp/introduction">MCP server</a> needs a Browserbase API key. Its open-source project is <a href="https://github.com/browserbase/stagehand">Stagehand</a> (MIT), an SDK for browser agents.</p><p>Storkseek is MIT-licensed, runs entirely on your machine and needs no account.</p>',
        },
      ]),
    },
  ],

  privacy: {
    title: 'Website privacy',
    description: 'How storkseek.com handles web requests, browser preferences and website analytics.',
    h1: 'Website privacy',
    html: `<h2>When you visit or download a file</h2>
<p>Amazon Web Services hosts the site on S3 and delivers pages and downloads through CloudFront. CloudFront receives your IP address, the requested URL, the time of the request and browser headers. The website’s CloudFront access logs are retained for 395 days.</p>
<h2>Preferences on your device</h2>
<p>If you switch the colour theme, the site saves your choice in your browser’s local storage under <code>storkseek-theme</code>. It stays there until you change it or clear site data.</p>`,
    analytics: `<h2>Website analytics</h2>
<p>I use a self-hosted Umami instance at <code>analytics.iconslice.com</code> to count pageviews and clicks on the homepage install command’s Copy button. A click tells me someone used the button. It does not confirm an installation.</p>
<p>The tracker excludes query strings and URL fragments. It sends the page title, URL, referring page, browser language and screen size. If your browser has Do Not Track enabled, the tracker skips pageviews and clicks.</p>`,
    noAnalytics: 'Website analytics are disabled on this build.',
    rights: `<h2>Service providers and international processing</h2>
<p>Amazon delivers the website through its global network. Email to the contact address below is handled by Microsoft Outlook. AWS and Microsoft may process information outside North Macedonia, including in the United States. You can ask me about the safeguards for a particular transfer.</p>
<h2>Your self-hosted installation</h2>
<p>Your instance stores its browser profile, downloads and session history on infrastructure you control. This website has no access to those records. Sites you visit, clients you connect and services you configure receive information through those connections.</p>
<h2>Questions and privacy rights</h2>
<p>Email <a href="mailto:smickovskid@outlook.com">smickovskid@outlook.com</a> about this notice or your data. My legitimate interest in answering enquiries is the basis for handling your address and message. For a rights request, I also use this information to meet my legal obligations. Depending on applicable law, you may request access, correction, deletion, restriction or portability, object to processing based on legitimate interests, or complain to your local data protection authority. In North Macedonia, you can <a href="https://azlp.mk/en/">contact the Personal Data Protection Agency</a>.</p>`,
  },

  contact: {
    title: 'Contact',
    description: 'Who builds Storkseek and how to get in touch: GitHub issues, email and damjan-smickovski.dev.',
    h1: 'Contact',
    html: `<p>Storkseek is built and maintained by <a href="https://damjan-smickovski.dev">Damjan Smickovski</a>.</p>
<ul>
<li>Bugs and feature requests: <a href="{repo}/issues">GitHub issues</a>.</li>
<li>Email: <a href="mailto:smickovskid@outlook.com">smickovskid@outlook.com</a>.</li>
<li>Blog and more: <a href="https://damjan-smickovski.dev">damjan-smickovski.dev</a>.</li>
</ul>`,
  },

  terms: {
    title: 'Terms of use',
    description: 'Terms for using the Storkseek website, documentation and downloads.',
    h1: 'Terms of use',
    html: `<h2>Using the website</h2>
<p>You can read, link to and use the documentation to set up Storkseek. Use the site lawfully, respect other people’s rights and avoid disrupting access for other visitors.</p>
<h2>Software and third-party services</h2>
<p>Check the licence notices supplied with each software component for permission to copy, modify or redistribute it. When you follow a link to GitHub or another service, that provider’s terms and privacy policy apply there.</p>
<h2>Running your own instance</h2>
<p>You control who can connect, which credentials you provide and what your agents can access. Review scripts before running them and keep backups of data you need. Only give agents access to systems and data you have permission to use.</p>
<h2>Availability and responsibility</h2>
<p>I maintain the documentation and downloads on a best-effort basis. They can change as the project develops. I cannot guarantee continuous availability or that a particular version will work in your environment. These terms preserve any rights and remedies that applicable law gives you and that cannot be excluded.</p>
<h2>Privacy and contact</h2>
<p>The <a href="{base}/privacy/">website privacy notice</a> explains how this site handles visitor data. For questions about these terms, email <a href="mailto:smickovskid@outlook.com">smickovskid@outlook.com</a>.</p>`,
  },

  benchmark: {
    title: 'Browser MCP benchmark: Storkseek vs Playwright MCP, Chrome DevTools MCP and agent web tools',
    description:
      '{n} bot-protected and ordinary web pages, one question each, answered by {agents} through each web tool. Results per tool and per site.',
    h1: 'Browser MCP benchmark',
    headline: '{n} web pages, {runs}: can an agent get a fact from the page with one web tool?',
    correctH: 'Correct answers',
    chartNote: 'Mean over {runs}.',
    sitesH: 'Results per site',
    sitesNote: 'Correct answers out of {runs}. Hover a site for the question.',
    hostedNote:
      "Codex web search runs on OpenAI's servers: the page is fetched from there, not from the machine running the benchmark, and only result titles and snippets reach the agent's log.",
    cols: {
      tool: 'Tool',
      site: 'Site',
      protection: 'Protection',
      correct: 'Correct',
    },
    category: { antibot: 'Bot-protected', js: 'JS-rendered', long: 'Long', plain: 'Plain' },
  },

  notFound: {
    title: 'Page not found',
    h1: 'Page not found',
    body: 'That page does not exist.',
    home: 'Go to the homepage',
  },

  jsonLd: {
    featureList: [
      'One Camoufox tab per MCP session',
      'Web search through DuckDuckGo, Google, Bing or Brave',
      'Challenge detection with a human live view',
      'Per-site politeness and cooldowns',
      'Signed download links',
      'Dashboard with live view and call history',
    ],
  },
} as const;
