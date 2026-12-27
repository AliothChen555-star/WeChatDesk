"""Cross-process exclusion, single-use previews and minimal local receipts."""

import contextlib
import hashlib
import json
import secrets
import sqlite3
import time

from .errors import DeskError, require

TTL = 180


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


@contextlib.contextmanager
def exclusive(directory):
    directory.mkdir(parents=True, exist_ok=True)
    import msvcrt

    with (directory / "desk.lock").open("a+b") as f:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as e:
            raise DeskError("busy", "其他微信操作还在进行中。") from e
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


class Receipts:
    def __init__(self, directory):
        directory.mkdir(parents=True, exist_ok=True)
        self.db = directory / "receipts.sqlite"
        with self.connect() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS requests(
                         id TEXT PRIMARY KEY, signature TEXT, created REAL, status TEXT,
                         attempted INTEGER, verified INTEGER, total INTEGER)""")
            c.execute("DELETE FROM requests WHERE created < ?", (time.time() - 7 * 86400,))

    @contextlib.contextmanager
    def connect(self):
        c = sqlite3.connect(self.db, timeout=3)
        c.row_factory = sqlite3.Row
        try:
            with c:
                yield c
        finally:
            c.close()

    def issue(self, signature, total):
        token = secrets.token_urlsafe(18)
        with self.connect() as c:
            c.execute(
                "INSERT INTO requests VALUES(?,?,?,'preview',0,0,?)",
                (digest(token), digest([token, signature]), time.time(), total),
            )
        return token

    def consume(self, token, signature):
        with self.connect() as c:
            now = time.time()
            count = c.execute(
                """UPDATE requests SET status='staging' WHERE id=? AND signature=?
                              AND status='preview' AND created BETWEEN ? AND ?""",
                (digest(token), digest([token, signature]), now - TTL, now),
            ).rowcount
            require(
                count == 1, "invalid_ticket", "预演已过期、已使用或内容/窗口发生变化。请先查询回执。"
            )

    def mark(self, token, status, attempted, verified):
        with self.connect() as c:
            c.execute(
                "UPDATE requests SET status=?, attempted=?, verified=? WHERE id=?",
                (status, attempted, verified, digest(token)),
            )

    def read(self, token):
        with self.connect() as c:
            row = c.execute(
                "SELECT created,status,attempted,verified,total FROM requests WHERE id=?",
                (digest(token),),
            ).fetchone()
        require(row is not None, "unknown_ticket", "找不到这个预演编号或回执。")
        item = dict(row)
        if item["status"] == "preview" and time.time() - item["created"] > TTL:
            item["status"] = "expired"
        return item
