"""Cross-page regression tests against synthetic data only."""
from pathlib import Path

from fastapi.testclient import TestClient

from docs.acceptance.r8.fixture import seed
from loomind_bench.core.operations import OperationService
from loomind_bench.web.server import create_app


def test_project_gallery_and_fallback(tmp_path, monkeypatch):
    cfg, db, _, _, owner = seed(tmp_path)
    ops = OperationService(db)
    ops.execute('projects', dict(operation="update", slug="p00", expected_revision=1, request_id="gallery-1",
                                 data={"cover": {"type": "template", "template": "piano"}}), owner)
    with TestClient(create_app(config=cfg, db=db)) as client:
        def page():
            response = client.get('/api/v1/pages/projects')
            assert 'no-store' in response.headers['cache-control']
            return response.json()

        result = page()
        assert result['project_gallery'], result.get('layout_source')
        data = result['data']
        assert len(data['main']) == 1
        assert len(data['others']) == 19
        assert data['main'][0]['unscheduled_count'] == 23
        assert data['main'][0]['cover']['template'] == 'piano'
        assert sum(p['unscheduled_count'] for p in data['others']) == 11
        for part in ('IDEAS', 'CALENDAR', 'PROJECTS', 'COVERS'):
            monkeypatch.setenv('R8_DISABLE_'+part, '1')
        assert not page()['project_gallery']
        assert not page()['data']['main'][0].get('cover')
        assert {p['id'] for p in client.get('/api/v1/pages').json()['pages'] if p.get('legacy_view')} == {'ideas','calendar'}
        ops.execute('projects', dict(operation='update', slug='p00', expected_revision=2, request_id='legacy-1',
                                     data={'name':'旧客户端修改'}), owner)
        for part in ('IDEAS', 'CALENDAR', 'PROJECTS', 'COVERS'):
            monkeypatch.delenv('R8_DISABLE_'+part)
        main = page()['data']['main'][0]
        assert main['name'] == '旧客户端修改' and main['cover'] == data['main'][0]['cover']
        folder = Path(cfg.config_file).parent / 'pages' / 'projects'
        folder.mkdir(parents=True, exist_ok=True)
        (folder/'binding.json').write_text('{"main":{"data":"/main"},"all":{"data":"/others"}}')
        assert not page()['project_gallery']
