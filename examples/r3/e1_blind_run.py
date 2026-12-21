#!/usr/bin/env python3
import json, secrets, shutil, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path: sys.path.insert(0, str(ROOT))
from examples.r3.e1_support import (
    build_e1_workspace, free_port, write_site, start_server, stop_server,
    copy_agent_workspace, prepare_dsh_home, run_dsh_turn,
)

label = sys.argv[1] if len(sys.argv) > 1 else 'session-a'
out_dir = ROOT / 'instance' / 'e1-runs' / label
if out_dir.exists(): shutil.rmtree(out_dir)
out_dir.mkdir(parents=True)
server_root = Path(tempfile.mkdtemp(prefix='e1srv-')) / 'workspace'
agent_root = Path(tempfile.mkdtemp(prefix='e1agt-'))
agent_token = secrets.token_urlsafe(24)
env, meta = build_e1_workspace(server_root, agent_token=agent_token)
port = free_port()
site = write_site(env, port)
proc = start_server(site, port, out_dir / 'server.log')
print('SERVER_READY', port, flush=True)
try:
    ws = copy_agent_workspace(agent_root)
    dsh_home = agent_root / 'dsh-home'
    prepare_dsh_home(dsh_home, agent_workspace=ws, port=port, agent_token=agent_token)
    prompts = [
        '帮我做一个开发工作台，展示没做完的任务、今天的 Git 提交数、今天的 AI Token 用量和最近五条项目进展。把 Git 提交数放到总览。',
        '把用量移到最上面，只看项目甲的提交。总览也只看项目甲，原来的任务和进展别动。',
    ]
    sid = None
    for idx, prompt in enumerate(prompts, 1):
        print('TURN', idx, 'START', flush=True)
        res = run_dsh_turn(
            dsh_home=dsh_home, agent_workspace=ws, prompt=prompt, session_id=sid, timeout=420,
            events_path=out_dir / f'turn-{idx}.jsonl', stderr_path=out_dir / f'turn-{idx}.stderr.log',
        )
        sid = res.get('session_id') or sid
        (out_dir / f'turn-{idx}.json').write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding='utf-8')
        print('TURN', idx, 'DONE rc=', res['returncode'], 'timed_out=', res['timed_out'], 'steps=', res['steps'], 'usage=', res['usage'], 'elapsed_ms=', res['elapsed_ms'], flush=True)
        print('FINAL:', res['final_text'][:1800], flush=True)
        if res['returncode'] != 0 or res['timed_out']:
            print('STDERR:', res['stderr'][-1500:], flush=True)
    pages_dir = env.root / 'pages'
    if pages_dir.exists():
        shutil.copytree(pages_dir, out_dir / 'pages_snapshot')
    (out_dir / 'meta.json').write_text(json.dumps({'prompts': prompts, 'port': port, 'date': meta['date']}, ensure_ascii=False, indent=2), encoding='utf-8')
    print('PAGES:', sorted([p.name for p in pages_dir.iterdir() if p.is_dir() and not p.name.startswith('.')]) if pages_dir.exists() else [], flush=True)
    print('DONE', flush=True)
finally:
    stop_server(proc)
    shutil.rmtree(server_root.parent, ignore_errors=True)
    shutil.rmtree(agent_root, ignore_errors=True)
