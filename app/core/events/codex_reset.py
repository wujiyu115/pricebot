"""AI Reset Alert 中的 Codex 总重置和 Plus 用户重置。"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import httpx

from ..notify import Message
from .base import Event, EventSource

SITE = "https://airesetalert.com"
SCOPES = {"所有付费用户": "总重置", "所有用户": "总重置", "Plus 用户": "Plus 重置"}
STAGES = {"scheduled": "预告", "rolling_out": "发放中", "completed": "已完成"}


def resets(events: list, now: datetime) -> Iterator[Event]:
    if not isinstance(events, list) or not events:
        raise ValueError("AI Reset Alert 事件列表异常")
    for event in events:
        if event["tool"] != "codex" or event["type"] != "usage_reset":
            continue
        # 全体付费用户的预告也可能标记为 global=false。
        label = SCOPES.get(event["scope"])
        if not label:
            continue
        stage = event["stage"]
        if stage not in STAGES:
            continue
        done = stage == "completed"
        timestamp = event["completedAt" if done else "announcedAt"]
        when = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if when > now:
            raise ValueError("Codex 事件时间晚于当前时间")
        if not done and now - when >= timedelta(days=7):
            continue
        event_id = event["id"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+", event_id) or not event["summary"].strip():
            raise ValueError("Codex 重置消息缺少有效编号或摘要")
        beijing = when.astimezone(timezone(timedelta(hours=8)))
        action = "完成" if done else "公布"
        message = Message(
            title=f"Codex {label}{STAGES[stage]}",
            body=f"{event['summary']}\nAI Reset Alert · {action}于北京时间 {beijing:%m月%d日 %H:%M}",
            url=f"{SITE}/reset/{event_id}/",
        )
        yield Event(event_id, message, "completed" if done else "announced", when if done else None)


class CodexResetSource(EventSource):
    id = "codex"
    name = "Codex 总重置及 Plus 重置"
    source = "AI Reset Alert"
    url = f"{SITE}/api/events"
    rule_id = "codex_reset"  # 沿用旧任务的告警编号和去重文件
    phases = ("announced", "completed")
    channels = ("bark", "ntfy")
    revision = ",".join(sorted(SCOPES))

    def cache_valid(self, state: dict) -> bool:
        if "revision" not in state:
            return state.get("scopes") == sorted(SCOPES)
        return super().cache_valid(state)

    def parse(self, response: httpx.Response, now: datetime) -> list[Event]:
        events = list(resets(response.json()["events"], now))
        if not events:
            raise ValueError("AI Reset Alert 未返回 Codex 重置记录")
        return events
