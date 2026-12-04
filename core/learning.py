"""自主学习内核：需求、选题、学习提示词、结果解析、注入格式。

不依赖 AstrBot，纯逻辑，方便单测。
"""
from __future__ import annotations

import json
import random
import re
import time

# 需求每小时涨多少（0.05 → 20 小时涨满）
DEFAULT_GROWTH = 0.05
# 学一次之后需求回落到原来的多少
SATISFY_RATIO = 0.3

DEFAULT_TOPICS = (
    "人为什么会做梦",
    "猫为什么喜欢纸箱",
    "为什么听老歌会想起以前的事",
    "人为什么要睡觉",
    "为什么夏天的雨来得快去得也快",
)

STUDY_SYSTEM = (
    "你是{bot_name}。你现在不是在跟人聊天，而是在**自己学习**。\n"
    "你要弄明白的是：「{topic}」\n"
    "用你平时说话的口吻，不要教科书腔。"
)

STUDY_PROMPT = (
    "你手边有这么一行字：「{topic}」\n\n"
    "先把它收成一个**你自己能查、能弄明白的通用问题**（去掉具体人名、这次发生的事，"
    "只留可学的那个点），然后回答：\n"
    "1. 你弄明白了什么（3~5 条，每条一行，一句话说完，别抄百科腔）\n"
    "2. 你原来以为是什么样，现在改主意了吗\n"
    "3. 你对此的看法（一句话，可以是喜欢/嫌弃/觉得有意思，用你自己的口吻）\n"
    "4. 这条算什么：knowledge 学科/常识 / person 某个人的习惯或性格 / skill 怎么做事\n"
    "   选 person 的话，额外写 subject（那个人的名字）\n"
    "5. confidence：你对这次学到的东西有多大把握，0~1\n"
    "6. next_question：下一次再往深里学，你最该弄明白的那个问题\n\n"
    "只输出一个 JSON 对象：\n"
    '{{"topic": "收好的通用问题", "kind": "knowledge|person|skill", "subject": "", '
    '"notes": ["…", "…"], "changed": "…", "opinion": "…", '
    '"confidence": 0.6, "next_question": "…"}}\n'
    "如果这行字其实没什么可学的，就输出 {{\"skip\": true}}。"
)

# 深度：第一次学 / 再学（修正+补漏）/ 深挖（原理、边界、反例）
DEPTH_INITIAL = "initial"
DEPTH_RELEARN = "relearn"
DEPTH_DEEP = "deep"

DEPTH_CN = {
    DEPTH_INITIAL: "初次学习",
    DEPTH_RELEARN: "再学习",
    DEPTH_DEEP: "深度学习",
}

_DEPTH_EXTRA = {
    DEPTH_RELEARN: (
        "\n\n# 这次是**再学习**\n"
        "你以前学过这个，但没学透（或者没把握）。上次记的是：\n{previous}\n"
        "这次要：① 把上次说错、说糊的地方**改过来**；② 补上上次漏掉的点；"
        "③ 别重复上次已经写对的话，只说新的或改过的。\n"
    ),
    DEPTH_DEEP: (
        "\n\n# 这次是**深度学习**\n"
        "以前学过：\n{previous}\n"
        "这次往深里挖，别再复述现象：\n"
        "① 它为什么是这样（机制）；② 边界在哪（什么情况下不成立）；"
        "③ 一个反例；④ 它跟你已经知道的东西怎么连起来。\n"
    ),
}


