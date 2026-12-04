"""学习库：学到的东西、学习需求的状态。独立 SQLite，不碰别的插件。"""
from __future__ import annotations

import json
import os
import time

import aiosqlite

SCHEMA = """
-- 学到的东西：topic + 要点 + 她自己的看法 + 学到第几层
CREATE TABLE IF NOT EXISTS learnings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    topic       TEXT NOT NULL,
    content     TEXT DEFAULT '',
    opinion     TEXT DEFAULT '',
    changed     TEXT DEFAULT '',
    kind        TEXT DEFAULT 'knowledge',
    subject     TEXT DEFAULT '',
    source      TEXT DEFAULT '',
    topic_source TEXT DEFAULT '',
    depth       TEXT DEFAULT 'initial',
    round       INTEGER DEFAULT 1,
    parent_id   INTEGER DEFAULT 0,
    confidence  REAL DEFAULT 0.6,
    mention_count INTEGER DEFAULT 0,
    next_question TEXT DEFAULT '',
    sources     TEXT DEFAULT '[]',
    created_at  REAL NOT NULL
);

-- 学习需求（单行）：攒够了才想去学
CREATE TABLE IF NOT EXISTS learn_state (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    need          REAL DEFAULT 0,
    last_study_at REAL DEFAULT 0,
    studies_total INTEGER DEFAULT 0,
    updated_at    REAL DEFAULT 0
);

-- 同一题反复失败要退避，别每轮都撞
CREATE TABLE IF NOT EXISTS topic_attempts (
    topic      TEXT PRIMARY KEY,
    fails      INTEGER DEFAULT 0,
    last_at    REAL DEFAULT 0,
    last_error TEXT DEFAULT ''
);

-- 记忆插件发现「她不知道」时塞进来，学习循环 30 秒内就能看见
CREATE TABLE IF NOT EXISTS learn_requests (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    topic      TEXT NOT NULL,
    reason     TEXT DEFAULT '',
    status     TEXT DEFAULT 'pending',
    created_at REAL NOT NULL,
    handled_at REAL DEFAULT 0
);

-- 每一次学习跑成什么样：轮数、耗时、成没成
CREATE TABLE IF NOT EXISTS study_runs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    topic      TEXT DEFAULT '',
    depth      TEXT DEFAULT '',
    ok         INTEGER DEFAULT 0,
    rounds     INTEGER DEFAULT 0,
    tools      INTEGER DEFAULT 0,
    elapsed_ms INTEGER DEFAULT 0,
    note       TEXT DEFAULT '',
    created_at REAL NOT NULL
);
"""


_STOP = set("的了吗呢吧啊呀是什么怎么为什么它他她你这那我你有个一和与及或者就都还很太更最把被让给对从到在用")

_PUNCT = "，。！？、；：,.!?;:\"'“”‘’()（）【】[]<>《》 \t\n\r"


def _norm_topic(text: str) -> str:
    """归一化题目：去标点、去虚词，只留实词。"""
    t = str(text or "")
    for ch in _PUNCT:
        t = t.replace(ch, "")
    return "".join(c for c in t if c not in _STOP)


def _bigrams(text: str) -> set[str]:
    return {text[i: i + 2] for i in range(len(text) - 1)} or {text} if text else set()


def _topic_similarity(a: str, b: str) -> float:
    """两个字串的相似度：字集合 Jaccard 与 2 字组 Jaccard 取大。"""
    if not a or not b:
        return 0.0
    ca, cb = set(a), set(b)
    char_j = len(ca & cb) / max(1, len(ca | cb))
    ba, bb = _bigrams(a), _bigrams(b)
    bi_j = len(ba & bb) / max(1, len(ba | bb))
    return max(char_j, bi_j)


