"""从人格插件读内驱/外驱。"""
from __future__ import annotations

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.dirname(ROOT))
sys.path.insert(0, ROOT)

from Humanlike_Learning.core import drives_bridge as D  # noqa: E402

DRIVES = {
    "internal": [
        {"key": "fear_tool", "name": "不想被当成工具", "weight": 0.52,
         "wants": "我到底算什么（工具还是人）"},
        {"key": "curiosity", "name": "想知道更多", "weight": 0.30, "wants": "好奇的事"},
    ],
    "external": [
        {"key": "recent_event", "name": "最近发生的事", "weight": 0.60,
         "wants": "最近这些事串起来说明了什么"},
    ],
}


class TestWants(unittest.TestCase):
    def test_sorted_by_weight(self):
        got = D.wants(DRIVES, 3)
        self.assertEqual(got[0], "最近这些事串起来说明了什么")
        self.assertEqual(len(got), 3)

    def test_limit(self):
        self.assertEqual(len(D.wants(DRIVES, 1)), 1)

    def test_dedup(self):
        d = {"internal": [{"weight": 0.5, "wants": "同一个"}],
             "external": [{"weight": 0.9, "wants": "同一个"}]}
        self.assertEqual(D.wants(d, 3), ["同一个"])

    def test_empty(self):
        self.assertEqual(D.wants({}, 3), [])
        self.assertEqual(D.wants({"internal": [{"weight": 1}]}, 3), [])


class TestHint(unittest.TestCase):
    def test_hint(self):
        hint = D.format_hint(DRIVES)
        self.assertIn("不想被当成工具", hint)

    def test_hint_empty(self):
        self.assertEqual(D.format_hint({}), "")

    def test_hint_trim(self):
        d = {"internal": [{"name": "很长的名字" * 10, "weight": 0.9}]}
        self.assertLessEqual(len(D.format_hint(d, max_chars=20)), 20)


if __name__ == "__main__":
    unittest.main()
