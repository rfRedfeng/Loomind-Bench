import { lazy, Suspense, useCallback, useRef, useState } from 'react';
import Layout from '../components/Layout';
import { ErrorBox, Loading } from '../components/States';
import { useApi } from '../hooks/useApi';
import { useLiveRefresh } from '../hooks/useLiveRefresh';
import { isStatic, readPage } from './transport';
import { useContainerBreakpoint } from './breakpoints';
import ReadOnlyCanvas from './ReadOnlyCanvas';
import { normalizeRegions } from './regions';
import type { PagePayload } from './types';

const PageEditor = lazy(() => import('./PageEditor'));

function PageView({ page, refresh, stale, onEdit }: {
  page: PagePayload; refresh: () => void; stale: boolean; onEdit: () => void;
}) {
  const hostRef = useRef<HTMLDivElement>(null);
  const { bp } = useContainerBreakpoint(hostRef);
  const [headerSlot, setHeaderSlot] = useState<HTMLDivElement | null>(null);
  const hasStatistics = normalizeRegions(page.layout[bp]).some(r => r.mode === 'columns' && r.placement === 'header');
  return <Layout title={page.label} subtitle={page.definition?.purpose}
    actions={(isStatic || page.capabilities.saveLayout) ? <button type="button" className="btn" onClick={onEdit}>编辑面板</button> : undefined}
    statistics={hasStatistics ? <div ref={setHeaderSlot} /> : undefined}>
    <div ref={hostRef} className="page-host-body">
      {stale && <p role="status" className="mb-3 text-xs text-dim">后台更新暂不可用；当前内容已保留。</p>}
      <ReadOnlyCanvas page={page} bp={bp} headerSlot={headerSlot} refresh={refresh} />
    </div>
  </Layout>;
}

function PageBody({ page, refresh, stale }: { page: PagePayload; refresh: () => void; stale: boolean }) {
  const [editing, setEditing] = useState(false);
  const exit = useCallback(() => setEditing(false), []);
  if (editing) {
    return <Suspense fallback={<Layout title={page.label}><Loading /></Layout>}>
      <PageEditor page={page} refresh={refresh} stale={stale} onExit={exit} />
    </Suspense>;
  }
  return <PageView page={page} refresh={refresh} stale={stale} onEdit={() => setEditing(true)} />;
}

export default function PageHost({ id }: { id: string }) {
  const page = useApi(() => readPage(id), [id]);
  useLiveRefresh(page.reload, !isStatic);
  if (page.data?.definition) return <PageBody key={id} page={page.data} refresh={page.reload} stale={Boolean(page.error)} />;
  return <Layout title="页面">{page.error ? <ErrorBox message={page.error} onRetry={page.reload} /> : <Loading />}</Layout>;
}
