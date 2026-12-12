import type { PanelEditor } from './usePanelEditor';
import { constrained, type EditorDocument } from './editor';
import { validateLayout } from './validation';
export default function ConfigurationFiles({ editor }: {
    editor: PanelEditor;
}) {
    const { exportConfig, input, catalog, commit, setNotice, setError } = editor;
    return <div className="mt-5 flex flex-wrap gap-2"><button className="btn" onClick={exportConfig}>导出配置</button><button className="btn" onClick={() => input.current?.click()}>导入配置</button><input ref={input} type="file" accept=".json,application/json" className="hidden" aria-label="导入面板配置" onChange={async (e) => { const file = e.target.files?.[0]; e.target.value = ''; if (!file)
        return; try {
        const next = JSON.parse(await file.text()) as EditorDocument;
        validateLayout(next.layout, constrained(next.components, catalog));
        commit(d => { d.components = next.components; d.bindings = next.bindings; d.layout = next.layout; });
        setNotice('配置已导入预览，保存后生效。');
    }
    catch (e) {
        setError((e as Error).message);
    } }}/></div>;
}
