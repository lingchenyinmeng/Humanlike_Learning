"""读人格插件算出来的内驱/外驱（只读，不依赖它一定装着）。"""
from __future__ import annotations

import json
import os

import aiosqlite


def personality_db(plugin_data_dir: str) -> str:
    """从学习插件的数据目录反推人格库位置。"""
    try:
        root = os.path.dirname(plugin_data_dir)  # .../plugin_data
        cand = os.path.join(
            root, "Humanlike_Personality", "personality.db"
        )
        return cand if os.path.exists(cand) else ""
    except Exception:
        return ""


async def read_drives(path: str) -> dict:
    if not path:
        return {}
    try:
        uri = f"file:{path.replace(os.sep, '/')}?mode=ro"
        async with aiosqlite.connect(uri, uri=True) as db:
            db.row_factory = aiosqlite.Row
            cur = await db.execute("SELECT data FROM drive_state WHERE id = 1")
            row = await cur.fetchone()
        if not row:
            return {}
        data = json.loads(row["data"] or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def wants(drives: dict, limit: int = 3) -> list[str]:
    """从两边取「想弄明白的事」，按强度排序。"""
    rows: list[tuple[float, str]] = []
    for scope in ("internal", "external"):
        for d in (drives or {}).get(scope) or []:
            w = str(d.get("wants") or "").strip()
            if w:
                rows.append((float(d.get("weight") or 0), w))
    rows.sort(key=lambda x: x[0], reverse=True)
    out: list[str] = []
    for _, w in rows:
        if w not in out:
            out.append(w)
        if len(out) >= limit:
            break
    return out


def format_hint(drives: dict, *, max_chars: int = 120) -> str:
    """一句「她为什么想学这个」。"""
    if not drives:
        return ""
    names = []
    for scope in ("internal", "external"):
        for d in (drives.get(scope) or [])[:2]:
            n = str(d.get("name") or "").strip()
            if n:
                names.append(n)
    if not names:
        return ""
    return ("这几样是顺着你现在的劲头来的：" + "、".join(names[:4]))[:max_chars]


__all__ = ["personality_db", "read_drives", "wants", "format_hint"]
