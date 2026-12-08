import "../styles/base.css";
import { render } from "@solidjs/web";
import { Dashboard } from "./Dashboard";
import { History } from "./History";
import { Settings } from "./Settings";
import { TabHistory } from "./TabHistory";

const root = document.getElementById("root");
if (!root) throw new Error("Dashboard root element missing");
// one page, four views: app.py serves it at /dashboard, /dashboard/history (?session=&tab= for one tab)
// and /dashboard/settings
const q = new URLSearchParams(location.search);
const session = q.get("session");
const tab = q.get("tab");
render(() => {
  if (location.pathname === "/dashboard/settings") return <Settings />;
  if (location.pathname !== "/dashboard/history") return <Dashboard />;
  return session && tab ? <TabHistory session={session} tab={tab} /> : <History />;
}, root);
