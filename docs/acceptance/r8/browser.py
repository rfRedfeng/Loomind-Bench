"""Run after the web build with PYTHONPATH=. and an output directory argument."""
import base64
import io
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import httpx
import uvicorn
from PIL import Image
from playwright.sync_api import sync_playwright

from examples.r6.r6_workspace import TOKENS
from examples.r6.verify_browser import _pick_port, _wait_for_port, _login
from fixture import seed
from loomind_bench.core.operations import OperationService
from loomind_bench.core.r8_covers import TEMPLATES
from loomind_bench.web.server import create_app


def run(root, out):
    cfg, db, r5, _, owner = seed(root, auth=True)
    ops = OperationService(db)
    out.mkdir(exist_ok=True, parents=True)
    for i, template in enumerate(TEMPLATES):
        data = {'cover': {'type': 'template', 'template': template}}
        if i == 1:
            raw = io.BytesIO()
            Image.new('RGB', (800, 340), '#2d7a87').save(raw, 'PNG')
            evidence = r5.upload_evidence('p01', dict(mime='image/png', kind='actual', label='样机',
                version='v1.0', data_base64=base64.b64encode(raw.getvalue()).decode()), owner)
            data['cover'] = {'type':'evidence','evidence_id':evidence['id']}
        result = ops.execute('projects', dict(operation='update', slug=f'p{i:02}', expected_revision=1,
                                              data=data, request_id=f'art{i}'), owner)
        assert result['ok'], result
    app = create_app(config=cfg, db=db)
    port = _pick_port()
    base = f'http://127.0.0.1:{port}'
    server = uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=port,log_level='warning'))
    thread = Thread(target=server.run,daemon=True)
    thread.start()
    _wait_for_port(port)

    def mcp(actor, **args):
        proto = (app.state.mcp_info or {}).get('latest_protocol_version','2025-06-18')
        headers = {'Authorization':'Bearer '+TOKENS[actor], 'Accept':'application/json, text/event-stream',
                   'MCP-Protocol-Version':proto, 'Mcp-Method':'tools/call','Mcp-Name':'loomind_data'}
        meta = {'io.modelcontextprotocol/protocolVersion':proto,'io.modelcontextprotocol/clientCapabilities':{}}
        body = dict(jsonrpc='2.0',id=42,method='tools/call',params=dict(_meta=meta,name='loomind_data',
                                                                      arguments=dict(resource_id='ideas',id='i00',**args)))
        reply = httpx.post(base+'/mcp',headers=headers,json=body,trust_env=False,timeout=15)
        assert reply.status_code == 200, reply.status_code
        result = reply.json()['result']
        value = result.get('structuredContent') or json.loads(result['content'][0]['text'])
        value = value.get('result',value)
        assert value['ok'], value.get('message')
        return value

    mcp('agent_a',operation='update',expected_revision=1,request_id='browser-cover',
        data={'cover':{'type':'template','template':'book'}})
    errors, requests = [], []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        p = browser.new_page(viewport={'width':1440,'height':900})
        p.set_default_timeout(9000)
        p.on('pageerror', lambda e: errors.append(str(e)))
        p.on('request',lambda req:requests.append(req.url) if '/api/' in req.url else None)
        p.add_init_script("""window.cls=0;window.times=[];
            new PerformanceObserver(l=>l.getEntries().forEach(e=>{if(!e.hadRecentInput) cls+=e.value})).observe({type:'layout-shift',buffered:true});
            new PerformanceObserver(l=>l.getEntries().forEach(e=>{if(e.interactionId) times.push(e.duration)})).observe({type:'event',buffered:true,durationThreshold:16});""")
        _login(p,base,TOKENS['owner'],'/projects')

        def visit(path, selector):
            requests.clear()
            p.goto(base+path,wait_until='domcontentloaded')
            p.wait_for_selector(selector)
            p.wait_for_timeout(350)
            print(path,'API',len(requests),'CLS',round(p.evaluate('cls'),5))

        visit('/projects','.pg-main')
        assert not any('/api/v1/r5/projects/' in req for req in requests)
        for mode in ('light','dark'):
            p.evaluate("mode=>localStorage.setItem('loomind:appearance:mode', mode)",mode)
            p.reload(wait_until='domcontentloaded')
            p.wait_for_selector('.pg-main .r8-cover')
            for width in (1440,1024,736,390,320):
                p.set_viewport_size({'width':width,'height':900})
                p.wait_for_timeout(140)
                assert p.evaluate('document.documentElement.scrollWidth <= innerWidth'), (mode,width)
                p.screenshot(path=out/f'projects-{mode}-{width}.png',full_page=True)
        p.locator('.pg-tabs button').nth(2).press('Enter')
        p.wait_for_selector('.pg-main',state='detached')
        p.locator('.pg-tabs button').first.click()
        p.fill('.pg-search','不存在的项目')
        p.wait_for_selector('.r8-projects [role=status]')
        p.fill('.pg-search','')
        p.wait_for_selector('.pg-main')
        ids = []
        while True:
            ids.extend(p.locator('[data-project]').evaluate_all('els=>els.map(e=>e.dataset.project)'))
            nxt = p.locator('.pg-pager [aria-label=下一页]')
            if nxt.is_disabled():
                break
            before=p.url
            nxt.press('Enter')
            p.wait_for_function('url=>location.href!==url',arg=before)
            p.wait_for_timeout(100)
        assert len(ids)==len(set(ids))==20,ids
        print('projects',len(ids),'interaction max',p.evaluate('Math.max(0,...times)'))
        p.set_viewport_size({'width':1024,'height':900})
        visit('/projects?q=p01','button.r8-cover')
        p.click('button.r8-cover')
        p.click('dialog.r8-preview a')
        p.wait_for_selector('#evidence')
        assert 'evidence=' in p.url
        p.go_back()
        p.wait_for_selector('button.r8-cover')
        assert p.input_value('.pg-search') == 'p01'
        p.click('.pg-backlog')
        p.wait_for_selector('.cal-task')
        assert 'project=p01' in p.url
        p.go_back()
        p.wait_for_selector('.pg-backlog')
        assert p.input_value('.pg-search') == 'p01'

        visit('/ideas','.idea-feature .r8-cover')
        assert mcp('agent_b',operation='read',data={'view':'cover'})['data']['cover']['template']=='book'
        ids = []
        while True:
            ids.extend(p.locator('[id^=idea-card-]').evaluate_all('els=>els.map(e=>e.id)'))
            nxt = p.locator('.idea-pager [aria-label=下一页]')
            if nxt.is_disabled():
                break
            prev = p.locator('.idea-leaf').first.get_attribute('id')
            nxt.press('Enter')
            p.wait_for_function("old=>document.querySelector('.idea-leaf')?.id!==old",arg=prev)
            p.wait_for_selector('.idea-leaf')
        assert len(ids)==len(set(ids))==61,ids
        print('ideas',len(ids),'interaction max',p.evaluate('Math.max(0,...times)'))
        visit('/ideas?id=i00','a.idea-link[href="/projects/p00"]')
        p.click('a.idea-link[href="/projects/p00"]')
        p.click('.r5-project-toc a[href*="calendar"]')
        p.wait_for_selector('.cal-task')
        assert 'project=p00' in p.url
        p.locator('.cal-task a').first.click()
        p.wait_for_selector('#r6-task-detail')
        for selector in ('.cal-task','.r5-project-toc','.idea-link'):
            p.go_back()
            p.wait_for_selector(selector)
        assert 'id=i00' in p.url
        visit('/calendar','.cal-group')
        p.locator('.cal-group').first.press('Enter')
        p.wait_for_timeout(300)
        print('calendar interaction max',p.evaluate('Math.max(0,...times)'))
        with db._connect() as conn:
            conn.execute('UPDATE projects SET is_main=0')
        visit('/projects','.pg-item')
        p.wait_for_selector('.pg-main',state='detached')
        with db._connect() as conn:
            conn.execute("UPDATE projects SET is_main=1 WHERE slug in ('p01','p00')")
        visit('/projects','.pg-switch')
        p.select_option('.pg-switch select','p01')
        p.wait_for_selector('.pg-main[data-project=p01]')
        assert not errors, errors
        browser.close()
    server.should_exit = True
    thread.join(6)
    print('PASS')

if __name__ == '__main__':
    with TemporaryDirectory() as temp:
        run(Path(temp), Path(sys.argv[1]))
