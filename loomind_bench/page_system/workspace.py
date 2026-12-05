"""File-only checks and static packaging; never initializes SQLite implicitly."""
from __future__ import annotations
import json
import re
import shutil
from pathlib import Path
import jsonschema
from loomind_bench.core import page_files
from loomind_bench.core.layout import auto_place, stack_layout, validate_or_raise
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
    validate_or_raise(rec['components'], layout)
    for instance in rec['components']:
        bound = pointer(data, instance.get('bind',''))
        if instance['type'] in STANDARD:
            type = instance['type']
            schema = {'Metric':{'type':['number','string','null']}, 'Markdown':{'type':'string'}, 'Progress':{'type':'number','minimum':0,'maximum':100},'ProjectFocus':{'type':['object','null']},'Card':{},'CalendarMonth':{'type':'object'}}.get(type,{'type':'array'})
        else:
            if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*',instance['type']):
                raise ValueError('invalid component type')
            folder = components_dir / instance['type']
            manifest = json.loads((folder/'component.json').read_text(encoding='utf-8'))
            if manifest['id'] != instance['type'] or not (folder/'index.js').exists():
                raise ValueError('component must have matching id and compiled index.js')
            schema = manifest['dataSchema']
        jsonschema.validate(bound,schema)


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
            if type not in STANDARD:
                folder=out/'custom-components'/type;folder.mkdir(parents=True,exist_ok=True)
                for name in ['component.json','index.js']:
                    shutil.copyfile(workspace/'components'/type/name,folder/name)
    (target/'pages.json').write_text(json.dumps(dict(pages=entries),ensure_ascii=False),encoding='utf-8')
    (target/'theme.json').write_text(json.dumps(read_theme(workspace/'theme.json')),encoding='utf-8')
    return entries
