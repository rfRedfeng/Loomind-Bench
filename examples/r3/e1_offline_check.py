#!/usr/bin/env python3
"""E1 offline human acceptance: desktop + mobile task checks, stats, overview edit, restart, Git failure."""
from __future__ import annotations
import argparse, json, re, secrets, shutil, sys, tempfile, time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from playwright.sync_api import expect, sync_playwright
ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path: sys.path.insert(0, str(ROOT))
from examples.r3.e1_support import (
    build_e1_workspace, free_port, write_site, start_server, stop_server, http_json, TZ,
)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--snapshot', default=str(ROOT / 'instance/e1-runs/session-b1/pages_snapshot'))
    ap.add_argument('--out', default=str(ROOT / 'instance/e1-runs/offline-result.json'))
    args = ap.parse_args()
    snapshot = Path(args.snapshot)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp_root = Path(tempfile.mkdtemp(prefix='e1off-'))
    server_root = tmp_root / 'workspace'
    env, meta = build_e1_workspace(server_root, agent_token=secrets.token_urlsafe(16))
    pages = env.root / 'pages'
    if pages.exists(): shutil.rmtree(pages)
    shutil.copytree(snapshot, pages)
    port = free_port()
    site = write_site(env, port)
    base = f'http://127.0.0.1:{port}'
    human = env.cfg.auth.user_token
    write_tok = env.cfg.auth.write_token
    proc = start_server(site, port, out.parent / 'offline-server.log')
    model_calls = 0
    checks = {}
    def api(method, path, body=None):
        return http_json(base, method, path, token=write_tok, body=body)
    def open_page(page, path, expected):
        page.goto(base + path)
        field = page.get_by_label('用户令牌', exact=True)
        for _ in range(50):
            if field.count():
                field.fill(human); field.press('Enter'); break
            page.wait_for_timeout(100)
        expect(page.locator('body')).to_contain_text(expected)
    def check_width(page, width):
        page.wait_for_timeout(150)
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), (page.url, width)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            errors = []
            try:
                ctx_d = browser.new_context(viewport={'width': 1280, 'height': 900})
                ctx_m = browser.new_context(viewport={'width': 390, 'height': 844})
                wb = ctx_d.new_page(); wb.set_default_timeout(12000); wb.on('pageerror', lambda e: errors.append(str(e)))
                daily = ctx_d.new_page(); daily.set_default_timeout(12000); daily.on('pageerror', lambda e: errors.append(str(e)))
                overview = ctx_d.new_page(); overview.set_default_timeout(12000); overview.on('pageerror', lambda e: errors.append(str(e)))
                wb.goto(base + '/dev-workbench')
                field = wb.get_by_label('用户令牌', exact=True)
                for _ in range(50):
                    if field.count(): field.fill(human); field.press('Enter'); break
                    wb.wait_for_timeout(100)
                expect(wb.locator('body')).to_contain_text('今日 AI Token 用量')
                expect(wb.locator('body')).to_contain_text(re.compile(r'1,?200\s*tokens'))
                expect(wb.locator('body')).to_contain_text(re.compile(r'7\s*commits'))
                expect(wb.locator('body')).to_contain_text('当前筛选 2 条 · 全部 3 条')
                table = wb.locator('table.p1-data-table')
                expect(table.locator('tbody tr')).to_have_count(5)
                table_text = table.locator('tbody').inner_text()
                assert '里程碑进展 #7' in table_text and '里程碑进展 #3' in table_text
                assert '里程碑进展 #2' not in table_text and '里程碑进展 #1' not in table_text
                check_width(wb, 1280)
                checks['initial_workbench'] = True
                # Overview initial state includes legacy usage and project-a git card.
                overview.goto(base + '/')
                expect(overview.locator('body')).to_contain_text('今日 Token')
                expect(overview.locator('body')).to_contain_text(re.compile(r'1,?200\s*tokens'))
                expect(overview.locator('body')).to_contain_text(re.compile(r'7\s*commits'))
                daily.goto(base + '/daily-work')
                expect(daily.locator('body')).to_contain_text('当前筛选 2 条 · 全部 3 条')
                expect(daily.locator('body')).to_contain_text('全部完成 1/3（33%）')
                wb.evaluate('window.__offlineNoReload = 1')
                daily.locator('.task-list-item', has_text='整理 R2a 能力契约').locator('input.task-checkbox').click()
                expect(daily.locator('body')).to_contain_text('当前筛选 1 条 · 全部 3 条')
                expect(daily.locator('body')).to_contain_text('全部完成 2/3（67%）')
                expect(wb.locator('body')).to_contain_text('当前筛选 1 条 · 全部 3 条')
                expect(wb.locator('body')).not_to_contain_text('整理 R2a 能力契约')
                expect(wb.locator('body')).to_contain_text('检查真实宿主工具清单')
                assert wb.evaluate('window.__offlineNoReload') == 1
                checks['desktop_task_check_live'] = True
                # Mobile login, view stats, view all tasks, uncheck/check to end with remaining 1.
                m_wb = ctx_m.new_page(); m_wb.set_default_timeout(12000); m_wb.on('pageerror', lambda e: errors.append(str(e)))
                m_wb.goto(base + '/dev-workbench')
                mf = m_wb.get_by_label('用户令牌', exact=True)
                for _ in range(50):
                    if mf.count(): mf.fill(human); mf.press('Enter'); break
                    m_wb.wait_for_timeout(100)
                expect(m_wb.locator('body')).to_contain_text(re.compile(r'1,?200\s*tokens'))
                expect(m_wb.locator('body')).to_contain_text(re.compile(r'7\s*commits'))
                expect(m_wb.locator('body')).to_contain_text('当前筛选 1 条 · 全部 3 条')
                expect(m_wb.locator('table.p1-data-table tbody tr')).to_have_count(5)
                check_width(m_wb, 390)
                m_wb.goto(base + '/daily-work')
                expect(m_wb.locator('body')).to_contain_text('当前筛选 1 条 · 全部 3 条')
                m_wb.get_by_role('button', name='显示全部').click()
                expect(m_wb.locator('body')).to_contain_text('共 3 条')
                m_wb.locator('.task-list-item', has_text='整理 R2a 能力契约').locator('input.task-checkbox').click()
                expect(m_wb.locator('body')).to_contain_text('全部完成 1/3（33%）')
                m_wb.locator('.task-list-item', has_text='检查真实宿主工具清单').locator('input.task-checkbox').click()
                expect(m_wb.locator('body')).to_contain_text('全部完成 2/3（67%）')
                check_width(m_wb, 390)
                expect(wb.locator('body')).to_contain_text('整理 R2a 能力契约')
                expect(wb.locator('body')).not_to_contain_text('检查真实宿主工具清单')
                checks['mobile_task_check_live'] = True
                # Modify overview as human via HTTP (no model calls) and verify both viewports.
                st, ov = api('GET', '/api/v1/builder/overview')
                assert st == 200, ov
                st, prev = api('POST', '/api/v1/builder/preview', {
                    'mode': 'overview', 'expected_revision': ov['revision'],
                    'operations': [{'action': 'add', 'target_app': 'dev-workbench', 'target_view': 'today-tokens',
                                    'heading': '人工添加的 Token 卡片', 'width': 'half'}],
                })
                assert st == 200 and prev.get('ok'), prev
                st, pub = api('POST', '/api/v1/builder/publish', {'plan_id': prev['plan_id'], 'request_id': 'e1-offline-overview-add'})
                assert st == 200 and pub.get('ok'), pub
                expect(overview.locator('body')).to_contain_text('人工添加的 Token 卡片')
                expect(overview.locator('body')).to_contain_text(re.compile(r'1,?200\s*tokens'))
                m_wb.goto(base + '/')
                expect(m_wb.locator('body')).to_contain_text('人工添加的 Token 卡片')
                check_width(m_wb, 390)
                checks['overview_human_edit'] = True
                # Restart server and read back state on both viewports.
                stop_server(proc); proc = None
                time.sleep(0.5)
                proc = start_server(site, port, out.parent / 'offline-server.log')
                for p in (wb, m_wb):
                    open_page(p, '/dev-workbench', '今日 AI Token 用量')
                    expect(p.locator('body')).to_contain_text(re.compile(r'1,?200\s*tokens'))
                    expect(p.locator('body')).to_contain_text(re.compile(r'7\s*commits'))
                    expect(p.locator('body')).to_contain_text('当前筛选 1 条 · 全部 3 条')
                    expect(p.locator('body')).to_contain_text('整理 R2a 能力契约')
                    expect(p.locator('table.p1-data-table tbody tr')).to_have_count(5)
                open_page(overview, '/', '人工添加的 Token 卡片')
                expect(overview.locator('body')).to_contain_text(re.compile(r'7\s*commits'))
                checks['restart_persistence'] = True
                # Git failure report: Git cards degrade, task operations remain functional.
                today = datetime.now(TZ).date()
                now_iso = datetime.now(TZ).isoformat(timespec='seconds')
                git_payload = {
                    'schema_version': '1.0', 'report_id': 'e1-offline-git-failure',
                    'collected_at': now_iso, 'data_at': now_iso, 'status': 'ok', 'error': '',
                    'payload': {'generated_at': now_iso, 'timezone': 'Asia/Shanghai', 'projects': {
                        'project-a': {'is_repo': True, 'branch': 'main', 'commits_today': {
                            'status': 'data_unavailable', 'reason': 'commit_log_failed', 'value': None,
                            'unit': 'commits', 'time_window': 'today', 'timezone': 'Asia/Shanghai',
                            'date': today.isoformat(), 'branch': 'main', 'commit_time': 'committer',
                            'reachable_scope': 'branch'}},
                    }},
                    'source_results': [{'source_id': 'git-tracker', 'status': 'ok', 'count': 1}],
                }
                st, git_res = http_json(base, 'POST', '/api/v1/ingest/git-tracker', token=write_tok, body=git_payload)
                assert st == 200 and git_res.get('ok'), git_res
                expect(wb.locator('body')).not_to_contain_text(re.compile(r'7\s*commits'))
                expect(wb.locator('body')).to_contain_text('暂无样本')
                expect(overview.locator('body')).not_to_contain_text(re.compile(r'7\s*commits'))
                expect(overview.locator('body')).to_contain_text('暂无样本')
                # Tasks still toggle under Git failure and return to remaining 1.
                daily.goto(base + '/daily-work')
                expect(daily.locator('body')).to_contain_text('当前筛选 1 条 · 全部 3 条')
                daily.locator('.task-list-item', has_text='整理 R2a 能力契约').locator('input.task-checkbox').click()
                expect(daily.locator('body')).to_contain_text('当前筛选 0 条 · 全部 3 条')
                daily.get_by_role('button', name='显示全部').click()
                daily.locator('.task-list-item', has_text='整理 R2a 能力契约').locator('input.task-checkbox').click()
                expect(daily.locator('body')).to_contain_text('全部完成 2/3（67%）')
                daily.goto(base + '/daily-work')
                expect(daily.locator('body')).to_contain_text('当前筛选 1 条 · 全部 3 条')
                checks['git_failure_task_available'] = True
                checks['page_errors'] = errors
                assert not errors, errors
                result = {'ok': True, 'checks': checks, 'model_calls': model_calls, 'snapshot': str(snapshot)}
                out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + chr(10), encoding='utf-8')
                print('OFFLINE_E2E_OK', json.dumps(checks, ensure_ascii=False))
            finally:
                browser.close()
    finally:
        stop_server(proc)
        shutil.rmtree(tmp_root, ignore_errors=True)

if __name__ == '__main__':
    main()
