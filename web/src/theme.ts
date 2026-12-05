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


export const COLOR_FIELDS = [
  ['bg','背景'],['panel','面板'],['panel2','次级面板'],['ink','文字'],['dim','次要文字'],['faint','辅助文字'],['accent','强调色'],['ok','成功'],['warn','警告'],['bad','错误'],
] as const;
export type ThemeColors = Partial<Record<(typeof COLOR_FIELDS)[number][0],string>>;
const CUSTOM_KEY = 'loomind_custom_colors';
let workspaceColors: ThemeColors = {};
export function setWorkspaceColors(colors: ThemeColors) { workspaceColors=colors; applyCustomColors(getCustomColors(),false); }
export function getCustomColors(): ThemeColors {
  try { return JSON.parse(localStorage.getItem(CUSTOM_KEY)||'{}'); } catch { return {}; }
}
export function applyCustomColors(userColors: ThemeColors, persist = true) {
  const colors={...workspaceColors,...userColors};
  for (const [key] of COLOR_FIELDS) {
    const value=colors[key];
    if (value && !/^#[0-9a-f]{6}$/i.test(value)) throw new Error('主题颜色必须是六位十六进制颜色');
  }
  for (const [key] of COLOR_FIELDS) {
    const value=colors[key];
    if(value) {
      const rgb=[1,3,5].map(i=>parseInt(value.slice(i,i+2),16)).join(' ');
      document.documentElement.style.setProperty('--c-'+key,rgb);
      if(key==='accent') {
        document.documentElement.style.setProperty('--c-accent2',rgb);
        const c=[1,3,5].map(i=>parseInt(value.slice(i,i+2),16)/255).map(v=>v<=.04045?v/12.92:((v+.055)/1.055)**2.4);
        const luminance=c[0]*.2126+c[1]*.7152+c[2]*.0722;
        document.documentElement.style.setProperty('--c-on-accent',luminance>.179?'0 0 0':'255 255 255');
      }
    } else {
      document.documentElement.style.removeProperty('--c-'+key);
      if(key==='accent') {document.documentElement.style.removeProperty('--c-accent2');document.documentElement.style.removeProperty('--c-on-accent');}
    }
  }
  if(persist) localStorage.setItem(CUSTOM_KEY,JSON.stringify(userColors));
}
