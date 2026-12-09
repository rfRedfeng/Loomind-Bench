"""The dashboard contract: definitions, bindings, CAS and independent layouts."""
import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import httpx
import pytest
from loomind_bench.config import SiteConfig
from loomind_bench.core.db import LoomindDB
from loomind_bench.core import page_files, regions
from loomind_bench.core.layout import LayoutError, check_layout
from loomind_bench.core.page_store import PageStore, PageError
from loomind_bench.core.page_runtime import business_data, definitions, BUILTIN_DIR
from loomind_bench.i18n import LocaleContext
from loomind_bench.page_system.workspace import static_build, inspect_page, pointer
from loomind_bench.web.server import create_app


@pytest.fixture
def workspace(tmp_path):
    folder=tmp_path/'pages'/'fitness';folder.mkdir(parents=True)
    definition=dict(id='fitness',label='健身',route='/fitness',purpose='训练记录',schema=dict(type='object',required=['count','sessions'],properties=dict(count=dict(type='integer',minimum=0),sessions=dict(type='array'))),components=[dict(id='count',type='Metric',bind='/count',minSize=[2,2],maxSize=[12,8]),dict(id='sessions',type='DataTable',bind='/sessions')])
    layout=dict(revision='0',desktop=[dict(id='count',x=0,y=0,w=3,h=2),dict(id='sessions',x=3,y=0,w=9,h=4)],mobile=[dict(id='count',x=0,y=0,w=12,h=2),dict(id='sessions',x=0,y=2,w=12,h=4)])
    for name,value in [('page',definition),('data',dict(count=2,sessions=[])),('layout',layout)]:
        (folder/(name+'.json')).write_text(json.dumps(value),encoding='utf-8')
    cfg=SiteConfig(db_path=str(tmp_path/'test.db'),config_file=str(tmp_path/'site.json'))
    cfg.modules['usage']=True
    db=LoomindDB(tmp_path/'test.db',cfg)
    return tmp_path, cfg, db, PageStore(db,tmp_path/'pages'),layout


def test_definition_discovery_and_static_fallback(workspace):
    root,cfg,db,store,layout=workspace
    assert 'fitness' in {p['id'] for p in definitions(root/'pages')}
    assert store.read_data('fitness')['data']['count']==2
    assert store.read_data('fitness')['revision']==0
    assert store.read_layout('overview')['revision']==0
    for rec in page_files.scan_pages(BUILTIN_DIR):
        data=store.read_data(rec['id'])['data']
        layout=store.read_layout(rec['id'])['layout']
        inspect_page(rec,data,layout,root/'components')


def test_builtin_view_data_uses_the_requested_locale(workspace):
    root,cfg,db,store,layout=workspace
    locale=LocaleContext('en-US',cfg.display_time_zone)
    assert store.read_data('overview',locale=locale)['data']==business_data('overview',db,cfg,locale)


def test_schema_and_revision_are_mandatory(workspace):
    root,cfg,db,store,layout=workspace
    with pytest.raises(PageError,match='revision'):
        store.write_data('fitness',dict(count=3,sessions=[]))
    with pytest.raises(PageError) as error:
        store.write_data('fitness',dict(count=-1,sessions=[]),0)
    assert error.value.reason=='schema_violation'
    assert store.write_data('fitness',dict(count=3,sessions=[]),0)['revision']==1
    with pytest.raises(PageError) as error:
        store.write_data('fitness',dict(count=4,sessions=[]),0)
    assert error.value.reason=='conflict'
    with pytest.raises(ValueError,match='PageStore'):
        db.set_kv('page:fitness',{})


def test_data_write_keeps_layout_and_concurrent_data_has_one_winner(workspace):
    root,cfg,db,store,layout=workspace
    path=root/'pages'/'fitness'/'layout.json';before=path.read_bytes()
    def write(n):
        try:
            return store.write_data('fitness',dict(count=n,sessions=[]),0)['revision']
        except PageError as error:
            return error.reason
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(write,[3,4]))
    assert sorted(map(str,results))==['1','conflict']
    assert path.read_bytes()==before


