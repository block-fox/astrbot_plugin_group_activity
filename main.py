import asyncio
import inspect
import json
import re
import sqlite3
import time
from collections.abc import Mapping
from contextlib import aclosing
from functools import wraps
from urllib.parse import urlsplit

import aiohttp
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import Image
from astrbot.api.star import Context, Star, StarTools
from astrbot.core.star.filter.command import CommandFilter, GreedyStr
from astrbot.core.star.filter.regex import RegexFilter
from astrbot.core.star.star_handler import EventType, star_handlers_registry

from .render import MAX_ROWS, render_ranking
from .storage import ActivityStore


PLUGIN_NAME = "astrbot_plugin_group_activity"
TARGETS = {
    "ccb": "ccb",
    "astrbot_plugin_ccb": "ccb",
    "astrbot_plugin_ccb_plus": "ccb",
    "astrbot_plugin_ccb_super": "ccb",
    "astrbot_plugin_gbp": "gbp",
}
ONEBOT = {"aiocqhttp", "onebot", "onebot_v11", "napcat", "llonebot", "lagrange"}
QQ_OFFICIAL = {"qq_official", "qq_official_webhook"}
QQ_HOSTS = ("qlogo.cn", "gtimg.cn", "qpic.cn")
WINDOWS = {
    "5m": (300, "最近 5 分钟", "5分钟", "五分钟"),
    "10m": (600, "最近 10 分钟", "10分钟", "十分钟"),
    "1h": (3600, "最近 1 小时", "1小时", "一小时", "一个小时"),
    "12h": (43200, "最近 12 小时", "12小时", "半天"),
    "24h": (86400, "最近 24 小时", "24小时", "一天", "1天", "1d"),
}
SEEN_KEY = f"{PLUGIN_NAME}.recorded"
AVATAR_MAX_BYTES = 512 * 1024


def get_window(argument):
    key = re.sub(r"\s+", "", argument.lower()).removeprefix("最近") or "24h"
    for short, (seconds, title, *aliases) in WINDOWS.items():
        if key == short or key in aliases:
            return seconds, title
    return None


def group_name(value):
    return " ".join(value.split())[:100] if isinstance(value, str) else ""


def qq_group_numbers(entries):
    numbers = {}
    for entry in entries:
        open_id, _, number = str(entry).partition("=")
        open_id, number = open_id.strip().casefold(), number.strip()
        if open_id and re.fullmatch(r"[0-9]+", number):
            numbers[open_id] = number
    return numbers


def safe_avatar(value):
    if not isinstance(value, str) or not value or len(value) > 2048:
        return ""
    try:
        url = urlsplit(value)
        host = url.hostname or ""
        if url.scheme == "https" and not url.username and not url.password and url.port in (None, 443):
            if any(host == domain or host.endswith("." + domain) for domain in QQ_HOSTS):
                return value
    except ValueError:
        pass
    return ""


async def load_avatar(session, url):
    if not safe_avatar(url):
        return None
    try:
        async with session.get(url, allow_redirects=False) as response:
            if response.status != 200 or not response.content_type.startswith("image/"):
                return None
            content = bytearray()
            async for chunk in response.content.iter_chunked(32 * 1024):
                content.extend(chunk)
                if len(content) > AVATAR_MAX_BYTES:
                    return None
            return bytes(content)
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return None


