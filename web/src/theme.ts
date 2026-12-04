// Theme state lives outside React so the first paint can set it before hydration.

export const THEMES = [
  { id: "warm", label: "暖棕" },
  { id: "dark", label: "深色" },
  { id: "cool", label: "冷色" },
] as const;

export type ThemeId = (typeof THEMES)[number]["id"];

const KEY = "loomind_theme";
const BG_KEY = "loomind_bg_image";

export function getTheme(): ThemeId {
  const stored = localStorage.getItem(KEY) as ThemeId | null;
  if (stored && THEMES.some((t) => t.id === stored)) return stored;
  const server = document.documentElement.dataset.defaultTheme as ThemeId | undefined;
  if (server && THEMES.some((t) => t.id === server)) return server;
  return "warm";
}

export function applyTheme(id: ThemeId) {
  document.documentElement.setAttribute("data-theme", id);
  localStorage.setItem(KEY, id);
}

/** Override the page background with an image URL (empty string clears it). */
export function setBackgroundImage(url: string) {
  const root = document.documentElement;
  if (url) {
    root.style.setProperty("--bg-image", `url("${url}")`);
    localStorage.setItem(BG_KEY, url);
  } else {
    root.style.removeProperty("--bg-image");
    localStorage.removeItem(BG_KEY);
  }
}

export function getBackgroundImage(): string {
  return localStorage.getItem(BG_KEY) || "";
}

export function restoreBackground() {
  const url = getBackgroundImage();
  if (url) document.documentElement.style.setProperty("--bg-image", `url("${url}")`);
}
