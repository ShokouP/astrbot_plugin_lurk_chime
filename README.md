# Lurk Chime

AstrBot 群聊插件，管理主动接话、冷却和重复回复检查，也可以为不同群配置表达风格、语义提示和本地记忆覆盖检查。

## 功能

- 按概率参与群聊，并设置每日上限、安静时段和最短发言间隔。
- 被点名或提到配置的关键词时提高参与概率。
- 检查话题是否已经转移，过滤过时或重复回复。
- 根据消息长度模拟简短的输入等待，并扣除模型生成所花时间。
- 对反话、认真求助和玩梗提供轻量语义提示。
- 通过本地配置为指定群添加表达提示、创作模式和人设替换。
- 可选使用知识库检索相近用法，或对照本地记忆库与备份。

知识库和记忆检查均为可选。没有配置时，插件不会读取群聊数据库或连接向量服务。

## 安装

1. 将插件目录放入 AstrBot 的 data/plugins/astrbot_plugin_lurk_chime。
2. 将 config.example.json 复制为 config.json。
3. 在 groups 中填入允许主动接话的群号。
4. 在 AstrBot 中启用插件，并确保该群有可用的大模型提供商。

没有 config.json 时，插件采用默认设置，且不会主动向任何群接话。

## 配置

常用参数如下。

| 字段 | 作用 | 默认值 |
|---|---|---:|
| groups | 允许主动接话的群号 | 空列表 |
| chance | 普通消息的主动接话概率 | 0.1 |
| name_boost_chance | 命中名称关键词时的概率 | 0.6 |
| min_interval_sec | 群内主动接话间隔 | 2700 秒 |
| max_per_day | 每日主动接话上限 | 6 |
| context_lines | 保留的上下文条数 | 12 |
| quiet_start / quiet_end | 安静时段 | 23:00–08:00 |
| max_reply_len | 普通主动回复长度上限 | 40 字 |
| group_profiles | 各群的可选风格和语义设置 | 空对象 |

group_profiles 以群号为键。可配置 style_prompt、expressive_writing、typing_delay、persona_replacements、knowledge_base_id、embedding_model、embedding_base_url、semantic_timeout_sec、semantic_top_k、memory_database_path 和 memory_snapshot_path。

知识库检索需要填写 knowledge_base_id，并设置与知识库一致的向量模型和地址。记忆覆盖检查需要填写本机可读的 memory_snapshot_path。群号、本机路径和知识库标识属于本地配置，只保存在 config.json。该文件已加入 .gitignore。

persona_replacements 是可选的字符串替换表，用于调整特定群的人设提示。保持为空即可使用通用行为。

## 发送策略

- 主动接话前等待两秒。最后一条消息过时或已有成员回复时就跳过。
- 每个群使用独立的冷却和去重状态。
- 默认主动接话冷却为 180 秒，直接互动后暂停主动接话 120 秒。
- 语义检索会在设定的超时内完成，失败时继续使用本地规则。
- 严肃求助不触发玩梗提示。

## 隐私

本仓库不包含群聊记录、训练样本、群号、用户 ID、知识库 ID、记忆数据库或本机配置。配置文件、数据库、日志和本地模式状态文件会被 Git 忽略。群消息只按 AstrBot 配置发送给当前使用的模型提供商。

## 许可

MIT License，详见 LICENSE。
