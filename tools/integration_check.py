"""四插件联合自测（Humanlike_Memory / Personality / Learning / FromMe）。

放在 Humanlike_Learning/tools/ 下跑：
    python tools/integration_check.py

会做：
1. 检查四个插件加载状态、工具注册、旧 id 是否清除
2. 检查四个库在新路径下、数据量正常
3. 检查 FromMe 能摸到三个器官（数字与库一致）
4. 检查学习能读人格驱动力并换算成题目
5. 检查人格按驱动力自动调记忆参数（共享参数库）
6. 真链路：记忆写急单 → 学习 30 秒内接单 → 写回知识库 → 记录运行
7. 真实模型判知识边界（知道 / 不知道各一题）
8. 九块面板全通
9. 清理测试数据
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_DIR = os.path.dirname(HERE)
PLUGINS_ROOT = os.path.dirname(PLUGIN_DIR)
DATA = os.path.join(os.path.dirname(PLUGINS_ROOT), "plugin_data")
sys.path.insert(0, PLUGINS_ROOT)

PRIV = r"A:\dafeiyu\private"
MEM_DB = os.path.join(DATA, "Humanlike_Memory", "memory.db")
PER_DB = os.path.join(DATA, "Humanlike_Personality", "personality.db")
LRN_DB = os.path.join(DATA, "Humanlike_Learning", "learning.db")
PARAMS_DB = os.path.join(DATA, "_shared", "params.db")

ok = 0
fail = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global ok, fail
    if cond:
        ok += 1
        print(f"  [PASS] {name}" + (f" — {detail}" if detail else ""))
    else:
        fail += 1
        print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""))


def sqlite_ro(path: str, sql: str, args: tuple = ()):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return con.execute(sql, args).fetchall()
    finally:
        con.close()


def login() -> tuple[str, str]:
    d = {}
    for line in open(os.path.join(PRIV, "backend.txt"), encoding="utf-8-sig"):
        k, sep, v = line.replace("：", ":", 1).partition(":")
        if sep and v.strip():
            d[k.strip().lower()] = v.strip()
    url = (d.get("url") or "http://127.0.0.1:6185").split()[0].rstrip("/")
    req = urllib.request.Request(
        url + "/api/v1/auth/login",
        data=json.dumps({"username": d["username"], "password": d["password"]}).encode(),
        method="POST",
    )
    req.add_header("Content-Type", "application/json")
    tok = json.loads(urllib.request.urlopen(req, timeout=30).read())["data"]["token"]
    return url, tok


def api(url: str, tok: str, path: str, body=None, method=None, timeout=180):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url + "/api/v1" + path, data=data, method=method or ("POST" if data else "GET")
    )
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", "Bearer " + tok)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def deepseek_chat(prompt: str, system: str = "") -> str:
    cfg = json.load(open(os.path.join(os.path.dirname(DATA), "cmd_config.json"), encoding="utf-8-sig"))
    src = next(s for s in cfg["provider_sources"] if s.get("provider_type") == "chat_completion")
    key = src["key"][0] if isinstance(src.get("key"), list) else src["key"]
    base = str(src.get("api_base") or "").rstrip("/")
    body = {
        "model": "deepseek-flash",
        "messages": (
            ([{"role": "system", "content": system}] if system else [])
            + [{"role": "user", "content": prompt}]
        ),
        "temperature": 0.2,
        "max_tokens": 500,
        "thinking": {"type": "disabled"},
    }
    req = urllib.request.Request(
        base + "/chat/completions", data=json.dumps(body).encode(), method="POST"
    )
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", "Bearer " + key)
    with urllib.request.urlopen(req, timeout=90) as r:
        data = json.loads(r.read().decode("utf-8", "replace"))
    return data["choices"][0]["message"].get("content") or ""


async def main() -> None:
    url, tok = login()
    started = time.time()

    print("== 1. 四个插件都加载了吗 ==")
    code, text = api(url, tok, "/plugins")
    plugins = json.loads(text).get("data") or []
    by_name = {str(p.get("name")): p for p in plugins}
    for name in ("Humanlike_Memory", "Humanlike_Personality", "Humanlike_Learning", "Humanlike_FromMe"):
        p = by_name.get(name)
        check(name, bool(p and p.get("activated")), f"v{p.get('version') if p else '?'}")
    code, text = api(url, tok, "/plugins/failed")
    check("没有加载失败的插件", not (json.loads(text).get("data") or {}))
    check("旧 id 已不存在", not any("astrbot_plugin_human_like" in n for n in by_name))

    code, text = api(url, tok, "/tools")
    tools = {t["name"] for t in json.loads(text).get("data") or []}
    for t in ("do_i_know", "my_tools", "set_plugin_param", "recall_memory",
              "person_card", "recall_knowledge", "learn_about", "my_learnings", "my_body", "who_am_i"):
        check(f"工具 {t}", t in tools)

    print("\n== 2. 四个库都在新路径下 ==")
    for db in (MEM_DB, PER_DB, LRN_DB):
        check("库存在 " + os.path.basename(os.path.dirname(db)), os.path.exists(db))
    atoms = int(sqlite_ro(MEM_DB, "SELECT COUNT(*) FROM atoms")[0][0])
    atoms_live = int(sqlite_ro(
        MEM_DB, "SELECT COUNT(*) FROM atoms WHERE status IN ('active','candidate')")[0][0])
    knowledge = int(sqlite_ro(MEM_DB, "SELECT COUNT(*) FROM knowledge")[0][0])
    learnings = int(sqlite_ro(LRN_DB, "SELECT COUNT(*) FROM learnings")[0][0])
    version = int(sqlite_ro(PER_DB, "SELECT version FROM self_profile WHERE id=1")[0][0])
    check("记忆原子可读", atoms > 1000, f"{atoms} 条（活跃 {atoms_live}）")
    check("知识库可读", knowledge >= 0, f"{knowledge} 条")
    check("人格自我模型可读", version > 0, f"第 {version} 版")
    check("学习库可读", learnings >= 0, f"{learnings} 条")

    print("\n== 3. 跨插件读：FromMe 摸得到三个器官 ==")
    code, text = api(url, tok, "/plugins/extensions/Humanlike_FromMe/page/body")
    body = json.loads(text).get("data") or {}
    btext = str(body.get("text") or "")
    check("FromMe 面板 200", code == 200 and bool(btext))
    check("读到海马体数字", "记得" in btext and "段事" in btext)
    check("读到人格版本", "版" in btext)
    check("读到学习条数", "学过" in btext)
    check("身体自述含统一「我」", "【我】" in btext)
    stats = body.get("stats") or {}
    check("面板数字与库一致", int(stats.get("atoms") or 0) == atoms_live,
          f"面板 {stats.get('atoms')} / 活跃 {atoms_live}")

    print("\n== 4. 学习读人格驱动力 ==")
    from Humanlike_Learning.core import drives_bridge as bridge

    path = bridge.personality_db(os.path.join(DATA, "Humanlike_Learning"))
    check("学习能定位人格库", bool(path), path)
    drives = await bridge.read_drives(path)
    wants = bridge.wants(drives, 3)
    check("驱动力非空", bool(drives.get("internal") or drives.get("external")),
          f"内{len(drives.get('internal') or [])}/外{len(drives.get('external') or [])}")
    check("能换算出题目", bool(wants), "；".join(w[:16] for w in wants[:2]))

    print("\n== 5. 人格自动调记忆参数（共享参数库）==")
    code, text = api(url, tok,
                     "/plugins/extensions/Humanlike_Personality/page/drives/refresh",
                     body={}, method="POST", timeout=240)
    check("重算驱动力接口", code == 200)
    drives2 = {}
    try:
        raw = sqlite_ro(PER_DB, "SELECT data FROM drive_state WHERE id=1")[0][0]
        drives2 = json.loads(raw or "{}")
    except Exception:
        pass
    fear = max(
        [float(d.get("weight") or 0) for d in (drives2.get("internal") or [])
         if "忘" in str(d.get("name")) or "怕" in str(d.get("name"))] or [0.0]
    )
    params = {}
    if os.path.exists(PARAMS_DB):
        for scope, key, value, by, reason in sqlite_ro(
            PARAMS_DB, "SELECT scope, key, value, updated_by, reason FROM params"
        ):
            params[f"{scope}.{key}"] = (value, by, reason)
    if fear >= 0.6:
        check("怕被忘 → 调慢记忆遗忘", "memory.ttl_scale" in params,
              f"fear={fear:.2f} { {k: v[0] for k, v in params.items()} }")
    else:
        check("驱动力未到阈值（已有参数保留）", True,
              f"fear={fear:.2f} 现有:{ {k: v[0] for k, v in params.items()} }")

    print("\n== 6. 记忆→学习急单→知识回写（真实链路）==")
    max_learning_id = int(sqlite_ro(LRN_DB, "SELECT COALESCE(MAX(id),0) FROM learnings")[0][0])
    max_kb_id = int(sqlite_ro(MEM_DB, "SELECT COALESCE(MAX(id),0) FROM knowledge")[0][0])
    marker = f"联调自测{int(time.time())}"
    topic = f"什么是布隆过滤器（{marker}）"

    from types import SimpleNamespace

    from Humanlike_Memory.main import LingguangMemory

    fake = SimpleNamespace(data_dir=os.path.join(DATA, "Humanlike_Memory"))
    await LingguangMemory._request_learn(fake, topic, "联调：验证「不知道→去学」链路")
    pend = sqlite_ro(
        LRN_DB,
        "SELECT COUNT(*) FROM learn_requests WHERE topic=? AND status='pending'",
        (topic,),
    )[0][0]
    check("记忆插件能写学习急单", int(pend) >= 1, topic)

    status = "pending"
    got_learning = 0
    for _ in range(9):
        time.sleep(10)
        rows = sqlite_ro(
            LRN_DB, "SELECT status FROM learn_requests WHERE topic=? ORDER BY id DESC LIMIT 1", (topic,)
        )
        if rows:
            status = str(rows[0][0])
        got_learning = int(sqlite_ro(
            LRN_DB, "SELECT COUNT(*) FROM learnings WHERE id > ?", (max_learning_id,)
        )[0][0])
        if status != "pending" and got_learning:
            break
    check("学习循环接单", status in ("done", "failed", "skipped"), f"status={status}")
    check("产生了学习记录", got_learning >= 1, f"{got_learning} 条")

    got_kb = sqlite_ro(
        MEM_DB,
        "SELECT id, category, substr(content,1,40) FROM knowledge WHERE id > ?",
        (max_kb_id,),
    )
    check("学习结果写回知识库", bool(got_kb), str(got_kb[:1]))
    if got_kb:
        check("知识来源标成 learning",
              sqlite_ro(MEM_DB, "SELECT source FROM knowledge WHERE id=?", (got_kb[-1][0],))[0][0] == "learning")
    runs = int(sqlite_ro(LRN_DB, "SELECT COUNT(*) FROM study_runs")[0][0])
    check("记录了这次学习运行", runs >= 1, f"累计 {runs} 次")

    print("\n== 7. 知识边界自检（模型判，不是关键词猜）==")
    from Humanlike_Memory.core import selfcheck as sc
    from Humanlike_Memory.core.store import MemoryStore

    store = MemoryStore(MEM_DB, {})
    await store.initialize()

    async def judge(question: str) -> dict:
        ev = []
        for a in await store.search_atoms(question, limit=3):
            ev.append({"kind": "记忆", "text": str(a.content)[:80]})
        for r in await store.search_knowledge(question, limit=3):
            ev.append({"kind": "知识", "text": str(r.get("content") or "")[:120]})
        sys_p, user_p = sc.build_judge_prompt(question, ev, bot_name="铃光")
        raw = await asyncio.to_thread(deepseek_chat, user_p, sys_p)
        return sc.parse_judge(raw)

    g1 = await judge("铃光的生日是哪天")
    check("知道的能判「知道」", float(g1.get("p") or 0) >= 0.6,
          f"p={g1.get('p')} {str(g1.get('reason'))[:30]}")
    g2 = await judge("什么是同态加密")
    check("不知道的能判「不知道/大概」", float(g2.get("p") or 0) < 0.75,
          f"p={g2.get('p')} {str(g2.get('reason'))[:30]}")

    print("\n== 8. 四块面板都通 ==")
    for path, label in (
        ("/plugins/extensions/Humanlike_Memory/page/stats", "记忆"),
        ("/plugins/extensions/Humanlike_Memory/page/unknowns", "不知道"),
        ("/plugins/extensions/Humanlike_Memory/page/persons", "人物卡"),
        ("/plugins/extensions/Humanlike_Memory/page/knowledge?limit=3", "知识库"),
        ("/plugins/extensions/Humanlike_Personality/page/overview", "人格"),
        ("/plugins/extensions/Humanlike_Personality/page/self", "自我模型"),
        ("/plugins/extensions/Humanlike_Personality/page/drives", "驱动力"),
        ("/plugins/extensions/Humanlike_Learning/page/overview", "学习"),
        ("/plugins/extensions/Humanlike_Learning/page/learnings?limit=3", "学习列表"),
        ("/plugins/extensions/Humanlike_FromMe/page/body", "身体"),
    ):
        code, text = api(url, tok, path)
        try:
            okk = json.loads(text).get("status") == "ok"
        except Exception:
            okk = False
        check(f"面板 {label}", code == 200 and okk)

    print("\n== 9. 清理测试数据 ==")
    con = sqlite3.connect(LRN_DB)
    with con:
        con.execute("DELETE FROM learnings WHERE id > ? OR topic LIKE '%联调自测%'", (max_learning_id,))
        con.execute("DELETE FROM learn_requests WHERE topic = ? OR topic LIKE '%联调自测%'", (topic,))
        con.execute("DELETE FROM study_runs WHERE created_at >= ?", (started,))
    con.close()
    con = sqlite3.connect(MEM_DB)
    with con:
        con.execute("DELETE FROM knowledge WHERE id > ? OR content LIKE '%联调自测%'", (max_kb_id,))
    con.close()
    left = int(sqlite_ro(LRN_DB, "SELECT COUNT(*) FROM learnings WHERE id > ?", (max_learning_id,))[0][0])
    check("测试数据已清理", left == 0, f"剩 {left} 条")

    print(f"\n== 结果：{ok} 项通过，{fail} 项没通过（耗时 {int(time.time()-started)} 秒）==")
    if fail:
        sys.exit(1)


asyncio.run(main())