def test_layout_lock_revision_and_separate_breakpoints(workspace):
    root,cfg,db,store,layout=workspace
    before_data=store.read_data('fitness')
    desktop=json.loads(json.dumps(layout));desktop['desktop'][0]['h']=3
    mobile=json.loads(json.dumps(layout));mobile['mobile'][1]['h']=6
    def save(value):
        try:
            return store.write_layout('fitness',value,0)['revision']
        except PageError as error:
            return error.reason
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(save,[desktop,mobile]))
    assert sorted(map(str,results))==['1','conflict']
    assert store.read_data('fitness')==before_data
    current=store.read_layout('fitness')
    assert current['revision']==1
    current['layout']['desktop'][0]['h']=2
    store.write_layout('fitness',current['layout'],1)
    assert store.read_layout('fitness')['layout']['mobile']==current['layout']['mobile']


@pytest.mark.parametrize('mutation', ['overlap','fraction','unknown','bounds','bad-hidden'])
def test_invalid_layouts_do_not_replace_saved_layout(workspace,mutation):
    root,cfg,db,store,layout=workspace
    path=root/'pages'/'fitness'/'layout.json';before=path.read_bytes()
    if mutation=='overlap':layout['desktop'][1]['x']=0
    if mutation=='fraction':layout['desktop'][0]['x']=.5
    if mutation=='unknown':layout['desktop'][0]['id']='unknown'
    if mutation=='bounds':layout['desktop'][1]['w']=12
    if mutation=='bad-hidden':layout['desktop'][0]['hidden']='true'
    with pytest.raises(LayoutError):store.write_layout('fitness',layout,0)
    assert path.read_bytes()==before


def test_layout_cannot_drop_components_silently(workspace):
    root,cfg,db,store,layout=workspace
    layout['desktop']=[]
    with pytest.raises(LayoutError,match='缺少组件'):
        store.write_layout('fitness',layout,0)
    assert store.read_layout('fitness')['revision']==0


def test_hidden_components_preserve_coordinates_and_allow_visible_space(workspace):
    root,cfg,db,store,layout=workspace
    layout['desktop'][0]['hidden']=True
    layout['desktop'][1]['x']=0
    store.write_layout('fitness',layout,0)
    saved=store.read_layout('fitness')['layout']
    assert regions.all_boxes(saved['desktop'])[0]==dict(id='count',x=0,y=0,w=3,h=2,hidden=True)
    regions.all_boxes(saved['desktop'])[0].pop('hidden')
    with pytest.raises(LayoutError,match='overlaps'):
        store.write_layout('fitness',saved,1)


def test_layout_subset_requires_explicit_hidden_or_instance_removal(workspace):
    root,cfg,db,store,layout=workspace
    layout['desktop'].pop()
    with pytest.raises(LayoutError,match='缺少组件'):
        store.write_layout('fitness',layout,0)


def test_calendar_minimum_height_applies_on_mobile(workspace):
    root,cfg,db,store,layout=workspace
    definition=store.get_def('calendar')
    assert all(component['minSize']==[4,6] for component in definition['components'])
    layout=store.read_layout('calendar')['layout']
    regions.all_boxes(layout['mobile'])[0]['h']=5
    with pytest.raises(LayoutError) as error:
        store.write_layout('calendar',layout,0)
    assert any(problem['rule']=='below-min-size' for problem in error.value.errors)


def test_pointer_escaping_and_missing_data():
    assert pointer({'a/b':{'~key':[9]}},'/a~1b/~0key/0')==9
    assert pointer(5,'')==5
    with pytest.raises(KeyError):pointer({},'/missing')
    with pytest.raises(ValueError):pointer({},'/bad~2')


def test_static_build_does_not_need_database_and_has_no_credentials(workspace):
    root,cfg,db,store,layout=workspace
    out=root/'export'
    (root/'site.json').write_text('{"auth":{"write_token":"do-not-export"}}')
    result=static_build(root,out,['fitness'])
    assert result[0]['id']=='fitness'
    assert 'data-loomind-mode="static"' in (out/'index.html').read_text()
    assert '"./assets/' in (out/'index.html').read_text()
    assert not (out/'site.json').exists()
    assert not list(out.rglob('*.db'))
    assert json.loads((out/'workspace/fitness.json').read_text())['data']['count']==2
    with pytest.raises(ValueError,match='exists'):static_build(root,out)


