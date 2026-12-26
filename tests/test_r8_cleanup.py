from examples.r6.r6_workspace import DUAL_DISPLAY_GRAPH, build_r6_workspace
from loomind_bench.core.identity import Principal
from loomind_bench.core.r8_schedule import project_unscheduled_counts

P = 'ink-frame'


def remove(svc, user, tid, status='open', rev=1):
    return svc.patch_workflow(P, 'adhoc', [{'op':'remove_task', 'id':tid, 'expected_status':status}],
                              user, expected_revision=rev, auto_approve=True)


def test_temporary_cleanup_tracks_live_rows_and_preserves_history(tmp_path):
    _, db, _, svc, owner = build_r6_workspace(tmp_path)
    for tid in ('TEMP1', 'TEMP2'):
        assert svc.claim_task(P, tid, owner, instance_id='tmp', read_only=True)['ok']
        assert svc.release_task(P, tid, owner, instance_id='tmp')['ok']
    agent = Principal('a', 'agent', frozenset({'read','write'}), frozenset({'*'}), 'bearer', 'Agent')
    assert remove(svc, agent, 'TEMP1')['status'] == 403
    assert remove(svc, owner, 'TEMP1', 'accepted')['status'] == 409
    assert remove(svc, owner, 'TEMP1')['ok']
    assert svc.task_detail_view(P, 'TEMP1', owner, workflow_id='adhoc')['status'] == 404
    assert remove(svc, owner, 'TEMP2')['status'] == 409
    assert svc.claim_task(P, 'TEMP3', owner, instance_id='tmp', read_only=True)['ok']
    assert remove(svc, owner, 'TEMP3', rev=2)['status'] == 409
    assert remove(svc, owner, 'TEMP2', rev=2)['ok']
    assert svc.release_task(P, 'TEMP3', owner, instance_id='tmp')['ok']
    assert remove(svc, owner, 'TEMP3', rev=3)['ok']
    view = svc.collaboration_view(owner, project_slug=P)
    assert all(w['workflow_id'] != 'adhoc' for w in view['workflows'])
    assert all(t['workflow_id'] != 'adhoc' for t in view['tasks'])
    assert all(w['workflow_id'] != 'adhoc' for w in svc.project_architecture(P, owner)['workflows'])
    assert all(i.get('workflow_id') != 'adhoc' for i in svc.directory(P, owner)['items'])
    assert svc.get_workflow(P,'adhoc',owner,revision=2)['graph']['tasks'][0]['id']=='TEMP2'
    with db._connect() as c:
        assert c.execute("SELECT count(*) FROM r6_runs WHERE workflow_id='adhoc'").fetchone()[0] == 3


def test_project_lock_is_one_notice_and_real_conflicts_are_live(tmp_path):
    _, db, _, svc, owner = build_r6_workspace(tmp_path)
    draft = svc.propose_workflow(P, 'dual-display', owner, expected_revision=0, graph=DUAL_DISPLAY_GRAPH)
    assert svc.approve_draft(draft['draft_id'], owner)['ok']
    assert db.claim(P, by='legacy', principal_id='agent:legacy')['ok']
    view = svc.collaboration_view(owner, project_slug=P)
    assert len(view['project_claims']) == 1 and not view['conflicts']
    assert svc.task_detail_view(P,'F01',owner)['preflight']['state']=='project_claimed'
    assert svc.claim_task(P,'F01',owner)['reason']=='project_claimed'
    assert db.release(P, by='legacy', force=True)['ok']
    assert svc.claim_task(P, 'F01', owner, instance_id='first')['ok']
    view = svc.collaboration_view(owner, project_slug=P)
    assert not view['project_claims'] and {c['task_id'] for c in view['conflicts']} == {'F04'}
    pf = svc.task_detail_view(P, 'F04',owner)['preflight']
    assert pf['held_workflow']=='dual-display' and pf['held_by_task']=='F01'
    assert svc.release_task(P, 'F01', owner, instance_id='first')['ok']
    assert not svc.collaboration_view(owner, project_slug=P)['conflicts']


def test_submitted_work_does_not_reenter_the_backlog(tmp_path):
    _, db, _, svc, owner = build_r6_workspace(tmp_path)
    for tid, status in [('J1','verified'),('J2','accepted'),('J3','submitted')]:
        assert svc.claim_task(P, tid, owner, instance_id='tmp', read_only=True)['ok']
        assert svc.release_task(P, tid, owner, instance_id='tmp')['ok']
        with db._connect() as c:
            c.execute('UPDATE r6_tasks SET status=? WHERE task_id=?',(status,tid))
    assert db.claim(P,by='legacy',principal_id='agent:legacy')['ok']
    schedule = svc.schedule_r6_view(owner)
    entries = [i for i in schedule['unscheduled'] if i['project_slug']==P]
    assert not any(i['workflow_id']=='adhoc' for i in entries)
    assert project_unscheduled_counts(db,[P]).get(P,0)==len(entries)
    assert svc.task_detail_view(P,'J1',owner)['preflight']['state']=='verified'


def test_old_submission_cannot_recreate_a_removed_task(tmp_path):
    _, _, _, svc, owner = build_r6_workspace(tmp_path)
    run = svc.claim_task(P, 'OLD', owner, instance_id='tmp', read_only=True)
    sub = svc.submit_task(P, 'OLD', owner, instance_id='tmp', run_id=run['run_id'],
                          lease_epoch=run['lease_epoch'], summary='已完成', mark_verified=True,
                          verification_evidence='首次通过', release_after=True)
    assert remove(svc, owner, 'OLD', 'verified')['ok']
    sid = sub['submission_id']
    assert svc.verify_submission(sid, owner, evidence='重试')['status'] == 404
    assert svc.accept_submission(sid, 'accepted', owner)['status'] == 404
    assert not svc.collaboration_view(owner, project_slug=P)['tasks']


def test_expired_temporary_claim_reopens_without_a_phantom_lock(tmp_path):
    _, _, _, svc, owner = build_r6_workspace(tmp_path)
    assert svc.claim_task(P, 'STALE', owner, instance_id='tmp', read_only=True, ttl_min=10, now_ts=10)['ok']
    snapshot = svc.collaboration_view(owner, project_slug=P, now_ts=7000)
    assert not snapshot['active_runs'] and not snapshot['conflicts']
    assert snapshot['tasks'][0]['status'] == 'open' and snapshot['tasks'][0]['can_remove']
    assert remove(svc, owner, 'STALE')['ok']
