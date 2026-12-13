"""Shared per-group timing, duplicate checks, and local configuration."""

import asyncio
import json
import random
import re
import time
from collections import deque
from difflib import SequenceMatcher
from pathlib import Path


_CONFIG_PATH = Path(__file__).with_name("config.json")
_CONFIG = {}
_until = {}
_recent = {}
_direct = {}
_tasks = set()
_typing_lock = asyncio.Lock()
_last_text = 0.0

DEFAULTS = {
    "groups": [],
    "chance": 0.1,
    "name_boost_chance": 0.6,
    "name_keywords": [],
    "min_interval_sec": 2700,
    "max_per_day": 6,
    "context_lines": 12,
    "quiet_start": 23,
    "quiet_end": 8,
    "max_reply_len": 40,
    "group_profiles": {},
}


def load_config():
    config = {**DEFAULTS}
    try:
        local = json.loads(_CONFIG_PATH.read_text("utf-8-sig"))
        if isinstance(local, dict):
            config.update(local)
    except FileNotFoundError:
        pass
    config["groups"] = [str(group) for group in config.get("groups", [])]
    config["group_profiles"] = config.get("group_profiles", {})
    return config


def configure(config):
    global _CONFIG
    _CONFIG = config


def group_id(umo):
    parts = str(umo).split(":")
    if len(parts) == 3 and parts[1] == "GroupMessage":
        return parts[2]
    return ""


def group_enabled(umo):
    return group_id(umo) in _CONFIG.get("groups", [])


def group_profile(umo):
    if not group_enabled(umo):
        return {}
    profiles = _CONFIG.get("group_profiles", {})
    profile = profiles.get(group_id(umo), {}) if isinstance(profiles, dict) else {}
    return profile if isinstance(profile, dict) else {}


def available(umo):
    return time.monotonic() >= _until.get(str(umo), 0)


def claim(umo):
    if not available(umo):
        return False
    _until[str(umo)] = time.monotonic() + 180
    return True


def pause(umo):
    key = str(umo)
    _direct[key] = time.monotonic()
    _until[key] = max(_until.get(key, 0), _direct[key] + 120)


def ordinary(event):
    if event.is_at_or_wake_command:
        pause(event.unified_msg_origin)
        return False
    if str(event.get_self_id()) == str(event.get_sender_id()):
        return False
    if (event.message_str or "").strip().startswith(("/", "!", "#", "！")):
        return False
    return not any(
        type(segment).__name__ in ("At", "Reply", "AtAll")
        for segment in event.message_obj.message or []
    )


def schedule(umo, fn, *args):
    if not claim(umo):
        return
    task = asyncio.create_task(fn(*args))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def current(umo, started):
    return (
        _direct.get(str(umo), 0) <= started
        and time.monotonic() - started < 35
    )


def line(text, limit=40):
    text = str(text or "").strip().strip('“”"').rstrip("。").strip()
    if not text or len(text) > limit or "\n" in text:
        return ""
    if re.search(
        r"(?i)skip|跳过|不回复|不发言|保持沉默|^\s*(回复|答)[:：]|"
        r"https?://|@|\[CQ:|<think|^\W+$",
        text,
    ):
        return ""
    return text


def novel(umo, text, incoming):
    normalize = lambda value: re.sub(r"[\W_]+", "", value.casefold())
    value = normalize(text)
    recent = _recent.setdefault(str(umo), deque(maxlen=10))
    if (
        not value
        or value == normalize(incoming)
        or any(SequenceMatcher(None, value, old).ratio() >= 0.8 for old in recent)
    ):
        return False
    recent.append(value)
    return True


def typing_seconds(text, factor=1.0):
    units = sum(0.45 if char.isascii() else 1 for char in text if char.isalnum())
    if not units:
        return 0.0
    breaks = len(re.findall(r"[，,。！？?!…\n]+", text))
    return min(3.0, (0.22 + units * 0.10 + min(3, breaks) * 0.06) * factor)


async def pace(text, elapsed=0.0):
    """Approximate typing time while crediting model generation time."""
    global _last_text
    duration = typing_seconds(text, random.uniform(0.88, 1.12))
    if not duration:
        return
    start = time.monotonic() - max(0.0, elapsed)
    async with _typing_lock:
        now = time.monotonic()
        delay = duration - (now - max(start, _last_text))
        if delay > 0:
            await asyncio.sleep(delay)
        _last_text = time.monotonic()
