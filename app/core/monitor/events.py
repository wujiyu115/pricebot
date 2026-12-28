"""独立于报价轮询的事件检查、按渠道去重和告警记录。"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx

from ...utils.logger import logger
from ..config.settings import ConfigManager
from ..events.base import EventSource
from ..notify import list_notifiers
from ..notify.manager import NotificationManager
from .store import Store


class EventMonitor:
    def __init__(
        self, source: EventSource, config: ConfigManager, store: Store, notifier: NotificationManager
    ):
        self.source = source
        self.config = config
        self.store = store
        self.notifier = notifier
        self.path = store.db_path.with_name(f"{source.rule_id}.json")
        self.active = self.enabled
        self.changed = asyncio.Event()
        self.last_check: float | None = None
        self.status = "等待检查"

    @property
    def enabled(self) -> bool:
        settings = self.config.user_config.get("event_monitors")
        return isinstance(settings, dict) and settings.get(self.source.id) is True

    def snapshot(self) -> dict:
        source = self.source
        enabled = self.enabled
        status = self.status if enabled else "已停用"
        if enabled and self.last_check and time.time() - self.last_check > 2 * source.interval_seconds:
            status = "检查超时"
        return {
            "id": source.id, "name": source.name, "source": source.source,
            "interval_seconds": source.interval_seconds, "last_check": self.last_check,
            "status": status, "enabled": enabled,
        }

    def _save(self, state: dict) -> None:
        with NamedTemporaryFile(mode="w", dir=self.path.parent, delete=False) as tmp:
            json.dump(state, tmp)
        Path(tmp.name).replace(self.path)

    async def check(self, client: httpx.AsyncClient) -> str:
        source = self.source
        notify = self.config.user_config.get("notify", {})
        candidates = source.channels or tuple(c["name"] for c in list_notifiers())
        channels = [name for name in candidates if notify.get(name, {}).get("enabled")]
        if not channels:
            return "未启用通知渠道"
        if self.path.exists():
            state = json.loads(self.path.read_text(encoding="utf-8"))
        else:
            state = {"started": time.time(), "sent": {}}
        etag = state.pop("etag", None)
        if not source.cache_valid(state):
            etag = None
            state["revision"] = source.revision
        response = await source.fetch(client, etag)
        if response.status_code == 304:
            return "正常"
        response.raise_for_status()
        now = datetime.now(timezone.utc)
        events = source.parse(response, now)
        failed = False
        for event in events:
            if not self.enabled:
                return "已停用"
            sent = state["sent"].setdefault(event.id, {})
            if not sent and event.occurred_at and event.occurred_at.timestamp() < state["started"]:
                sent.update(dict.fromkeys(candidates, event.phase))
                continue
            reached = source.phases[source.phases.index(event.phase):]
            pending = [ch for ch in channels if sent.get(ch) not in reached]
            if not pending:
                continue
            message = event.message
            results = await self.notifier.send(message, channels=pending)
            for result in results:
                if result.ok:
                    sent[result.channel] = event.phase
            if any(sent.get(ch) != event.phase for ch in pending):
                failed = True
            self._save(state)
            self.store.add_alert(
                ts=now.timestamp(), rule_id=source.rule_id, target_id=source.id,
                rule_name=message.title, price=None,
                message="\n".join(filter(None, (message.body, message.url))), channels=pending,
                results=[
                    {"channel": r.channel, "ok": r.ok, "detail": "ok" if r.ok else "发送失败"}
                    for r in results
                ],
            )
        # 有渠道失败时不缓存 ETag，避免 304 跳过补发。
        if not failed:
            state["etag"] = response.headers.get("etag")
        self._save(state)
        return "推送失败，等待重试" if failed else "正常"

    async def wake(self) -> None:
        self.active = self.enabled
        if self.active:
            self.status = "等待检查"
        self.changed.set()

    async def run_forever(self) -> None:
        while True:
            self.changed.clear()
            if not self.enabled:
                await self.changed.wait()
                continue
            started = time.monotonic()
            self.status = "检查中"
            try:
                async with httpx.AsyncClient(timeout=15) as client:
                    self.status = await self.check(client)
            except Exception as exc:
                self.status = "检查失败"
                logger.warning(f"event[{self.source.id}] check failed: {type(exc).__name__}")
            self.last_check = time.time()
            delay = max(1.0, self.source.interval_seconds - (time.monotonic() - started))
            try:
                await asyncio.wait_for(self.changed.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass
