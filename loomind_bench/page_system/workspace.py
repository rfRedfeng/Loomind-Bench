"""File-only checks and static packaging; never initializes SQLite implicitly."""
from __future__ import annotations
import json
import re
import shutil
from pathlib import Path
import jsonschema
from loomind_bench.core import page_files
from loomind_bench.core.layout import auto_place, stack_layout, validate_or_raise
from loomind_bench.core.component_registry import ComponentRegistry
from loomind_bench.core import regions as region_layout
from loomind_bench.core.page_runtime import BUILTIN_DIR, public_definition

STANDARD = {'Metric','DataTable','BarChart','Timeline','Progress','StatusList','Markdown','Card','ProjectFocus','ProjectList','ProjectGroups','Decisions','IdeaBrowser','CalendarMonth'}


def pointer(data, path):
    if path == '':
        return data
    if not path.startswith('/') or re.search(r'~(?![01])', path):
        raise ValueError('invalid JSON Pointer: '+path)
    for segment in path[1:].split('/'):
        key = segment.replace('~1','/').replace('~0','~')
        data = data[int(key)] if isinstance(data,list) and re.fullmatch(r'0|[1-9][0-9]*',key) else data[key]
    return data


def inspect_page(rec, data, layout, components_dir):
    jsonschema.Draft202012Validator.check_schema(rec['schema'])
    jsonschema.validate(data, rec['schema'])

    # 布局可能是区域结构，也可能还是旧的平数组。两种都要能校验。
    for bp in ('desktop', 'mobile'):
        regions = region_layout.normalize({bp: layout.get(bp)})[bp]
        problems = region_layout.check_regions(rec['components'], regions, bp)
        if problems:
            raise ValueError('%s 布局不合法：%s' % (bp, region_layout.format_problems(problems)))

    # 组件 schema 从注册表拿，不再写死一张类型表——那张表一旦漏了某个类型，
    # 绑定的数据就会被拿去和错误的 schema 比对。
    registry = ComponentRegistry(components_dir=components_dir)
    declare = registry.declared_inputs()
    bindings = rec.get('bindings') or {}

    for instance in rec['components']:
        cid = instance.get('id')
        ctype = instance.get('type')
        entry = registry.get(ctype)
        if entry is None:
            raise ValueError('组件类型没有注册：%s' % ctype)
        if entry.get('source') == 'custom':
            folder = components_dir / ctype
            if not (folder / 'index.js').exists():
                raise ValueError('自定义组件 %s 缺少编译产物 index.js' % ctype)

        for input_name, path in (bindings.get(cid) or {}).items():
            try:
                bound = pointer(data, path)
            except (KeyError, IndexError, ValueError):
                raise ValueError('%s.%s 指向的路径不存在：%s' % (cid, input_name, path))
            schema = declare.get(ctype, {}).get(input_name)
            if schema:
                jsonschema.validate(bound, schema)


def static_build(workspace, out, selected=None, snapshots=None):
    workspace=Path(workspace);out=Path(out)
    # Refuse overwrite so a failed validation cannot destroy a working export.
    if out.exists():
        raise ValueError('output already exists; choose a new directory')
    records=page_files.scan_pages(workspace/'pages')
    if snapshots:
        records+=page_files.scan_pages(BUILTIN_DIR)
    if selected:
        records=[r for r in records if r['id'] in selected]
        missing=set(selected)-{r['id'] for r in records}
        if missing:
            raise ValueError('page not found: '+', '.join(sorted(missing)))
    elif snapshots:
        raise ValueError('dynamic snapshots require explicit --pages selection')
    records=[r for r in records if r['components'] and not r['hidden']]
    if not records:
        raise ValueError('no JSON dashboard pages selected')
    from loomind_bench.page_system.theme import read_theme
    read_theme(workspace/'theme.json')
    payloads=[]
    for rec in records:
        directory=Path(rec['path']).parent
        layout_path=workspace/'pages'/rec['id']/'layout.json'
        if not layout_path.exists():
            layout_path=directory/'layout.json'
        layout=json.loads(layout_path.read_text(encoding='utf-8')) if layout_path.exists() else dict(revision='0',desktop=auto_place(rec['components']),mobile=stack_layout(rec['components']))
        if snapshots and rec['id'] in snapshots:
            data=snapshots[rec['id']]
        else:
            data=json.loads((directory/'data.json').read_text(encoding='utf-8'))
        inspect_page(rec,data,layout,workspace/'components')
        definition=public_definition(rec)
        payloads.append(dict(id=rec['id'],label=definition['label'],route=rec['route'],definition=definition,data=data,revision=0,layout=layout,layout_revision=0,capabilities=dict(writeData=False,saveLayout=False)))
    webdist=Path(__file__).resolve().parent.parent/'webdist'
    if not (webdist/'index.html').exists():
        raise ValueError('frontend build missing; run cd web && npm run build')
    out.mkdir(parents=True)
    shutil.copytree(webdist/'assets',out/'assets')
    html=(webdist/'index.html').read_text(encoding='utf-8')
    html=html.replace('<html', '<html data-loomind-mode="static"',1).replace('"/assets/','"./assets/')
    (out/'index.html').write_text(html,encoding='utf-8')
    registry=ComponentRegistry(components_dir=workspace/'components')
    target=out/'workspace';target.mkdir()
    entries=[]
    for p in payloads:
        (target/(p['id']+'.json')).write_text(json.dumps(p,ensure_ascii=False),encoding='utf-8')
        entries.append(dict(id=p['id'],label=p['label'],route=p['route'],kind='dashboard'))
        # Preserve the source format alongside the runtime payload.
        source=target/'pages'/p['id'];source.mkdir(parents=True)
        for name,value in [('page',p['definition']),('data',p['data']),('layout',p['layout'])]:
            (source/(name+'.json')).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        for instance in p['definition']['components']:
            type=instance['type']
            # 标准组件已经打进主包里，只有自定义组件需要复制产物。
            # 判断依据是注册表，不是一张手写的名单——名单会漏掉新组件。
            entry=registry.get(type)
            if entry is None or entry.get('source')=='standard':
                continue
            folder=out/'custom-components'/type
            folder.mkdir(parents=True,exist_ok=True)
            for name in ['component.json','index.js']:
                src=workspace/'components'/type/name
                if src.exists():
                    shutil.copyfile(src,folder/name)
    (target/'pages.json').write_text(json.dumps(dict(pages=entries),ensure_ascii=False),encoding='utf-8')
    (target/'theme.json').write_text(json.dumps(read_theme(workspace/'theme.json')),encoding='utf-8')
    return entries
