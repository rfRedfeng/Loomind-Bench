"""Exercise the actual editor API and shared constraints, including failure recovery."""
import asyncio
import copy
import json
from pathlib import Path

import httpx
import pytest

from loomind_bench.config import SiteConfig
from loomind_bench.core.db import LoomindDB
from loomind_bench.core import page_txn
from loomind_bench.web.server import create_app


@pytest.fixture
def panel(tmp_path):
    folder = tmp_path / 'pages' / 'panel'
    folder.mkdir(parents=True)
    component = {'id':'count','type':'Metric'}
    page = {'id':'panel','label':'面板','schema':{'type':'object'},'components':[component]}
    layout = {'revision':'0','desktop':[{'id':'count','x':0,'y':0,'w':3,'h':2}], 'mobile':[{'id':'count','x':0,'y':0,'w':12,'h':2}]}
    for name, value in [('page',page),('binding',{'count':{'data':'/count'}}),('data',{'count':24,'completed':8,'text':'hello','items':[]}),('layout',layout)]:
        (folder / f'{name}.json').write_text(json.dumps(value))
    cfg = SiteConfig(db_path=str(tmp_path/'test.db'), config_file=str(tmp_path/'site.json'))
    db = LoomindDB(tmp_path/'test.db',cfg)
    return tmp_path, create_app(cfg,db)


def run(panel, operation):
    async def main():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=panel[1]),base_url='http://test') as client:
            await operation(client)
    asyncio.run(main())


def edit_body(page):
    return dict(components=page['definition']['components'],bindings=page['bindings'],layout=page['layout'],revision=page['config_revision'])


def test_editor_atomic_roundtrip_conflict_and_clearing(panel):
    async def operation(client):
        page = (await client.get('/api/v1/pages/panel')).json()
        body = edit_body(page)
        body['components'].append({'id':'other','type':'Metric','props':{'label':'完成'}})
        body['bindings']['other'] = {'data':'/completed'}
        for bp in ['desktop','mobile']:
            body['layout'][bp][0]['items'].append({'id':'other','x':0,'y':2,'w':12 if bp=='mobile' else 3,'h':2})
        result=await client.put('/api/v1/pages/panel/edit',json=body)
        assert result.status_code==200,result.text
        assert (await client.put('/api/v1/pages/panel/edit',json=body)).status_code==409
        latest=(await client.get('/api/v1/pages/panel')).json()
        assert latest['data']==page['data']
        assert latest['bindings']['other']=={'data':'/completed'}
        assert latest['config_revision']==result.json()['config_revision']
        clean=edit_body(latest);clean['components']=[];clean['bindings']={};clean['layout']['desktop']=[];clean['layout']['mobile']=[]
        assert (await client.put('/api/v1/pages/panel/edit',json=clean)).status_code==200
        saved=(await client.get('/api/v1/pages/panel')).json()
        assert saved['definition']['components']==[] and saved['bindings']=={}
        assert saved['data']==page['data']
    run(panel,operation)


@pytest.mark.parametrize('invalid',['minimum','maximum','missing','duplicate','column-width','pointer','type','bypass'])
def test_invalid_edit_does_not_change_any_file(panel,invalid):
    async def operation(client):
        page=(await client.get('/api/v1/pages/panel')).json();body=edit_body(page)
        before={name:(panel[0]/'pages/panel'/name).read_bytes() for name in page_txn.FILES}
        box=body['layout']['desktop'][0]['items'][0]
        if invalid=='minimum':box['h']=1
        if invalid=='maximum':box['h']=100
        if invalid=='missing':body['layout']['desktop']=[]
        if invalid=='duplicate':body['layout']['desktop'][0]['items'].append(copy.deepcopy(box))
        if invalid=='column-width':body['layout']['desktop']=[{'id':'columns','mode':'columns','columns':[{'width':1,'items':[{'id':'count','h':2}]},{'width':11,'items':[]}]}]
        if invalid=='pointer':body['bindings']['count']['data']='/wrong~2path'
        if invalid=='type':body['bindings']['count']['data']='/items'
        if invalid=='bypass':body['components'][0]['minSize']=[1,1];box['h']=1
        result=await client.put('/api/v1/pages/panel/edit',json=body)
        assert result.status_code==422,result.text
        assert before=={name:(panel[0]/'pages/panel'/name).read_bytes() for name in page_txn.FILES}
    run(panel,operation)


def test_unbounded_flow_and_multiple_inputs(panel):
    async def operation(client):
        page=(await client.get('/api/v1/pages/panel')).json();body=edit_body(page)
        body['components']=[{'id':'count','type':'Progress'},{'id':'text','type':'Markdown'}]
        body['bindings']={'count':{'completed':'/completed','total':'/count'},'text':{'data':'/text'}}
        for bp in ['desktop','mobile']:
            body['layout'][bp]=[{'id':'flow','mode':'columns','columns':[{'width':12,'items':[{'id':'count','h':2},{'id':'text','h':'auto'}]}]}]
        result=await client.put('/api/v1/pages/panel/edit',json=body)
        assert result.status_code==200,result.text
        latest=(await client.get('/api/v1/pages/panel')).json()
        assert latest['bindings']['count']=={'completed':'/completed','total':'/count'}
        assert latest['layout']['desktop'][0]['columns'][0]['items'][1]['h']=='auto'
    run(panel,operation)


