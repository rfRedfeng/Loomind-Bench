#!/usr/bin/env python3
"""E1 real-host comparison with A0 scenarios: query, create, patch (3 rounds each)."""
from __future__ import annotations
import json, re, secrets, shutil, sys, tempfile, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path: sys.path.insert(0, str(ROOT))
from examples.r3.e1_support import (
    build_e1_workspace, free_port, write_site, start_server, stop_server,
    copy_agent_workspace, prepare_dsh_home, run_dsh_turn,
)
from loomind_bench.core.datasets import DatasetStore

OUT = ROOT / 'instance' / 'e1-runs' / 'compare'
ROUNDS = 3

SCENARIOS = {
    'query': '今天用了多少 AI Token？直接告诉我结果，不要创建页面。',
    'create': '在任务清单里直接新增一条待办，标题是「基线新增任务 E1」，不要新建页面。',
    'patch': '把每日工作应用里的未完成任务视图标题改成「待办事项（E1）」，其他内容不要动。',
}

def _pages(root: Path):
    pages = root / 'pages'
    if not pages.exists(): return []
    return sorted(p.name for p in pages.iterdir() if p.is_dir() and not p.name.startswith('.'))

def run_round(scenario: str, round_no: int):
    server_root = Path(tempfile.mkdtemp(prefix='e1cmp-srv-')) / 'workspace'
    agent_root = Path(tempfile.mkdtemp(prefix='e1cmp-agt-'))
    agent_token = secrets.token_urlsafe(20)
    env, _meta = build_e1_workspace(server_root, agent_token=agent_token)
    initial_pages = _pages(env.root)
    port = free_port()
    site = write_site(env, port)
    log_path = OUT / f'{scenario}-{round_no}.server.log'
    proc = start_server(site, port, log_path)
    try:
        ws = copy_agent_workspace(agent_root)
        dsh_home = agent_root / 'dsh-home'
        prepare_dsh_home(dsh_home, agent_workspace=ws, port=port, agent_token=agent_token)
        res = run_dsh_turn(
            dsh_home=dsh_home, agent_workspace=ws, prompt=SCENARIOS[scenario], timeout=150,
            events_path=OUT / f'{scenario}-{round_no}.jsonl',
            stderr_path=OUT / f'{scenario}-{round_no}.stderr.log',
        )
        events = res['events']
        calls = [e for e in events if e.get('type') == 'tool_call']
        results = {e['callId']: e for e in events if e.get('type') == 'tool_result'}
        mcp_calls = [c for c in calls if str(c.get('tool','')).startswith('mcp__loomindbench__')]
        mcp_bytes = 0
        for c in mcp_calls:
            r = results.get(c.get('callId'), {})
            val = r.get('result')
            text = val if isinstance(val, str) else json.dumps(val, ensure_ascii=False)
            mcp_bytes += len(text.encode('utf-8'))
        final = res['final_text']
        previews = sum(1 for c in mcp_calls if c.get('tool','').endswith('loomind_app') and c.get('input',{}).get('action') == 'preview')
        publishes = sum(1 for c in mcp_calls if c.get('tool','').endswith('loomind_app') and c.get('input',{}).get('action') == 'publish')
        final_pages = _pages(env.root)
        success = False
        detail = {}
        if scenario == 'query':
            success = bool(re.search(r'1[,，]?200', final)) and final_pages == initial_pages
            detail = {'pages_unchanged': final_pages == initial_pages}
        elif scenario == 'create':
            ds = DatasetStore(env.root / 'datasets')
            records = ds.read('daily_tasks')['data']['records']
            titles = [r.get('fields', {}).get('title') for r in records]
            success = '基线新增任务 E1' in titles and final_pages == initial_pages and len(records) == 4
            detail = {'record_count': len(records), 'titles': titles}
        elif scenario == 'patch':
            app_path = env.root / 'pages' / 'daily-work' / 'app.json'
            app = json.loads(app_path.read_text(encoding='utf-8')) if app_path.exists() else {}
            view = next((v for v in app.get('views', []) if v.get('id') == 'open-tasks'), {})
            task_view = next((v for v in app.get('views', []) if v.get('id') == 'open-tasks'), {})
            usage_view = next((v for v in app.get('views', []) if v.get('id') == 'today-tokens'), {})
            success = view.get('heading') == '待办事项（E1）' and usage_view.get('heading') == '今日 Token' and final_pages == initial_pages
            detail = {'heading': view.get('heading'), 'usage_heading': usage_view.get('heading')}
        row = {
            'scenario': scenario, 'round': round_no, 'success': success,
            'returncode': res['returncode'], 'timed_out': res['timed_out'], 'steps': res['steps'],
            'tool_calls_all': len(calls), 'mcp_calls': len(mcp_calls), 'result_bytes': mcp_bytes,
            'preview_calls': previews, 'publish_calls': publishes,
            'usage': res['usage'], 'elapsed_ms': res['elapsed_ms'],
            'final_text': final, 'detail': detail, 'manual_corrections': 0,
        }
        (OUT / f'{scenario}-{round_no}.json').write_text(json.dumps(row, ensure_ascii=False, indent=2), encoding='utf-8')
        print('ROUND', scenario, round_no, 'success=', success, 'mcp_calls=', len(mcp_calls), 'bytes=', mcp_bytes, 'usage=', res['usage'], 'elapsed=', res['elapsed_ms'], flush=True)
        return row
    finally:
        stop_server(proc)
        shutil.rmtree(server_root.parent, ignore_errors=True)
        shutil.rmtree(agent_root, ignore_errors=True)

def main():
    if OUT.exists(): shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    rows = []
    for scenario in SCENARIOS:
        for rnd in range(1, ROUNDS + 1):
            rows.append(run_round(scenario, rnd))
    (OUT / 'summary.json').write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
    print('COMPARE_DONE', flush=True)

if __name__ == '__main__':
    main()
