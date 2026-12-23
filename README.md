# Humanlike_Learning

> **⚠️ 已合并进 [Humanlike_AloneTime](https://github.com/lingchenyinmeng/Humanlike_AloneTime) v2.0.0，本仓库不再单独维护。**
>
> 学习功能（求知欲、工具查资料、知识库、`learn_about` / `my_learnings`、`/学习` 命令、学习面板）
> 已整体迁入 **Humanlike_AloneTime**，并成为独处活动之一「学点东西」；原来的独立学习循环已停用。
> 数据 `learning.db` 迁到 `plugin_data/Humanlike_AloneTime/learning.db`；旧目录只作为备份保留。
> 新仓库里有两个页面：**独处日志** 与 **学习**。

给 AstrBot 的机器人一条**自己的求知线**。

配合 `Humanlike_Memory`（记忆）和 `Humanlike_Personality`（人格）用，
但**不装它们也能单独跑**。

## 为什么要有这个插件

人格演化（从对话里归纳）长出来的是「别人眼里的她」。
要长出自己的世界，还得有一点「我自己想知道的事」——所以给一个学习需求：

```
求知欲随时间涨（默认每小时 +0.05，约 20 小时涨满）
     ↓ 涨到门槛（默认 0.6）
自己去学一件事（先把她好奇过的记忆收成通用问题）
     ↓ 学完
求知欲回落三成，学到的连同「她自己的看法」一起存下来
```

## 学什么

1. **从记忆里找**（可选）：类人记忆库里 emotion=curiosity 或带「为什么/怎么/是什么/吗？」的原子，
   只读，不改记忆库；
2. 记忆里没有 → 用配置的 `topics` 话题池；
3. 都没有 → 内置 5 个通用话题。

学到的东西会先被**收成一个可查的通用问题**，再回答要点 + 她自己的看法。比如：

```
素材：鲸宝问顾非言发的图片是什么，说只看到个空框
收成：为什么聊天里发的图片，对方有时只看到一个空框
看法：这种空框挺烦人的，明明发了却像没发一样
```

## 用在哪

| 场景 | 表现 |
|---|---|
| 平时对话 | 最近学的 1~2 条注入上下文，聊到能顺口提起（`[你最近在琢磨的]`） |
| 遇到不懂的 | 模型可调 `learn_about(topic)` 当场学一次再回话 |
| 想看学了什么 | 模型调 `my_learnings()` |
| 主人查状态 | `/学习` 看求知欲进度；`/学习 列表` 看最近学了什么 |

## 配置

| 键 | 默认 | 说明 |
|---|---|---|
| `enabled` | 开 | 总开关 |
| `need_threshold` | 0.6 | 求知欲到多少才学 |
| `growth_per_hour` | 0.05 | 每小时涨多少 |
| `daily_cap` | 3 | 每天最多学几次 |
| `loop_interval_minutes` | 10 | 多久检查一次 |
| `topics` | 空 | 话题池，逗号分隔 |
| `use_memory_curiosity` | 开 | 从记忆里找题目 |
| `memory_db_path` | 空 | 记忆库路径，留空自动探测 |
| `inject_enabled` / `inject_count` / `inject_chars` | 开 / 2 / 220 | 注入设置 |
| `study_timeout` | 40 | 学习调用超时（秒） |
| `provider_id` | 空 | 指定用哪个模型，留空用默认 |

## 边界

- 只学见识，**不碰价值观和底线**（那是人格插件的事）
- 每天有上限，学不到就跳过，不硬凑
- 学过的话题不重复学

## 安装

```bash
cd AstrBot/data/plugins
git clone <this repo>
```

重载插件即可。数据存在 `data/plugin_data/Humanlike_Learning/learning.db`。

## 兼容

AstrBot >= 4.18，不额外依赖第三方库。
