"""Synthetic R8 studio baseline. Only use with a fresh temporary directory."""
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from examples.r6.r6_workspace import build_r6_workspace


def seed(root: Path, mode="scale", *, auth=False):
    assert not (root / "r6.db").exists()
    cfg, db, r5, svc, owner = build_r6_workspace(root, with_auth=auth)
    today = date.today()
    with db._connect() as con:
        con.execute("DELETE FROM projects")
        if mode == "empty":
            return cfg, db, r5, svc, owner
        for i in range(30):
            slug = f"p{i:02}"
            con.execute("INSERT INTO projects(slug,name,status,doing,next,parent,is_main,deadline,updated_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?)",
                        (slug, ["琴房里的练习笔记", "彩墨屏", "工作台", "微型天气站", "声波记录器"][i] if i < 5 else f"实验项目 {i}",
                         ["进行", "排队", "搁置"][i % 3], "对照不同设备复核第一轮使用体验", "整理反馈并补充验证记录",
                         "" if i < 20 else f"p{i-20:02}", int(i == 0),
                         (today+timedelta(days=i+1)).isoformat() if i < 2 else "", today.isoformat()))
        for i in range(61):
            con.execute("INSERT INTO ideas(slug,title,type,summary,body,project_slug,created_at,updated_at) "
                        "VALUES(?,?,?,?,?,?,?,?)",
                        (f"i{i:02}", f"一块小屏幕的阅读实验 {i}", f"分类 {i%9}", "用相同的内容对比不同的阅读尺寸与排版。",
                         "开" + "测" * (5816 if i == 0 else 1100 if i < 16 else 35) + "完", f"p{i%20:02}" if i < 26 else "",
                         today.isoformat(), today.isoformat()))
        for i in range(46):
            con.execute("INSERT INTO idea_notes(idea_slug,date,text,source) VALUES('i00',?,?,?)",
                        (today.isoformat(), f"补记 {i+1}", "fixture"))
    db.set_kv("schedule", {"items": [{"id":f"s{i}", "date":today.isoformat(),"title":f"讨论 {i}","time":"09:00"}
                                      for i in range(25 if mode=="dense" else 2)]})
    for i, n in enumerate((23, 4, 3, 2, 2)):
        slug=f"p{i:02}"
        tasks=[dict(id=f"T{j}",title=f"阅读测试 {j}",writes=[f"repo:{slug}/test/{j}"],outputs=["report"],acceptance="确认显示")
               for j in range(n)]
        tasks[0]["id"]="D0"
        graph=dict(schema_version=1,title="交付核对",tasks=tasks,edges=[])
        draft=svc.propose_workflow(slug,"studio",owner,expected_revision=0,graph=graph)
        assert svc.approve_draft(draft["draft_id"],owner)["ok"]
        if i<2:
            assert svc.claim_task(slug,"T1",owner,workflow_id="studio",heartbeat_enabled=True)["ok"]
            assert svc.progress_task(slug,"T1","核对",owner,workflow_id="studio")["ok"]
    return cfg, db, r5, svc, owner


if __name__ == "__main__":
    for mode in ("empty","scale","dense"):
        with TemporaryDirectory() as tmp:
            _,db,_,svc,owner=seed(Path(tmp),mode)
            items=svc.schedule_r6_view(owner)
            result=(len(db.list_projects()), len(db.list_projects(False)), len(db.list_ideas()),
                    len(items["items"]),len(items["unscheduled"]),sum(x["state"]=="working" for x in items["unscheduled"]))
            print(mode,result)
            assert result==((0,)*6 if mode=="empty" else (30,20,61,4 if mode=="scale" else 27,34,2))
