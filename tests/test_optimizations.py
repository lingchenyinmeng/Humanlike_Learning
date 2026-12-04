"""学习优化项：下一次目标、来源、失败退避、请求队列、运行统计、去重。"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.dirname(ROOT))
sys.path.insert(0, ROOT)

from Humanlike_Learning.core.store import LearningStore  # noqa: E402


def _db(name):
    p = os.path.join(tempfile.gettempdir(), name)
    if os.path.exists(p):
        os.remove(p)
    return p


class TestStoreExtras(unittest.TestCase):
    def test_next_question_and_sources(self):
        async def run():
            p = _db("lrn_x1.db")
            s = LearningStore(p)
            await s.initialize()
            await s.add_learning(
                "什么是零知识证明", "定义：…",
                next_question="它跟普通加密的区别",
                sources=["web_search: 定义", "recall_memory: 上次提过"],
                topic_source="unknown",
            )
            row = (await s.recent_learnings(1))[0]
            self.assertEqual(row["next_question"], "它跟普通加密的区别")
            self.assertIn("web_search", row["sources"])
            self.assertEqual(row["topic_source"], "unknown")
            os.remove(p)

        asyncio.run(run())

    def test_similar_paraphrase(self):
        async def run():
            p = _db("lrn_x2.db")
            s = LearningStore(p)
            await s.initialize()
            await s.add_learning("什么是零知识证明", "x")
            self.assertIsNotNone(await s.find_similar_learning("零知识证明是什么"))
            self.assertIsNone(await s.find_similar_learning("量子力学"))
            os.remove(p)

        asyncio.run(run())

    def test_fail_backoff(self):
        async def run():
            p = _db("lrn_x3.db")
            s = LearningStore(p)
            await s.initialize()
            for _ in range(3):
                await s.bump_fail("难学的题")
            cooling = await s.cooling_topics(fails=3, hours=6)
            self.assertIn("难学的题", cooling)
            await s.clear_fail("难学的题")
            self.assertEqual(await s.cooling_topics(fails=3, hours=6), set())
            os.remove(p)

        asyncio.run(run())

    def test_requests(self):
        async def run():
            p = _db("lrn_x4.db")
            s = LearningStore(p)
            await s.initialize()
            rid = await s.add_learn_request("量子纠缠", "被问住了")
            reqs = await s.pending_requests()
            self.assertEqual(len(reqs), 1)
            self.assertEqual(reqs[0]["topic"], "量子纠缠")
            await s.finish_request(rid)
            self.assertEqual(await s.pending_requests(), [])
            os.remove(p)

        asyncio.run(run())

    def test_runs_stats(self):
        async def run():
            p = _db("lrn_x5.db")
            s = LearningStore(p)
            await s.initialize()
            await s.record_run("A", depth="initial", ok=True, rounds=2, tools=1, elapsed_ms=1200)
            await s.record_run("B", depth="deep", ok=False, elapsed_ms=800)
            st = await s.run_stats()
            self.assertEqual(st["total"], 2)
            self.assertEqual(st["ok"], 1)
            self.assertAlmostEqual(st["ok_rate"], 0.5)
            os.remove(p)

        asyncio.run(run())

    def test_stale(self):
        async def run():
            import time

            p = _db("lrn_x6.db")
            s = LearningStore(p)
            await s.initialize()
            await s.add_learning("学得浅的", "x", confidence=0.4)
            # 把 created_at 改成 10 天前
            import sqlite3

            con = sqlite3.connect(p)
            con.execute(
                "UPDATE learnings SET created_at = ? WHERE topic = '学得浅的'",
                (time.time() - 10 * 86400,),
            )
            con.commit()
            con.close()
            rows = await s.findstale_learnings(days=7, max_conf=0.7)
            self.assertEqual(len(rows), 1)
            os.remove(p)

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
