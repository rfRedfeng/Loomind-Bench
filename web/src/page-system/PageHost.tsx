import { lazy, Suspense, useCallback, useRef, useState, type ReactNode } from 'react';
import ProjectGallery from '../r8/ProjectGallery';
import PanelBindings from '../r6/PanelBindings';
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

function PageView({ page, refresh, stale, onEdit, extra }: {
  page: PagePayload; refresh: () => void; stale: boolean; onEdit: () => void; extra?: ReactNode;
}) {
  const hostRef = useRef<HTMLDivElement>(null);
  const { bp } = useContainerBreakpoint(hostRef);
  const [headerSlot, setHeaderSlot] = useState<HTMLDivElement | null>(null);
  const gallery = !isStatic && page.id === 'projects' && page.project_gallery &&
    page.bindings?.main?.data === '/main' && page.bindings?.all?.data === '/others';
  const hasStatistics = normalizeRegions(page.layout[bp]).some(r => r.mode === 'columns' && r.placement === 'header');
  return <Layout title={page.label} subtitle={gallery ? undefined : page.definition?.purpose}
    actions={(isStatic || page.capabilities.saveLayout) ? <button type="button" className="btn" onClick={onEdit}>编辑面板</button> : undefined}
    statistics={hasStatistics ? <div ref={setHeaderSlot} /> : undefined}>
    {extra}
    <div ref={hostRef} className="page-host-body">
      {stale && <p role="status" className="mb-3 text-xs text-dim">后台更新暂不可用；当前内容已保留。</p>}
      <PanelBindings key={page.id} id={page.id}>
        {gallery ? <ProjectGallery data={page.data} refresh={refresh} /> :
          <ReadOnlyCanvas page={page} bp={bp} headerSlot={headerSlot} refresh={refresh} />}
      </PanelBindings>
    </div>
  </Layout>;
}

function PageBody({ page, refresh, stale, extra }: { page: PagePayload; refresh: () => void; stale: boolean; extra?: ReactNode }) {
  const [editing, setEditing] = useState(false);
  const exit = useCallback(() => setEditing(false), []);
  if (editing) {
    return <Suspense fallback={<Layout title={page.label}><Loading /></Layout>}>
      <PageEditor page={page} refresh={refresh} stale={stale} onExit={exit} />
    </Suspense>;
  }
  return <PageView page={page} refresh={refresh} stale={stale} onEdit={() => setEditing(true)} extra={extra} />;
}

export default function PageHost({ id, extra }: { id: string; extra?: ReactNode }) {
  const page = useApi(() => readPage(id), [id]);
  useLiveRefresh(page.reload, !isStatic);
  if (page.data?.definition) return <PageBody key={id} page={page.data} refresh={page.reload} stale={Boolean(page.error)} extra={extra} />;
  return <Layout title="页面">{page.error ? <ErrorBox message={page.error} onRetry={page.reload} /> : <Loading />}</Layout>;
}