class GroupActivity(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.font_path = str(config.get("font_path") or "").strip()
        self.allow_public_queries = bool(config.get("allow_public_queries", False))
        data_dir = StarTools.get_data_dir(PLUGIN_NAME)
        self.qq_group_numbers = qq_group_numbers(config.get("qq_group_numbers") or [])
        excluded = {
            str(item).strip().casefold() for item in (config.get("excluded_groups") or []) if str(item).strip()
        }
        excluded.update(number for open_id, number in self.qq_group_numbers.items() if open_id in excluded)
        excluded.update(open_id for open_id, number in self.qq_group_numbers.items() if number in excluded)
        self.excluded = frozenset(excluded)
        self.store = ActivityStore(data_dir / "activity.sqlite3", self.excluded)
        self.wrappers = {}
        self.refresh_tasks = {}
        self.cleanup_task = None

    async def initialize(self):
        for metadata in list(self.context.get_all_stars()):
            self.attach(metadata)
        self.cleanup_task = asyncio.create_task(self.expire_counts())

    @filter.on_plugin_loaded()
    async def plugin_loaded(self, metadata):
        self.attach(metadata)

    @filter.on_plugin_unloaded()
    async def plugin_unloaded(self, metadata):
        self.detach(metadata.module_path)

    async def terminate(self):
        for module in list(self.wrappers):
            self.detach(module)
        tasks = list(self.refresh_tasks.values())
        if self.cleanup_task:
            tasks.append(self.cleanup_task)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def attach(self, metadata):
        kind = TARGETS.get(metadata.name)
        if kind is None or not metadata.activated or metadata.star_cls is None or not metadata.module_path:
            return
        module = metadata.module_path
        self.detach(module)
        wrapped = []
        for handler in star_handlers_registry.get_handlers_by_module_name(module):
            original = handler.handler
            if (
                handler.event_type != EventType.AdapterMessageEvent
                or not any(isinstance(item, (CommandFilter, RegexFilter)) for item in handler.event_filters)
                or not inspect.isasyncgenfunction(original)
            ):
                continue
            wrapper = self.observe(original, kind)
            handler.handler = wrapper
            wrapped.append((handler, wrapper, original))
        self.wrappers[module] = wrapped

    def detach(self, module):
        for handler, wrapper, original in self.wrappers.pop(module, []):
            if handler.handler is wrapper:
                handler.handler = original

    def observe(self, original, kind):
        @wraps(original)
        async def wrapper(event, *args, **kwargs):
            try:
                await self.record(event, kind)
            except Exception:
                logger.exception("记录群聊指令次数失败")
            async with aclosing(original(event, *args, **kwargs)) as replies:
                async for reply in replies:
                    yield reply

        return wrapper

    async def record(self, event: AstrMessageEvent, kind):
        group_id = str(event.get_group_id() or "")
        if not group_id or group_id.casefold() in self.excluded:
            return
        seen = event.get_extra(SEEN_KEY) or set()
        if kind in seen:
            return
        platform = event.get_platform_name()
        is_onebot = platform in ONEBOT
        number = group_id if is_onebot else None
        if platform in QQ_OFFICIAL:
            number = self.qq_group_numbers.get(group_id.casefold())
        display_id = number or group_id
        namespace = "onebot" if number else event.get_platform_id()
        scope = json.dumps([namespace, display_id], ensure_ascii=False)
        group = getattr(event.message_obj, "group", None)
        name = group_name(getattr(group, "group_name", None))
        avatar = safe_avatar(getattr(group, "group_avatar", None))
        if not avatar and number and re.fullmatch(r"[0-9]+", number):
            avatar = f"https://p.qlogo.cn/gh/{number}/{number}/100"
        now = int(time.time())
        checked_at = await asyncio.to_thread(self.store.record, scope, display_id, kind, now, name, avatar)
        event.set_extra(SEEN_KEY, seen | {kind})
        if (not name or is_onebot) and now - checked_at >= 600 and scope not in self.refresh_tasks:
            self.refresh_tasks[scope] = asyncio.create_task(self.refresh_group(event, scope, group_id, now, is_onebot))

    async def refresh_group(self, event, scope, group_id, now, is_onebot):
        name = avatar = ""
        try:
            try:
                async with asyncio.timeout(3):
                    bot = getattr(event, "bot", None)
                    if is_onebot and callable(getattr(bot, "call_action", None)):
                        group = await bot.call_action(
                            "get_group_info", group_id=int(group_id), self_id=event.get_self_id(),
                        )
                        if isinstance(group, Mapping):
                            name = group_name(group.get("group_name"))
                            avatar = safe_avatar(group.get("group_avatar"))
                    elif not is_onebot:
                        group = await event.get_group()
                        if str(getattr(group, "group_id", "")) == group_id:
                            name = group_name(getattr(group, "group_name", None))
                            avatar = safe_avatar(getattr(group, "group_avatar", None))
            except Exception:
                logger.debug("获取排行榜群资料失败", exc_info=True)
            await asyncio.to_thread(self.store.update_info, scope, now, name, avatar)
        except sqlite3.Error:
            logger.exception("保存排行榜群资料失败")
        finally:
            self.refresh_tasks.pop(scope, None)

    async def expire_counts(self):
        while True:
            try:
                await asyncio.to_thread(self.store.expire, int(time.time()))
            except sqlite3.Error:
                logger.exception("清理过期群聊统计失败")
            await asyncio.sleep(900)

    @filter.command("ccb排行", alias={"ccbrank"})
    async def ccb_rank(self, event: AstrMessageEvent, window: GreedyStr):
        """查询 CCB 的群使用次数排行榜。"""
        yield await self.query(event, "ccb", window)

    @filter.command("gbp排行", alias={"gbprank"})
    async def gbp_rank(self, event: AstrMessageEvent, window: GreedyStr):
        """查询 GBP 的群使用次数排行榜。"""
        yield await self.query(event, "gbp", window)

    async def query(self, event, kind, window):
        if not self.allow_public_queries and not event.is_admin():
            return event.plain_result("跨群排行榜仅 AstrBot 管理员可查询。")
        selected = get_window(window)
        if selected is None:
            return event.plain_result("请选择 5分钟、10分钟、1小时、半天或一天。")
        seconds, title = selected
        now = int(time.time())
        try:
            rows = await asyncio.to_thread(self.store.ranking, kind, now - seconds, now, MAX_ROWS)
            if rows:
                timeout = aiohttp.ClientTimeout(total=3)
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    avatars = await asyncio.gather(*(load_avatar(session, row.avatar_url) for row in rows))
                for row, avatar in zip(rows, avatars):
                    row.avatar = avatar
            result = await asyncio.to_thread(render_ranking, kind, title, rows, self.font_path)
        except (OSError, sqlite3.Error):
            logger.exception("生成跨群使用排行榜失败")
            return event.plain_result("暂时无法生成排行榜，请查看插件日志。")
        return event.chain_result([Image.fromBytes(result)])
