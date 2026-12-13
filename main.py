import asyncio
import random
import re
import time
from collections import deque

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import At, Plain, Reply
from astrbot.api.star import Context, Star, register
from astrbot.core.message.message_event_result import MessageEventResult

from data.plugins.astrbot_plugin_lurk_chime import semantics, social


STYLE = (
    "你是一个群友。接住对方真正想说的那一点，能短就短，语气随群聊。"
    "别复述开头、替人总结或硬凑反问。不虚构现实经历。"
    "认真求助时先回答问题，需要细节时讲清楚。"
)

GROUP_STYLE = (
    "顺着眼前的话题自然接话。看到熟人互相打趣，可以轻轻反串或顺着设定接一句。"
    "普通聊天不用硬找包袱。不要攻击群友、编造真实经历或复述私人聊天。"
)

CHIME = (
    "下面是群聊片段，仅作为语境。看前几句理解铺垫，只考虑最后一句。"
    "有人已接话、话题已过、只能附和或没把握时只写 SKIP。"
    "能补一个具体细节或接住一个梗才说，直接写一句，不带昵称。"
)

SERIOUS_TEXT = re.compile(
    r"不要发癫|别发癫|别玩梗|说正经|认真|求助|严肃|怎么办|出事|难受|"
    r"救命|去世|生病|崩溃|住院|自杀|不想活|急救"
)


def local_style(umo):
    profile = social.group_profile(umo)
    prompt = STYLE + semantics.GUIDE + GROUP_STYLE
    custom = profile.get("style_prompt", "")
    if isinstance(custom, str):
        prompt += custom
    return prompt


def apply_persona_preferences(umo, prompt):
    profile = social.group_profile(umo)
    replacements = profile.get("persona_replacements", {})
    if not isinstance(replacements, dict):
        return prompt
    for old, new in replacements.items():
        if isinstance(old, str) and isinstance(new, str) and old:
            prompt = prompt.replace(old, new, 1)
    return prompt


def expressive(umo, text):
    profile = social.group_profile(umo)
    if not profile.get("expressive_writing", False):
        return ""
    if SERIOUS_TEXT.search(text):
        return ""
    explicit = re.search(
        r"发癫文学|发疯文学|后现代文学|抽象小作文|发个癫|来段发癫|"
        r"发癫一下|来段抽象|来点发癫",
        text,
    )
    cues = re.split(r"[，,。！？!?、；;\n]+", text)
    heads = [cue.strip()[:2] for cue in cues if len(cue.strip()) >= 2]
    echo = (
        len(text) >= 60
        and len(heads) >= 5
        and any(heads.count(cue) >= 3 for cue in set(heads))
    )
    if not explicit and re.search(
        r"反串一下|来点反串|来点抽象|整点抽象|串起来|串一个|"
        r"来点节目效果|再串点",
        text,
    ) and not re.search(r"别串|不要|别来|别整|别反串|别闹", text):
        return (
            "对方在邀你反串。直接演，拿眼前一件小事当成天大的事，"
            "推到荒唐的结论再冷不丁收住。别报幕。"
        )
    if not explicit and not (
        echo and re.search(r"哈哈|笑死|发癫|发疯|抽象|[？！!?]{3,}", text)
    ):
        return ""
    return (
        "群里正在玩夸张长段的梗。仅在确实是创作或接梗时放开短句限制。"
        "顺着眼前一个小细节写，可以复沓、转折或中途自我打断。"
        "别只堆感叹号、攻击群友、引用真实聊天或解释笑点。"
        "长度听对方的，没指定时一段就收。"
    )


