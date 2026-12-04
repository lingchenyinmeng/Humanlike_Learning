"""学习提示词带上「她当时缺什么」。"""
from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.dirname(ROOT))
sys.path.insert(0, ROOT)

from Humanlike_Learning.core import learning as L  # noqa: E402


class TestHint(unittest.TestCase):
    def test_hint_in_prompt(self):
        _, prompt = L.build_study_prompt(
            "什么是零知识证明", hint="它跟普通加密的区别在哪"
        )
        self.assertIn("你当时答不上来", prompt)
        self.assertIn("它跟普通加密的区别在哪", prompt)
        self.assertIn("这道题是怎么来的", prompt)

    def test_no_hint(self):
        _, prompt = L.build_study_prompt("猫为什么喜欢纸箱")
        self.assertNotIn("这道题是怎么来的", prompt)

    def test_hint_with_depth(self):
        _, prompt = L.build_study_prompt(
            "什么是零知识证明",
            depth=L.DEPTH_DEEP,
            previous=[{"topic": "什么是零知识证明", "content": "只知道是个证明"}],
            round_no=2,
            hint="零知识的定义",
        )
        self.assertIn("深度学习", prompt)
        self.assertIn("零知识的定义", prompt)


if __name__ == "__main__":
    unittest.main()
