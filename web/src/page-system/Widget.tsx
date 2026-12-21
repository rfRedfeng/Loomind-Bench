import { useEffect, useState } from 'react';
import type { ComponentInstance, ComponentProps, ComponentRegistration, PagePayload } from './types';
import { ErrorBox, Loading } from '../components/States';
import { loadComponent } from './components';
import { resolveBinding, validateData } from './validation';
import { standardSamples } from './standard/samples';
import { schemaAt } from './editor';
export default function Widget({ instance, page, bindings, auto, showSample, refresh, write }: {
    instance: ComponentInstance;
    page: PagePayload;
    bindings: Record<string, string>;
    auto: boolean;
    showSample: boolean;
    refresh: () => void;
    write?: ComponentProps['writeData'];
}) {
    const [entry, setEntry] = useState<ComponentRegistration>();
    const [error, setError] = useState('');
    useEffect(() => { let active = true; setEntry(undefined); setError(''); loadComponent(instance.type).then(c => { if (active)
        setEntry(c); }).catch(e => { if (active)
        setError(e.message); }); return () => { active = false; }; }, [instance.type]);
    if (error)
        return <ErrorBox message={error}/>;
    if (!entry)
        return <Loading what="加载组件"/>;
    const View = entry.render;
    const config = instance.props || {};
    if (
        (entry.inputs && Object.keys(entry.inputs).length === 0) ||
        (typeof config.source === 'string' && config.source.startsWith('dataset.')) ||
        (config.source === 'usage' && typeof config.projection === 'string' && Boolean(config.projection)) ||
        (typeof config.providerResource === 'string' && Boolean(config.providerResource)) ||
        (typeof config.resourceId === 'string' && Boolean(config.resourceId) && config.source !== 'usage')
    ) {
        return <View inputs={{}} data={undefined} config={config} autoHeight={auto} refresh={refresh} reload={refresh} writeData={write}/>;
    }
    const sample = standardSamples[instance.type];
    if (!Object.keys(bindings).length) {
        if (showSample && Object.prototype.hasOwnProperty.call(standardSamples, instance.type)) {
            const sampleConfig = instance.type === 'Metric' ? {label: '示例指标', ...config} : config;
            return <div className="widget-sample"><span className="widget-sample-label">示例 · 未绑定</span>
              <View inputs={{data: sample}} data={sample} config={sampleConfig} autoHeight={auto} refresh={refresh} reload={refresh}/>
            </div>;
        }
        return <p className="binding-state" data-state="unbound">待配置 · 尚未绑定数据。进入编辑模式选择数据字段。</p>;
    }
    const inputs: Record<string, unknown> = {};
    const schemas = entry.inputs || { data: entry.dataSchema };
    const groups = entry.inputAlternatives || [Object.keys(schemas)];
    if (!groups.some(group => group.every(name => name in bindings)))
        return <p className="binding-state" data-state="unbound">待配置 · 请补齐输入：{groups.map(g => g.join(' + ')).join('，或 ')}</p>;
    for (const [name, path] of Object.entries(bindings)) {
        try {
            inputs[name] = resolveBinding(page.data, path);
        }
        catch (e) {
            const declared = Boolean(schemaAt(page.definition!.schema, path));
            return <p role="status" className="binding-state" data-state={declared ? 'missing' : 'invalid-path'}>{declared ? '当前数据暂缺' : '绑定路径无效'}：{path} · {(e as Error).message}</p>;
        }
        try {
            validateData(schemas[name] || {}, inputs[name]);
        }
        catch (e) {
            return <p role="alert" className="binding-state text-bad" data-state="invalid">输入 {name} 类型错误：{(e as Error).message}</p>;
        }
    }
    if (inputs.data === null)
        return <p className="binding-state" data-state="empty">当前无数据（null）</p>;
    return <View inputs={inputs} data={inputs.data} config={config} autoHeight={auto} refresh={refresh} reload={refresh} writeData={write}/>;
}