def build_study_prompt(
    topic: str,
    bot_name: str = "我",
    *,
    depth: str = DEPTH_INITIAL,
    previous: list[dict] | None = None,
    round_no: int = 1,
    hint: str = "",
    sub_goal: str = "",
) -> tuple[str, str]:
    topic = str(topic or "").strip()
    prev_text = ""
    if previous:
        lines = []
        for p in previous[:3]:
            t = str(p.get("topic") or "")
            c = str(p.get("content") or "")[:160]
            lines.append(f"- {t}：{c}")
        prev_text = "\n".join(lines) or "（想不起上次学了什么）"
    system = STUDY_SYSTEM.format(bot_name=bot_name or "我", topic=topic)
    prompt = STUDY_PROMPT.format(topic=topic)
    if hint:
        prompt = prompt.replace(
            "\n\n只输出一个 JSON 对象",
            "\n\n# 这道题是怎么来的\n"
            f"别人问过你「{topic}」，你当时答不上来，缺的是：{str(hint)[:120]}\n"
            "这次就照着这个缺口去补，别绕开。\n\n只输出一个 JSON 对象",
        )
    extra = _DEPTH_EXTRA.get(str(depth or DEPTH_INITIAL), "")
    if extra:
        prompt = prompt.replace(
            "\n\n只输出一个 JSON 对象", extra.format(previous=prev_text) + "\n只输出一个 JSON 对象"
        )
    if sub_goal:
        prompt = prompt.replace(
            "\n\n只输出一个 JSON 对象",
            f"\n\n# 这次先解决这个\n上次学完你自己写下的下一个问题：{str(sub_goal)[:120]}"
            "\n这一轮优先把它答掉。\n\n只输出一个 JSON 对象",
        )
    if int(round_no or 1) >= 3:
        prompt += "\n（这已经是第 {} 轮了，别再绕回同一个说法。）".format(int(round_no))
    return system, prompt


def depth_label(depth: str, round_no: int = 1) -> str:
    name = DEPTH_CN.get(str(depth or ""), DEPTH_CN[DEPTH_INITIAL])
    r = int(round_no or 1)
    return name if r <= 1 else f"{name}·第{r}轮"


def grow_need(need: float, hours: float, *, rate: float = DEFAULT_GROWTH) -> float:
    """学习需求随时间上涨（封顶 1.0）。"""
    try:
        n = float(need or 0.0)
    except (TypeError, ValueError):
        n = 0.0
    try:
        h = max(0.0, float(hours or 0.0))
    except (TypeError, ValueError):
        h = 0.0
    try:
        r = max(0.0, float(rate or 0.0))
    except (TypeError, ValueError):
        r = DEFAULT_GROWTH
    return max(0.0, min(1.0, n + h * r))


def satisfy(need: float) -> float:
    try:
        n = float(need or 0.0)
    except (TypeError, ValueError):
        n = 0.0
    return max(0.0, min(1.0, n * SATISFY_RATIO))


def sanitize_topic(text: str) -> str:
    """把记忆里的一句话收成话题。"""
    t = str(text or "").strip()
    t = re.sub(r"^[^\s，。]{1,8}(说|问|讲|提到)", "", t)
    t = re.sub(r"[「」『』\"“”]", "", t)
    t = t.strip("，。,.；;！!？? ")
    return t[:40]


def pick_topic(
    curiosities: list[str] | None = None,
    pool: list[str] | None = None,
    *,
    seen: set[str] | None = None,
    rng: random.Random | None = None,
) -> str:
    """选题：先只从的好奇记忆里挑；一个都没有才退回话题池。"""
    rnd = rng or random
    seen = {str(x).strip() for x in (seen or set()) if str(x).strip()}

    def _clean(items: list[str] | None) -> list[str]:
        out: list[str] = []
        for item in items or []:
            t = str(item or "").strip()
            if not t or t in seen or len(t) < 4 or len(t) > 60:
                continue
            out.append(t)
        return out

    cands = _clean(curiosities)
    if not cands:
        cands = _clean(pool)
    if not cands:
        return ""
    return rnd.choice(cands)


