"""学习系统读「我不知道」并优先去学，学会后标掉。"""
from __future__ import annotations

import asyncio
import os
import sqlite3
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.dirname(ROOT))
sys.path.insert(0, ROOT)

from astrbot.core.agent.tool import ToolSet  # noqa: E402

from Humanlike_Learning.core.store import LearningStore  # noqa: E402
from Humanlike_Learning.main import HumanLikeLearning  # noqa: E402

SCHEMA = """
CREATE TABLE IF NOT EXISTS unknowns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic TEXT NOT NULL UNIQUE,
    asked_count INTEGER DEFAULT 1,
    source TEXT DEFAULT 'asked',
    status TEXT DEFAULT 'open',
    note TEXT DEFAULT '',
    created_at REAL NOT NULL,
    last_asked_at REAL DEFAULT 0,
    resolved_at REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS knowledge (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT DEFAULT 'common',
    subject TEXT DEFAULT '',
    content TEXT NOT NULL,
    source TEXT DEFAULT '',
    confidence REAL DEFAULT 0.7,
    created_at REAL NOT NULL,
    last_used_at REAL DEFAULT 0,
    use_count INTEGER DEFAULT 0,
    mention_count INTEGER DEFAULT 0,
    last_mention_at REAL DEFAULT 0,
    depth INTEGER DEFAULT 0
);
"""


class _Ctx:
    def get_using_provider(self):
        return None

    def get_config(self):
        return {}

    def get_llm_tool_manager(self):
        class M:
            def get_full_tool_set(self):
                return ToolSet()

        return M()


def _plugin(tmp, mem_db, lrn_db, conf=None):
    p = HumanLikeLearning(_Ctx(), conf or {})
    p.db_path = lrn_db
    p.data_dir = tmp
    p.conf["memory_db_path"] = mem_db
    p.store = LearningStore(lrn_db)
    return p


class TestUnknownLearning(unittest.TestCase):
    def test_unknown_topics_and_priority(self):
        async def run():
            tmp = os.path.join(tempfile.gettempdir(), "lrn_unk")
            os.makedirs(tmp, exist_ok=True)
            mem = os.path.join(tmp, "memory.db")
            lrn = os.path.join(tmp, "learning.db")
            for f in (mem, lrn):
                if os.path.exists(f):
                    os.remove(f)
            con = sqlite3.connect(mem)
            con.executescript(SCHEMA)
            con.execute(
                "INSERT INTO unknowns(topic, asked_count, status, created_at) "
                "VALUES ('量子纠缠是什么', 3, 'open', 0)"
            )
            con.commit()
            con.close()

            p = _plugin(tmp, mem, lrn)
            await p.store.initialize()

            topics = await p._unknown_topics()
            self.assertEqual(topics, ["量子纠缠是什么"])

            # 应该优先于话题池
            picked = await p._pick_topic()
            self.assertEqual(picked, "量子纠缠是什么")

            # 学会后自动标掉
            await p._resolve_unknown("量子纠缠是什么")
            con = sqlite3.connect(mem)
            row = con.execute(
                "SELECT status FROM unknowns WHERE topic = '量子纠缠是什么'"
            ).fetchone()
            con.close()
            self.assertEqual(row[0], "resolved")
            self.assertEqual(await p._unknown_topics(), [])

        asyncio.run(run())

    def test_threshold(self):
        async def run():
            tmp = os.path.join(tempfile.gettempdir(), "lrn_unk2")
            os.makedirs(tmp, exist_ok=True)
            mem = os.path.join(tmp, "memory.db")
            lrn = os.path.join(tmp, "learning.db")
            for f in (mem, lrn):
                if os.path.exists(f):
                    os.remove(f)
            con = sqlite3.connect(mem)
            con.executescript(SCHEMA)
            con.execute(
                "INSERT INTO unknowns(topic, asked_count, status, created_at) "
                "VALUES ('只问过一次的事', 1, 'open', 0)"
            )
            con.commit()
            con.close()

            p = _plugin(tmp, mem, lrn, {"unknown_min_asked": 2})
            await p.store.initialize()
            self.assertEqual(await p._unknown_topics(), [])

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
