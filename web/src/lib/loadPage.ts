import { assetUrl } from '../page-system/transport';
/**
 * Loads an instance page component.
 *
 * The server serves `instance/pages/<id>.js` at `/custom-pages/<id>.js`. That
 * file is a plain script (built by `loomind page build`) which assigns its
 * default export to `window.__LOOMIND_PAGES__[id]`.
 *
 * Using a global instead of a dynamic `import()` avoids the whole ESM/CORS/
 * importmap dance and works with a plain <script> tag, which is what an agent
 * can produce without a build pipeline.
 */

type PageComponent = (props: {
  data: unknown;
  api: unknown;
  reload: () => void;
}) => unknown;

type PageRegistry = Record<string, PageComponent>;

const registry = (): PageRegistry => {
  const w = window as unknown as { __LOOMIND_PAGES__?: PageRegistry };
  w.__LOOMIND_PAGES__ = w.__LOOMIND_PAGES__ || {};
  return w.__LOOMIND_PAGES__;
};

const errors = (): Record<string, string> => {
  const w = window as unknown as { __LOOMIND_PAGE_ERRORS__?: Record<string, string> };
  w.__LOOMIND_PAGE_ERRORS__ = w.__LOOMIND_PAGE_ERRORS__ || {};
  return w.__LOOMIND_PAGE_ERRORS__;
};

const loaded = new Set<string>();

export async function loadPageComponent(id: string): Promise<PageComponent | null> {
  if (registry()[id]) return registry()[id];
  if (loaded.has(id)) {
    // Script tag already ran but registered nothing — surface the reason.
    const err = errors()[id];
    if (err) throw new Error(err);
    return null;
  }

  const check = await fetch(assetUrl(`custom-pages/${encodeURIComponent(id)}.js`), { method: 'HEAD' });
  if (check.status === 404) return null;
  if (!check.ok) throw new Error(`无法读取页面组件（${check.status}）`);

  loaded.add(id);

  await new Promise<void>((resolve, reject) => {
    const el = document.createElement("script");
    el.src = assetUrl(`custom-pages/${encodeURIComponent(id)}.js`);
    el.async = true;

    el.onload = () => resolve();
    el.onerror = () => {
      const msg = errors()[id] || `无法加载 /custom-pages/${id}.js`;
      reject(new Error(msg));
    };

    // A syntax error inside the user's script surfaces here, not in onerror.
    window.addEventListener(
      "error",
      (ev) => {
        if (ev.filename?.includes(`/custom-pages/${id}.js`)) {
          reject(new Error(`组件脚本报错: ${ev.message}`));
        }
      },
      { once: true, capture: true }
    );

    document.head.appendChild(el);
  });

  const comp = registry()[id];
  if (!comp) {
    throw new Error(
      errors()[id] ||
        `${id}.js 已加载但没有注册组件（需要 window.__LOOMIND_PAGES__["${id}"] = 组件）`
    );
  }
  return comp;
}
