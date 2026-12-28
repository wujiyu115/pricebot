from __future__ import annotations

import json
from contextlib import closing
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.core.config.settings import ConfigManager
from app.core.events.codex_reset import CodexResetSource, resets
from app.core.monitor.events import EventMonitor
from app.core.monitor.store import Store
from app.core.notify import SendResult
from app.core.notify.manager import NotificationManager

NOW = datetime.now(timezone.utc)
EVENT = {
    "id": "2136595292728484104-2",
    "tool": "codex",
    "type": "usage_reset",
    "stage": "scheduled",
    "global": False,
    "scope": "所有付费用户",
    "announcedAt": (NOW - timedelta(hours=2)).isoformat(),
    "completedAt": None,
    "summary": "所有付费用户的 Codex 额度即将重置，预计北京时间 12月27日 08:00前到账。",
}
DONE = {**EVENT, "global": True, "stage": "completed", "completedAt": NOW.isoformat(), "summary": "已重置"}
NOTIFY = {"bark": {"enabled": True}, "ntfy": {"enabled": True}, "webhook": {"enabled": True}}


async def check(client, data, notify):
    # 每轮重建实例，验证重启和旧脚本状态兼容。
    config = ConfigManager(data)
    config.user_config.update(event_monitors={"codex": True}, notify=notify)
    with closing(Store(data / "pricebot.db")) as store:
        monitor = EventMonitor(CodexResetSource(), config, store, NotificationManager(lambda: notify))
        return await monitor.check(client)


def test_codex_only():
    excluded = [
        {**DONE, "tool": "claude-code"},
        {**DONE, "tool": "antigravity"},
        {**EVENT, "scope": "Plus 和 Pro 用户"},
        {**EVENT, "scope": "Pro 用户"},
        {**EVENT, "scope": "Plus 用户", "type": "reset_card"},
        {**EVENT, "announcedAt": (NOW - timedelta(days=8)).isoformat()},
        {**EVENT, "stage": "cancelled"},
        *[{**DONE, "type": name} for name in ("policy", "reset_card", "credit_grant")],
    ]
    assert not list(resets(excluded, NOW))
    assert len(list(resets([EVENT, DONE], NOW))) == 2
    with pytest.raises(ValueError):
        list(resets([{**EVENT, "id": "../../bad"}], NOW))


async def test_poll_and_persist(tmp_path, monkeypatch):
    sent = []

    async def send(self, message, channels):
        sent.append((message, channels))
        return [SendResult(ch, True) for ch in channels]

    monkeypatch.setattr(NotificationManager, "send", send)
    old = {**DONE, "id": "old"}
    feed = [EVENT, old]
    status = 200
    headers = []

    def respond(request):
        headers.append(request.headers.get("If-None-Match"))
        assert request.url == "https://airesetalert.com/api/events"
        return httpx.Response(status, json={"events": feed}, headers={"ETag": '"test"'})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        await check(client, tmp_path, {"bark": {"enabled": True}})
        assert len(sent) == 1
        message, channels = sent[0]
        assert channels == ["bark"]
        assert message.title == "Codex 总重置预告" and "08:00前" in message.body
        assert message.url.endswith("/reset/2136595292728484104-2/")
        status = 304
        await check(client, tmp_path, NOTIFY)
        assert headers == [None, '"test"']
        status = 200
        feed[:] = [{**EVENT, "stage": "rolling_out"}]
        await check(client, tmp_path, {"bark": {"enabled": True}})
        assert len(sent) == 1
        feed[:] = [old, DONE, {**EVENT, "id": "next"}]
        await check(client, tmp_path, NOTIFY)
        assert sent[1][1] == ["bark", "ntfy"]
        feed[:] = [old, EVENT, {**EVENT, "id": "next"}]
        await check(client, tmp_path, NOTIFY)
        assert [m.title for m, _ in sent] == ["Codex 总重置预告", "Codex 总重置已完成", "Codex 总重置预告"]
        state = tmp_path / "codex_reset.json"
        assert state.stat().st_mode & 0o077 == 0
        saved = state.read_bytes()
        status = 429
        with pytest.raises(httpx.HTTPStatusError):
            await check(client, tmp_path, NOTIFY)
        status = 200
        feed.clear()
        with pytest.raises(ValueError):
            await check(client, tmp_path, NOTIFY)
        assert state.read_bytes() == saved
    with closing(Store(tmp_path / "pricebot.db")) as store:
        alerts = store.list_alerts()
        assert len(alerts) == 3 and all(a["price"] is None for a in alerts)
        assert sum("已重置" in alert["message"] for alert in alerts) == 1


async def test_plus_scope_rechecks_old_etag_once(tmp_path, monkeypatch):
    event_id = "2136995950824673692-2"
    plus = {**EVENT, "id": event_id, "scope": "Plus 用户", "summary": "Plus 用户额度即将重置"}
    path = tmp_path / "codex_reset.json"
    path.write_text(json.dumps({"started": NOW.timestamp() - 3600, "etag": '"same"',
                                "sent": {DONE["id"]: {"bark": "completed"}}}))
    titles = []
    headers = []

    async def send(self, message, channels):
        assert channels == ["bark"] and message.url.endswith(f"/{event_id}/")
        titles.append(message.title)
        return [SendResult("bark", True)]

    def respond(request):
        headers.append(request.headers.get("If-None-Match"))
        return httpx.Response(200, json={"events": [DONE, plus]}, headers={"ETag": '"same"'})

    monkeypatch.setattr(NotificationManager, "send", send)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        for phase in ("scheduled", "rolling_out", "completed", "completed"):
            plus.update(stage=phase, completedAt=NOW.isoformat())
            await check(client, tmp_path, {"bark": {"enabled": True}})
    assert headers == [None, '"same"', '"same"', '"same"']
    assert titles == ["Codex Plus 重置预告", "Codex Plus 重置已完成"]
    assert json.loads(path.read_text())["sent"][event_id] == {"bark": "completed"}


async def test_legacy_state_does_not_resend(tmp_path):
    state = tmp_path / "codex_reset.json"
    sent = {EVENT["id"]: {"bark": "completed", "ntfy": "announced"}}
    state.write_text(json.dumps({"started": 1, "sent": sent, "etag": "test", "scopes": ["所有用户"]}))
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"events": [EVENT]}))
    async with httpx.AsyncClient(transport=transport) as client:
        assert await check(client, tmp_path, NOTIFY) == "正常"
        with closing(Store(tmp_path / "pricebot.db")) as store:
            assert not store.list_alerts()
        assert json.loads(state.read_text())["sent"] == sent
        assert await check(client, tmp_path, {}) == "未启用通知渠道"


async def test_completed_without_forecast_and_partial_retry(tmp_path, monkeypatch):
    attempts = []

    async def send(self, message, channels):
        attempts.append(channels)
        return [SendResult(ch, ch == "bark" or len(attempts) > 1) for ch in channels]

    def respond(request):
        assert "If-None-Match" not in request.headers
        return httpx.Response(200, json={"events": [DONE]}, headers={"ETag": '"done"'})

    monkeypatch.setattr(NotificationManager, "send", send)
    path = tmp_path / "codex_reset.json"
    path.write_text(json.dumps({"started": NOW.timestamp() - 300, "sent": {}}))
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        assert await check(client, tmp_path, NOTIFY) == "推送失败，等待重试"
        assert await check(client, tmp_path, NOTIFY) == "正常"
    assert attempts == [["bark", "ntfy"], ["ntfy"]]
    assert json.loads(path.read_text())["etag"] == '"done"'
