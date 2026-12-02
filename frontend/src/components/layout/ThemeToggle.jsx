import { useState } from "react";
import { applyTheme, loadTheme, nextTheme } from "../../lib/theme";

export default function ThemeToggle() {
  const [theme, setTheme] = useState(() => {
    const t = loadTheme();
    applyTheme(t, false);
    return t;
  });
  const flip = () => {
    const t = nextTheme(theme);
    applyTheme(t);
    setTheme(t);
  };
  return (
    <button type="button" onClick={flip} aria-pressed={theme === "light"}
      aria-label={`Switch to ${nextTheme(theme)} theme`}
      className="h-8 rounded border border-graphite-border px-2 font-mono text-[11px] text-ink-300 hover:bg-graphite-700">
      {theme === "dark" ? "Light" : "Dark"} theme
    </button>
  );
}
