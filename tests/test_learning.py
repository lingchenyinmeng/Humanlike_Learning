"""自主学习：需求增长、选题、解析、入库、注入格式。"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.dirname(ROOT))
sys.path.insert(0, ROOT)

from Humanlike_Learning.core import learning as L  # noqa: E402


class TestNeed(unittest.TestCase):
    def test_grow(self):
        self.assertAlmostEqual(L.grow_need(0.0, 10.0, rate=0.05), 0.5, places=3)
        self.assertEqual(L.grow_need(0.9, 100.0, rate=0.05), 1.0)
        self.assertEqual(L.grow_need(0.3, 0.0), 0.3)
        self.assertEqual(L.grow_need(0.3, -5.0), 0.3)

    def test_satisfy(self):
        self.assertAlmostEqual(L.satisfy(0.8), 0.24, places=3)
        self.assertEqual(L.satisfy(0.0), 0.0)


class TestTopic(unittest.TestCase):
    def test_prefers_curiosity(self):
        self.assertEqual(
            L.pick_topic(["猫为什么喜欢纸箱"], ["人为什么做梦"], seen=set()),
            "猫为什么喜欢纸箱",
        )

    def test_skips_seen(self):
        self.assertEqual(
            L.pick_topic(["猫为什么喜欢纸箱"], [], seen={"猫为什么喜欢纸箱"}), ""
        )

    def test_falls_back_to_pool(self):
        self.assertEqual(
            L.pick_topic([], ["人为什么做梦"], seen=set()), "人为什么做梦"
        )

    def test_empty(self):
        self.assertEqual(L.pick_topic([], [], seen=set()), "")

    def test_too_short_or_long(self):
        self.assertEqual(L.pick_topic(["为什么"], [], seen=set()), "")
        self.assertEqual(L.pick_topic(["为什么" * 40], [], seen=set()), "")


class TestParse(unittest.TestCase):
    def test_valid(self):
        raw = (
            '{"topic": "猫为什么喜欢纸箱", '
            '"notes": ["猫喜欢封闭空间", "纸箱保暖"], '
            '"changed": "以前以为是玩", "opinion": "有点可爱"}'
        )
        got = L.parse_study(raw)
        self.assertEqual(len(got["notes"]), 2)
        self.assertEqual(got["opinion"], "有点可爱")
        self.assertEqual(got["topic"], "猫为什么喜欢纸箱")

    def test_skip(self):
        self.assertEqual(L.parse_study('{"skip": true}'), {})

    def test_garbage(self):
        self.assertEqual(L.parse_study("我也不知道"), {})

    def test_fenced(self):
        got = L.parse_study('```json\n{"notes": ["a"], "opinion": "b"}\n```')
        self.assertEqual(got["notes"], ["a"])


class TestFormat(unittest.TestCase):
    def test_block(self):
        rows = [
            {"topic": "猫为什么喜欢纸箱", "content": "封闭空间有安全感", "opinion": "可爱"},
            {"topic": "人为什么会做梦", "content": "整理记忆", "opinion": ""},
        ]
        out = L.format_block(rows, max_chars=200)
        self.assertIn("[你最近在琢磨的]", out)
        self.assertIn("猫为什么喜欢纸箱", out)
        self.assertIn("我的看法", out)

    def test_block_trims(self):
        rows = [{"topic": "x" * 30, "content": "y" * 80, "opinion": ""} for _ in range(4)]
        self.assertLessEqual(len(L.format_block(rows, max_chars=120)), 200)

    def test_sanitize(self):
        self.assertEqual(L.sanitize_topic("噩壤说「猫为什么喜欢纸箱」？"), "猫为什么喜欢纸箱")

    def test_age(self):
        now = time.time()
        self.assertEqual(L.age_text(now - 60, now), "刚刚")
        self.assertEqual(L.age_text(now - 3 * 3600, now), "3 小时前")
        self.assertEqual(L.age_text(now - 86400, now), "昨天")


class TestStore(unittest.TestCase):
    def test_roundtrip(self):
        from Humanlike_Learning.core.store import LearningStore

        async def run():
            tmp = os.path.join(tempfile.gettempdir(), "hll_learning_test.db")
            if os.path.exists(tmp):
                os.remove(tmp)
            store = LearningStore(tmp)
            await store.initialize()

            await store.add_learning("猫为什么喜欢纸箱", "封闭空间有安全感", "可爱")
            await store.add_learning("人为什么会做梦", "整理白天的记忆", "", changed="以前以为是乱想")
            rows = await store.recent_learnings(5)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["topic"], "人为什么会做梦")
            self.assertEqual(rows[0]["changed"], "以前以为是乱想")

            self.assertEqual(await store.count_since(time.time() - 60), 2)
            self.assertEqual(await store.count_since(time.time() + 60), 0)
            self.assertIn("猫为什么喜欢纸箱", await store.studied_topics())

            state = await store.get_state()
            self.assertEqual(float(state.get("need") or 0), 0.0)
            await store.set_state(0.7)
            self.assertAlmostEqual(float((await store.get_state())["need"]), 0.7, places=3)
            await store.set_state(0.2, last_study_at=time.time(), studied=True)
            state = await store.get_state()
            self.assertAlmostEqual(float(state["need"]), 0.2, places=3)
            self.assertEqual(int(state["studies_total"]), 1)

            one = await store.recent_learnings(1)
            self.assertTrue(await store.delete_learning(int(one[0]["id"])))
            self.assertEqual(len(await store.recent_learnings(5)), 1)
            os.remove(tmp)

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
