"""学习面板后端 API。

页面在 views/dashboard/，路由前缀 /Humanlike_Learning/page
"""
from __future__ import annotations

import time
from typing import Any

from astrbot.api import logger
from astrbot.api.web import json_response, request

from . import drives_bridge as drives_mod
from . import learning as learning_mod

PLUGIN_NAME = "Humanlike_Learning"
PAGE_API_PREFIX = f"/{PLUGIN_NAME}/page"

KIND_CN = {"knowledge": "学科", "person": "某人", "skill": "技能"}


def _fmt_ts(ts: Any) -> str:
    try:
        t = float(ts or 0)
    except (TypeError, ValueError):
        return "-"
    if t <= 0:
        return "-"
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


class PageApi:
    def __init__(self, plugin) -> None:
        self.plugin = plugin

    def register_routes(self) -> None:
        register = self.plugin.context.register_web_api
        register(f"{PAGE_API_PREFIX}/overview", self.overview, ["GET"], "HLL overview")
        register(f"{PAGE_API_PREFIX}/learnings", self.learnings, ["GET"], "HLL learnings")
        register(f"{PAGE_API_PREFIX}/study", self.study, ["POST"], "HLL study now")
        register(f"{PAGE_API_PREFIX}/delete", self.delete, ["POST"], "HLL delete")
        register(f"{PAGE_API_PREFIX}/drives", self.drives, ["GET"], "HLL drives")

    # ---------- 接口 ----------

    async def overview(self):
        store = getattr(self.plugin, "store", None)
        if store is None:
            return json_response({"status": "error", "message": "插件还没初始化"}, status_code=503)
        try:
            state = await store.get_state()
            need = float(state.get("need") or 0)
            threshold = float(self.plugin.conf.get("need_threshold", 0.6) or 0.6)
            recent = await store.recent_learnings(200)
            counts = {"knowledge": 0, "person": 0, "skill": 0}
            for r in recent:
                k = str(r.get("kind") or "knowledge")
                counts[k] = counts.get(k, 0) + 1
            today = await store.count_since(time.time() - 86400)
            drives = await self._drives_data()
            try:
                depths = await store.depth_stats()
            except Exception:
                depths = {}
            try:
                runs = await store.run_stats(time.time() - 86400)
            except Exception:
                runs = {}
            return json_response(
                {
                    "status": "ok",
                    "data": {
                        "need": round(need, 3),
                        "threshold": threshold,
                        "studies_total": int(state.get("studies_total") or 0),
                        "last_text": _fmt_ts(state.get("last_study_at")),
                        "today": today,
                        "total": len(recent),
                        "counts": counts,
                        "depths": depths,
                        "runs": runs,
                        "enabled": bool(self.plugin.conf.get("enabled", True)),
                        "drives": drives,
                    },
                }
            )
        except Exception as e:
            logger.warning(f"[human_like_learn] 面板概览失败: {e!r}")
            return json_response({"status": "error", "message": str(e)[:200]}, status_code=500)

    async def _drives_data(self) -> dict:
        try:
            path = str(self.plugin.conf.get("personality_db_path") or "").strip()
            if not path:
                path = drives_mod.personality_db(self.plugin.data_dir)
            data = await drives_mod.read_drives(path)
        except Exception:
            data = {}
        return {
            "wants": drives_mod.wants(data, 3),
            "hint": drives_mod.format_hint(data),
            "internal": (data or {}).get("internal") or [],
            "external": (data or {}).get("external") or [],
        }

    async def learnings(self):
        store = getattr(self.plugin, "store", None)
        if store is None:
            return json_response({"status": "error", "message": "插件还没初始化"}, status_code=503)
        try:
            limit = max(1, min(100, int(request.query.get("limit") or 20)))
            offset = max(0, int(request.query.get("offset") or 0))
            kind = str(request.query.get("kind") or "").strip()
        except (TypeError, ValueError):
            limit, offset, kind = 20, 0, ""
        try:
            rows = await store.recent_learnings(200)
            if kind:
                rows = [r for r in rows if str(r.get("kind") or "knowledge") == kind]
            rows.sort(key=lambda r: float(r.get("created_at") or 0), reverse=True)
            total = len(rows)
            page = rows[offset: offset + limit]
            items = []
            for r in page:
                items.append(
                    {
                        "id": r.get("id"),
                        "topic": r.get("topic") or "",
                        "content": r.get("content") or "",
                        "opinion": r.get("opinion") or "",
                        "changed": r.get("changed") or "",
                        "kind": r.get("kind") or "knowledge",
                        "kind_cn": KIND_CN.get(str(r.get("kind") or "knowledge"), ""),
                        "subject": r.get("subject") or "",
                        "source": r.get("source") or "",
                        "depth": r.get("depth") or "initial",
                        "depth_cn": learning_mod.depth_label(
                            str(r.get("depth") or "initial"), int(r.get("round") or 1)
                        ),
                        "confidence": float(r.get("confidence") or 0),
                        "topic_source": r.get("topic_source") or "",
                        "next_question": r.get("next_question") or "",
                        "created_text": _fmt_ts(r.get("created_at")),
                        "age": learning_mod.age_text(float(r.get("created_at") or 0)),
                    }
                )
            return json_response(
                {"status": "ok", "data": {"items": items, "total": total}}
            )
        except Exception as e:
            logger.warning(f"[human_like_learn] 面板列表失败: {e!r}")
            return json_response({"status": "error", "message": str(e)[:200]}, status_code=500)

    async def study(self):
        """面板上点一下：现在学一个。"""
        try:
            topic = await self.plugin._pick_topic()
            if not topic:
                return json_response(
                    {"status": "error", "message": "现在没有可学的题目（没驱动力、没好奇、话题池也空）"}
                )
            got = await self.plugin._study_with_tools(topic, None, source="panel")
            if not got:
                return json_response(
                    {"status": "error", "message": f"「{topic}」没学成，模型这次没给结果"}
                )
            return json_response(
                {
                    "status": "ok",
                    "data": {"topic": got.get("topic") or topic, "opinion": got.get("opinion") or ""},
                    "message": "学完了",
                }
            )
        except Exception as e:
            logger.warning(f"[human_like_learn] 面板触发学习失败: {e!r}")
            return json_response({"status": "error", "message": str(e)[:200]}, status_code=500)

    async def delete(self):
        store = getattr(self.plugin, "store", None)
        if store is None:
            return json_response({"status": "error", "message": "插件还没初始化"}, status_code=503)
        body = await request.json({}) or {}
        try:
            lid = int(body.get("id") or 0)
        except (TypeError, ValueError):
            lid = 0
        if not lid:
            return json_response({"status": "error", "message": "缺少 id"}, status_code=400)
        try:
            ok = await store.delete_learning(lid)
            return json_response(
                {"status": "ok" if ok else "error", "message": "" if ok else "没找到这条"}
            )
        except Exception as e:
            logger.warning(f"[human_like_learn] 面板删除失败: {e!r}")
            return json_response({"status": "error", "message": str(e)[:200]}, status_code=500)

    async def drives(self):
        try:
            return json_response({"status": "ok", "data": await self._drives_data()})
        except Exception as e:
            return json_response({"status": "error", "message": str(e)[:200]}, status_code=500)