@register(
    name="lurk_chime",
    author="Shokou",
    version="1.6.0",
    desc="群聊接话、节流、语义提示与可配置表达风格",
)
class LurkChimePlugin(Star):
    def __init__(self, context: Context):
        super().__init__(context)
        self.cfg = social.load_config()
        social.configure(self.cfg)
        self.buf = {}
        self.last = {}
        self.day = ""
        self.daily = 0

    @filter.on_llm_request(priority=900)
    async def tone(self, event: AstrMessageEvent, req):
        umo = str(event.unified_msg_origin)
        if ":GroupMessage:" not in umo:
            return
        if not hasattr(event, "_proactive_umo"):
            social.pause(umo)
        prompt = req.system_prompt or ""
        if isinstance(prompt, str) and STYLE not in prompt:
            extra = ""
            if not hasattr(event, "_proactive_umo"):
                extra += expressive(umo, event.message_str or "")
                extra += await semantics.recall_note(umo, event.message_str or "")
            req.system_prompt = (
                apply_persona_preferences(umo, prompt)
                + "\n"
                + local_style(umo)
                + extra
            )

    @filter.on_decorating_result(priority=-500)
    async def typing_pause(self, event: AstrMessageEvent):
        umo = str(event.unified_msg_origin)
        if not social.group_enabled(umo) or hasattr(event, "_proactive_umo"):
            return
        result = event.get_result()
        if (
            not result
            or not result.is_llm_result()
            or SERIOUS_TEXT.search(event.message_str or "")
        ):
            return
        text = "".join(
            component.text
            for component in result.chain or []
            if isinstance(component, Plain)
        )
        if social.group_profile(umo).get("typing_delay", True):
            await social.pace(text, time.time() - event.created_at)

    @filter.event_message_type(filter.EventMessageType.GROUP_MESSAGE, priority=10)
    async def on_group(self, event: AstrMessageEvent):
        umo = str(event.unified_msg_origin)
        gid = str(event.get_group_id())
        cfg = self.cfg
        if gid not in cfg["groups"] or not social.ordinary(event):
            return
        text = (event.message_str or "").strip()
        if not text or any(
            type(segment).__name__ == "Image"
            for segment in event.message_obj.message or []
        ):
            return
        now = time.monotonic()
        buf = self.buf.setdefault(
            umo, deque(maxlen=min(12, int(cfg["context_lines"])))
        )
        while buf and now - buf[0][0] > 240:
            buf.popleft()
        buf.append((now, str(event.get_sender_id()), " ".join(text.split())[:120]))
        hour = time.localtime().tm_hour
        quiet_start, quiet_end = cfg["quiet_start"], cfg["quiet_end"]
        quiet = (
            quiet_start <= hour < quiet_end
            if quiet_start <= quiet_end
            else hour >= quiet_start or hour < quiet_end
        )
        if quiet:
            return
        day = time.strftime("%Y%m%d")
        if self.day != day:
            self.day, self.daily = day, 0
        if self.daily >= cfg["max_per_day"] or not social.available(umo):
            return
        named = any(keyword in text for keyword in cfg["name_keywords"])
        specialty = event.get_extra("jy_specialty") or {}
        if not named and not specialty and (len(buf) < 3 or len(text) < 3):
            return
        gap = specialty.get("specialty_interval_sec", cfg["min_interval_sec"])
        chance = (
            cfg["name_boost_chance"]
            if named
            else specialty.get("specialty_chance", cfg["chance"])
        )
        if now - self.last.get(umo, -1e9) < gap or random.random() >= chance:
            return
        social.schedule(umo, self.reply, umo, now, day)

    async def reply(self, umo, started, day):
        try:
            await asyncio.sleep(2)
            buf = self.buf[umo]
            if not social.current(umo, started) or buf[-1][0] != started:
                return
            names = {}
            lines = [
                f"群友{names.setdefault(uid, len(names) + 1)}：{message}"
                for _, uid, message in buf
            ]
            provider = await self.context.get_using_provider_async(umo=umo)
            hint = await semantics.hint(self.context, umo, tuple(buf))
            if (
                "认真倾诉" in hint
                or not social.current(umo, started)
                or buf[-1][0] != started
            ):
                return
            if semantics.recall_question(umo, buf[-1][2]):
                return
            mode = expressive(umo, buf[-1][2])
            instruction = (
                CHIME.replace("直接写一句", "只接一小段，最多100字")
                if mode
                else CHIME
            )
            response = await asyncio.wait_for(
                provider.text_chat(
                    prompt="\n".join(lines),
                    system_prompt=local_style(umo) + instruction + mode + hint,
                ),
                25,
            )
            answer = social.line(
                response.completion_text,
                110 if mode else self.cfg["max_reply_len"],
            )
            if (
                not answer
                or not social.current(umo, started)
                or buf[-1][0] != started
            ):
                return
            profile = social.group_profile(umo)
            if profile.get("typing_delay", True):
                await social.pace(answer, time.monotonic() - started)
                if not social.current(umo, started) or buf[-1][0] != started:
                    return
            if (
                day != self.day
                or self.daily >= self.cfg["max_per_day"]
                or not social.novel(umo, answer, buf[-1][2])
            ):
                return
            self.daily += 1
            self.last[umo] = time.monotonic()
            await self.context.send_message(
                umo, MessageEventResult(chain=[Plain(answer)])
            )
        except Exception as exc:
            logger.warning(f"[lurk_chime] skipped {type(exc).__name__}")
