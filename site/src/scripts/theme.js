// Light/dark toggle. The no-flash resolution happens in the is:inline script in Base.astro;
// this module wires the button and follows the OS setting live until the visitor picks.
const KEY = 'storkseek-theme';
const root = document.documentElement;
const mq = matchMedia('(prefers-color-scheme: dark)');
const meta = document.querySelector('meta[name="theme-color"]');
const toggle = document.querySelector('[data-theme-toggle]');

function stored() {
  try {
    const v = localStorage.getItem(KEY);
    if (v === 'light' || v === 'dark') return v;
  } catch {
    // Safari private mode throws on access; fall through to the OS setting.
  }
  return null;
}

function apply(t) {
  root.dataset.theme = t;
  if (meta) meta.content = t === 'dark' ? '#16191c' : '#ffffff';
  toggle?.setAttribute('aria-pressed', String(t === 'dark'));
}

apply(stored() ?? (mq.matches ? 'dark' : 'light'));

toggle?.addEventListener('click', () => {
  const next = root.dataset.theme === 'dark' ? 'light' : 'dark';
  try {
    localStorage.setItem(KEY, next);
  } catch {
    // Choice won't persist, but the page still switches.
  }
  apply(next);
});

mq.addEventListener('change', () => {
  if (!stored()) apply(mq.matches ? 'dark' : 'light');
});
