"""Maintain the derived index from committed writes to the source tables."""
from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager
from threading import Event, Thread

from .contracts import RESOURCES
from .documents import MAX_RECORDS_PER_RESOURCE, read_document, source_filter
from .index import TABLE, SemanticIndex, _create
from .provider import SemanticUnavailable


PENDING = "semantic_pending"
BATCH_SIZE = 32
IDLE_SECONDS = 0.5
logger = logging.getLogger(__name__)


def _configure(db, resources):
    # These identifiers come from the fixed source contracts. The triggers write
    # only keys, in the caller's existing transaction, including imports by
    # another process and writes through older entry points.
    with db._connect() as conn, conn:
        if not resources and not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (PENDING,)
        ).fetchone():
            return
        conn.execute("BEGIN IMMEDIATE")
        if resources:
            _create(conn)
            conn.execute(f"""CREATE TABLE IF NOT EXISTS {PENDING} (
                resource TEXT NOT NULL, record_id TEXT NOT NULL,
                PRIMARY KEY(resource, record_id)
            ) WITHOUT ROWID""")

        for resource in RESOURCES:
            prefix = f"{PENDING}_{resource}"
            if resource not in resources:
                for event in ("insert", "update", "delete"):
                    conn.execute(f"DROP TRIGGER IF EXISTS {prefix}_{event}")
                conn.execute(f"DELETE FROM {PENDING} WHERE resource=?", (resource,))
                continue
            ident, eligible = source_filter(resource)
            added = f"""INSERT INTO {PENDING} VALUES ('{resource}',NEW.{ident})
                ON CONFLICT(resource,record_id) DO NOTHING;"""
            removed = f"""INSERT INTO {PENDING} VALUES ('{resource}',OLD.{ident})
                ON CONFLICT(resource,record_id) DO NOTHING;"""
            renamed = f"""INSERT INTO {PENDING} SELECT '{resource}',OLD.{ident}
                WHERE OLD.{ident} IS NOT NEW.{ident}
                ON CONFLICT(resource,record_id) DO NOTHING;"""
            for event, body in (("insert", added), ("update", added + renamed), ("delete", removed)):
                conn.execute(f"""CREATE TRIGGER IF NOT EXISTS {prefix}_{event} AFTER {event}
                    ON {resource} BEGIN {body} END""")
            # Catch up at startup and after a configuration or model change.
            conn.execute(f"""INSERT OR IGNORE INTO {PENDING}
                SELECT ?, {ident} FROM {resource} WHERE ({eligible}) ORDER BY {ident} LIMIT ?""",
                (resource, MAX_RECORDS_PER_RESOURCE))
            conn.execute(f"""INSERT OR IGNORE INTO {PENDING}
                SELECT resource,record_id FROM {TABLE} WHERE resource=?""", (resource,))


def _discard(conn, keys):
    conn.executemany(f"DELETE FROM {TABLE} WHERE resource=? AND record_id=?", keys)
    conn.executemany(f"DELETE FROM {PENDING} WHERE resource=? AND record_id=?", keys)


def _refresh_batch(index, stop):
    db = index.db
    resources = index.config.resources
    scope = "resource IN (" + ",".join("?" for _ in resources) + ")"
    with db._connect() as conn:
        keys = conn.execute(f"SELECT resource,record_id FROM {PENDING} WHERE {scope} LIMIT ?",
                            (*resources, BATCH_SIZE)).fetchall()
        if not keys:
            return False
        # Clean up tombstones even when the embedding service is down.
        removed = []
        for resource in resources:
            ident, eligible = source_filter(resource)
            rows = conn.execute(f"""SELECT record_id FROM {PENDING} q WHERE resource=?
                AND NOT EXISTS(SELECT 1 FROM {resource} WHERE {ident}=q.record_id AND ({eligible}))
                LIMIT ?""", (resource, BATCH_SIZE)).fetchall()
            removed.extend((resource, row[0]) for row in rows)
        sampled = [read_document(conn, *key) for key in keys]
        batch = [(doc, index._cached(conn, doc)) for doc in sampled if doc is not None]

    if stop.is_set():
        return False
    if removed:
        with db._connect() as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            _discard(conn, [key for key in removed if read_document(conn, *key) is None])
    vectors, _ = index._embed_batch([(doc, cached) for doc, cached in batch
                                    if doc.text and not index._current(cached, doc)])
    if batch and not stop.is_set():
        with db._connect() as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            for doc, _ in batch:
                if read_document(conn, doc.resource, doc.id) != doc:
                    continue
                if not doc.text:
                    _discard(conn, [(doc.resource, doc.id)])
                    continue
                vector = vectors.get((doc.resource, doc.id))
                if vector is not None:
                    index._store(conn, doc, vector)
                elif not index._current(index._cached(conn, doc), doc):
                    continue
                conn.execute(f"DELETE FROM {PENDING} WHERE resource=? AND record_id=?", (doc.resource, doc.id))
    return True


def _run(db, stop):
    index = SemanticIndex(db)
    configured = False
    delay = IDLE_SECONDS
    last_error = None
    while not stop.is_set():
        try:
            if not configured:
                index.check_ready()
                _configure(db, index.config.resources)
                configured = True
            active = _refresh_batch(index, stop)
        except (SemanticUnavailable, sqlite3.Error) as exc:
            reason = str(exc) if isinstance(exc, SemanticUnavailable) else type(exc).__name__
            if reason != last_error:
                logger.warning("Semantic index update paused: %s", reason)
                last_error = reason
            delay = min(10, delay * 2)
            stop.wait(delay)
        else:
            if last_error:
                logger.info("Semantic index updates resumed")
                last_error = None
            delay = IDLE_SECONDS
            if not active:
                stop.wait(delay)


@contextmanager
def background_updates(db):
    if not db.config.semantic_search.enabled:
        try:
            _configure(db, ())
        except sqlite3.Error:
            logger.warning("Could not disable semantic change tracking")
        yield
        return

    stop = Event()
    worker = Thread(target=_run, args=(db, stop), name="loomind-semantic-index", daemon=True)
    worker.start()
    try:
        yield
    finally:
        # Outstanding keys are durable. Don't keep server shutdown waiting for
        # an in-flight provider request.
        stop.set()
