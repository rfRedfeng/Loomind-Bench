"""Crash recovery, two-process concurrency, and filesystem safety tests for DatasetStore."""
from __future__ import annotations

import errno
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from loomind_bench.core.datasets import (
    DatasetError,
    DatasetStore,
    can_create_dataset,
)
from loomind_bench.core.identity import Principal, principal_for_collector, principal_for_role

ROOT = Path(__file__).resolve().parents[1]

TODOS_SCHEMA = {
    "id": "todos",
    "label": "待办事项",
    "storage_kind": "records",
    "fields": [
        {"id": "title", "type": "text", "role": "title", "required": True, "maxLength": 200},
        {"id": "completed", "type": "boolean", "role": "completed", "default": False},
        {"id": "priority", "type": "number", "default": 1},
    ],
}


def _env_with_root() -> dict[str, str]:
    env = dict(os.environ)
    prev = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{ROOT}{os.pathsep}{prev}" if prev else str(ROOT)
    return env


def test_can_create_dataset_permission_matrix():
    assert can_create_dataset(principal_for_role("write", "cookie")) is True
    assert can_create_dataset(principal_for_role("write", "open")) is True
    assert can_create_dataset(principal_for_role("write", "bearer")) is True
    assert can_create_dataset(principal_for_role("read", "bearer")) is False
    assert can_create_dataset(principal_for_collector("usage-tracker")) is False

    scoped_no_create = Principal("agent:a", "agent", frozenset({"read", "write"}), frozenset({"dataset.todos"}), "bearer")
    assert can_create_dataset(scoped_no_create) is False

    scoped_creator = Principal(
        "agent:builder", "agent", frozenset({"read", "write"}),
        frozenset({"datasets:create", "dataset.todos"}), "bearer",
    )
    assert can_create_dataset(scoped_creator) is True


def test_two_process_concurrent_update_enforces_cas(tmp_path: Path):
    ds_root = tmp_path / "datasets"
    store = DatasetStore(ds_root)
    store.create_dataset(TODOS_SCHEMA)
    created = store.create("todos", {"title": "Initial"}, principal_id="human:workspace", request_id="seed-1")
    rec_id = created["id"]

    worker = (
        "import json, sys, time\n"
        "from pathlib import Path\n"
        "from loomind_bench.core.datasets import DatasetError, DatasetStore\n"
        "store = DatasetStore(Path(sys.argv[1]))\n"
        "req_id = sys.argv[2]\n"
        "title = sys.argv[3]\n"
        "time.sleep(0.05)\n"
        "try:\n"
        "    res = store.update('todos', sys.argv[4], 1, {'title': title}, principal_id='agent:a', request_id=req_id)\n"
        "    print(json.dumps({'ok': True, 'revision': res['revision']}))\n"
        "except DatasetError as exc:\n"
        "    print(json.dumps({'ok': False, 'reason': exc.reason, 'status': exc.status}))\n"
    )

    env = _env_with_root()
    p1 = subprocess.Popen(
        [sys.executable, "-c", worker, str(ds_root), "race-1", "Winner A", rec_id],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
    )
    p2 = subprocess.Popen(
        [sys.executable, "-c", worker, str(ds_root), "race-2", "Winner B", rec_id],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
    )
    out1, err1 = p1.communicate(timeout=10)
    out2, err2 = p2.communicate(timeout=10)
    assert p1.returncode == 0, err1
    assert p2.returncode == 0, err2

    r1 = json.loads(out1.strip())
    r2 = json.loads(out2.strip())
    results = [r1, r2]
    assert sum(1 for r in results if r["ok"]) == 1
    assert sum(1 for r in results if not r["ok"] and r["reason"] == "revision_conflict" and r["status"] == 409) == 1

    final = store.read("todos", record_id=rec_id)
    assert final["revision"] == 2
    assert final["data"]["fields"]["title"] in ("Winner A", "Winner B")


