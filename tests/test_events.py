"""用无关的单阶段事件源覆盖注册、调度、隔离与重启去重。"""

import json
import time

import httpx
from fastapi.testclient import TestClient

from app.core.events.base import Event, EventSource
from app.core.notify import Message
from app.server.app import create_app
from tests import helpers


class BulletinSource(EventSource):
    id = "bulletin"
    name = "公告"
    source = "测试站"
    interval_seconds = 1

    async def fetch(self, client, etag):
        return httpx.Response(200, request=httpx.Request("GET", "https://example.test/"), json=["news"])

    def parse(self, response, now):
        return [Event(key, Message(title="新公告", body="正文")) for key in response.json()]


class UnavailableSource(BulletinSource):
    id = "unavailable"
    name = "维护中"

    async def fetch(self, client, etag):
        raise httpx.ReadTimeout("timed out")


def wait_for(client, condition):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        data = client.get("/api/targets").json()
        monitors = {m["id"]: m for m in data["event_monitors"]}
        if condition(monitors):
            return monitors
        time.sleep(0.03)
    raise AssertionError(monitors)


def test_registered_sources_run_independently(tmp_path, monkeypatch):
    monkeypatch.setattr("app.server.services.EVENT_SOURCES", (BulletinSource(), UnavailableSource()))
    config = tmp_path / "config"
    config.mkdir()
    settings = {"notify": {"fake_push": {"enabled": True}}}
    (config / "user_settings.json").write_text(json.dumps(settings))
    url = "/api/targets/events/bulletin"
    with TestClient(create_app(str(tmp_path))) as client:
        for key in ("unavailable", "bulletin"):
            assert client.patch(f"/api/targets/events/{key}", json={"enabled": True}).is_success
        first = wait_for(client, lambda ms: all(m["last_check"] for m in ms.values()))
        assert first["unavailable"]["status"] == "检查失败"
        assert first["bulletin"]["status"] == "正常" and len(helpers.PUSHED) == 1
        wait_for(client, lambda ms: ms["bulletin"]["last_check"] > first["bulletin"]["last_check"])
        assert client.get("/api/dashboard").json()["engine"]["running"]
        [alert] = client.get("/api/alerts?target_id=bulletin").json()["alerts"]
        assert alert["rule_id"] == "event_bulletin" and alert["price"] is None
        assert client.patch(url, json={"enabled": False}).json()["monitor"]["status"] == "已停用"
    with TestClient(create_app(str(tmp_path))) as client:
        [bulletin, failed] = client.get("/api/targets").json()["event_monitors"]
        assert not bulletin["enabled"] and bulletin["last_check"] is None and failed["enabled"]
        assert client.patch(url, json={"enabled": True}).is_success
        wait_for(client, lambda ms: ms["bulletin"]["status"] == "正常")
        assert len(helpers.PUSHED) == 1
        assert client.delete("/api/settings/keys/event_monitors.bulletin").is_success
        assert not client.get("/api/targets").json()["event_monitors"][0]["enabled"]
