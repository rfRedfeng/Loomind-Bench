import { useEffect, useRef, useState } from 'react';
import Layout from '../components/Layout';
import { ErrorBox, Loading } from '../components/States';
import { useApi } from '../hooks/useApi';
import { useLiveRefresh } from '../hooks/useLiveRefresh';
import { isStatic, readPage } from './transport';
import Dashboard from './Dashboard';
import PanelToolbar from './PanelToolbar';
import { usePanelEditor } from './usePanelEditor';
import { useContainerBreakpoint } from './breakpoints';
import type { PagePayload } from './types';

function PageBody({ page, refresh, stale }: { page: PagePayload; refresh: () => void; stale: boolean }) {
  const hostRef = useRef<HTMLDivElement>(null);
  const { bp: canvasBp } = useContainerBreakpoint(hostRef);
  const editor = usePanelEditor(page, refresh, canvasBp);
  const [headerSlot, setHeaderSlot] = useState<HTMLDivElement | null>(null);
  const [libraryOpen, setLibraryOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);

  useEffect(() => {
    document.documentElement.classList.toggle('is-panel-editing', editor.editing);
    return () => document.documentElement.classList.remove('is-panel-editing');
  }, [editor.editing]);

  useEffect(() => {
    if (!editor.editing) {
      setLibraryOpen(false);
      setSettingsOpen(false);
    }
  }, [editor.editing]);

  const hasStatistics = editor.doc.layout[editor.activeBp].some(
    (region) => region.mode === 'columns' && region.placement === 'header',
  );

  return (
    <Layout
      title={page.label}
      subtitle={page.definition?.purpose}
      actions={<PanelToolbar editor={editor} refresh={refresh} />}
      statistics={
        hasStatistics ? (
          <div ref={setHeaderSlot} className={editor.editing && editor.bp === 'mobile' ? 'canvas-mobile' : undefined} />
        ) : undefined
      }
    >
      <div ref={hostRef} className="page-host-body">
        {stale && (
          <p role="status" className="mb-3 text-xs text-dim">
            后台更新暂不可用；当前内容与编辑草稿已保留。
          </p>
        )}
        <Dashboard
          editor={editor}
          refresh={refresh}
          headerSlot={headerSlot}
          libraryOpen={libraryOpen}
          setLibraryOpen={setLibraryOpen}
          settingsOpen={settingsOpen}
          setSettingsOpen={setSettingsOpen}
        />
      </div>
    </Layout>
  );
}

export default function PageHost({ id }: { id: string }) {
  const page = useApi(() => readPage(id), [id]);
  useLiveRefresh(page.reload, !isStatic);
  if (page.data?.definition) {
    return <PageBody key={id} page={page.data} refresh={page.reload} stale={Boolean(page.error)} />;
  }
  return (
    <Layout title="页面">
      {page.error ? <ErrorBox message={page.error} onRetry={page.reload} /> : <Loading />}
    </Layout>
  );
}