def test_failed_file_commit_restores_all_three(panel,monkeypatch):
    folder=panel[0]/'pages/panel'
    before={name:(folder/name).read_bytes() for name in page_txn.FILES}
    original=page_txn._atomic_write
    def fail(path,text):
        if path.name=='binding.json':raise OSError('simulated write failure')
        return original(path,text)
    monkeypatch.setattr(page_txn,'_atomic_write',fail)
    with pytest.raises(page_txn.TxnError,match='已回滚'):
        page_txn.mutate(panel[0]/'pages','panel',lambda state:{**state,'page.json':{**state['page.json'],'components':[]}})
    assert before=={name:(folder/name).read_bytes() for name in page_txn.FILES}


def test_builtin_layout_only_edit_does_not_fork_page_or_binding(panel):
    async def operation(client):
        page = (await client.get('/api/v1/pages/projects')).json()
        body = edit_body(page)
        body['layout']['desktop'][0]['columns'][0]['items'].reverse()
        res = await client.put('/api/v1/pages/projects/edit', json=body)
        assert res.status_code == 200, res.text
        folder = panel[0] / 'pages' / 'projects'
        assert (folder / 'layout.json').exists()
        assert not (folder / 'page.json').exists()
        assert not (folder / 'binding.json').exists()
        # Subsequent read reflects saved order and keeps data/bindings intact
        latest = (await client.get('/api/v1/pages/projects')).json()
        assert [it['id'] for it in latest['layout']['desktop'][0]['columns'][0]['items']] == ['all', 'main']
        assert latest['bindings'] == page['bindings']
    run(panel, operation)


def test_mobile_widths_columns_w_align_and_auto_maxh(panel):
    async def operation(client):
        page = (await client.get('/api/v1/pages/panel')).json()
        body = edit_body(page)
        # Allow compact Metric (minSize 2x2) side-by-side 6+6 on mobile, plus auto maxH=20 > fixed maxSize[1]=16
        body['components'] = [
            {'id': 'count', 'type': 'Metric'},
            {'id': 'other', 'type': 'Metric', 'props': {'label': '完成'}},
            {'id': 'text', 'type': 'Markdown', 'maxSize': [12, 16]},
            {'id': 'heat', 'type': 'Heatmap'},
        ]
        body['bindings'] = {
            'count': {'data': '/count'},
            'other': {'data': '/completed'},
            'text': {'data': '/text'},
        }
        body['layout']['desktop'] = [
            {
                'id': 'col',
                'mode': 'columns',
                'columns': [
                    {'width': 8, 'items': [
                        {'id': 'count', 'h': 2, 'w': 4, 'align': 'center'},
                        {'id': 'text', 'h': 'auto', 'maxH': 20},
                    ]},
                    {'width': 4, 'items': [{'id': 'other', 'h': 2}]},
                ],
            },
            {'id': 'g', 'mode': 'grid', 'items': [{'id': 'heat', 'x': 0, 'y': 0, 'w': 12, 'h': 4}]},
        ]
        body['layout']['mobile'] = [
            {
                'id': 'col',
                'mode': 'columns',
                'columns': [
                    {'width': 6, 'items': [{'id': 'count', 'h': 2}]},
                    {'width': 6, 'items': [{'id': 'other', 'h': 2}]},
                ],
            },
            {
                'id': 'rest',
                'mode': 'columns',
                'columns': [
                    {'width': 12, 'items': [
                        {'id': 'text', 'h': 'auto', 'maxH': 20},
                        {'id': 'heat', 'h': 4},
                    ]},
                ],
            },
        ]
        ok = await client.put('/api/v1/pages/panel/edit', json=body)
        assert ok.status_code == 200, ok.text

        # Reject illegal narrow width on mobile: Heatmap (minSize 6) at w=6 in grid
        bad_heat = copy.deepcopy(body)
        bad_heat['revision'] = ok.json()['config_revision']
        bad_heat['layout']['mobile'] = [
            {'id': 'col', 'mode': 'columns', 'columns': [{'width': 12, 'items': [
                {'id': 'count', 'h': 2}, {'id': 'other', 'h': 2}, {'id': 'text', 'h': 'auto'},
            ]}]},
            {'id': 'g', 'mode': 'grid', 'items': [{'id': 'heat', 'x': 0, 'y': 0, 'w': 6, 'h': 4}]},
        ]
        assert (await client.put('/api/v1/pages/panel/edit', json=bad_heat)).status_code == 422

        # Reject Metric at w=2 on mobile grid (< mobile_min_width(2) == 6)
        bad_metric = copy.deepcopy(body)
        bad_metric['revision'] = ok.json()['config_revision']
        bad_metric['layout']['mobile'] = [
            {'id': 'col', 'mode': 'columns', 'columns': [{'width': 12, 'items': [
                {'id': 'other', 'h': 2}, {'id': 'text', 'h': 'auto'}, {'id': 'heat', 'h': 4},
            ]}]},
            {'id': 'g', 'mode': 'grid', 'items': [{'id': 'count', 'x': 0, 'y': 0, 'w': 2, 'h': 2}]},
        ]
        assert (await client.put('/api/v1/pages/panel/edit', json=bad_metric)).status_code == 422
    run(panel, operation)