def test_http_registry_data_layout_and_validation(workspace):
    root,cfg,db,store,layout=workspace
    app=create_app(cfg,db)
    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://test') as client:
            pages=(await client.get('/api/v1/pages')).json()['pages']
            assert pages[0]['id']=='overview'
            assert len({p['route'] for p in pages})==len(pages)
            assert 'fitness' in {p['id'] for p in pages}
            payload=(await client.get('/api/v1/pages/fitness')).json()
            assert payload['definition']['components'][0]['bind']=='/count'
            assert payload['data']['count']==2
            assert (await client.put('/api/v1/pages/fitness/data',json=dict(data=dict(count=3,sessions=[])))).status_code==422
            assert (await client.put('/api/v1/pages/fitness/data',json=dict(data=dict(count=3,sessions=[]),revision=0))).status_code==200
            assert (await client.put('/api/v1/pages/fitness/data',json=dict(data=dict(count=4,sessions=[]),revision=0))).status_code==409
            assert (await client.put('/api/v1/pages/fitness/layout',json=dict(layout=layout,revision=0))).status_code==200
            assert (await client.put('/api/v1/pages/fitness/layout',json=dict(layout=layout,revision=0))).status_code==409
            assert (await client.put('/api/v1/pages/overview/data',json=dict(data={},revision=0))).status_code==403
    asyncio.run(run())


def test_component_type_error_keeps_previous_artifact(tmp_path):
    from loomind_bench.cli import main
    folder=tmp_path/'components'/'Broken';folder.mkdir(parents=True)
    (tmp_path/'site.json').write_text('{}')
    (folder/'component.json').write_text(json.dumps(dict(id='Broken',dataSchema={'type':'array'})))
    (folder/'index.tsx').write_text("import React from 'react'; const value: number = 'wrong'; export default function Broken(){ return <div>{value}</div>; }")
    (folder/'index.js').write_text('previous-working-artifact')
    assert main(['component','build','Broken','--config',str(tmp_path/'site.json')]) != 0
    assert (folder/'index.js').read_text()=='previous-working-artifact'


def test_theme_file_validation(tmp_path):
    from loomind_bench.page_system.theme import read_theme
    assert read_theme(tmp_path/'missing.json')['colors']=={}
    path=tmp_path/'theme.json'
    path.write_text('{"version":1,"colors":{"accent":"#336699"}}')
    assert read_theme(path)['colors']['accent']=='#336699'
    path.write_text('{"version":1,"colors":{"accent":"red"}}')
    with pytest.raises(ValueError):read_theme(path)


def test_usage_adapter_handles_collector_day_objects(workspace):
    root,cfg,db,store,layout=workspace
    from loomind_bench.core.page_runtime import business_data
    class Source:
        def get_plugin_data(self, plugin_id):
            return {'payload': {'days': {'2026-12-02':{'total':400},'2026-12-01':{'total':100}},'sources':[{'key':'agent','input':300,'output':200}],'totals':{'tokens':500}}}
    data=business_data('usage',Source(),cfg)
    assert data['trend']==[{'label':'2026-12-01','value':100},{'label':'2026-12-02','value':400}]
    assert data['totals']['input']==300


def test_derive_mobile_regions_when_missing(workspace):
    root,cfg,db,store,layout=workspace
    folder = root / 'pages' / 'derived'
    folder.mkdir(parents=True)
    page = {'id':'derived','label':'派生','schema':{'type':'object'},'components':[
        {'id':'a','type':'Metric'}, {'id':'b','type':'Markdown'}, {'id':'c','type':'Metric'}
    ]}
    raw_layout = {
        'revision': '1',
        'desktop': [
            {'id':'top','mode':'grid','items':[{'id':'a','x':0,'y':0,'w':4,'h':2}]},
            {'id':'cols','mode':'columns','columns':[
                {'width':8,'items':[{'id':'b','h':'auto'}]},
                {'width':4,'items':[{'id':'c','h':2}]},
            ]},
        ],
    }
    (folder / 'page.json').write_text(json.dumps(page), encoding='utf-8')
    (folder / 'layout.json').write_text(json.dumps(raw_layout), encoding='utf-8')
    got = store.read_layout('derived')['layout']
    assert got['mobile'] == [
        {'id':'top','mode':'grid','items':[{'id':'a','x':0,'y':0,'w':12,'h':2}]},
        {'id':'cols','mode':'columns','columns':[{'width':12,'items':[{'id':'b','h':'auto'},{'id':'c','h':2}]}]},
    ]
