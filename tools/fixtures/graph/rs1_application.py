"""Local, independently durable application target for the RS-1 publication carrier.

The first POST a fresh database receives commits and then drops its reply, so the worker must
recover the original observation with a GET under the same key. Every call is recorded.
"""

import argparse
import base64
import hashlib
import hmac
import json
import socket
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

PORT = 19693


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def note(database, method, key, observation):
    with closing(sqlite3.connect(database)) as db, db:
        db.execute(
            "INSERT INTO calls(method,key,observation) VALUES(?,?,?)", (method, key, observation)
        )


def read_products(database):
    """Every stored delivery as (key, receipt, request, body), for an independent reader."""
    if not Path(database).exists():
        return []
    with closing(sqlite3.connect(database)) as db:
        rows = db.execute("SELECT key,receipt,request,body FROM product ORDER BY rowid").fetchall()
    return [(key, json.loads(r), json.loads(q), bytes(body)) for key, r, q, body in rows]


def read_calls(database, key):
    """The calls the receiver recorded under one key, in arrival order, as (method, observation)."""
    with closing(sqlite3.connect(database)) as db:
        query = "SELECT method,observation FROM calls WHERE key=? ORDER BY id"
        return [tuple(row) for row in db.execute(query, (key,)).fetchall()]


class Product(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body):
        raw = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def authenticated(self):
        if hmac.compare_digest(
            self.headers.get("Authorization", ""), "Bearer " + self.server.token
        ):
            return True
        self.reply(403, {"state": "refused", "reason": "unauthorized"})
        return False

    def do_GET(self):
        if not self.authenticated():
            return
        url = urlsplit(self.path)
        key = parse_qs(url.query).get("key", [None])[0]
        if url.path != "/publish" or not key or key != self.headers.get("Idempotency-Key"):
            self.reply(400, {"state": "refused", "reason": "invalid_probe"})
            return
        with closing(sqlite3.connect(self.server.database)) as db:
            row = db.execute("SELECT receipt FROM product WHERE key=?", (key,)).fetchone()
        note(self.server.database, "GET", key, "confirmed" if row else "absent")
        self.reply(
            200 if row else 404, json.loads(row[0]) if row else {"state": "absent", "key": key}
        )

    def do_POST(self):
        if not self.authenticated():
            return
        if self.path != "/publish":
            self.reply(404, {"state": "absent"})
            return
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size < 512_000:
                raise ValueError("body limit")
            doc = json.loads(self.rfile.read(size))
            key = doc["key"]
            if key != self.headers.get("Idempotency-Key") or doc["as"] != "sdk-evidence-report":
                raise ValueError("grant")
            body = base64.b64decode(doc["body_base64"], validate=True)
            if doc["hash"] != digest(body) or doc["size"] != len(body):
                raise ValueError("body digest")
            original = {k: v for k, v in doc.items() if k not in ("key", "input_hash")}
            encoded = json.dumps(
                original, sort_keys=True, ensure_ascii=False, separators=(",", ":")
            ).encode()
            if doc["input_hash"] != digest(encoded):
                raise ValueError("request digest")
        except (ValueError, KeyError, TypeError) as error:
            key = self.headers.get("Idempotency-Key")
            note(self.server.database, "POST", key, "refused:" + str(error))
            self.reply(422, {"state": "refused", "reason": str(error)})
            return
        with closing(sqlite3.connect(self.server.database)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT input_hash,receipt FROM product WHERE key=?", (key,)
            ).fetchone()
            if row:
                status = 200 if row[0] == doc["input_hash"] else 409
                answer = json.loads(row[1]) if status == 200 else {"state": "conflict", "key": key}
                drop = False
            else:
                drop = db.execute("SELECT count(*) FROM product").fetchone()[0] == 0
                status = 200
                answer = {
                    "state": "confirmed",
                    "key": key,
                    "input_hash": doc["input_hash"],
                    "operation_id": uuid4().hex,
                    "destination": "application/sdk-evidence-report",
                    "revision_id": doc["revision_id"],
                    "hash": doc["hash"],
                }
                db.execute(
                    "INSERT INTO product VALUES(?,?,?,?,?)",
                    (key, doc["input_hash"], json.dumps(answer), json.dumps(original), body),
                )
            observation = "committed_reply_lost" if drop else answer["state"]
            db.execute(
                "INSERT INTO calls(method,key,observation) VALUES('POST',?,?)", (key, observation)
            )
        if drop:
            self.connection.shutdown(socket.SHUT_RDWR)
            self.connection.close()
            return
        self.reply(status, answer)


class ExclusiveServer(ThreadingHTTPServer):
    allow_reuse_address = False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--token-file", type=Path, required=True)
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args()
    args.database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(args.database)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS product"
            "(key TEXT PRIMARY KEY,input_hash TEXT,receipt TEXT,request TEXT,body BLOB)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS calls"
            "(id INTEGER PRIMARY KEY,method TEXT,key TEXT,observation TEXT)"
        )
    with ExclusiveServer(("127.0.0.1", args.port), Product) as server:
        server.database = args.database
        server.token = args.token_file.read_text(encoding="utf-8").strip()
        if not server.token:
            raise ValueError("Empty target credential")
        print(f"Serving RS-1 application on 127.0.0.1:{args.port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
