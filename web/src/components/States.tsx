import { ReactNode } from "react";

export function Empty({ children }: { children: ReactNode }) {
  return (
    <div className="rounded-card border border-line bg-panel">
      <p className="p-8 text-center text-sm text-faint">{children}</p>
    </div>
  );
}

export function Loading({ what = "载入中" }: { what?: string }) {
  return <p className="p-8 text-center text-sm text-faint">{what}…</p>;
}

export function ErrorBox({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="rounded-card border border-bad/40 bg-bad/5">
      <div className="flex items-center justify-between gap-3 p-4">
        <p className="text-sm text-bad">{message}</p>
        {onRetry && (
          <button type="button" className="btn shrink-0 text-xs" onClick={onRetry}>
            重试
          </button>
        )}
      </div>
    </div>
  );
}

/**
 * Uniform loading / error / empty handling.
 *
 * Pages pass the hook result straight in and never repeat the three branches.
 */
export function Async<T>({
  state,
  children,
  empty,
  isEmpty,
}: {
  state: { data: T | null; error: string; loading: boolean };
  children: (data: T) => ReactNode;
  empty?: ReactNode;
  isEmpty?: (data: T) => boolean;
}) {
  if (state.error && state.data === null) return <ErrorBox message={state.error} />;
  if (state.loading && state.data === null) return <Loading />;
  if (state.data === null) return <Loading />;
  if (isEmpty?.(state.data)) return <>{empty ?? <Empty>还没有内容。</Empty>}</>;
  return <>{state.error&&<p role="status" className="mb-3 text-xs text-dim">后台更新暂不可用，正在显示上次内容。</p>}{children(state.data)}</>;
}
