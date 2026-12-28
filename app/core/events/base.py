"""事件源声明。阶段按先后排列，同一事件只向后推进。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime

import httpx

from ..notify import Message


@dataclass(frozen=True)
class Event:
    id: str
    message: Message
    phase: str = "new"
    # 提供时间时，首次接入会跳过早于监控起点的历史事件。留空用于仍有效的预告。
    occurred_at: datetime | None = None


class EventSource(ABC):
    id: str
    name: str
    source: str
    url: str
    interval_seconds = 300
    phases = ("new",)
    channels: tuple[str, ...] = ()  # 默认使用所有已启用渠道
    revision = "1"  # 过滤条件变化时使缓存失效

    @property
    def rule_id(self) -> str:
        return f"event_{self.id}"

    def cache_valid(self, state: dict) -> bool:
        return state.get("revision") == self.revision

    async def fetch(self, client: httpx.AsyncClient, etag: str | None) -> httpx.Response:
        return await client.get(self.url, headers={"If-None-Match": etag} if etag else {})

    @abstractmethod
    def parse(self, response: httpx.Response, now: datetime) -> list[Event]:
        """返回有效事件。无效响应应抛异常，以保留上次状态并在下一轮重试。"""
