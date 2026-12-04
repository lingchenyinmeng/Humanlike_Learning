"""类人学习：给她一条自己的求知线。

思路：人格要「完备」，光靠从对话里归纳还不够——那长出来的是别人眼里的她。
再加一条内驱：**她自己想知道点什么**。

- 需求（need）随时间涨，攒到阈值就去学一件事；
- 学完落回低值，学到的连同「她自己的看法」一起存下来；
- 最近学的会注入上下文，聊到时能顺口提起；
- 聊天里遇到不懂的，她还能调工具当场学一次，不必不懂装懂。

只学见识，不碰价值观和底线；每天有上限，学不到就跳过。
"""
from __future__ import annotations

import asyncio
import os
import re
import time
from typing import Any

import aiosqlite

from astrbot.api import logger, AstrBotConfig
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star, StarTools, register

from astrbot.core.agent.message import AssistantMessageSegment, ToolCallMessageSegment
from astrbot.core.agent.run_context import ContextWrapper
from astrbot.core.agent.tool import ToolSet
from astrbot.core.astr_agent_context import AstrAgentContext, AgentContextWrapper
from astrbot.core.astr_agent_tool_exec import FunctionToolExecutor
from astrbot.core.provider.entities import ToolCallsResult

from .core import drives_bridge as drives_mod
from .core import learning as learning_mod
from .core.params import SCOPE_LEARNING, ParamStore
from .core.store import LearningStore

PLUGIN_NAME = "Humanlike_Learning"


