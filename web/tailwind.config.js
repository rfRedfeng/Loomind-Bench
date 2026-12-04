/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        // Warm-brown palette carried over from the old stylesheet so the
        // visual identity survives the rewrite.
        bg:      "#f7f3ec",
        panel:   "#fffdf9",
        panel2:  "#f2ece2",
        line:    "#e2d9c9",
        ink:     "#2b2621",
        dim:     "#6b6157",
        faint:   "#9a9086",
        accent:  "#c2703d",
        accent2: "#8f4f28",
        ok:      "#3f7d4f",
        warn:    "#a8761f",
        bad:     "#a2493a",
      },
      fontFamily: {
        sans: ['-apple-system', 'BlinkMacSystemFont', '"Segoe UI"', 'Roboto',
               '"Noto Sans SC"', '"PingFang SC"', '"Microsoft YaHei"', 'sans-serif'],
        mono: ['ui-monospace', 'SFMono-Regular', 'Menlo', 'Consolas', 'monospace'],
      },
      borderRadius: { card: "10px" },
    },
  },
  plugins: [],
};
