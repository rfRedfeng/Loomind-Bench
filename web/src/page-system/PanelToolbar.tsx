import type { PanelEditor } from './usePanelEditor';

export default function PanelToolbar({
  editor,
  refresh,
}: {
  editor: PanelEditor;
  refresh: () => void;
}) {
  const { editing, dirty, busy, cancel, save, begin } = editor;
  return (
    <div className="panel-toolbar">
      {editing ? (
        <>
          {dirty && <span className="text-xs text-dim">未保存</span>}
          <button type="button" className="btn" disabled={busy} onClick={cancel}>
            取消
          </button>
          <button type="button" className="btn-primary" disabled={busy} onClick={save}>
            {busy ? '保存中…' : '保存面板'}
          </button>
        </>
      ) : (
        <>
          <button type="button" className="btn" onClick={refresh}>
            刷新数据
          </button>
          <button type="button" className="btn-primary" onClick={begin}>
            编辑面板
          </button>
        </>
      )}
    </div>
  );
}
