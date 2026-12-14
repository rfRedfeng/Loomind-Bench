"""A rebuildable sqlite-vec index and bounded, permission-filtered discovery."""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from contextlib import contextmanager

from pydantic import ValidationError

from .contracts import SearchInput, SimilarInput
from .documents import PROJECTION_VERSION, documents, read_document
from .provider import Embeddings, SemanticUnavailable


TABLE = "semantic_vectors"
DEFINITION = {
    "id": "context",
    "description": "在已授权的项目、想法和待办中发现相关资料。排序仅供参考。",
    "operations": ["describe", "search", "similar"],
    "availableOperations": ["describe", "search", "similar"],
    "operationSchemas": {
        "search": {"data": SearchInput.model_json_schema()},
        "similar": {"data": SimilarInput.model_json_schema()},
    },
}


def _failure(reason, status):
    return {"ok": False, "reason": reason, "status": status, "mode": "semantic"}


def _create(conn):
    conn.execute(f"""CREATE TABLE IF NOT EXISTS {TABLE} (
        identity TEXT NOT NULL, resource TEXT NOT NULL, record_id TEXT NOT NULL,
        revision INTEGER NOT NULL, content_hash TEXT NOT NULL, vector BLOB NOT NULL,
        PRIMARY KEY (identity, resource, record_id)
    ) WITHOUT ROWID""")
    conn.execute(f"CREATE INDEX IF NOT EXISTS {TABLE}_source ON {TABLE}(resource,record_id)")


def _exists(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (TABLE,)).fetchone() is not None


def _load(conn):
    try:
        import sqlite_vec
        conn.enable_load_extension(True)
        try:
            sqlite_vec.load(conn)
        finally:
            conn.enable_load_extension(False)
    except (ImportError, AttributeError, OSError, sqlite3.Error) as exc:
        raise SemanticUnavailable("vector_extension_unavailable") from exc


@contextmanager
def _snapshot(conn):
    conn.execute("BEGIN")
    try:
        yield
    finally:
        conn.execute("ROLLBACK")