def parse_study(raw: str) -> dict:
    """解析学习结果；skip 或解析失败返回 {}。"""
    text = str(raw or "")
    i, j = text.find("{"), text.rfind("}")
    if i < 0 or j <= i:
        return {}
    try:
        obj = json.loads(text[i: j + 1])
    except Exception:
        return {}
    if not isinstance(obj, dict) or obj.get("skip"):
        return {}
    notes = [str(x).strip() for x in (obj.get("notes") or []) if str(x).strip()]
    opinion = str(obj.get("opinion") or "").strip()
    changed = str(obj.get("changed") or "").strip()
    topic = str(obj.get("topic") or "").strip()
    kind = str(obj.get("kind") or "").strip().lower()
    if kind not in ("knowledge", "person", "skill"):
        kind = "knowledge"
    subject = str(obj.get("subject") or "").strip()[:20]
    try:
        confidence = float(obj.get("confidence") or 0.6)
    except (TypeError, ValueError):
        confidence = 0.6
    confidence = max(0.0, min(1.0, confidence))
    next_question = str(obj.get("next_question") or "").strip()[:120]
    if not notes and not opinion:
        return {}
    return {
        "topic": topic[:60],
        "kind": kind,
        "subject": subject,
        "notes": notes[:6],
        "opinion": opinion[:120],
        "changed": changed[:120],
        "confidence": round(confidence, 2),
        "next_question": next_question,
    }


def format_learning(title: str, content: str, opinion: str = "") -> str:
    t = str(title or "").strip()
    c = str(content or "").strip().replace("\n", "；")
    o = str(opinion or "").strip()
    parts = [f"「{t}」"]
    if c:
        parts.append(c[:80])
    if o:
        parts.append(f"（我的看法：{o[:40]}）")
    return "".join(parts)


def format_block(
    learnings: list[dict],
    *,
    max_chars: int = 220,
    depth_stats: dict | None = None,
    need: float = 0.0,
) -> str:
    rows: list[str] = []
    used = 0
    for item in learnings or []:
        depth = str(item.get("depth") or DEPTH_INITIAL)
        tag = ""
        if depth != DEPTH_INITIAL:
            tag = f"（{depth_label(depth, int(item.get('round') or 1))}）"
        line = "- " + tag + format_learning(
            item.get("topic", ""), item.get("content", ""), item.get("opinion", "")
        )
        if used + len(line) > max_chars:
            break
        rows.append(line)
        used += len(line) + 1
    if not rows:
        return ""
    tail = "（你自己学的，聊到可以顺口提一句，别背课文。"
    if depth_stats:
        total = sum(int(v or 0) for v in depth_stats.values())
        if total:
            tail += f"你一共学了 {total} 条，其中再学习 {int(depth_stats.get('relearn') or 0)} 条、"
            tail += f"深度学习 {int(depth_stats.get('deep') or 0)} 条。"
    if float(need or 0) >= 0.5:
        tail += f"你现在求知欲 {int(float(need) * 100)}%，有点想再学点东西。"
    tail += "）"
    return "[你最近在琢磨的]\n" + "\n".join(rows) + "\n" + tail


def age_text(ts: float, now: float | None = None) -> str:
    """学了多久了。"""
    now = time.time() if now is None else float(now)
    delta = max(0.0, now - float(ts or now))
    if delta < 3600:
        return "刚刚"
    if delta < 86400:
        return f"{int(delta // 3600)} 小时前"
    days = int(delta // 86400)
    if days == 1:
        return "昨天"
    if days < 30:
        return f"{days} 天前"
    return f"{days // 30} 个月前"


__all__ = [
    "DEFAULT_GROWTH",
    "SATISFY_RATIO",
    "DEFAULT_TOPICS",
    "grow_need",
    "satisfy",
    "sanitize_topic",
    "pick_topic",
    "build_study_prompt",
    "DEPTH_INITIAL",
    "DEPTH_RELEARN",
    "DEPTH_DEEP",
    "DEPTH_CN",
    "depth_label",
    "parse_study",
    "format_learning",
    "format_block",
    "age_text",
]
