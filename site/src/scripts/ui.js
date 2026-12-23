// Tabs (the tool-call panel and the tool groups) and copy buttons. Markup ships every panel
// visible-by-structure and the first one selected, so the page reads fine without JS.

function nextTab(key, i, tabs) {
  const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[key];
  if (step) return tabs[(i + step + tabs.length) % tabs.length];
  if (key === 'Home') return tabs[0];
  if (key === 'End') return tabs.at(-1);
  return null;
}

// WAI-ARIA tabs: click or arrow keys select; only the selected tab is in the tab order.
for (const list of document.querySelectorAll('[role="tablist"]')) {
  const tabs = [...list.querySelectorAll('[role="tab"]')];
  const select = (tab) => {
    for (const t of tabs) {
      const on = t === tab;
      t.setAttribute('aria-selected', String(on));
      t.tabIndex = on ? 0 : -1;
      document.getElementById(t.getAttribute('aria-controls')).hidden = !on;
    }
  };
  list.addEventListener('click', (e) => {
    const tab = e.target.closest('[role="tab"]');
    if (tab) select(tab);
  });
  list.addEventListener('keydown', (e) => {
    const i = tabs.indexOf(document.activeElement);
    if (i < 0) return;
    const next = nextTab(e.key, i, tabs);
    if (!next) return;
    e.preventDefault();
    select(next);
    next.focus();
  });
}

for (const btn of document.querySelectorAll('[data-copy]')) {
  btn.addEventListener('click', async () => {
    const label = btn.textContent;
    try {
      await navigator.clipboard.writeText(btn.dataset.copy);
      btn.textContent = btn.dataset.copied;
    } catch {
      // Clipboard blocked (insecure context or denied): the command stays selectable.
      return;
    }
    setTimeout(() => (btn.textContent = label), 1500);
  });
}