class SemanticIndex:
    def __init__(self, db, provider=None):
        self.db = db
        self.config = db.config.semantic_search
        self.provider = provider if provider is not None else Embeddings(self.config)
        cfg = self.config
        self.identity = hashlib.sha256(json.dumps([
            cfg.endpoint, cfg.model, cfg.dimensions, cfg.document_prefix, PROJECTION_VERSION,
        ]).encode()).hexdigest()

    def _ready(self):
        if not self.config.enabled:
            raise SemanticUnavailable("semantic_disabled")
        if not self.config.endpoint or not self.config.model or not self.config.resources:
            raise SemanticUnavailable("semantic_not_configured")
        try:
            self.config.validate_destination()
        except ValueError as exc:
            raise SemanticUnavailable("embedding_destination_not_allowed") from exc

    def _scope(self, principal, requested):
        configured = self.config.resources
        permitted = [resource for resource in configured if principal.allows("read", resource)]
        if requested is not None and any(resource not in permitted for resource in requested):
            return []
        return list(dict.fromkeys(requested or permitted))

    def _cached(self, conn, doc):
        return conn.execute(
            f"SELECT revision, content_hash, vector FROM {TABLE} WHERE identity=? AND resource=? AND record_id=?",
            (self.identity, doc.resource, doc.id),
        ).fetchone()

    def _current(self, row, doc):
        return bool(row and row["revision"] == doc.revision and row["content_hash"] == doc.digest
                    and len(row["vector"]) == 4 * self.config.dimensions)

    def check_ready(self, resource=None):
        self._ready()
        if resource and resource not in self.config.resources:
            raise ValueError("Index scope is not configured")
        with self.db._connect() as conn:
            _load(conn)

    def sync(self, resource=None, record_id=None, *, limit=32):
        """Index one local operator-selected batch. The provider runs outside write transactions."""
        self._ready()
        if not 1 <= limit <= 64 or (record_id is not None and resource is None):
            raise ValueError("Use limit 1–64 and specify a resource when indexing one record")
        scope = [resource] if resource else self.config.resources
        if any(value not in self.config.resources for value in scope):
            raise ValueError("Index scope is not configured")
        with self.db._connect() as conn:
            _load(conn)
            _create(conn)
            if record_id is None:
                found, truncated = documents(conn, scope)
                rows = found.values()
            else:
                doc = read_document(conn, resource, record_id)
                rows, truncated = ([doc] if doc and doc.text else []), False
            pending = []
            for doc in rows:
                cached = self._cached(conn, doc)
                if not self._current(cached, doc):
                    pending.append((doc, cached))
            batch = pending[:limit]

        vectors, embedded = self._embed_batch(batch)
        updated = changed = 0
        if batch:
            with self.db._connect() as conn, conn:
                conn.execute("BEGIN IMMEDIATE")
                for doc, _ in batch:
                    live = read_document(conn, doc.resource, doc.id)
                    if live != doc:
                        changed += 1
                        continue
                    self._store(conn, doc, vectors[(doc.resource, doc.id)])
                    updated += 1
        return {"updated": updated, "embedded": embedded,
                "remaining": len(pending) - len(batch) + changed, "scope_truncated": truncated}

    def _embed_batch(self, batch):
        vectors = {}
        requests = []
        for doc, cached in batch:
            key = (doc.resource, doc.id)
            if cached and cached["content_hash"] == doc.digest and len(cached["vector"]) == 4 * self.config.dimensions:
                vectors[key] = cached["vector"]
            else:
                requests.append(doc)
        if requests:
            calculated = self.provider.embed([self.config.document_prefix + doc.text for doc in requests])
            if len(calculated) != len(requests) or any(len(vec) != 4 * self.config.dimensions for vec in calculated):
                raise SemanticUnavailable("embedding_invalid_response")
            vectors.update(zip(((doc.resource, doc.id) for doc in requests), calculated, strict=True))

        return vectors, len(requests)

    def _store(self, conn, doc, vector):
        conn.execute(f"""INSERT INTO {TABLE}
            (identity,resource,record_id,revision,content_hash,vector) VALUES (?,?,?,?,?,?)
            ON CONFLICT(identity,resource,record_id) DO UPDATE SET
            revision=excluded.revision,content_hash=excluded.content_hash,vector=excluded.vector""",
            (self.identity, doc.resource, doc.id, doc.revision, doc.digest, vector))

    def purge(self, resource=None, record_id=None):
        """Delete derived rows across model versions, without touching source records."""
        if record_id is not None and not resource:
            raise ValueError("Specify a resource for a single record")
        with self.db._connect() as conn:
            if not _exists(conn):
                return {"deleted": 0}
            if resource is None:
                cursor = conn.execute(f"DELETE FROM {TABLE}")
            elif record_id is None:
                cursor = conn.execute(f"DELETE FROM {TABLE} WHERE resource=?", (resource,))
            else:
                cursor = conn.execute(f"DELETE FROM {TABLE} WHERE resource=? AND record_id=?", (resource, record_id))
            return {"deleted": cursor.rowcount}

    def _rank(self, conn, found, vector, exclude, limit):
        # The temp table is populated only with accessible, current source snapshots.
        # Matching the projection hash also catches legacy writers with unchanged revisions.
        conn.execute("""CREATE TEMP TABLE semantic_scope (
            resource TEXT, record_id TEXT, revision INTEGER, content_hash TEXT,
            PRIMARY KEY(resource,record_id)
        ) WITHOUT ROWID""")
        conn.executemany("INSERT INTO semantic_scope VALUES (?,?,?,?)", [
            (d.resource, d.id, d.revision, d.digest) for key, d in found.items() if key != exclude
        ])
        match = f"""FROM semantic_scope s JOIN {TABLE} v
            ON v.resource=s.resource AND v.record_id=s.record_id
            AND v.revision=s.revision AND v.content_hash=s.content_hash
            WHERE v.identity=? AND length(v.vector)=?"""
        args = (self.identity, 4 * self.config.dimensions)
        indexed = conn.execute("SELECT count(*) " + match, args).fetchone()[0]
        ranked = conn.execute(
            "SELECT s.resource,s.record_id,vec_distance_cosine(v.vector,?) AS distance " + match
            + " ORDER BY distance,s.resource,s.record_id LIMIT ?", (vector, *args, limit),
        ).fetchall()
        items = []
        for row in ranked:
            if row["distance"] is None or not math.isfinite(row["distance"]):
                continue
            doc = found[(row["resource"], row["record_id"])]
            items.append({"source": doc.ref, "title": doc.title,
                          "excerpt": doc.text[:220], "score": round(1 - row["distance"], 6)})
        return items, indexed

    def search(self, operation, raw, principal):
        try:
            self._ready()
            parsed = (SearchInput if operation == "search" else SimilarInput).model_validate(raw)
            scope = self._scope(principal, parsed.resources)
            if not scope:
                return _failure("forbidden", 403)
            exclude = None
            if operation == "similar":
                ref = parsed.source
                if ref.resource not in self.config.resources or not principal.allows("read", ref.resource):
                    return _failure("forbidden", 403)
                exclude = (ref.resource, ref.id)
            with self.db._connect() as conn:
                _load(conn)
                if not _exists(conn):
                    return _failure("semantic_index_not_ready", 503)
            vector = None
            if operation == "search":
                query = parsed.query.strip()
                if not query:
                    return _failure("validation_failed", 422)
                vectors = self.provider.embed([self.config.query_prefix + query])
                if len(vectors) != 1 or len(vectors[0]) != 4 * self.config.dimensions:
                    raise SemanticUnavailable("embedding_invalid_response")
                vector = vectors[0]
            with self.db._connect() as conn, _snapshot(conn):
                _load(conn)
                if exclude:
                    source = read_document(conn, *exclude)
                    if source is None:
                        return _failure("record_not_found", 404)
                    saved = self._cached(conn, source)
                    if not self._current(saved, source):
                        return _failure("source_not_indexed", 409)
                    vector = saved["vector"]
                found, truncated = documents(conn, scope)
                items, indexed = self._rank(conn, found, vector, exclude, parsed.limit)
                available = len(found) - int(exclude in found)
            return {"ok": True, "mode": "semantic", "results": items,
                    "coverage": {"resources": scope, "available": available, "indexed": indexed,
                                 "incomplete": truncated or indexed < available}}
        except ValidationError:
            return _failure("validation_failed", 422)
        except SemanticUnavailable as exc:
            return _failure(str(exc), 503)
        except sqlite3.Error:
            return _failure("semantic_index_unavailable", 503)