class LearningStore:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path

    async def initialize(self) -> None:
        os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        async with aiosqlite.connect(self.db_path) as db:
            await db.executescript(SCHEMA)
            # 老库补 kind / subject（1.2.x → 1.3.0）
            cur = await db.execute("PRAGMA table_info(learnings)")
            cols = {row[1] for row in await cur.fetchall()}
            if "kind" not in cols:
                await db.execute(
                    "ALTER TABLE learnings ADD COLUMN kind TEXT DEFAULT 'knowledge'"
                )
            if "subject" not in cols:
                await db.execute(
                    "ALTER TABLE learnings ADD COLUMN subject TEXT DEFAULT ''"
                )
            # 1.4.x → 1.5.0：学习分层
            for _col, _decl in {
                "depth": "TEXT DEFAULT 'initial'",
                "round": "INTEGER DEFAULT 1",
                "parent_id": "INTEGER DEFAULT 0",
                "confidence": "REAL DEFAULT 0.6",
                "mention_count": "INTEGER DEFAULT 0",
                "next_question": "TEXT DEFAULT ''",
                "sources": "TEXT DEFAULT '[]'",
                "topic_source": "TEXT DEFAULT ''",
            }.items():
                if _col not in cols:
                    await db.execute(
                        f"ALTER TABLE learnings ADD COLUMN {_col} {_decl}"
                    )
            await db.commit()

    # ---------- 学习记录 ----------

    async def add_learning(
        self,
        topic: str,
        content: str,
        opinion: str = "",
        *,
        changed: str = "",
        kind: str = "knowledge",
        subject: str = "",
        source: str = "self",
        depth: str = "initial",
        round_no: int = 1,
        parent_id: int = 0,
        confidence: float = 0.6,
        mention_count: int = 0,
        next_question: str = "",
        sources: list | None = None,
        topic_source: str = "",
    ) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                "INSERT INTO learnings(topic, content, opinion, changed, kind, subject, "
                "source, topic_source, depth, round, parent_id, confidence, mention_count, "
                "next_question, sources, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(topic or "")[:120],
                    str(content or "")[:800],
                    str(opinion or "")[:200],
                    str(changed or "")[:200],
                    str(kind or "knowledge")[:20],
                    str(subject or "")[:40],
                    str(source or ""),
                    str(topic_source or "")[:20],
                    str(depth or "initial")[:16],
                    max(1, int(round_no or 1)),
                    int(parent_id or 0),
                    max(0.0, min(1.0, float(confidence or 0.6))),
                    max(0, int(mention_count or 0)),
                    str(next_question or "")[:160],
                    json.dumps(list(sources or [])[:8], ensure_ascii=False),
                    time.time(),
                ),
            )
            await db.commit()
            return int(cur.lastrowid or 0)

    async def recent_learnings(self, limit: int = 3) -> list[dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT id, topic, content, opinion, changed, kind, subject, source, "
                "depth, round, parent_id, confidence, mention_count, next_question, "
                "sources, topic_source, created_at "
                "FROM learnings ORDER BY id DESC LIMIT ?",
                (max(1, int(limit)),),
            )
            return [dict(r) for r in await cur.fetchall()]

    async def find_similar_learning(self, topic: str) -> dict | None:
        """找之前学过的同一条。

        归一化（去标点/虚词）+ 汉字集合 + 2 字组，取较高分；短题不误配。
        """
        target = _norm_topic(topic)
        if not target:
            return None
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM learnings ORDER BY id DESC LIMIT 300"
            )
            rows = await cur.fetchall()
        best: tuple[float, dict] | None = None
        for r in rows:
            other = _norm_topic(r["topic"])
            score = _topic_similarity(target, other)
            if score >= 0.62 and (best is None or score > best[0]):
                best = (score, dict(r))
        return best[1] if best else None

    async def findstale_learnings(self, *, days: float = 7, max_conf: float = 0.7,
                                  limit: int = 5) -> list[dict]:
        """学过但没吃透、又放了一阵的：值得再学一遍。"""
        cutoff = time.time() - max(1.0, float(days)) * 86400.0
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM learnings WHERE confidence <= ? AND created_at <= ? "
                "ORDER BY confidence ASC, created_at ASC LIMIT ?",
                (float(max_conf), cutoff, max(1, int(limit))),
            )
            return [dict(r) for r in await cur.fetchall()]

    # ---------- 失败退避 ----------

    async def bump_fail(self, topic: str, error: str = "") -> int:
        t = str(topic or "").strip()[:120]
        if not t:
            return 0
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "INSERT INTO topic_attempts(topic, fails, last_at, last_error) "
                "VALUES (?, 1, ?, ?) ON CONFLICT(topic) DO UPDATE SET "
                "fails = fails + 1, last_at = excluded.last_at, "
                "last_error = excluded.last_error",
                (t, time.time(), str(error or "")[:200]),
            )
            await db.commit()
            cur = await db.execute(
                "SELECT fails FROM topic_attempts WHERE topic = ?", (t,)
            )
            row = await cur.fetchone()
        return int((row or [0])[0] or 0)

    async def clear_fail(self, topic: str) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "DELETE FROM topic_attempts WHERE topic = ?",
                (str(topic or "").strip()[:120],),
            )
            await db.commit()

    async def cooling_topics(self, *, fails: int = 3, hours: float = 6.0) -> set[str]:
        """失败太多次、还在冷却期里的题。"""
        cutoff = time.time() - max(0.1, float(hours)) * 3600.0
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                "SELECT topic FROM topic_attempts WHERE fails >= ? AND last_at >= ?",
                (int(fails), cutoff),
            )
            return {str(r[0]) for r in await cur.fetchall() if r and r[0]}

    # ---------- 学习请求（记忆插件递过来的「我不知道」） ----------

    async def add_learn_request(self, topic: str, reason: str = "") -> int:
        t = str(topic or "").strip()[:120]
        if not t:
            return 0
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                "INSERT INTO learn_requests(topic, reason, status, created_at) "
                "VALUES (?, ?, 'pending', ?)",
                (t, str(reason or "")[:200], time.time()),
            )
            await db.commit()
            return int(cur.lastrowid or 0)

    async def pending_requests(self, limit: int = 5) -> list[dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM learn_requests WHERE status = 'pending' "
                "ORDER BY id ASC LIMIT ?",
                (max(1, int(limit)),),
            )
            return [dict(r) for r in await cur.fetchall()]

    async def finish_request(self, req_id: int, status: str = "done") -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE learn_requests SET status = ?, handled_at = ? WHERE id = ?",
                (str(status or "done"), time.time(), int(req_id)),
            )
            await db.commit()

    # ---------- 每次学习的运行记录 ----------

    async def record_run(
        self,
        topic: str,
        *,
        depth: str = "",
        ok: bool = False,
        rounds: int = 0,
        tools: int = 0,
        elapsed_ms: int = 0,
        note: str = "",
    ) -> None:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "INSERT INTO study_runs(topic, depth, ok, rounds, tools, elapsed_ms, "
                "note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(topic or "")[:120],
                    str(depth or "")[:16],
                    1 if ok else 0,
                    int(rounds or 0),
                    int(tools or 0),
                    int(elapsed_ms or 0),
                    str(note or "")[:200],
                    time.time(),
                ),
            )
            await db.commit()

    async def run_stats(self, since: float = 0) -> dict:
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                "SELECT COUNT(*), SUM(ok), AVG(rounds), AVG(tools), AVG(elapsed_ms) "
                "FROM study_runs WHERE created_at >= ?",
                (float(since or 0),),
            )
            row = await cur.fetchone() or (0, 0, 0, 0, 0)
        total = int(row[0] or 0)
        ok = int(row[1] or 0)
        return {
            "total": total,
            "ok": ok,
            "ok_rate": round(ok / total, 3) if total else 0.0,
            "avg_rounds": round(float(row[2] or 0), 2),
            "avg_tools": round(float(row[3] or 0), 2),
            "avg_ms": int(float(row[4] or 0)),
        }

    async def mark_relearned(self, parent_id: int, confidence: float = 0.75) -> None:
        """再学习之后，把原来那条的把握提上去（同一条知识越嚼越实）。"""
        if not parent_id:
            return
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE learnings SET confidence = MAX(confidence, ?) WHERE id = ?",
                (max(0.0, min(1.0, float(confidence))), int(parent_id)),
            )
            await db.commit()

    async def depth_stats(self) -> dict:
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                "SELECT depth, COUNT(*) FROM learnings GROUP BY depth"
            )
            rows = await cur.fetchall()
        out = {"initial": 0, "relearn": 0, "deep": 0}
        for depth, n in rows:
            out[str(depth or "initial")] = int(n or 0)
        return out

    async def count_since(self, since: float) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                "SELECT COUNT(*) FROM learnings WHERE created_at > ?", (float(since),)
            )
            row = await cur.fetchone()
            return int((row or [0])[0] or 0)

    async def studied_topics(self, limit: int = 200) -> set[str]:
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                "SELECT topic FROM learnings ORDER BY id DESC LIMIT ?",
                (max(1, int(limit)),),
            )
            return {str(r[0]) for r in await cur.fetchall() if r and r[0]}

    async def get_learning(self, learning_id: int) -> dict | None:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute(
                "SELECT * FROM learnings WHERE id = ?", (int(learning_id),)
            )
            row = await cur.fetchone()
            return dict(row) if row else None

    async def delete_learning(self, learning_id: int) -> bool:
        async with aiosqlite.connect(self.db_path) as db:
            cur = await db.execute(
                "DELETE FROM learnings WHERE id = ?", (int(learning_id),)
            )
            await db.commit()
            return bool(cur.rowcount)

    # ---------- 需求状态 ----------

    async def get_state(self) -> dict:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT * FROM learn_state WHERE id = 1")
            row = await cur.fetchone()
            if row is None:
                return {
                    "need": 0.0,
                    "last_study_at": 0.0,
                    "studies_total": 0,
                    "updated_at": 0.0,
                }
            return dict(row)

    async def set_state(
        self,
        need: float,
        *,
        last_study_at: float | None = None,
        studied: bool = False,
    ) -> None:
        now = time.time()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "INSERT INTO learn_state(id, need, last_study_at, studies_total, updated_at) "
                "VALUES (1, ?, ?, 0, ?) ON CONFLICT(id) DO UPDATE SET "
                "need = excluded.need, "
                "last_study_at = CASE WHEN excluded.last_study_at > 0 "
                "THEN excluded.last_study_at ELSE learn_state.last_study_at END, "
                "studies_total = learn_state.studies_total + ?, "
                "updated_at = excluded.updated_at",
                (
                    max(0.0, min(1.0, float(need or 0))),
                    float(last_study_at or 0),
                    now,
                    1 if studied else 0,
                ),
            )
            await db.commit()


__all__ = ["LearningStore", "SCHEMA"]
