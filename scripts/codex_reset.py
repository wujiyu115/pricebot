"""Unraid 定时运行一次，复用 PriceBot 的渠道和告警历史。工作目录为 /app。"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Iterator
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx

from app.core.config.settings import ConfigManager
from app.core.monitor.store import Store
from app.core.notify import Message
from app.core.notify.manager import NotificationManager
from app.utils.logger import logger

SITE = "https://airesetalert.com"
CHANNELS = ("bark", "ntfy")
SCOPES = {"所有付费用户": "总重置", "所有用户": "总重置", "Plus 用户": "Plus 重置"}
STAGES = {"scheduled": "预告", "rolling_out": "发放中", "completed": "已完成"}


def resets(events: list, now: datetime) -> Iterator[tuple[str, str, datetime, Message]]:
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
        yield event_id, "completed" if done else "announced", when, message


def save(path: Path, state: dict) -> None:
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        json.dump(state, tmp)
    Path(tmp.name).replace(path)


async def check(client: httpx.AsyncClient, data: Path, notify: dict) -> str:
    channels = [name for name in CHANNELS if notify.get(name, {}).get("enabled")]
    if not channels:
        return "未启用通知渠道"
    path = data / "codex_reset.json"
    if path.exists():
        state = json.loads(path.read_text(encoding="utf-8"))
    else:
        state = {"started": datetime.now(timezone.utc).timestamp(), "sent": {}}
    # 范围扩大时即使上游未更新，也要重新匹配当前预告。
    etag = state.pop("etag", None)
    if state.get("scopes") != sorted(SCOPES):
        etag = None
        state["scopes"] = sorted(SCOPES)
    response = await client.get(f"{SITE}/api/events", headers={"If-None-Match": etag} if etag else {})
    if response.status_code == 304:
        print("AI Reset Alert 未更新 (304)")
        return "正常"
    response.raise_for_status()
    now = datetime.now(timezone.utc)
    events = list(resets(response.json()["events"], now))
    if not events:
        raise ValueError("AI Reset Alert 未返回 Codex 重置记录")
    notifier = NotificationManager(lambda: notify)
    failed = False
    for event_id, phase, when, message in events:
        sent = state["sent"].setdefault(event_id, {})
        # 以后再启用其他渠道，也不补发监控开始前已完成的事件。
        if phase == "completed" and not sent and when.timestamp() < state["started"]:
            sent.update(dict.fromkeys(CHANNELS, "completed"))
            continue
        pending = [ch for ch in channels if sent.get(ch) not in (phase, "completed")]
        if not pending:
            continue
        results = await notifier.send(message, channels=pending)
        for result in results:
            if result.ok:
                sent[result.channel] = phase
            else:
                failed = True
            print(message.title, event_id, result.channel, "ok" if result.ok else "failed")
        save(path, state)
        with closing(Store(data / "pricebot.db")) as store:
            store.add_alert(
                ts=now.timestamp(),
                rule_id="codex_reset",
                target_id="codex",
                rule_name=message.title,
                price=None,
                message=f"{message.body}\n{message.url}",
                channels=pending,
                results=[
                    {"channel": r.channel, "ok": r.ok, "detail": "ok" if r.ok else "发送失败"}
                    for r in results
                ],
            )
    # 有渠道失败时下次重新拉取，避免 304 跳过补发。
    if not failed:
        state["etag"] = response.headers.get("etag")
    save(path, state)
    print(f"已检查 {len(events)} 条 Codex 重置记录")
    return "推送失败，等待重试" if failed else "正常"


async def run(client: httpx.AsyncClient, data: Path, notify: dict) -> None:
    status = "检查失败"
    try:
        status = await check(client, data, notify)
    finally:
        # 304 也写心跳，和去重状态分开，避免将事件编号、ETag 等暴露给页面。
        directory = data / "event_monitors"
        directory.mkdir(exist_ok=True)
        save(directory / "codex.json", {
            "id": "codex", "name": "Codex 总重置及 Plus 重置", "source": "AI Reset Alert",
            "interval_seconds": 300, "last_check": datetime.now(timezone.utc).timestamp(),
            "status": status,
        })


async def main() -> None:
    logger.disable("app.core.notify.manager")  # User Scripts 日志不记录设备信息和 ntfy 主题
    notify = ConfigManager("config").user_config.get("notify", {})
    async with httpx.AsyncClient(timeout=15) as client:
        await run(client, Path("data"), notify)


if __name__ == "__main__":
    asyncio.run(main())
