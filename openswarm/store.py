"""SQLite persistence for node identity, tasks, and trusted peers."""
from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .identity import decode_key, encode_key, fingerprint, generate_private_key, public_key_from_private


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()
        try:
            os.chmod(self.path.parent, 0o700)
        except OSError:
            pass

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=10000")
        for protected in (self.path, Path(str(self.path) + "-wal"), Path(str(self.path) + "-shm")):
            try:
                os.chmod(protected, 0o600)
            except OSError:
                pass
        return db

    def _init_db(self) -> None:
        with closing(self._connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS metadata (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    status TEXT NOT NULL CHECK(status IN ('queued','running','completed','failed')),
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    claimed_by TEXT,
                    lease_until REAL,
                    result TEXT,
                    error TEXT,
                    origin_node TEXT,
                    idempotency_key TEXT,
                    origin_task_id TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_tasks_status_created
                    ON tasks(status, created_at);
                CREATE TABLE IF NOT EXISTS peers (
                    url TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    added_at REAL NOT NULL,
                    node_id TEXT,
                    public_key TEXT,
                    fingerprint TEXT
                );
                CREATE TABLE IF NOT EXISTS peer_nonces (
                    node_id TEXT NOT NULL,
                    nonce TEXT NOT NULL,
                    seen_at REAL NOT NULL,
                    PRIMARY KEY(node_id, nonce)
                );
                CREATE TABLE IF NOT EXISTS federation_origins (
                    origin_task_id TEXT PRIMARY KEY,
                    remote_node_id TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    remote_task_id TEXT,
                    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','completed','failed')),
                    result TEXT,
                    error TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS federation_outbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    destination_node TEXT NOT NULL,
                    origin_task_id TEXT NOT NULL,
                    remote_task_id TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL UNIQUE,
                    payload TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    next_attempt_at REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','delivered','dead')),
                    last_error TEXT,
                    delivered_at REAL,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_federation_outbox_due
                    ON federation_outbox(status,next_attempt_at);
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(tasks)")}
            if "attempts" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
            if "max_attempts" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN max_attempts INTEGER NOT NULL DEFAULT 3")
            if "available_at" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN available_at REAL NOT NULL DEFAULT 0")
            task_columns = {row["name"] for row in db.execute("PRAGMA table_info(tasks)")}
            for column in ("origin_node", "idempotency_key", "origin_task_id"):
                if column not in task_columns:
                    db.execute(f"ALTER TABLE tasks ADD COLUMN {column} TEXT")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_origin_idempotency ON tasks(origin_node,idempotency_key) WHERE idempotency_key IS NOT NULL")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_origin_task ON tasks(origin_node,origin_task_id) WHERE origin_task_id IS NOT NULL")
            peer_columns = {row["name"] for row in db.execute("PRAGMA table_info(peers)")}
            for column in ("node_id", "public_key", "fingerprint"):
                if column not in peer_columns:
                    db.execute(f"ALTER TABLE peers ADD COLUMN {column} TEXT")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_peers_node_id ON peers(node_id) WHERE node_id IS NOT NULL")
            row = db.execute("SELECT value FROM metadata WHERE key='node_id'").fetchone()
            if row is None:
                db.execute(
                    "INSERT INTO metadata(key,value) VALUES('node_id',?)",
                    (str(uuid.uuid4()),),
                )
            key_row = db.execute("SELECT value FROM metadata WHERE key='ed25519_private_key'").fetchone()
            if key_row is None:
                db.execute(
                    "INSERT INTO metadata(key,value) VALUES('ed25519_private_key',?)",
                    (encode_key(generate_private_key()),),
                )
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def node_id(self) -> str:
        with closing(self._connect()) as db:
            return db.execute(
                "SELECT value FROM metadata WHERE key='node_id'"
            ).fetchone()["value"]

    def node_identity(self) -> dict[str, str]:
        with closing(self._connect()) as db:
            values = dict(db.execute(
                "SELECT key,value FROM metadata WHERE key IN ('node_id','ed25519_private_key')"
            ).fetchall())
        private_key = decode_key(values["ed25519_private_key"])
        public = public_key_from_private(private_key)
        return {
            "node_id": values["node_id"],
            "public_key": encode_key(public),
            "fingerprint": fingerprint(public),
            "key_type": "Ed25519",
        }

    def private_key_bytes(self) -> bytes:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT value FROM metadata WHERE key='ed25519_private_key'"
            ).fetchone()
        return decode_key(row["value"])

    def trusted_peer(self, node_id: str) -> dict[str, str] | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT node_id,public_key,fingerprint FROM peers WHERE node_id=?",
                (node_id,),
            ).fetchone()
        return dict(row) if row and row["public_key"] else None

    def accept_peer_nonce(self, node_id: str, nonce: str, seen_at: float) -> bool:
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM peer_nonces WHERE seen_at < ?", (seen_at - 600,))
            try:
                db.execute(
                    "INSERT INTO peer_nonces(node_id,nonce,seen_at) VALUES(?,?,?)",
                    (node_id, nonce, seen_at),
                )
            except sqlite3.IntegrityError:
                db.rollback()
                return False
            db.commit()
        return True

    @staticmethod
    def _task(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["payload"] = json.loads(item["payload"])
        if item["result"] is not None:
            item["result"] = json.loads(item["result"])
        return item

    def create_task(
        self,
        payload: dict[str, Any],
        max_attempts: int = 3,
        *,
        origin_node: str | None = None,
        idempotency_key: str | None = None,
        origin_task_id: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("payload must be a dictionary")
        if not isinstance(max_attempts, int) or isinstance(max_attempts, bool) or not 1 <= max_attempts <= 20:
            raise ValueError("max_attempts must be between 1 and 20")
        if idempotency_key is not None and (
            not isinstance(idempotency_key, str) or not idempotency_key.strip()
            or len(idempotency_key) > 128
        ):
            raise ValueError("idempotency_key must be a non-empty string (max 128)")
        if origin_node is not None and (
            not isinstance(origin_node, str) or not origin_node.strip()
            or len(origin_node) > 128
        ):
            raise ValueError("origin_node must be a non-empty string (max 128)")
        if origin_task_id is not None and (
            not isinstance(origin_task_id, str) or not origin_task_id.strip()
            or len(origin_task_id) > 64
        ):
            raise ValueError("origin_task_id must be a non-empty string (max 64)")
        if idempotency_key is not None and origin_node is None:
            raise ValueError("origin_node is required when idempotency_key is supplied")
        now, task_id = time.time(), str(uuid.uuid4())
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            if idempotency_key is not None:
                existing = db.execute(
                    "SELECT * FROM tasks WHERE origin_node=? AND idempotency_key=?",
                    (origin_node, idempotency_key),
                ).fetchone()
                if existing is not None:
                    existing_payload = json.loads(existing["payload"])
                    if (existing_payload != payload or existing["max_attempts"] != max_attempts
                            or existing["origin_task_id"] != origin_task_id):
                        db.rollback()
                        raise ValueError(
                            "idempotency_key was already used with a different payload or task parameters"
                        )
                    db.commit()
                    return self._task(existing)
            if origin_task_id is not None:
                existing_origin = db.execute(
                    "SELECT * FROM tasks WHERE origin_node=? AND origin_task_id=?",
                    (origin_node, origin_task_id),
                ).fetchone()
                if existing_origin is not None:
                    db.rollback()
                    raise ValueError("origin_task_id is already assigned to another task")
            db.execute(
                """INSERT INTO tasks(
                    id,payload,status,created_at,updated_at,max_attempts,available_at,
                    origin_node,idempotency_key,origin_task_id
                ) VALUES(?,?,'queued',?,?,?,?,?,?,?)""",
                (
                    task_id, json.dumps(payload, allow_nan=False), now, now,
                    max_attempts, now, origin_node, idempotency_key, origin_task_id,
                ),
            )
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            db.commit()
        return self._task(row)

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return self._task(row) if row else None

    def list_tasks(self, limit: int = 100) -> list[dict[str, Any]]:
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._task(row) for row in rows]

    @staticmethod
    def _enqueue_result_outbox(
        db: sqlite3.Connection,
        task: sqlite3.Row,
        status: str,
        result: Any,
        error: str | None,
        now: float,
    ) -> None:
        if not task["origin_node"] or not task["origin_task_id"]:
            return
        event_key = "result:" + task["origin_task_id"]
        event_payload = {
            "origin_task_id": task["origin_task_id"],
            "remote_task_id": task["id"],
            "idempotency_key": event_key,
            "status": status,
            "result": result,
            "error": error,
        }
        db.execute(
            """INSERT OR IGNORE INTO federation_outbox(
                destination_node,origin_task_id,remote_task_id,idempotency_key,
                payload,attempts,next_attempt_at,status,created_at
            ) VALUES(?,?,?,?,?,0,?,'pending',?)""",
            (
                task["origin_node"], task["origin_task_id"], task["id"],
                event_key, json.dumps(event_payload, allow_nan=False), now, now,
            ),
        )

    def claim_task(self, worker_id: str, lease_seconds: int = 60) -> dict[str, Any] | None:
        if not isinstance(worker_id, str) or not worker_id.strip() or len(worker_id) > 128:
            raise ValueError("worker_id must be a non-empty string (max 128)")
        if not isinstance(lease_seconds, int) or isinstance(lease_seconds, bool) or not 5 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds must be between 5 and 3600")
        now = time.time()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            exhausted = db.execute(
                """SELECT * FROM tasks
                   WHERE status='running' AND lease_until < ? AND attempts >= max_attempts""",
                (now,),
            ).fetchall()
            for expired in exhausted:
                db.execute(
                    """UPDATE tasks SET status='failed',
                       error='lease expired; maximum attempts exhausted',
                       lease_until=NULL, updated_at=? WHERE id=?""",
                    (now, expired["id"]),
                )
                self._enqueue_result_outbox(
                    db, expired, "failed", None,
                    "lease expired; maximum attempts exhausted", now,
                )
            row = db.execute(
                """SELECT * FROM tasks
                   WHERE (status='queued' AND available_at <= ?)
                      OR (status='running' AND lease_until < ? AND attempts < max_attempts)
                   ORDER BY created_at ASC LIMIT 1""",
                (now, now),
            ).fetchone()
            if row is None:
                db.commit()
                return None
            db.execute(
                """UPDATE tasks SET status='running', claimed_by=?, lease_until=?,
                   updated_at=?, attempts=attempts+1 WHERE id=?""",
                (worker_id, now + lease_seconds, now, row["id"]),
            )
            updated = db.execute("SELECT * FROM tasks WHERE id=?", (row["id"],)).fetchone()
            db.commit()
        return self._task(updated)

    def renew_task(self, task_id: str, worker_id: str, lease_seconds: int = 60) -> dict[str, Any] | None:
        """Extend a live lease owned by worker_id; expired leases cannot be resurrected."""
        if not 5 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds must be between 5 and 3600")
        now = time.time()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM tasks WHERE id=? AND status='running' AND claimed_by=? AND lease_until>=?",
                (task_id, worker_id, now),
            ).fetchone()
            if row is None:
                db.rollback()
                return None
            db.execute(
                "UPDATE tasks SET lease_until=?, updated_at=? WHERE id=?",
                (now + lease_seconds, now, task_id),
            )
            updated = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            db.commit()
        return self._task(updated)

    def finish_task(
        self, task_id: str, worker_id: str, *, result: Any = None, error: str | None = None
    ) -> dict[str, Any] | None:
        result_json = json.dumps(result, allow_nan=False) if result is not None else None
        if error is not None and not isinstance(error, str):
            raise ValueError("error must be a string")
        now = time.time()
        status = "failed" if error is not None else "completed"
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if (row is None or row["status"] != "running" or row["claimed_by"] != worker_id
                    or row["lease_until"] is None or row["lease_until"] < now):
                db.rollback()
                return None
            db.execute(
                """UPDATE tasks SET status=?, result=?, error=?, lease_until=NULL, updated_at=?
                   WHERE id=?""",
                (status, result_json, error, now, task_id),
            )
            updated = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            self._enqueue_result_outbox(db, row, status, result, error, now)
            db.commit()
        return self._task(updated)

    def create_origin(
        self, origin_task_id: str, remote_node_id: str, idempotency_key: str
    ) -> dict[str, Any]:
        if not isinstance(origin_task_id, str) or not origin_task_id.strip() or len(origin_task_id) > 64:
            raise ValueError("origin_task_id must be a non-empty string (max 64)")
        if not isinstance(remote_node_id, str) or not remote_node_id.strip() or len(remote_node_id) > 128:
            raise ValueError("remote_node_id must be a non-empty string (max 128)")
        if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 128:
            raise ValueError("idempotency_key must be a non-empty string (max 128)")
        now = time.time()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT * FROM federation_origins WHERE idempotency_key=?",
                (idempotency_key,),
            ).fetchone()
            if existing is not None:
                if existing["remote_node_id"] != remote_node_id:
                    db.rollback()
                    raise ValueError("idempotency key is already assigned to a different origin or peer")
                db.commit()
                return dict(existing)
            existing_id = db.execute(
                "SELECT * FROM federation_origins WHERE origin_task_id=?",
                (origin_task_id,),
            ).fetchone()
            if existing_id is not None:
                db.rollback()
                raise ValueError("origin_task_id is already assigned to a different delivery")
            db.execute(
                """INSERT INTO federation_origins(
                    origin_task_id,remote_node_id,idempotency_key,created_at,updated_at
                ) VALUES(?,?,?,?,?)""",
                (origin_task_id, remote_node_id, idempotency_key, now, now),
            )
            row = db.execute(
                "SELECT * FROM federation_origins WHERE origin_task_id=?",
                (origin_task_id,),
            ).fetchone()
            db.commit()
        return dict(row)

    def get_origin(self, origin_task_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT * FROM federation_origins WHERE origin_task_id=?",
                (origin_task_id,),
            ).fetchone()
        if row is None:
            return None
        item = dict(row)
        if item["result"] is not None:
            item["result"] = json.loads(item["result"])
        return item

    def list_origins(self, limit: int = 100) -> list[dict[str, Any]]:
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT * FROM federation_origins ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            if item["result"] is not None:
                item["result"] = json.loads(item["result"])
            items.append(item)
        return items

    def update_origin_remote(self, origin_task_id: str, remote_node_id: str, remote_task_id: str) -> bool:
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM federation_origins WHERE origin_task_id=?",
                (origin_task_id,),
            ).fetchone()
            if row is None or row["remote_node_id"] != remote_node_id:
                db.rollback()
                return False
            if row["remote_task_id"] not in (None, remote_task_id):
                db.rollback()
                return False
            db.execute(
                "UPDATE federation_origins SET remote_task_id=?,updated_at=? WHERE origin_task_id=?",
                (remote_task_id, time.time(), origin_task_id),
            )
            db.commit()
        return True

    def complete_origin(
        self, origin_task_id: str, remote_node_id: str, remote_task_id: str,
        *, result: Any = None, error: str | None = None,
    ) -> dict[str, Any] | None:
        now = time.time()
        status = "failed" if error is not None else "completed"
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM federation_origins WHERE origin_task_id=?",
                (origin_task_id,),
            ).fetchone()
            if (
                row is None or row["remote_node_id"] != remote_node_id
                or row["remote_task_id"] not in (None, remote_task_id)
            ):
                db.rollback()
                return None
            if row["status"] in ("completed", "failed"):
                db.commit()
                item = dict(row)
                if item["result"] is not None:
                    item["result"] = json.loads(item["result"])
                return item
            db.execute(
                """UPDATE federation_origins SET remote_task_id=?,status=?,result=?,error=?,updated_at=?
                   WHERE origin_task_id=?""",
                (
                    remote_task_id, status,
                    json.dumps(result, allow_nan=False) if result is not None else None,
                    error, now, origin_task_id,
                ),
            )
            updated = db.execute(
                "SELECT * FROM federation_origins WHERE origin_task_id=?",
                (origin_task_id,),
            ).fetchone()
            db.commit()
        item = dict(updated)
        if item["result"] is not None:
            item["result"] = json.loads(item["result"])
        return item

    def list_due_outbox(self, limit: int = 100) -> list[dict[str, Any]]:
        with closing(self._connect()) as db:
            rows = db.execute(
                """SELECT o.*,p.url AS peer_url
                   FROM federation_outbox o
                   JOIN peers p ON p.node_id=o.destination_node
                   WHERE o.status='pending' AND o.next_attempt_at<=?
                   ORDER BY o.created_at LIMIT ?""",
                (time.time(), limit),
            ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            item["payload"] = json.loads(item["payload"])
            items.append(item)
        return items

    def list_outbox(self, limit: int = 100) -> list[dict[str, Any]]:
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT * FROM federation_outbox ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            item["payload"] = json.loads(item["payload"])
            items.append(item)
        return items

    def requeue_outbox(self, outbox_id: int) -> bool:
        with closing(self._connect()) as db:
            cursor = db.execute(
                """UPDATE federation_outbox SET status='pending',attempts=0,
                   next_attempt_at=?,last_error=NULL,delivered_at=NULL
                   WHERE id=? AND status='dead'""",
                (time.time(), outbox_id),
            )
        return cursor.rowcount == 1

    def mark_outbox_delivered(self, outbox_id: int) -> None:
        with closing(self._connect()) as db:
            db.execute(
                "UPDATE federation_outbox SET status='delivered',delivered_at=?,last_error=NULL WHERE id=?",
                (time.time(), outbox_id),
            )

    def mark_outbox_retry(self, outbox_id: int, error: str, max_attempts: int = 20) -> None:
        now = time.time()
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT attempts FROM federation_outbox WHERE id=?",
                (outbox_id,),
            ).fetchone()
            if row is None:
                return
            attempts = row["attempts"] + 1
            if attempts >= max_attempts:
                db.execute(
                    "UPDATE federation_outbox SET attempts=?,status='dead',last_error=? WHERE id=?",
                    (attempts, error[:1000], outbox_id),
                )
            else:
                delay = min(2 ** attempts, 300)
                db.execute(
                    """UPDATE federation_outbox SET attempts=?,next_attempt_at=?,last_error=?
                       WHERE id=?""",
                    (attempts, now + delay, error[:1000], outbox_id),
                )

    def add_peer(
        self, url: str, name: str, node_id: str | None = None, public_key: str | None = None
    ) -> None:
        if not isinstance(url, str) or len(url) > 2048:
            raise ValueError("peer URL must be a string no longer than 2048 characters")
        parsed = urlsplit(url)
        if (
            parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or parsed.path not in ("", "/")
        ):
            raise ValueError("peer URL must be an http(s) origin without credentials, path, query, or fragment")
        if not isinstance(name, str) or not name.strip() or len(name) > 128:
            raise ValueError("peer name must be a non-empty string (max 128)")
        if (node_id is None) != (public_key is None):
            raise ValueError("node_id and public_key must be supplied together")
        peer_fingerprint = None
        if public_key is not None:
            raw_public = decode_key(public_key)
            peer_fingerprint = fingerprint(raw_public)
            if not isinstance(node_id, str) or not node_id.strip() or len(node_id) > 128:
                raise ValueError("node_id must be a non-empty string (max 128)")
        with closing(self._connect()) as db:
            db.execute(
                "INSERT INTO peers(url,name,added_at,node_id,public_key,fingerprint) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(url) DO UPDATE SET name=excluded.name,node_id=excluded.node_id,"
                "public_key=excluded.public_key,fingerprint=excluded.fingerprint",
                (url.rstrip("/"), name, time.time(), node_id, public_key, peer_fingerprint),
            )

    def list_peers(self) -> list[dict[str, Any]]:
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT url,name,added_at,node_id,public_key,fingerprint FROM peers ORDER BY added_at"
            ).fetchall()
        return [dict(row) for row in rows]
