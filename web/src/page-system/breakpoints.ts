import { useEffect, useState, type RefObject } from 'react';
import type { Breakpoint } from './editor';

// Viewport & canvas width thresholds (keep aligned with workspace.css).
export const DESKTOP_VIEWPORT_MIN_WIDTH = 768;
export const DESKTOP_CANVAS_MIN_WIDTH = 720;
export const MOBILE_PREVIEW_WIDTH = 390;
export const MOBILE_PREVIEW_ALT_WIDTH = 420;
export const DESKTOP_PREVIEW_WIDTH = 1120;
export const desktopQuery = `(min-width: ${DESKTOP_VIEWPORT_MIN_WIDTH}px)`;

export function breakpointForWidth(width: number): Breakpoint {
  return width >= DESKTOP_CANVAS_MIN_WIDTH ? 'desktop' : 'mobile';
}

export function viewportBreakpoint(): Breakpoint {
  return window.matchMedia(desktopQuery).matches ? 'desktop' : 'mobile';
}

export function useContainerBreakpoint(ref: RefObject<HTMLElement | null>): {
  bp: Breakpoint;
  width: number;
} {
  const [state, setState] = useState<{ bp: Breakpoint; width: number }>(() => ({
    bp: typeof window === 'undefined' ? 'desktop' : viewportBreakpoint(),
    width: typeof window === 'undefined' ? DESKTOP_PREVIEW_WIDTH : Math.min(DESKTOP_PREVIEW_WIDTH, Math.max(320, window.innerWidth - 48)),
  }));

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => {
      const w = el.clientWidth;
      if (w > 0) {
        const nextBp = breakpointForWidth(w);
        setState((prev) => (prev.bp === nextBp && Math.abs(prev.width - w) < 1 ? prev : { bp: nextBp, width: w }));
      }
    };
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    measure();
    return () => observer.disconnect();
  }, [ref]);

  return state;
}

export function useCoarsePointer(): boolean {
  const [coarse, setCoarse] = useState(() =>
    typeof window !== 'undefined' ? window.matchMedia('(pointer: coarse)').matches : false,
  );
  useEffect(() => {
    const mq = window.matchMedia('(pointer: coarse)');
    const onChange = () => setCoarse(mq.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);
  return coarse;
}

export function useCompactViewport(): boolean {
  const [compact, setCompact] = useState(() =>
    typeof window !== 'undefined'
      ? window.matchMedia('(max-width: 767.98px), (max-height: 499.98px)').matches
      : false,
  );
  useEffect(() => {
    const mq = window.matchMedia('(max-width: 767.98px), (max-height: 499.98px)');
    const onChange = () => setCompact(mq.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);
  return compact;
}
