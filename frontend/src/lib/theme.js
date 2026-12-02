// Light/dark theme: explicit user choice (persisted) wins, otherwise follow the OS preference.
const KEY = "sg-insight-theme";

export function resolveTheme(stored, prefersDark) {
  if (stored === "light" || stored === "dark") return stored;
  return prefersDark ? "dark" : "light";
}

export function nextTheme(theme) {
  return theme === "dark" ? "light" : "dark";
}

export function loadTheme() {
  let stored = null;
  try { stored = localStorage.getItem(KEY); } catch { /* storage unavailable */ }
  const prefersDark = typeof matchMedia === "function" ? matchMedia("(prefers-color-scheme: dark)").matches : true;
  return resolveTheme(stored, prefersDark);
}

/** Apply a theme. Only an explicit user choice (persist = true) is saved; the initial OS-derived theme is not. */
export function applyTheme(theme, persist = true) {
  document.documentElement.setAttribute("data-theme", theme);
  if (!persist) return;
  try { localStorage.setItem(KEY, theme); } catch { /* storage unavailable */ }
}
