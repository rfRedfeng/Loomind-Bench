import { useEffect, useRef, useState } from 'react';
import Layout from '../components/Layout';
import Dashboard from './Dashboard';
import PanelToolbar from './PanelToolbar';
import { usePanelEditor } from './usePanelEditor';
import { useContainerBreakpoint } from './breakpoints';
import type { PagePayload } from './types';

export default function PageEditor({ page, refresh, stale, onExit }: { page: PagePayload; refresh: () => void; stale: boolean; onExit: () => void }) {
  const hostRef = useRef<HTMLDivElement>(null);
  const { bp: canvasBp } = useContainerBreakpoint(hostRef);
  const editor = usePanelEditor(page, refresh, canvasBp);
  const entered = useRef(false);
  const wasEditing = useRef(false);
  useEffect(() => {
    if (!entered.current) {
      entered.current = true;
      editor.begin();
    }
    if (editor.editing) wasEditing.current = true;
    else if (wasEditing.current) onExit();
  }, [editor.editing, onExit]);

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
