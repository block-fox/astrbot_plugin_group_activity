import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path


DAY_SECONDS = 86400


@dataclass(slots=True)
class RankingRow:
    name: str
    group_id: str
    count: int
    avatar_url: str
    avatar: bytes | None = None


class ActivityStore:
    def __init__(self, path: Path, excluded: frozenset[str]):
        self.path = path
        self.excluded = excluded
        with self.connect() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS chat_groups (
                    scope TEXT PRIMARY KEY,
                    group_id TEXT NOT NULL COLLATE NOCASE,
                    name TEXT NOT NULL,
                    avatar_url TEXT NOT NULL,
                    info_at INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS counts (
                    scope TEXT NOT NULL REFERENCES chat_groups(scope) ON DELETE CASCADE,
                    kind TEXT NOT NULL,
                    second INTEGER NOT NULL,
                    count INTEGER NOT NULL,
                    PRIMARY KEY (scope, kind, second)
                );
                CREATE INDEX IF NOT EXISTS activity_window ON counts (kind, second);
                CREATE INDEX IF NOT EXISTS activity_expiry ON counts (second);
            """)
            db.executemany("DELETE FROM chat_groups WHERE group_id = ?", ((gid,) for gid in excluded))

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            yield db

    def record(self, scope, group_id, kind, second, name, avatar_url):
        if group_id.casefold() in self.excluded:
            return 0
        with self.connect() as db:
            db.execute(
                """INSERT INTO chat_groups (scope, group_id, name, avatar_url) VALUES (?, ?, ?, ?)
                   ON CONFLICT(scope) DO UPDATE SET
                    name = COALESCE(NULLIF(excluded.name, ''), name),
                    avatar_url = COALESCE(NULLIF(excluded.avatar_url, ''), avatar_url)""",
                (scope, group_id, name, avatar_url),
            )
            db.execute(
                """INSERT INTO counts VALUES (?, ?, ?, 1)
                   ON CONFLICT(scope, kind, second) DO UPDATE SET count = count + 1""",
                (scope, kind, second),
            )
            return db.execute("SELECT info_at FROM chat_groups WHERE scope = ?", (scope,)).fetchone()[0]

    def update_info(self, scope, second, name="", avatar_url=""):
        with self.connect() as db:
            db.execute(
                """UPDATE chat_groups SET info_at = ?, name = COALESCE(NULLIF(?, ''), name),
                   avatar_url = COALESCE(NULLIF(?, ''), avatar_url) WHERE scope = ?""",
                (second, name, avatar_url, scope),
            )

    def ranking(self, kind, since, now, limit):
        with self.connect() as db:
            rows = db.execute(
                """SELECT g.name, g.group_id, sum(c.count) AS total, g.avatar_url
                   FROM counts c JOIN chat_groups g USING(scope)
                   WHERE c.kind = ? AND c.second > ? AND c.second <= ?
                   GROUP BY g.scope ORDER BY total DESC, g.group_id, g.scope""",
                (kind, since, now),
            )
            results = []
            for name, group_id, total, avatar_url in rows:
                if group_id.casefold() in self.excluded:
                    continue
                results.append(RankingRow(name or "未获取群名", group_id, total, avatar_url))
                if len(results) == limit:
                    break
            return results

    def expire(self, now):
        with self.connect() as db:
            db.execute("DELETE FROM counts WHERE second <= ?", (now - DAY_SECONDS,))
            db.execute("DELETE FROM chat_groups WHERE NOT EXISTS (SELECT 1 FROM counts WHERE scope = chat_groups.scope)")
