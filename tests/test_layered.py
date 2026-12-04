"""学习分层：初次 / 再学习 / 深度学习，以及频率催学。"""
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

from Humanlike_Learning.core import learning as L  # noqa: E402
from Humanlike_Learning.core.store import LearningStore  # noqa: E402


class TestDepthPrompt(unittest.TestCase):
    def test_initial_has_no_depth_extra(self):
        _, prompt = L.build_study_prompt("猫为什么喜欢纸箱")
        self.assertNotIn("再学习", prompt)
        self.assertNotIn("深度学习", prompt)

    def test_relearn_mentions_previous(self):
        _, prompt = L.build_study_prompt(
            "猫为什么喜欢纸箱",
            depth=L.DEPTH_RELEARN,
            previous=[{"topic": "猫为什么喜欢纸箱", "content": "以前说是因为暖和"}],
        )
        self.assertIn("再学习", prompt)
        self.assertIn("以前说是因为暖和", prompt)

    def test_deep_asks_for_mechanism(self):
        _, prompt = L.build_study_prompt(
            "猫为什么喜欢纸箱",
            depth=L.DEPTH_DEEP,
            previous=[{"topic": "猫为什么喜欢纸箱", "content": "封闭空间有安全感"}],
        )
        self.assertIn("深度学习", prompt)
        self.assertIn("机制", prompt)
        self.assertIn("反例", prompt)

    def test_round_tail(self):
        _, prompt = L.build_study_prompt("x", depth=L.DEPTH_DEEP, round_no=3)
        self.assertIn("第 3 轮", prompt)

    def test_depth_label(self):
        self.assertEqual(L.depth_label(L.DEPTH_INITIAL, 1), "初次学习")
        self.assertEqual(L.depth_label(L.DEPTH_RELEARN, 2), "再学习·第2轮")
        self.assertEqual(L.depth_label(L.DEPTH_DEEP, 3), "深度学习·第3轮")


class TestParseDepth(unittest.TestCase):
    def test_confidence_and_next_question(self):
        raw = (
            '{"topic":"t","kind":"knowledge","notes":["a"],"opinion":"不错",'
            '"confidence":0.82,"next_question":"为什么封闭空间有效？"}'
        )
        got = L.parse_study(raw)
        self.assertEqual(got["confidence"], 0.82)
        self.assertIn("封闭空间", got["next_question"])

    def test_confidence_clamped(self):
        got = L.parse_study('{"notes":["a"],"confidence":3}')
        self.assertEqual(got["confidence"], 1.0)


class TestStoreDepth(unittest.TestCase):
    def test_find_similar(self):
        async def run():
            p = os.path.join(tempfile.gettempdir(), "lrn_depth.db")
            if os.path.exists(p):
                os.remove(p)
            s = LearningStore(p)
            await s.initialize()
            await s.add_learning("猫为什么喜欢纸箱", "封闭空间有安全感")
            found = await s.find_similar_learning("猫为什么喜欢纸箱呢")
            self.assertIsNotNone(found)
            self.assertIsNone(await s.find_similar_learning("量子力学是什么"))
            os.remove(p)

        asyncio.run(run())

    def test_depth_stats_and_relearn(self):
        async def run():
            p = os.path.join(tempfile.gettempdir(), "lrn_depth2.db")
            if os.path.exists(p):
                os.remove(p)
            s = LearningStore(p)
            await s.initialize()
            lid = await s.add_learning("A", "a", depth="initial", confidence=0.4)
            await s.add_learning("A", "a2", depth="relearn", parent_id=lid, round_no=2)
            await s.add_learning("B", "b", depth="deep", round_no=3)
            stats = await s.depth_stats()
            self.assertEqual(stats["initial"], 1)
            self.assertEqual(stats["relearn"], 1)
            self.assertEqual(stats["deep"], 1)
            await s.mark_relearned(lid, 0.9)
            row = await s.get_learning(lid)
            self.assertGreaterEqual(float(row["confidence"]), 0.9)
            os.remove(p)

        asyncio.run(run())


class TestFormatBlock(unittest.TestCase):
    def test_depth_tag_and_stats(self):
        block = L.format_block(
            [
                {"topic": "A", "content": "a", "opinion": "好", "depth": "relearn", "round": 2},
                {"topic": "B", "content": "b", "opinion": "", "depth": "initial", "round": 1},
            ],
            depth_stats={"initial": 3, "relearn": 1, "deep": 1},
            need=0.7,
        )
        self.assertIn("再学习", block)
        self.assertIn("深度学习 1 条", block)
        self.assertIn("求知欲 70%", block)

    def test_empty(self):
        self.assertEqual(L.format_block([]), "")


if __name__ == "__main__":
    unittest.main()
