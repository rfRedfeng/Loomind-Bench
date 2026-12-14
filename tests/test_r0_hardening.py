"""Security and reuse checks for the bounded R0 workspace paths."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from argparse import Namespace

import httpx
import jsonschema
import pytest

from loomind_bench.config import AgentCredential, AuthConfig, SiteConfig, load_config
from loomind_bench.core.db import LoomindDB
from loomind_bench.core.events import EventBus
from loomind_bench.core.identity import principal_for_role, principal_for_token
from loomind_bench.core.operations import OperationService
from loomind_bench.core.component_registry import ComponentRegistry, RegistryError
from loomind_bench.core.page_bindings import BindingError, resolve_path
from loomind_bench.core.page_catalog import page_catalog
from loomind_bench.core.page_components import update_component
from loomind_bench.core.page_editor import effective_components, revision
from loomind_bench.core.page_store import PageStore
from loomind_bench.core.page_txn import TxnError
from loomind_bench.core.resources import public_definition
from loomind_bench.seed import seed_from_json
from loomind_bench.web.auth import MCPAuthASGIApp
from loomind_bench.agent.mcp import auth_principal_var, create_mcp_server
from loomind_bench.web.server import create_app

ROOT = Path(__file__).resolve().parents[1]


def workspace(tmp_path):
    cfg = load_config(str(ROOT / 'examples/demo/site.json'))
    cfg.config_file = str(tmp_path / 'site.json')
    cfg.db_path = str(tmp_path / 'workspace.sqlite')
    cfg.auth = AuthConfig(enabled=True, user_token='r0-human', read_token='r0-reader', write_token='r0-writer',
                          collector_tokens={'probe': 'r0-collector'}, agents={
        'alpha': AgentCredential(token='r0-alpha', role='write', resources=['actions', 'decisions']),
        'beta': AgentCredential(token='r0-beta', role='write', resources=['actions']),
    })
    db = LoomindDB(cfg.db_path, cfg, event_bus=EventBus())
    seed_from_json(ROOT / 'examples/demo/seed.json', db)
    return cfg, db, PageStore(db, tmp_path / 'pages')


def test_collector_payload_cannot_create_or_replace_business_ideas(tmp_path):
    cfg, db, _ = workspace(tmp_path)
    old = db.list_ideas()
    victim = old[0]['slug']
    payload = {'kind': 'ideas', 'items': [
        {'slug': victim, 'title': 'Forged replacement', 'body': 'replace source'},
        {'slug': 'injected-idea', 'title': 'Unauthorized idea', 'stage': 'opaque collector value'},
    ]}
    app = create_app(cfg, db)

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as c:
            response = await c.post('/api/v1/ingest/probe', headers={'Authorization': 'Bearer r0-collector'},
                                    json={'report_id': 'collector-probe', 'payload': payload})
            assert response.status_code == 200, response.text
    asyncio.run(exercise())
    assert db.list_ideas() == old
    assert db.get_plugin_data('probe')['payload'] == payload


def test_independent_http_credentials_have_scopes_identity_and_revocation(tmp_path):
    cfg, db, _ = workspace(tmp_path)
    app = create_app(cfg, db)

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as c:
            alpha = {'Authorization': 'Bearer r0-alpha', 'X-Loomind-Actor': 'human:workspace'}
            beta = {'Authorization': 'Bearer r0-beta'}
            context = await c.get('/api/v1/context?mode=full', headers=alpha)
            assert context.status_code == 200
            assert set(context.json()['resources']) == {'actions', 'decisions'}
            assert (await c.get('/api/v1/data/ideas', headers=alpha)).status_code == 403
            for path in ('/api/v1/status', '/api/v1/stream', '/api/v1/pages', '/api/v1/usage'):
                assert (await c.get(path, headers=alpha)).status_code == 403, path
            body = {'operation': 'create', 'request_id': 'same-logical-id', 'data': {'title': 'Scoped task'}}
            a = await c.post('/api/v1/data/actions/operations', headers=alpha, json=body)
            b = await c.post('/api/v1/data/actions/operations', headers=beta, json=body)
            assert a.status_code == b.status_code == 200
            assert a.json()['id'] != b.json()['id']
            update = {'operation': 'update', 'id': a.json()['id'], 'expected_revision': a.json()['revision'],
                      'request_id': 'concurrent-update', 'data': {'title': 'Updated'}}
            assert (await c.post('/api/v1/data/actions/operations', headers=alpha, json=update)).status_code == 200
            assert (await c.post('/api/v1/data/actions/operations', headers=beta, json=update)).status_code == 409
            cfg.auth.agents.pop('alpha')
            assert (await c.get('/api/v1/context', headers=alpha)).status_code == 401
    asyncio.run(exercise())
    with db._connect() as conn:
        principals = {row[0] for row in conn.execute('SELECT principal_id FROM operation_receipts')}
    assert {'agent:alpha', 'agent:beta'} <= principals
    assert 'human:workspace' not in principals


def test_mcp_uses_same_scoped_principal_and_blocks_legacy_global_tools(tmp_path):
    cfg, db, _ = workspace(tmp_path)
    seen = []
    async def accepted(scope, receive, send):
        seen.append(auth_principal_var.get())
        await send({'type': 'http.response.start', 'status': 204, 'headers': []})
        await send({'type': 'http.response.body'})

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=MCPAuthASGIApp(accepted, cfg)),
                                     base_url='http://testserver') as client:
            assert (await client.post('/mcp', headers={'Authorization': 'Bearer r0-alpha'})).status_code == 204
        assert seen[0].principal_id == 'agent:alpha'
        assert seen[0].resource_grants == frozenset({'actions', 'decisions'})
        assert auth_principal_var.get() is None
        mcp = create_mcp_server(db, cfg)
        token = auth_principal_var.set(seen[0])
        try:
            with pytest.raises(Exception) as rejected:
                await mcp.call_tool('loomind_status', {})
            cause = rejected.value
            while cause.__cause__ is not None:
                cause = cause.__cause__
            assert isinstance(cause, PermissionError)
        finally:
            auth_principal_var.reset(token)
    asyncio.run(exercise())


def test_agent_confirmation_text_cannot_resolve_decision(tmp_path):
    cfg, db, pages = workspace(tmp_path)
    service = OperationService(db, pages)
    local = principal_for_role('write', 'open')
    created = service.execute('decisions', {'operation': 'create', 'request_id': 'decision-create', 'data': {
        'project_slug': 'atlas-core', 'question': 'Which direction?', 'options': ['A', 'B'],
    }}, local)
    assert created['ok']
    agent = principal_for_token('r0-alpha', cfg)
    request = {'operation': 'resolve', 'id': created['id'], 'expected_revision': created['revision'],
               'request_id': 'decision-resolve', 'data': {'resolution': 'A', 'confirmation': 'User said yes'}}
    refused = service.execute('decisions', request, agent)
    assert refused['reason'] == 'human_confirmation_required'
    definition = next(x for x in service.definitions(agent)['resources'] if x['id'] == 'decisions')
    assert 'resolve' not in definition['availableOperations']
    resolved = service.execute('decisions', request, principal_for_role('write', 'cookie'))
    assert resolved['ok']
    reopened = service.execute('decisions', {'operation': 'reopen', 'id': created['id'],
        'expected_revision': resolved['revision'], 'request_id': 'agent-reopen'}, agent)
    assert reopened['reason'] == 'human_confirmation_required'


def page_workspace(tmp_path):
    cfg, db, pages = workspace(tmp_path)
    folder = pages.pages_dir / 'probe'
    folder.mkdir(parents=True)
    (folder / 'page.json').write_text(json.dumps({'id': 'probe', 'route': '/probe', 'label': 'Probe',
        'schema': {'type': 'object'}, 'components': [{'id': 'total', 'type': 'Metric', 'props': {'label': 'Total'}}]}))
    (folder / 'data.json').write_text('{"count": 1}')
    (folder / 'layout.json').write_text(json.dumps({'revision': '0', 'desktop': [{'id': 'total', 'x': 0, 'y': 0, 'w': 3, 'h': 2}], 'mobile': [{'id': 'total', 'x': 0, 'y': 0, 'w': 12, 'h': 2}]}))
    return cfg, db, pages


def test_component_update_requires_caller_revision_and_rejects_stale(tmp_path):
    _, _, pages = page_workspace(tmp_path)
    with pytest.raises(TxnError, match='revision'):
        update_component(pages.pages_dir, 'probe', 'total', props={'label': 'No version'})
    before = revision(pages.pages_dir, 'probe')
    update_component(pages.pages_dir, 'probe', 'total', props={'label': 'First'}, expected_revision=before)
    with pytest.raises(TxnError) as conflict:
        update_component(pages.pages_dir, 'probe', 'total', props={'label': 'Stale'}, expected_revision=before)
    assert conflict.value.reason == 'conflict'
    assert pages.get_def('probe')['components'][0]['props']['label'] == 'First'


def test_unknown_props_invalid_types_and_standard_id_collisions_are_rejected(tmp_path):
    registry = ComponentRegistry()
    for props in ({'unregistered': True}, {'count': 'yes'}, {'format': 'invalid'}):
        with pytest.raises(ValueError, match='props'):
            effective_components([{'id': 'probe', 'type': 'Metric', 'props': props}], registry)
    folder = tmp_path / 'components/Metric'
    folder.mkdir(parents=True)
    (folder / 'component.json').write_text('{"id":"Metric"}')
    with pytest.raises(RegistryError):
        ComponentRegistry(components_dir=folder.parent).listing()


def test_page_data_notifies_after_direct_write_and_not_after_conflict(tmp_path):
    cfg, db, pages = page_workspace(tmp_path)
    app = create_app(cfg, db)
    assert app.state.event_bus is db.event_bus
    queue = db.event_bus.subscribe()
    pages.write_data('probe', {'count': 2}, revision=0)
    message = json.loads(queue.get_nowait())
    assert message['type'] == 'page_data'
    assert message['data']['page_id'] == 'probe'
    with pytest.raises(Exception):
        pages.write_data('probe', {'count': 3}, revision=0)
    assert queue.empty()
    db.event_bus.unsubscribe(queue)


def test_catalog_does_not_read_page_bodies_or_fail_on_corrupt_data(tmp_path, monkeypatch):
    _, _, pages = page_workspace(tmp_path)
    (pages.pages_dir / 'probe/data.json').write_text('{broken')
    def forbidden(*args, **kwargs):
        raise AssertionError('Catalog must not read business bodies')
    monkeypatch.setattr(pages, 'read_data', forbidden)
    catalog = page_catalog(pages)
    assert any(row['id'] == 'probe' for row in catalog['records'])
    assert any(row['id'] == 'projects' for row in catalog['records'])


@pytest.mark.parametrize(('pointer', 'expected'), [('/', {'b': 1}), ('//b', 1), ('/a~1b/~0key', 2), ('/items/0', 3), ('/items/01', None)])
def test_pointer_keeps_empty_and_escaped_keys(pointer, expected):
    assert resolve_path({'': {'b': 1}, 'a/b': {'~key': 2}, 'items': [3]}, pointer) == expected


def test_project_discovery_schema_describes_actual_records(tmp_path):
    _, db, _ = workspace(tmp_path)
    schema = public_definition('projects')['recordSchema']
    for row in db.list_projects():
        jsonschema.validate(row, schema)
        jsonschema.validate(db.get_project(row['slug']), schema)


def test_source_export_has_required_package_files_and_excludes_private_artifacts(tmp_path, monkeypatch):
    from loomind_bench import cli
    source = tmp_path / 'source'
    package = source / 'loomind_bench'
    package.mkdir(parents=True)
    (package / '__init__.py').write_text('__version__ = "test"')
    (package / 'workspace.sqlite').write_text('private database')
    (package / '.env.local').write_text('private credential')
    outside = tmp_path / 'outside-private'
    outside.write_text('private outside data')
    (package / 'private-link').symlink_to(outside)
    for name in ('README.md', 'LICENSE', 'pyproject.toml'):
        (source / name).write_text(name)
    monkeypatch.setattr(cli, '_repo_root', lambda: source)
    out = tmp_path / 'export'
    assert cli.cmd_export_oss(Namespace(out=str(out), force=False)) == 0
    for name in ('README.md', 'LICENSE', 'pyproject.toml', 'loomind_bench/__init__.py'):
        assert (out / name).is_file()
    assert not (out / 'loomind_bench/workspace.sqlite').exists()
    assert not (out / 'loomind_bench/.env.local').exists()
    assert not (out / 'loomind_bench/private-link').exists()
    assert cli.cmd_export_oss(Namespace(out=str(source), force=True)) == 1
    assert (source / 'README.md').exists()


def test_original_idea_expression_is_not_subject_to_engineering_prose_rules(tmp_path):
    _, db, pages = workspace(tmp_path)
    body = '他说先保留原话。我负责自己的想法，等他反馈后再补充例子。'
    result = OperationService(db, pages).execute('ideas', {
        'operation': 'create', 'request_id': 'original-expression',
        'data': {'title': '我负责整理的想法', 'body': body},
    }, principal_for_role('write', 'open'))
    assert result['ok'], result
    assert result['data']['body'] == body


def test_installed_init_reuses_packaged_demo_without_repository(tmp_path, monkeypatch):
    import shutil
    import sysconfig
    from loomind_bench import cli
    shared = tmp_path / 'environment/share/loomind-bench/demo'
    shared.parent.mkdir(parents=True)
    shutil.copytree(ROOT / 'examples/demo', shared)
    monkeypatch.setattr(cli, '_repo_root', lambda: tmp_path / 'missing-source-tree')
    monkeypatch.setattr(sysconfig, 'get_path', lambda name: str(tmp_path / 'environment'))
    instance = tmp_path / 'instance'
    assert cli.cmd_init(Namespace(out=str(instance), force=False, demo=True)) == 0
    cfg = load_config(str(instance / 'site.json'))
    db = LoomindDB(cfg.resolved_db_path(), cfg)
    assert db.health_check()
    assert db.list_projects()


def test_static_export_reuses_props_contract_before_creating_output(tmp_path):
    from loomind_bench.page_system.workspace import static_build
    _, _, pages = page_workspace(tmp_path)
    path = pages.pages_dir / 'probe/page.json'
    definition = json.loads(path.read_text())
    definition['components'][0]['props'] = {'unregistered': True}
    path.write_text(json.dumps(definition))
    output = tmp_path / 'static-output'
    with pytest.raises(ValueError, match='props'):
        static_build(tmp_path, output, ['probe'])
    assert not output.exists()


def test_spa_and_api_emit_content_security_policy(tmp_path):
    cfg, db, _ = workspace(tmp_path)
    app = create_app(cfg, db)

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url='http://testserver') as client:
            spa = await client.get('/')
            assert spa.status_code == 200
            csp = spa.headers.get('content-security-policy', '')
            assert "default-src 'self'" in csp
            assert "object-src 'none'" in csp
            assert "frame-ancestors 'none'" in csp
            script_src = next((part.strip() for part in csp.split(';') if part.strip().startswith('script-src')), '')
            assert "script-src 'self'" in script_src
            assert "'unsafe-inline'" not in script_src
            assert "'sha256-" in script_src

            api = await client.get('/api/v1/data', headers={'Authorization': 'Bearer r0-reader'})
            assert api.status_code == 200
            assert "default-src 'self'" in api.headers.get('content-security-policy', '')

    asyncio.run(exercise())


def test_scoped_report_drives_standard_usage_page_and_llms_txt(tmp_path):
    from plugins.collector_sdk import build_report

    cfg, db, _ = workspace(tmp_path)
    cfg.modules['usage'] = True
    plugin = cfg.usage_plugin_id
    cfg.auth.collector_tokens[plugin] = 'r0-usage-collector'
    app = create_app(cfg, db)
    write = {'Authorization': f'Bearer {cfg.auth.write_token}'}
    read = {'Authorization': f'Bearer {cfg.auth.read_token}'}
    collector = {'Authorization': f'Bearer {cfg.auth.collector_tokens[plugin]}'}
    marker = 'SDK integration marker'

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://localhost') as client:
            register = f'/api/v1/plugins/{plugin}/register'
            ingest = f'/api/v1/ingest/{plugin}'
            registration = {'name': marker, 'sources': [{'id': 'sdk-source', 'name': marker}]}
            assert (await client.post(register, headers=collector, json=registration)).status_code == 401
            assert (await client.post(register, headers=write, json=registration)).status_code == 200
            snapshot = build_report({
                'totals': {'tokens': 345000, 'cost': 0.35},
                'sources': [{'key': 'sdk-source', 'name': marker, 'tokens': 345000, 'cost': 0.35}],
            })
            snapshot['source_results'] = [{'source_id': 'sdk-source', 'status': 'ok', 'count': 1}]
            assert (await client.post('/api/v1/ingest/other', headers=collector, json=snapshot)).status_code == 403
            assert (await client.post(ingest, headers=collector, json=snapshot)).json()['duplicate'] is False
            assert (await client.post(ingest, headers=collector, json=snapshot)).json()['duplicate'] is True

            page = '/api/v1/pages/usage'
            result = (await client.get(page, headers=read)).json()
            assert result['bindings']['sources']['data'] == '/sources'
            assert result['capabilities']['writeData'] is False
            assert result['data']['totals']['tokens'] == 345000
            assert result['data']['snapshot']['health'] == 'ok'
            assert (await client.get(page, headers=collector)).status_code == 401
            assert (await client.get(page)).status_code == 401

            failure = build_report({}, 'failed', 'demo test failure')
            assert (await client.post(ingest, headers=collector, json=failure)).status_code == 200
            after = (await client.get(page, headers=read)).json()['data']
            assert after['totals']['tokens'] == 345000
            assert after['snapshot']['health'] == 'failed'
            assert after['tiles'][0]['value'] == '采集失败'
            machine = (await client.get('/llms.txt?resource=usage', headers=read)).text
            assert '345000' in machine and 'failed' in machine

    asyncio.run(exercise())
