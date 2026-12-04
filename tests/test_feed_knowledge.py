"""学到的写进记忆插件的知识库。"""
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

SCHEMA = """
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
                from astrbot.core.agent.tool import ToolSet

                return ToolSet()

        return M()


class TestFeedKnowledge(unittest.TestCase):
    def test_feed_writes_rows(self):
        from Humanlike_Learning.main import HumanLikeLearning

        async def run():
            tmp = os.path.join(tempfile.gettempdir(), "hll_feed")
            os.makedirs(tmp, exist_ok=True)
            mem_db = os.path.join(tmp, "memory.db")
            if os.path.exists(mem_db):
                os.remove(mem_db)
            con = sqlite3.connect(mem_db)
            con.executescript(SCHEMA)
            con.commit()
            con.close()

            p = HumanLikeLearning(_Ctx(), {"feed_memory": True})
            p.db_path = os.path.join(tmp, "learning.db")
            p.data_dir = tmp
            p.conf["memory_db_path"] = mem_db
            await p.initialize()

            await p._feed_knowledge(
                "猫为什么喜欢纸箱", "封闭空间有安全感", "挺有意思",
                kind="knowledge", subject="猫",
            )
            await p._feed_knowledge(
                "主人的习惯", "熬夜时会先喝热水", "", kind="person", subject="主人",
            )
            con = sqlite3.connect(mem_db)
            rows = con.execute(
                "SELECT category, subject, content, source FROM knowledge ORDER BY id"
            ).fetchall()
            con.close()
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0][0], "subject")
            self.assertEqual(rows[1][0], "person")
            self.assertEqual(rows[1][1], "主人")
            self.assertIn("热水", rows[1][2])
            self.assertIn("我的看法", rows[0][2])
            self.assertEqual(rows[0][3], "learning")
            await p.terminate()

        asyncio.run(run())

    def test_feed_disabled(self):
        from Humanlike_Learning.main import HumanLikeLearning

        async def run():
            tmp = os.path.join(tempfile.gettempdir(), "hll_feed2")
            os.makedirs(tmp, exist_ok=True)
            mem_db = os.path.join(tmp, "memory.db")
            if os.path.exists(mem_db):
                os.remove(mem_db)
            con = sqlite3.connect(mem_db)
            con.executescript(SCHEMA)
            con.commit()
            con.close()

            p = HumanLikeLearning(_Ctx(), {"feed_memory": False})
            p.db_path = os.path.join(tmp, "learning.db")
            p.data_dir = tmp
            p.conf["memory_db_path"] = mem_db
            await p.initialize()
            await p._feed_knowledge("x", "y")
            con = sqlite3.connect(mem_db)
            n = con.execute("SELECT COUNT(*) FROM knowledge").fetchone()[0]
            con.close()
            self.assertEqual(n, 0)
            await p.terminate()

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