@register(
    PLUGIN_NAME,
    "他",
    "给她一条自己的求知线：攒够了就自己去学一件事，学到的连看法一起记住",
    "1.8.2",
)
class HumanLikeLearning(Star):
    def __init__(self, context: Context, config: AstrBotConfig | None = None) -> None:
        super().__init__(context)
        self.conf: dict[str, Any] = dict(config or {})
        self.data_dir = str(StarTools.get_data_dir(PLUGIN_NAME))
        self.db_path = os.path.join(self.data_dir, "learning.db")
        self.store: LearningStore | None = None
        self._task: asyncio.Task | None = None
        self._last_block_ts = 0.0
        self._block_cache = ""
        # 同一时间只学一件事，别让定时循环和聊天抢
        self._study_lock = asyncio.Lock()
        self._bg_tasks: set[asyncio.Task] = set()
        self.params = ParamStore(self.data_dir, SCOPE_LEARNING)
        self._eff_params: dict = {}
        self._params_ts = 0.0
        self._studying_topic = ""

    # ---------- 生命周期 ----------

    async def initialize(self) -> None:
        try:
            self.store = LearningStore(self.db_path)
            await self.store.initialize()
            logger.info(f"[human_like_learn] 学习库就绪: {self.db_path}")
        except Exception as e:
            logger.warning(f"[human_like_learn] 学习库初始化失败: {e!r}")
            self.store = None
            return
        try:
            await self._refresh_params()
        except Exception:
            pass
        # 面板 API（页面在 views/dashboard/）
        try:
            from .core.page_api import PageApi

            self.page_api = PageApi(self)
            self.page_api.register_routes()
            logger.info("[human_like_learn] 面板 API 已注册")
        except Exception as e:
            logger.warning(f"[human_like_learn] 面板 API 注册失败（不影响学习）: {e!r}")
        try:
            self._task = asyncio.create_task(self._loop())
        except Exception as e:
            logger.warning(f"[human_like_learn] 启动学习循环失败: {e!r}")

    async def terminate(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None
        logger.info("[human_like_learn] 已停止")

    # ---------- 配置快捷读取 ----------

    async def _refresh_params(self) -> None:
        now = time.time()
        if now - self._params_ts < 60:
            return
        try:
            self._eff_params = await self.params.all_effective(
                {
                    "need_threshold": self.conf.get("need_threshold", 0.6),
                    "growth_per_hour": self.conf.get("growth_per_hour", 0.05),
                    "daily_cap": self.conf.get("daily_cap", 3),
                    "inject_count": self.conf.get("inject_count", 2),
                }
            )
            self._params_ts = now
        except Exception as e:
            logger.debug(f"[human_like_learn] 读共享参数失败: {e!r}")

    def _cfg_bool(self, key: str, default: bool) -> bool:
        v = self.conf.get(key, default)
        if isinstance(v, str):
            return v.strip().lower() in ("1", "true", "yes", "on")
        return bool(v)

    def _cfg_float(self, key: str, default: float) -> float:
        try:
            return float(self._eff_params.get(key, self.conf.get(key, default)) or default)
        except (TypeError, ValueError):
            return default

    def _cfg_int(self, key: str, default: int) -> int:
        try:
            return int(self._eff_params.get(key, self.conf.get(key, default)) or default)
        except (TypeError, ValueError):
            return default

    def _bot_name(self) -> str:
        name = str(self.conf.get("bot_name") or "").strip()
        if name:
            return name
        try:
            cfg = self.context.get_config() or {}
            for p in cfg.get("persona", []) or []:
                if isinstance(p, dict) and p.get("name"):
                    return str(p["name"])
        except Exception:
            pass
        return "我"

    # ---------- 记忆库（只读，用来找题目） ----------

    def _memory_db(self) -> str:
        explicit = str(self.conf.get("memory_db_path") or "").strip()
        if explicit and os.path.exists(explicit):
            return explicit
        try:
            root = os.path.dirname(self.data_dir)  # .../plugin_data
            cand = os.path.join(
                root, "Humanlike_Memory", "memory.db"
            )
            if os.path.exists(cand):
                return cand
        except Exception:
            pass
        return ""

    async def _curiosity_topics(self, limit: int = 40) -> list[str]:
        if not self._cfg_bool("use_memory_curiosity", True):
            return []
        path = self._memory_db()
        if not path:
            return []
        try:
            uri = f"file:{path.replace(os.sep, '/')}?mode=ro"
            async with aiosqlite.connect(uri, uri=True) as db:
                db.row_factory = aiosqlite.Row
                cur = await db.execute(
                    "SELECT content FROM atoms "
                    "WHERE status IN ('active','candidate') "
                    "AND (emotion = 'curiosity' OR content LIKE '%为什么%') "
                    "AND (content LIKE '%为什么%' OR content LIKE '%怎么%' "
                    "OR content LIKE '%是什么%' OR content LIKE '%吗%' "
                    "OR content LIKE '%？%') "
                    "ORDER BY importance DESC, said_at DESC LIMIT ?",
                    (max(1, int(limit)),),
                )
                rows = await cur.fetchall()
            return [learning_mod.sanitize_topic(r["content"]) for r in rows]
        except Exception as e:
            logger.debug(f"[human_like_learn] 读记忆库失败: {e!r}")
            return []

    # ---------- 学习 ----------

    def _pool(self) -> list[str]:
        raw = str(self.conf.get("topics") or "")
        items = [x.strip() for x in raw.replace("；", ",").replace(";", ",").split(",")]
        items = [x for x in items if x]
        return items or list(learning_mod.DEFAULT_TOPICS)

    # ---------- 选题：先看人格推过来的劲头 ----------

    async def _drive_topics(self, limit: int = 3) -> list[str]:
        """读人格插件的内驱/外驱，换算成想学的题目。"""
        if not self._cfg_bool("use_drives", True):
            return []
        path = str(self.conf.get("personality_db_path") or "").strip()
        if not path or not os.path.exists(path):
            path = drives_mod.personality_db(self.data_dir)
        data = await drives_mod.read_drives(path)
        self._drives_hint = drives_mod.format_hint(data)
        return drives_mod.wants(data, limit)

    async def _frequency_topics(self, limit: int = 3) -> list[str]:
        """反复出现、但还没弄明白的概念——频率够高就来刺激学习。"""
        if not self._cfg_bool("freq_study_enabled", True):
            return []
        path = self._memory_db()
        if not path:
            return []
        try:
            async with aiosqlite.connect(path, timeout=8) as db:
                await db.execute("PRAGMA busy_timeout = 5000")
                cur = await db.execute(
                    "SELECT content FROM knowledge WHERE mention_count >= ? "
                    "AND confidence <= ? ORDER BY mention_count DESC, last_mention_at DESC "
                    "LIMIT ?",
                    (
                        max(1, self._cfg_int("freq_mention_threshold", 3)),
                        self._cfg_float("freq_conf_threshold", 0.65),
                        max(1, int(limit)),
                    ),
                )
                rows = await cur.fetchall()
        except Exception as e:
            logger.debug(f"[human_like_learn] 读频率失败: {e!r}")
            return []
        out: list[str] = []
        for (content,) in rows:
            topic = str(content or "").split("：")[0].strip()
            if 4 <= len(topic) <= 60:
                out.append(topic)
        return out

    async def _unknown_topics(self, limit: int = 3) -> list[str]:
        """记忆插件里「她答不上来」的事——优先拿去学。"""
        if not self._cfg_bool("unknown_priority", True):
            return []
        path = self._memory_db()
        if not path:
            return []
        min_asked = max(1, self._cfg_int("unknown_min_asked", 2))
        try:
            async with aiosqlite.connect(path, timeout=8) as db:
                await db.execute("PRAGMA busy_timeout = 5000")
                cur = await db.execute(
                    "SELECT topic, asked_count FROM unknowns WHERE status = 'open' "
                    "AND asked_count >= ? ORDER BY asked_count DESC, last_asked_at DESC "
                    "LIMIT ?",
                    (min_asked, max(1, int(limit))),
                )
                rows = await cur.fetchall()
        except Exception as e:
            logger.debug(f"[human_like_learn] 读 unknowns 失败: {e!r}")
            return []
        out: list[str] = []
        for topic, n in rows:
            t = str(topic or "").strip()
            if 3 <= len(t) <= 80:
                out.append(t)
        return out

    async def _unknown_hint(self, topic: str) -> str:
        """这条题目是被问住过的：把她当时缺的东西拿出来当学习提示。"""
        path = self._memory_db()
        t = str(topic or "").strip()
        if not path or not t:
            return ""
        try:
            async with aiosqlite.connect(path, timeout=8) as db:
                await db.execute("PRAGMA busy_timeout = 5000")
                cur = await db.execute(
                    "SELECT missing, note, confidence FROM unknowns "
                    "WHERE status = 'open' AND (topic = ? OR topic LIKE ?) "
                    "ORDER BY asked_count DESC LIMIT 1",
                    (t, f"%{t[:20]}%"),
                )
                row = await cur.fetchone()
        except Exception:
            return ""
        if not row:
            return ""
        missing, note, conf = row
        bits = [str(x).strip() for x in (missing, note) if str(x or "").strip()]
        return "；".join(bits)[:160]

    async def _resolve_unknown(self, topic: str) -> None:
        """学会了：记忆库那边把「不知道」标成已解决。"""
        path = self._memory_db()
        if not path:
            return
        t = str(topic or "").strip()
        if not t:
            return
        try:
            async with aiosqlite.connect(path, timeout=8) as db:
                await db.execute("PRAGMA busy_timeout = 5000")
                await db.execute(
                    "UPDATE unknowns SET status = 'resolved', resolved_at = ? "
                    "WHERE status = 'open' AND (topic = ? OR topic LIKE ?)",
                    (time.time(), t, f"%{t[:24]}%"),
                )
                await db.commit()
        except Exception as e:
            logger.debug(f"[human_like_learn] 标记已学会失败: {e!r}")

    async def _pick_topic(self) -> str:
        """挑一个要学的题目；把来源记在 self._last_topic_source。"""
        if self.store is None:
            return ""
        self._last_topic_source = ""
        try:
            seen = await self.store.studied_topics(200)
        except Exception:
            seen = set()
        # 冷却中的题（失败太多次）先跳过
        try:
            cooling = await self.store.cooling_topics(
                fails=self._cfg_int("fail_threshold", 3),
                hours=self._cfg_float("fail_backoff_hours", 6.0),
            )
        except Exception:
            cooling = set()

        def _fresh(cands: list[str]) -> list[str]:
            out = []
            for c in cands:
                if any(c == x or (len(x) > 3 and x[:6] in c) for x in cooling):
                    continue
                out.append(c)
            return out

        def _take(cands: list[str], skip_seen: bool, source: str) -> str:
            topic = learning_mod.pick_topic(
                _fresh(cands), [], seen=(seen if skip_seen else set())
            )
            if topic:
                self._last_topic_source = source
            return topic

        # 优先级：她答不上来的 > 人格驱动力 > 反复出现没弄懂 > 没吃透的旧知识 > 好奇记忆 > 话题池
        unknown = await self._unknown_topics()
        topic = unknown and _take(unknown, False, "unknown")
        if topic:
            logger.info(f"[human_like_learn] 因为不知道才学：{topic[:40]}")
            return topic
        driven = await self._drive_topics()
        topic = driven and _take(driven, True, "drives")
        if topic:
            return topic
        freq = await self._frequency_topics()
        topic = freq and _take(freq, True, "frequency")
        if topic:
            logger.info(f"[human_like_learn] 频率催学：{topic[:40]}")
            return topic
        # 学过但没吃透、放了一阵的：再学一遍
        try:
            stale = await self.store.findstale_learnings(
                days=self._cfg_float("stale_days", 7.0),
                max_conf=self._cfg_float("stale_conf", 0.7),
            )
        except Exception:
            stale = []
        stale_topics = [str(r.get("topic") or "") for r in stale if r.get("topic")]
        topic = stale_topics and _take(stale_topics, False, "stale")
        if topic:
            logger.info(f"[human_like_learn] 没吃透，复习：{topic[:40]}")
            return topic
        curiosities = await self._curiosity_topics()
        topic = _take(curiosities, True, "curiosity")
        if topic:
            return topic
        topic = _take(self._pool(), True, "pool")
        return topic or ""

    def _provider(self):
        pid = str(self.conf.get("provider_id") or "").strip()
        try:
            if pid:
                return self.context.get_provider_by_id(pid)
        except Exception as e:
            logger.debug(f"[human_like_learn] 取指定模型失败: {e!r}")
        try:
            return self.context.get_using_provider()
        except Exception:
            return None

    # ---------- 工具权限：学习时可以动用能动用的工具 ----------

    # 默认只放「查资料 / 翻记忆」这类，不放会改东西、会发消息、会动电脑的
    _DEFAULT_ALLOW = (
        "web_search", "web", "search", "bilibili", "recall_memory", "recall_detail",
        "who_is", "memory_status", "history_index", "read_saved", "who_said",
        "person_profile", "my_learnings", "my_opinion", "chat_stats",
    )
    _DEFAULT_DENY = (
        "delete", "remove", "write", "edit", "shell", "exec", "restart", "upload",
        "download", "send_", "click", "keyboard", "mouse", "screen", "install",
        "uninstall", "publish", "reload", "control_", "record_spending",
    )

    def _split_patterns(self, raw: str) -> list[str]:
        items = re.split(r"[,，;；\s]+", str(raw or ""))
        return [x.strip().lower() for x in items if x.strip()]

    def _build_toolset(self) -> ToolSet:
        """按白名单/黑名单从 AstrBot 的工具池里挑一批。"""
        try:
            full = self.context.get_llm_tool_manager().get_full_tool_set()
        except Exception as e:
            logger.debug(f"[human_like_learn] 取工具池失败: {e!r}")
            return ToolSet()
        if self._cfg_bool("allow_all_tools", False):
            # 全开放：学习时能摸到什么工具就用什么（出了事自己担）
            return full
        allow = self._split_patterns(str(self.conf.get("allowed_tools") or "")) or list(
            self._DEFAULT_ALLOW
        )
        deny = self._split_patterns(str(self.conf.get("deny_tools") or "")) or list(
            self._DEFAULT_DENY
        )
        ts = ToolSet()
        for tool in getattr(full, "tools", []) or []:
            name = str(getattr(tool, "name", "") or "")
            if not name:
                continue
            low = name.lower()
            if any(d in low for d in deny):
                continue
            if not any(a in low for a in allow):
                continue
            ts.add_tool(tool)
        return ts

    def _agent_ctx(self, event: AstrMessageEvent | None):
        """工具的执行上下文。

        工具要靠 event 才能跑（发消息、拿会话信息），所以：
        - 聊天里触发 → 用真 event；
        - 后台自学 → 用最近一次见过的 event（还能查网页/翻记忆）；
        - 一次都没见过 → 不用工具，退回纯模型学。
        """
        ev = event or getattr(self, "_last_event", None)
        if ev is None:
            return None
        try:
            return AgentContextWrapper(
                context=AstrAgentContext(context=self.context, event=ev)
            )
        except Exception as e:
            logger.debug(f"[human_like_learn] 构造工具上下文失败: {e!r}")
            return None

    def _tools_for_study(self, limit: int = 10) -> tuple[int, list[str]]:
        try:
            full = self.context.get_llm_tool_manager().get_full_tool_set()
        except Exception:
            return 0, []
        tools = list(getattr(full, "tools", []) or [])
        names = [str(getattr(t, "name", "") or "") for t in tools]
        return len(tools), [n for n in names if n][:limit]

    @staticmethod
    def _tool_text(result: Any) -> str:
        """把工具返回值压成一段文本。"""
        if result is None:
            return ""
        if isinstance(result, str):
            return result
        content = getattr(result, "content", None)
        if content:
            parts = []
            for c in content:
                t = getattr(c, "text", None)
                if t:
                    parts.append(str(t))
            if parts:
                return "\n".join(parts)
        if hasattr(result, "get_plain_text"):
            try:
                return str(result.get_plain_text())
            except Exception:
                pass
        return str(result)

    async def _run_tool(self, tool, ctx, args: dict) -> str:
        """执行一个工具，返回文本结果。"""
        outs: list[str] = []
        try:
            async for r in FunctionToolExecutor.execute(tool, ctx, **(args or {})):
                text = self._tool_text(r)
                if text:
                    outs.append(text)
        except Exception as e:
            return f"（这个工具现在用不了：{e.__class__.__name__}）"
        return "\n".join(outs)[:1500] or "（工具没有返回内容）"

    async def _study_with_tools(
        self,
        topic: str,
        event: AstrMessageEvent | None = None,
        *,
        source: str = "self",
        depth: dict | None = None,
    ) -> dict | None:
        """学一次（带锁 + 计时 + 成功/失败记账）。

        同一时间只允许一件；正在学时别的请求直接跳过，避免同一题被学两遍。
        """
        topic = str(topic or "").strip()
        if not topic or self.store is None:
            return None
        if self._study_lock.locked():
            logger.info("[human_like_learn] 手上还有一件没学完，这次先跳过")
            return None
        started = time.time()
        got: dict | None = None
        async with self._study_lock:
            self._studying_topic = topic
            try:
                got = await self._study_with_tools_impl(
                    topic, event, source=source, depth=depth
                )
            finally:
                self._studying_topic = ""
        elapsed = int((time.time() - started) * 1000)
        depth_name = str(
            (got or {}).get("depth") or (depth or {}).get("depth") or ""
        )
        if got:
            try:
                await self.store.record_run(
                    topic,
                    depth=depth_name,
                    ok=True,
                    rounds=int(got.get("rounds") or 0),
                    tools=len(got.get("used_tools") or []),
                    elapsed_ms=elapsed,
                )
            except Exception:
                pass
        else:
            try:
                await self.store.bump_fail(topic, "没学成")
                await self.store.record_run(
                    topic, depth=depth_name, ok=False, elapsed_ms=elapsed,
                    note="没学成",
                )
            except Exception:
                pass
        return got

    async def _study_with_tools_impl(
        self,
        topic: str,
        event: AstrMessageEvent | None = None,
        *,
        source: str = "self",
        depth: dict | None = None,
    ) -> dict | None:
        """带工具地学一次：让模型自己决定查什么、翻什么。

        任何一步不顺就退回「纯模型学一次」，不让学习卡死。
        """
        depth = depth or await self._decide_depth(topic)
        if not self._cfg_bool("use_tools", True):
            return await self._study_once(topic, source=source, depth=depth)
        toolset = self._build_toolset()
        if toolset.empty():
            return await self._study_once(topic, source=source, depth=depth)
        provider = self._provider()
        if provider is None:
            return await self._study_once(topic, source=source, depth=depth)

        hint = str(depth.get("hint") or "") or await self._unknown_hint(topic)
        sys_p, user_p = learning_mod.build_study_prompt(
            topic,
            self._bot_name(),
            depth=str(depth.get("depth") or learning_mod.DEPTH_INITIAL),
            previous=depth.get("previous"),
            round_no=int(depth.get("round") or 1),
            hint=hint,
        )
        try:
            total, names = self._tools_for_study()
            if total:
                sys_p = (
                    f"{sys_p}\n\n[你手上的工具] 一共 {total} 个，比如："
                    f"{('、'.join(names))}……\n（要查就去查，不用问别人。）"
                )
        except Exception:
            pass
        run_ctx = self._agent_ctx(event)
        if run_ctx is None:
            # 一次消息都没见过 → 工具没法用，退回纯模型
            return await self._study_once(topic, source=source, depth=depth)
        timeout = self._cfg_float("study_timeout", 40)
        used: list[str] = []
        srcs: list[str] = []
        try:
            resp = await asyncio.wait_for(
                provider.text_chat(
                    prompt=user_p, system_prompt=sys_p, contexts=[], func_tool=toolset
                ),
                timeout=timeout,
            )
        except Exception as e:
            logger.debug(f"[human_like_learn] 带工具学习失败，退回纯模型: {e!r}")
            return await self._study_once(topic, source=source, depth=depth)

        rounds = 0
        base_rounds = max(1, self._cfg_int("study_tool_rounds", 3))
        # 深挖多给两轮工具，再学习多给一轮
        if str(depth.get("depth") or "") == learning_mod.DEPTH_DEEP:
            base_rounds += 2
        elif str(depth.get("depth") or "") == learning_mod.DEPTH_RELEARN:
            base_rounds += 1
        max_rounds = base_rounds
        while getattr(resp, "tools_call_name", None) and rounds < max_rounds:
            names = list(resp.tools_call_name or [])
            args_list = list(resp.tools_call_args or [])
            ids = list(resp.tools_call_ids or [])
            blocks: list[ToolCallMessageSegment] = []
            for i, name in enumerate(names):
                args = args_list[i] if i < len(args_list) else {}
                cid = ids[i] if i < len(ids) else f"call_{rounds}_{i}"
                tool = toolset.get_tool(name)
                if tool is None:
                    out = f"没有这个工具：{name}"
                else:
                    try:
                        out = await asyncio.wait_for(
                            self._run_tool(tool, run_ctx, args or {}),
                            timeout=self._cfg_float("study_tool_timeout", 20),
                        )
                        used.append(name)
                        if len(srcs) < 6:
                            srcs.append(f"{name}: {str(out)[:60]}")
                    except Exception as e:
                        out = f"（这个工具现在用不了：{e.__class__.__name__}）"
                blocks.append(
                    ToolCallMessageSegment(content=str(out)[:1500], tool_call_id=cid)
                )
            try:
                tcr = ToolCallsResult(
                    tool_calls_info=AssistantMessageSegment(
                        tool_calls=resp.to_openai_tool_calls_model(), content=None
                    ),
                    tool_calls_result=blocks,
                )
                resp = await asyncio.wait_for(
                    provider.text_chat(
                        prompt=None,
                        system_prompt=sys_p,
                        contexts=[],
                        func_tool=toolset,
                        tool_calls_result=tcr,
                    ),
                    timeout=timeout,
                )
            except Exception as e:
                logger.debug(f"[human_like_learn] 工具回灌失败，退回纯模型: {e!r}")
                return await self._study_once(topic, source=source, depth=depth)
            rounds += 1

        raw = str(getattr(resp, "completion_text", "") or "")
        parsed = learning_mod.parse_study(raw)
        if not parsed:
            return await self._study_once(topic, source=source, depth=depth)
        if used:
            parsed["used_tools"] = used[:6]
        depth = dict(depth or {})
        depth["sources"] = srcs
        depth["rounds"] = rounds
        depth["evidence_n"] = len(used)
        depth["topic_source"] = str(getattr(self, "_last_topic_source", "") or "")
        if str(depth.get("depth") or "") == learning_mod.DEPTH_DEEP:
            parsed = await self._verify_deep(topic, parsed)
        return await self._save_study(topic, parsed, source=source, depth=depth)

    async def _feed_knowledge(
        self,
        topic: str,
        content: str,
        opinion: str = "",
        *,
        kind: str = "knowledge",
        subject: str = "",
        confidence: float = 0.75,
        depth: int = 0,
    ) -> None:
        """把学到的写进记忆插件的知识库（等于「学完记住了」）。

        同一条知识再学/深挖时：不重复插一条，而是把原来那条的把握和深度提上去。
        """
        if not self._cfg_bool("feed_memory", True):
            return
        path = self._memory_db()
        if not path:
            return
        cat = {"knowledge": "subject", "person": "person", "skill": "skill"}.get(
            str(kind or ""), "subject"
        )
        text = f"{topic}：{content}" if topic else content
        if opinion:
            text += f"（我的看法：{opinion}）"
        try:
            conf = max(0.0, min(1.0, float(confidence or 0.75)))
        except (TypeError, ValueError):
            conf = 0.75
        try:
            async with aiosqlite.connect(path, timeout=10) as db:
                await db.execute("PRAGMA busy_timeout = 8000")
                # 已经学过的同一条：更新而不是再插一条
                cur = await db.execute(
                    "SELECT id FROM knowledge WHERE source = 'learning' AND content LIKE ? "
                    "ORDER BY id DESC LIMIT 1",
                    (f"{str(topic or '')[:40]}：%",),
                )
                row = await cur.fetchone()
                if row and topic:
                    await db.execute(
                        "UPDATE knowledge SET content = ?, confidence = MAX(confidence, ?), "
                        "depth = MAX(depth, ?) WHERE id = ?",
                        (text[:500], conf, int(depth or 0), int(row[0])),
                    )
                else:
                    await db.execute(
                        "INSERT INTO knowledge(category, subject, content, source, "
                        "confidence, created_at, depth) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            cat,
                            str(subject or "")[:40],
                            text[:500],
                            "learning",
                            conf,
                            time.time(),
                            int(depth or 0),
                        ),
                    )
                await db.commit()
            logger.info(f"[human_like_learn] 已写进知识库（{cat}，把握 {conf:.2f}）：{topic[:30]}")
        except Exception as e:
            logger.debug(f"[human_like_learn] 写知识库失败（记忆插件没装/表不存在）: {e!r}")

    # ---------- 学习分层：初次 / 再学习 / 深挖 ----------

    async def _decide_depth(self, topic: str) -> dict:
        """看这条以前学过没，决定这次是初次、再学还是深挖。"""
        out = {
            "depth": learning_mod.DEPTH_INITIAL,
            "round": 1,
            "parent_id": 0,
            "previous": [],
        }
        if not self._cfg_bool("layered_enabled", True) or self.store is None:
            return out
        try:
            same = await self.store.find_similar_learning(topic)
        except Exception:
            same = None
        if not same:
            return out
        prev = [same]
        try:
            older = await self.store.recent_learnings(30)
        except Exception:
            older = []
        for r in older:
            if r.get("id") != same.get("id") and str(r.get("topic") or "")[:16] in str(
                same.get("topic") or ""
            ):
                prev.append(r)
        round_no = int(same.get("round") or 1) + 1
        conf = float(same.get("confidence") or 0.5)
        depth = learning_mod.DEPTH_RELEARN
        max_depth_rounds = max(1, self._cfg_int("deep_rounds", 2))
        if round_no > max_depth_rounds and conf < 0.85:
            depth = learning_mod.DEPTH_DEEP
        # 上次学完自己写的「下一步」：这次优先答掉
        sub_goal = str(same.get("next_question") or "").strip()
        out.update(
            {
                "depth": depth,
                "round": round_no,
                "parent_id": int(same.get("id") or 0),
                "previous": prev,
                "sub_goal": sub_goal,
            }
        )
        return out

    async def _verify_deep(self, topic: str, parsed: dict) -> dict:
        """深挖的笔记入库前自查一遍：有没有跟已知矛盾、有没有没根据的话。"""
        if not self._cfg_bool("verify_deep", True):
            return parsed
        provider = self._provider()
        if provider is None:
            return parsed
        import json as _json

        notes = parsed.get("notes") or []
        prompt = (
            "你在写自己的学习笔记，写完自查一遍。\n"
            f"题目：{topic}\n"
            "笔记：\n" + "\n".join(f"- {n}" for n in notes) + "\n\n"
            "自查两点：\n"
            "1. 有没有明显没根据、或者跟自己前面说法矛盾的地方？\n"
            "2. 有没有把「猜测」写成「确定」？\n"
            "没有就原样返回；有就改掉那几条。\n"
            "只输出 JSON："
            '{"notes": ["…"], "changed": "改了什么（没改就空）"}'
        )
        try:
            resp = await asyncio.wait_for(
                provider.text_chat(prompt=prompt, contexts=[]),
                timeout=self._cfg_float("study_timeout", 40),
            )
            raw = str(getattr(resp, "completion_text", "") or "")
            i, j = raw.find("{"), raw.rfind("}")
            if i < 0 or j <= i:
                return parsed
            obj = _json.loads(raw[i: j + 1])
            fixed = [str(x).strip() for x in (obj.get("notes") or []) if str(x).strip()]
            if fixed and len(fixed) >= max(1, len(notes) - 2):
                parsed = dict(parsed)
                parsed["notes"] = fixed[:10]
                extra = str(obj.get("changed") or "").strip()
                if extra:
                    parsed["changed"] = (str(parsed.get("changed") or "") + "；自查：" + extra)[:200]
        except Exception as e:
            logger.debug(f"[human_like_learn] 深挖自查失败: {e!r}")
        return parsed

    async def _save_study(
        self, topic: str, parsed: dict, *, source: str = "self", depth: dict | None = None
    ) -> dict | None:
        if self.store is None:
            return None
        depth = depth or {}
        final_topic = str(parsed.get("topic") or "").strip() or topic
        depth_name = str(depth.get("depth") or learning_mod.DEPTH_INITIAL)
        # 深挖的笔记放宽，别把细节削掉
        limit = 1500 if depth_name == learning_mod.DEPTH_DEEP else 800
        notes = parsed.get("notes") or []
        if depth_name == learning_mod.DEPTH_DEEP:
            notes = notes[:10]
        content = "；".join(notes)[:limit]
        kind = str(parsed.get("kind") or "knowledge")
        subject = str(parsed.get("subject") or "")
        round_no = int(depth.get("round") or 1)
        parent_id = int(depth.get("parent_id") or 0)
        try:
            confidence = float(parsed.get("confidence") or 0.6)
        except (TypeError, ValueError):
            confidence = 0.6
        if depth_name == learning_mod.DEPTH_DEEP:
            confidence = min(1.0, confidence + 0.1)
        # 证据够多才敢自信：工具查到的条数少，就把把握往下压
        try:
            evidence_n = int(depth.get("evidence_n") or 0)
        except (TypeError, ValueError):
            evidence_n = 0
        if evidence_n == 0 and depth_name != learning_mod.DEPTH_INITIAL:
            confidence = max(0.2, confidence - 0.1)
        elif evidence_n >= 3:
            confidence = min(1.0, confidence + 0.05)
        try:
            await self.store.add_learning(
                final_topic,
                content,
                parsed.get("opinion", ""),
                changed=parsed.get("changed", ""),
                kind=kind,
                subject=subject,
                source=source,
                depth=depth_name,
                round_no=round_no,
                parent_id=parent_id,
                confidence=confidence,
                next_question=str(parsed.get("next_question") or ""),
                sources=depth.get("sources") or [],
                topic_source=str(depth.get("topic_source") or ""),
            )
        except Exception as e:
            logger.warning(f"[human_like_learn] 存学习失败: {e!r}")
            return None
        # 再学/深挖：原来那条的把握也抬一点
        if parent_id:
            try:
                await self.store.mark_relearned(parent_id, max(confidence, 0.7))
            except Exception:
                pass
        # 回馈记忆系统：写进知识库（带上深度和把握）
        await self._feed_knowledge(
            final_topic,
            content,
            parsed.get("opinion", ""),
            kind=kind,
            subject=subject,
            confidence=confidence,
            depth=round_no if depth_name != learning_mod.DEPTH_INITIAL else 0,
        )
        # 这条本来是「我不知道」：现在学会了，标掉
        try:
            await self._resolve_unknown(final_topic)
        except Exception:
            pass
        # 学会了就不再算失败过
        try:
            await self.store.clear_fail(final_topic)
        except Exception:
            pass
        # 「某人的习惯」这类，顺手更新记忆库的人物卡
        if kind == "person" and subject:
            try:
                await self._update_person_card(subject, final_topic, content)
            except Exception as e:
                logger.debug(f"[human_like_learn] 更新人物卡失败: {e!r}")
        extra = ""
        if parsed.get("used_tools"):
            extra = f"（用了 {', '.join(parsed['used_tools'][:3])}）"
        logger.info(
            f"[human_like_learn] {learning_mod.depth_label(depth_name, round_no)}"
            f"「{final_topic}」{extra}：{content[:40]}"
        )
        return {
            "topic": final_topic,
            **parsed,
            "depth": depth_name,
            "round": round_no,
            "rounds": int(depth.get("rounds") or 0),
        }

    async def _update_person_card(
        self, subject: str, topic: str, content: str
    ) -> None:
        """把学到的「某人的习惯」并进人物卡的 habits。"""
        path = self._memory_db()
        if not path:
            return
        key = str(subject or "").strip()[:40]
        if not key:
            return
        habit_key = "近况"
        value = f"{str(topic)[:40]}：{str(content)[:80]}"
        try:
            async with aiosqlite.connect(path, timeout=8) as db:
                await db.execute("PRAGMA busy_timeout = 5000")
                db.row_factory = aiosqlite.Row
                cur = await db.execute(
                    "SELECT habits FROM person_cards WHERE person_key = ?", (key,)
                )
                row = await cur.fetchone()
                habits: dict = {}
                if row:
                    try:
                        habits = json.loads(row["habits"] or "{}")
                    except Exception:
                        habits = {}
                    if not isinstance(habits, dict):
                        habits = {}
                habits[habit_key] = value[:120]
                await db.execute(
                    "INSERT INTO person_cards(person_key, name, habits, source, updated_at) "
                    "VALUES (?, ?, ?, 'learning', ?) "
                    "ON CONFLICT(person_key) DO UPDATE SET habits = excluded.habits, "
                    "updated_at = excluded.updated_at",
                    (key, key, json.dumps(habits, ensure_ascii=False), time.time()),
                )
                await db.commit()
        except Exception as e:
            logger.debug(f"[human_like_learn] 人物卡写入失败: {e!r}")

    async def _study_once(
        self, topic: str, *, source: str = "self", depth: dict | None = None
    ) -> dict | None:
        """纯模型学一次（没有工具时的兜底）。"""
        topic = str(topic or "").strip()
        if not topic or self.store is None:
            return None
        provider = self._provider()
        if provider is None:
            logger.debug("[human_like_learn] 没有可用的模型")
            return None
        depth = depth or {}
        hint = str(depth.get("hint") or "") or await self._unknown_hint(topic)
        sys_p, user_p = learning_mod.build_study_prompt(
            topic,
            self._bot_name(),
            depth=str(depth.get("depth") or learning_mod.DEPTH_INITIAL),
            previous=depth.get("previous"),
            round_no=int(depth.get("round") or 1),
            hint=hint,
        )
        try:
            resp = await asyncio.wait_for(
                provider.text_chat(prompt=user_p, system_prompt=sys_p, contexts=[]),
                timeout=self._cfg_float("study_timeout", 40),
            )
            raw = str(getattr(resp, "completion_text", "") or "")
        except Exception as e:
            logger.debug(f"[human_like_learn] 学习调用失败: {e!r}")
            return None
        parsed = learning_mod.parse_study(raw)
        if not parsed:
            logger.debug(f"[human_like_learn] 学习结果没解析出来: {raw[:80]}")
            return None
        depth = dict(depth or {})
        depth["rounds"] = 1
        depth["topic_source"] = str(getattr(self, "_last_topic_source", "") or "")
        return await self._save_study(topic, parsed, source=source, depth=depth)

    async def _process_requests(self) -> bool:
        """记忆插件递过来的「她不知道」：不等攒需求，马上去学。"""
        if self.store is None or not self._cfg_bool("enabled", True):
            return False
        if not self._cfg_bool("request_driven", True):
            return False
        if self._study_lock.locked():
            return False
        try:
            reqs = await self.store.pending_requests(limit=1)
        except Exception:
            return False
        if not reqs:
            return False
        req = reqs[0]
        topic = str(req.get("topic") or "").strip()
        rid = int(req.get("id") or 0)
        if not topic:
            await self.store.finish_request(rid, "skipped")
            return False
        self._last_topic_source = "request"
        got = await self._study_with_tools(topic)
        try:
            await self.store.finish_request(rid, "done" if got else "failed")
        except Exception:
            pass
        return bool(got)

    async def _learning_pass(self) -> None:
        """需求攒够了就学一次。"""
        if self.store is None or not self._cfg_bool("enabled", True):
            return
        # 先处理「被问住」的急单
        if await self._process_requests():
            return
        now = time.time()
        try:
            state = await self.store.get_state()
        except Exception:
            return
        last = float(state.get("updated_at") or 0) or now
        hours = max(0.0, (now - last) / 3600.0)
        need = learning_mod.grow_need(
            float(state.get("need") or 0),
            hours,
            rate=self._cfg_float("growth_per_hour", learning_mod.DEFAULT_GROWTH),
        )
        threshold = self._cfg_float("need_threshold", 0.6)
        if need < threshold:
            await self.store.set_state(need)
            return
        topic = await self._pick_topic()
        if not topic:
            await self.store.set_state(need)
            return
        # 按来源加权配额：被问住 / 驱动力 催的，多给几次
        src = str(getattr(self, "_last_topic_source", "") or "")
        bonus = {"unknown": 3, "request": 3, "drives": 2, "stale": 1}.get(src, 0)
        cap = self._cfg_int("daily_cap", 3) + bonus
        try:
            done = await self.store.count_since(now - 86400)
        except Exception:
            done = 0
        if done >= cap:
            await self.store.set_state(min(1.0, need))
            return
        got = await self._study_with_tools(topic)
        if got:
            await self.store.set_state(
                learning_mod.satisfy(need), last_study_at=now, studied=True
            )
        else:
            await self.store.set_state(need)

    async def _loop(self) -> None:
        await asyncio.sleep(45)  # 启动后稍等，别和别的插件抢
        tick = max(20, self._cfg_int("request_poll_sec", 30))
        interval = max(60, self._cfg_int("loop_interval_minutes", 10) * 60)
        elapsed = 0
        while True:
            try:
                await self._refresh_params()
                # 每 30 秒看一眼有没有「被问住」的急单
                await self._process_requests()
                elapsed += tick
                if elapsed >= interval:
                    elapsed = 0
                    await self._learning_pass()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.debug(f"[human_like_learn] 学习循环出错: {e!r}")
            await asyncio.sleep(tick)

    # ---------- 注入 ----------

    async def _learning_block(self, query: str = "") -> str:
        if self.store is None or not self._cfg_bool("enabled", True):
            return ""
        if not self._cfg_bool("inject_enabled", True):
            return ""
        now = time.time()
        if self._block_cache and now - self._last_block_ts < 180 and not query:
            return self._block_cache
        try:
            n = max(1, min(5, self._cfg_int("inject_count", 2)))
            rows = await self.store.recent_learnings(30)
            stats = await self.store.depth_stats()
            state = await self.store.get_state()
            need = float(state.get("need") or 0)
        except Exception:
            return ""
        # 优先挑跟当前话题相关的；挑不到再退回最近几条
        picked = rows[:n]
        if query and rows:
            qchars = {c for c in str(query) if "\u4e00" <= c <= "\u9fff"}
            scored = []
            for r in rows:
                t = str(r.get("topic") or "")
                overlap = len(qchars & {c for c in t if "\u4e00" <= c <= "\u9fff"})
                if overlap >= 2:
                    scored.append((overlap, r))
            if scored:
                scored.sort(key=lambda x: -x[0])
                picked = [r for _, r in scored][:n]
        block = learning_mod.format_block(
            picked,
            max_chars=max(60, self._cfg_int("inject_chars", 220)),
            depth_stats=stats,
            need=need,
        )
        # 学习日记：今天学了什么（让她有个「这两天在忙这个」的印象）
        if block and self._cfg_bool("diary_inject", True):
            today = [
                r for r in rows
                if float(r.get("created_at") or 0) >= now - 86400
            ]
            if today:
                names = "、".join(str(r.get("topic") or "")[:16] for r in today[:3])
                block = block + f"\n（今天学了 {len(today)} 条：{names}）"
        # 统一的「我」
        if block and self._cfg_bool("self_inject_enabled", True):
            try:
                from .core import self_model as self_mod

                me = await self_mod.read_self(self.data_dir)
                head = self_mod.header(me)
                if head:
                    block = head + "\n" + block
            except Exception:
                pass
        self._block_cache = block
        self._last_block_ts = now
        return block

    @filter.on_llm_request()
    async def on_llm_request(self, event: AstrMessageEvent, request: ProviderRequest):
        """把最近学的塞进系统提示词；顺手记住 event，后台自学也能用工具。"""
        self._last_event = event
        try:
            block = await self._learning_block(
                str(getattr(event, "message_str", "") or "")
            )
            if not block:
                return
            sp = getattr(request, "system_prompt", "") or ""
            if block in sp:
                return
            setattr(request, "system_prompt", (sp.rstrip() + "\n\n" + block).strip())
        except Exception as e:
            logger.debug(f"[human_like_learn] 注入失败: {e!r}")

    # ---------- 工具 ----------

    @filter.llm_tool(name="learn_about")
    async def learn_about(self, event: AstrMessageEvent, topic: str = ""):
        '''自己学点东西。遇到不懂、好奇的事，用它弄明白再回话；别不懂装懂。

        这个工具是**异步**的：交出去就先回一句，学完再补一条消息，不会卡住回话。

        Args:
            topic(string): 想弄明白的事，一句话，比如「猫为什么喜欢纸箱」
        '''
        t = str(topic or "").strip()
        if not t:
            return "要学的东西还没说清。"
        if self._study_lock.locked():
            return f"我手上正在学「{self._studying_topic or '别的'}」，这个先记着，晚点再看。"
        try:
            task = asyncio.create_task(self._bg_learn(t, event))
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)
        except Exception as e:
            logger.debug(f"[human_like_learn] 起后台学习失败: {e!r}")
            return "这次没安排上学，我记着了。"
        return f"好，我去查「{t}」，弄明白再跟你说。"

    async def _bg_learn(self, topic: str, event: AstrMessageEvent) -> None:
        """后台学完补一句，顺便让群/私聊知道结果。"""
        try:
            got = await self._study_with_tools(topic, event, source="chat")
        except Exception as e:
            logger.debug(f"[human_like_learn] 后台学习失败: {e!r}")
            got = None
        if not got:
            return
        notes = "；".join(got.get("notes") or [])[:200]
        text = f"刚查了下「{got.get('topic') or topic}」：{notes}"
        if got.get("opinion"):
            text += f"（我的看法：{got['opinion']}）"
        depth = str(got.get("depth") or "")
        if depth and depth != learning_mod.DEPTH_INITIAL:
            text = f"（{learning_mod.depth_label(depth, int(got.get('round') or 1))}）" + text
        try:
            await self.context.send_message(
                str(event.unified_msg_origin or ""), MessageChain().message(text[:400])
            )
        except Exception as e:
            logger.debug(f"[human_like_learn] 学习结果回发失败: {e!r}")

    @filter.llm_tool(name="my_learnings")
    async def my_learnings(self, event: AstrMessageEvent, limit: int = 5):
        '''看看自己最近学了些什么。

        Args:
            limit(number): 看几条，默认 5
        '''
        if self.store is None:
            return "学习库还没准备好。"
        try:
            rows = await self.store.recent_learnings(max(1, min(10, int(limit or 5))))
        except Exception:
            return "翻不到记录。"
        if not rows:
            return "还没学过什么。"
        lines = []
        for r in rows:
            when = learning_mod.age_text(float(r.get("created_at") or 0))
            depth = str(r.get("depth") or learning_mod.DEPTH_INITIAL)
            tag = ""
            if depth != learning_mod.DEPTH_INITIAL:
                tag = f"［{learning_mod.depth_label(depth, int(r.get('round') or 1))}］"
            conf = float(r.get("confidence") or 0)
            lines.append(
                f"- {tag}「{r['topic']}」（{when}，把握 {conf:.0%}）{(r.get('content') or '')[:60]}"
            )
        stats = {}
        try:
            stats = await self.store.depth_stats()
        except Exception:
            stats = {}
        tail = ""
        if stats:
            total = sum(int(v or 0) for v in stats.values())
            tail = (
                f"\n（一共 {total} 条：初次 {stats.get('initial', 0)} / "
                f"再学习 {stats.get('relearn', 0)} / 深度 {stats.get('deep', 0)}）"
            )
        return "我最近学的：\n" + "\n".join(lines) + tail

    # ---------- 命令 ----------

    @filter.command("学习", alias={"learning"})
    async def cmd_learning(self, event: AstrMessageEvent, arg: str = ""):
        """看学习状态 / 最近学了什么。用法：/学习、/学习 列表"""
        if self.store is None:
            yield event.plain_result("学习库还没准备好。")
            return
        a = str(arg or "").strip()
        if a in ("列表", "list", "ls"):
            rows = await self.store.recent_learnings(10)
            if not rows:
                yield event.plain_result("还没学过什么。")
                return
            lines = []
            for r in rows:
                when = learning_mod.age_text(float(r.get("created_at") or 0))
                lines.append(f"·「{r['topic']}」（{when}）")
            yield event.plain_result("最近学的：\n" + "\n".join(lines))
            return
        try:
            state = await self.store.get_state()
            total = len(await self.store.studied_topics(500))
        except Exception:
            yield event.plain_result("状态读不出来。")
            return
        need = float(state.get("need") or 0)
        last = state.get("last_study_at") or 0
        last_txt = learning_mod.age_text(float(last)) if last else "还没学过"
        bar = "▰" * int(need * 10) + "▱" * (10 - int(need * 10))
        yield event.plain_result(
            f"求知欲 {bar} {need:.2f}\n"
            f"学过 {int(state.get('studies_total') or 0)} 次（不同话题 {total} 个）\n"
            f"上次学习：{last_txt}"
        )