@pytest.mark.parametrize(
    "stage",
    ["after_backup", "after_txn_marker", "after_first_file", "after_receipt", "before_txn_unlink"],
)
def test_hard_crash_recovery_never_exposes_half_commit(tmp_path: Path, stage: str):
    ds_root = tmp_path / "datasets"
    store = DatasetStore(ds_root)
    store.create_dataset(TODOS_SCHEMA)
    created = store.create("todos", {"title": "Stable", "completed": False}, principal_id="human:workspace", request_id="c-1")
    rec_id = created["id"]

    crash_script = (
        "import os, sys; "
        "from pathlib import Path; "
        "from loomind_bench.core.datasets import DatasetStore; "
        "store = DatasetStore(Path(sys.argv[1])); "
        "stage = sys.argv[2]; "
        "def hook(s):\n"
        "    if s == stage:\n"
        "        os._exit(1)\n"
        "store.update('todos', sys.argv[3], 1, {'title': 'Updated', 'completed': True}, "
        "principal_id='human:workspace', request_id='u-crash', fault_hook=hook)\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", crash_script, str(ds_root), stage, rec_id],
        capture_output=True, text=True, env=_env_with_root(), timeout=10,
    )
    assert proc.returncode != 0

    # Reader immediately observes clean pre-crash state (never partial commit).
    reader = DatasetStore(ds_root)
    snap = reader.read("todos", record_id=rec_id)
    assert snap["revision"] == 1
    assert snap["data"]["fields"]["title"] == "Stable"
    assert snap["data"]["fields"]["completed"] is False
    assert not (ds_root / "todos" / ".txn").exists()

    # Retrying with the same request_id succeeds cleanly.
    retried = reader.update(
        "todos", rec_id, 1, {"title": "Updated", "completed": True},
        principal_id="human:workspace", request_id="u-crash",
    )
    assert retried["revision"] == 2
    assert retried["data"]["fields"]["title"] == "Updated"
    assert retried["data"]["fields"]["completed"] is True


def test_filesystem_boundaries_and_error_recovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ds_root = tmp_path / "datasets"
    store = DatasetStore(ds_root)
    store.create_dataset(TODOS_SCHEMA)
    created = store.create("todos", {"title": "Keep me"}, principal_id="human:workspace", request_id="init-1")

    # 1. Invalid / traversal IDs rejected.
    for bad in ("../escape", "a/b", "Upper", ""):
        with pytest.raises(DatasetError) as exc:
            store.read(bad)
        assert exc.value.reason == "invalid_dataset_id"
        assert exc.value.status == 422

    # 2. Symlink dataset directory and symlink records.json rejected.
    outside = tmp_path / "outside"
    outside.mkdir()
    (ds_root / "symds").symlink_to(outside)
    with pytest.raises(DatasetError) as exc:
        store.read("symds")
    assert exc.value.reason == "path_escape"
    assert exc.value.status == 403

    # 3. Simulated ENOSPC rolls back cleanly and preserves prior visible data.
    import loomind_bench.core.datasets as ds_mod
    real_atomic = ds_mod._atomic_write

    failed_once = False

    def failing_atomic(path: Path, text: str):
        nonlocal failed_once
        if not failed_once and path.name == "receipts.json" and path.parent.name != ".backup":
            failed_once = True
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_atomic(path, text)

    monkeypatch.setattr(ds_mod, "_atomic_write", failing_atomic)
    with pytest.raises(DatasetError) as exc:
        store.update("todos", created["id"], 1, {"title": "Should rollback"}, principal_id="human:workspace", request_id="enospc-1")
    assert exc.value.reason == "io_failed"
    monkeypatch.undo()

    after = store.read("todos", record_id=created["id"])
    assert after["revision"] == 1
    assert after["data"]["fields"]["title"] == "Keep me"

    # 4. Corrupt records.json raises resource_corrupt (500).
    (ds_root / "todos" / "records.json").write_text("{corrupt", encoding="utf-8")
    with pytest.raises(DatasetError) as exc:
        store.read("todos")
    assert exc.value.reason == "resource_corrupt"
    assert exc.value.status == 500

    # 5. Missing .backup/OK with leftover .txn raises recovery_failed (500).
    (ds_root / "todos" / ".backup" / "OK").unlink(missing_ok=True)
    (ds_root / "todos" / ".txn").write_text("{}", encoding="utf-8")
    with pytest.raises(DatasetError) as exc:
        store.read("todos")
    assert exc.value.reason == "recovery_failed"
    assert exc.value.status == 500


def test_500_record_scale_and_timing_sample(tmp_path: Path):
    store = DatasetStore(tmp_path / "datasets")
    store.create_dataset(TODOS_SCHEMA)
    for i in range(500):
        store.create(
            "todos",
            {"title": f"Task {i}", "completed": i % 2 == 0, "priority": i % 5},
            principal_id="human:workspace",
            request_id=f"bulk-{i}",
        )
    t0 = time.perf_counter()
    page = store.read("todos", offset=200, limit=25)
    agg = store.aggregate("todos", op="ratio", field="completed")
    elapsed = time.perf_counter() - t0
    assert page["data"]["total"] == 500
    assert len(page["data"]["records"]) == 25
    assert agg["data"]["matched"] == 250
    assert agg["data"]["percent"] == 50.0
    assert elapsed < 1.0, f"500-record read+aggregate took {elapsed:.3f}s"
