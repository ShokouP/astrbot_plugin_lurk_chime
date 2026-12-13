"""Optional group-scoped semantic hints and memory coverage checks."""

import asyncio
import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from data.plugins.astrbot_plugin_lurk_chime import social


SERIOUS = re.compile(
    r"别开玩笑|别玩梗|说正经|认真|求助|出事|难受|生病|去世|崩溃|"
    r"住院|自杀|不想活|救命|急救"
)
PLAY = re.compile(r"哈{2,}|绷不住|笑死|蚌埠住|乐死|抽象|发癫|整活|玩梗")
QUESTION = re.compile(r"怎么|为啥|什么|为什么|到底|请问|吗[？?]?$|哪[个里]|多少")
NEG = re.compile(r"又坏|翻车|搞砸|失败|没了|白忙|搞错|倒霉|没过|输了|掉线|迟到|炸了|卡死|寄了")
PRAISE = re.compile(r"真棒|真好|厉害|可真|不愧|真行|太好了|真有你的|好一个")

GUIDE = (
    "结合最近几句判断最后一句是认真提问、反话、自嘲还是接梗。"
    "前文在说坏事时，表面夸奖可能是反话；不要跟着字面恭喜。"
    "现实困境先认真对待，没把握就别强行玩梗。"
)


def local(text, previous=""):
    if SERIOUS.search(text) or SERIOUS.search(previous[-100:]):
        return "可能有人在认真倾诉。不要调侃、反讽或编段子。"
    if PRAISE.search(text) and NEG.search(previous[-100:] + text):
        return "褒义词和上文的坏结果冲突，可能是反话。"
    if PLAY.search(text):
        return "有玩梗信号，顺着具体语境，不要解释笑点。"
    if QUESTION.search(text):
        return "可能在问具体问题，先看是否需要实际答案。"
    return ""


def votes(hits, text, profile):
    grams = {
        word[index : index + 3]
        for word in re.findall("[一-鿿]{3,}", text)
        for index in range(len(word) - 2)
    } - {"不知道", "是什么", "为什么", "我觉得", "是不是", "有没有", "这个是", "怎么办"}
    if not grams:
        return ""
    ignored = profile.get("exclude_sender_pattern", r"机器人|\bbot\b")
    try:
        ignored_names = re.compile(ignored, re.I)
    except (TypeError, re.error):
        ignored_names = re.compile(r"机器人|\bbot\b", re.I)
    seen, labels = set(), Counter()
    for hit in hits:
        if hit.similarity < float(profile.get("semantic_min_similarity", 0.55)):
            continue
        source = hit.data.get("text", "")
        for row in source.splitlines():
            match = re.match(
                r"^\d{4}-\d\d-\d\d \d\d:\d\d ([^:]{1,40}): (.{3,180})$",
                row,
            )
            if not match or ignored_names.search(match[1]):
                continue
            value = match[2].strip()
            if (
                value in seen
                or value == text
                or re.search(r"https?|@|\[|\d{6}", value)
                or not any(gram in value for gram in grams)
            ):
                continue
            seen.add(value)
            tag = local(value)
            if tag:
                labels[tag] += 1
                break
    if labels:
        top, count = labels.most_common(1)[0]
        if count >= 2 and count * 2 > labels.total():
            return "本群相近旧用法的弱提示（以眼前语境为准）：" + top
    return ""


async def hint(context, umo, buf):
    if not social.group_enabled(umo) or not buf:
        return ""
    profile = social.group_profile(umo)
    text = buf[-1][2]
    previous = " ".join(row[2] for row in list(buf)[-4:-1])
    signal = local(text, previous)
    kb_id = profile.get("knowledge_base_id")
    if signal or len(text) < 3 or not kb_id:
        return signal

    async def lookup():
        kb = await context.kb_manager.get_kb(kb_id)
        if kb is None:
            return ""
        vec = kb.vec_db
        provider = vec.embedding_provider
        expected_model = profile.get("embedding_model", "bge-m3")
        expected_base = profile.get("embedding_base_url", "http://127.0.0.1:11434")
        if provider.model != expected_model or provider.base_url.rstrip("/") != expected_base.rstrip("/"):
            return ""
        hits = await vec.retrieve(
            text,
            k=int(profile.get("semantic_top_k", 8)),
            rerank=False,
        )
        return votes(hits, text, profile)

    try:
        return await asyncio.wait_for(
            lookup(), timeout=float(profile.get("semantic_timeout_sec", 1.2))
        )
    except Exception:
        return ""


def recall_question(umo, text):
    profile = social.group_profile(umo)
    return bool(
        profile.get("memory_snapshot_path")
        and re.search(
            r"记忆|失忆|记得|还记|忘了|忘记|记不|想得起|想不起|以前说|那次|上次说|记错",
            text,
        )
    )


def coverage(umo, profile):
    relative_db = profile.get(
        "memory_database_path",
        "plugin_data/astrbot_plugin_livingmemory/livingmemory.db",
    )
    live = Path(__file__).resolve().parents[2] / relative_db
    snapshot = Path(profile["memory_snapshot_path"]).expanduser()

    def rows(path):
        with closing(
            sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.2)
        ) as database:
            return dict(
                database.execute(
                    "SELECT doc_id, text FROM documents "
                    "WHERE json_extract(metadata, '$.session_id') = ? "
                    "AND json_extract(metadata, '$.status') = 'active'",
                    (str(umo),),
                )
            )

    previous, current = rows(snapshot), rows(live)
    current_text = set(current.values())
    missing = sum(
        doc_id not in current and text not in current_text
        for doc_id, text in previous.items()
    )
    return len(previous), len(current), missing


async def recall_note(umo, text):
    if not recall_question(umo, text):
        return ""
    profile = social.group_profile(umo)
    try:
        old, current, missing = await asyncio.wait_for(
            asyncio.to_thread(coverage, umo, profile),
            timeout=float(profile.get("memory_check_timeout_sec", 0.8)),
        )
        if missing:
            return (
                "本群旧记忆库对照发现部分条目未出现在当前库中。"
                "问到记忆完整性时直接承认有些内容记不全。"
                "这不能说明某件具体的事已遗失，按本次检索证据回答。"
            )
        return "这次对照没有确认旧条目缺失，也不能推断所有经历都有记录。"
    except Exception:
        return "本次无法核对记忆完整性。只谈实际查到的内容，不能断言某条已丢。"
