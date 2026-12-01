/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,jsx}"],
  theme: {
    extend: {
      colors: {
        graphite: {
          950: "rgb(var(--c-graphite-950) / <alpha-value>)",
          900: "rgb(var(--c-graphite-900) / <alpha-value>)",
          800: "rgb(var(--c-graphite-800) / <alpha-value>)",
          700: "rgb(var(--c-graphite-700) / <alpha-value>)",
          600: "rgb(var(--c-graphite-600) / <alpha-value>)",
          border: "rgb(var(--c-graphite-border) / <alpha-value>)",
        },
        ink: {
          100: "rgb(var(--c-ink-100) / <alpha-value>)",
          300: "rgb(var(--c-ink-300) / <alpha-value>)",
          500: "rgb(var(--c-ink-500) / <alpha-value>)",
          700: "rgb(var(--c-ink-700) / <alpha-value>)",
        },
        signal: {
          amber: "rgb(var(--c-signal-amber) / <alpha-value>)",
          amberDim: "rgb(var(--c-signal-amberDim) / <alpha-value>)",
          green: "rgb(var(--c-signal-green) / <alpha-value>)",
          red: "rgb(var(--c-signal-red) / <alpha-value>)",
        },
      },
      fontFamily: {
        display: ["Space Grotesk", "system-ui", "sans-serif"],
        body: ["Inter", "system-ui", "sans-serif"],
        mono: ["JetBrains Mono", "ui-monospace", "monospace"],
      },
    },
  },
  plugins: [],
};
