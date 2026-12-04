/** @type {import('tailwindcss').Config} */

// Every colour resolves to a CSS variable so a theme can be swapped at runtime
// without rebuilding. Variables hold space-separated RGB channels, which is what
// lets Tailwind's opacity modifiers (bg-accent/10) keep working.
const v = (name) => `rgb(var(--c-${name}) / <alpha-value>)`;

export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        bg:      v("bg"),
        panel:   v("panel"),
        panel2:  v("panel2"),
        line:    v("line"),
        ink:     v("ink"),
        dim:     v("dim"),
        faint:   v("faint"),
        accent:  v("accent"),
        accent2: v("accent2"),
        ok:      v("ok"),
        warn:    v("warn"),
        bad:     v("bad"),
      },
      fontFamily: {
        sans: "var(--font-sans)",
        mono: "var(--font-mono)",
      },
      borderRadius: {
        card: "var(--radius-card)",
      },
      fontSize: {
        base: "var(--font-size-base)",
      },
    },
  },
  plugins: [],
};
