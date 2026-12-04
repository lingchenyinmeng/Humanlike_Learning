"""工具策略：默认白/黑名单可配；全开放时不受限制。"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.dirname(ROOT))
sys.path.insert(0, ROOT)

from astrbot.core.agent.tool import FunctionTool, ToolSet  # noqa: E402


async def noop(event, **kw):
    return "ok"


class _Mgr:
    def __init__(self, names):
        ts = ToolSet()
        for n in names:
            ts.add_tool(FunctionTool(name=n, description="x",
                                     parameters={"type": "object", "properties": {}},
                                     handler=noop))
        self._ts = ts

    def get_full_tool_set(self):
        return self._ts


class _Ctx:
    def __init__(self, names):
        self._mgr = _Mgr(names)

    def get_using_provider(self):
        return None

    def get_config(self):
        return {}

    def get_llm_tool_manager(self):
        return self._mgr


def _plugin(names, conf):
    from Humanlike_Learning.main import HumanLikeLearning

    p = HumanLikeLearning(_Ctx(names), conf)
    p.db_path = os.path.join(tempfile.gettempdir(), "hll_policy.db")
    p.data_dir = tempfile.gettempdir()
    return p


ALL_TOOLS = ["web_search_x", "delete_all", "learn_about", "send_message_to_user", "bilibili_search"]


class TestToolPolicy(unittest.TestCase):
    def test_default_policy_filters(self):
        p = _plugin(ALL_TOOLS, {"use_tools": True})
        got = sorted(t.name for t in p._build_toolset().tools)
        self.assertIn("web_search_x", got)
        self.assertIn("bilibili_search", got)
        self.assertNotIn("delete_all", got)
        self.assertNotIn("send_message_to_user", got)

    def test_allow_all(self):
        p = _plugin(ALL_TOOLS, {"use_tools": True, "allow_all_tools": True})
        got = sorted(t.name for t in p._build_toolset().tools)
        self.assertEqual(got, sorted(ALL_TOOLS))

    def test_custom_deny(self):
        p = _plugin(ALL_TOOLS, {"use_tools": True, "deny_tools": "bilibili"})
        got = sorted(t.name for t in p._build_toolset().tools)
        self.assertNotIn("bilibili_search", got)
        self.assertIn("web_search_x", got)

    def test_custom_allow(self):
        p = _plugin(ALL_TOOLS, {"use_tools": True, "allowed_tools": "bilibili"})
        got = sorted(t.name for t in p._build_toolset().tools)
        self.assertEqual(got, ["bilibili_search"])


if __name__ == "__main__":
    unittest.main()
