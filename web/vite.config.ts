import solid from "@solidjs/vite-plugin";
import { defineConfig } from "vitest/config";

// dev only: the Python server on 8931 answers everything Vite does not serve itself
const backend = { target: "http://127.0.0.1:8931", headers: { "x-forwarded-proto": "https" } };

export default defineConfig({
  plugins: [solid()],
  appType: "mpa",
  server: {
    proxy: {
      // the history and settings views are this dev server's dashboard.html, not the backend's built copy
      "/dashboard/": {
        ...backend,
        bypass: (req) =>
          ["/dashboard/history", "/dashboard/settings"].includes(req.url?.split("?")[0] ?? "")
            ? "/dashboard.html"
            : undefined,
      },
      "^/login(?:\\?|$)": {
        ...backend,
        bypass: (req) => (req.method === "GET" ? "/login.html" : undefined),
      },
      "/logout": backend,
      "/assets/": backend,
      "/novnc/": backend,
      "/live/": { ...backend, ws: true },
    },
  },
  build: {
    outDir: "../src/storkseek/web",
    emptyOutDir: true,
    rolldownOptions: { input: { dashboard: "dashboard.html", login: "login.html" } },
  },
  // format.test.ts checks DST: a zone that has it, whatever the machine or CI runs in
  test: {
    environment: "jsdom",
    env: { TZ: "Europe/Berlin" },
    coverage: {
      enabled: true,
      provider: "v8",
      include: ["src/**/*.{ts,tsx}"],
      exclude: [
        "src/**/*.test.{ts,tsx}",
        "src/dashboard/testing.tsx",
        "src/required.ts",
        "src/lib/fixtures.ts",
      ],
      reporter: ["text-summary", ["lcovonly", { projectRoot: ".." }]],
    },
  },
});
