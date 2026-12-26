"""监控引擎端到端单测（fake 数据源，验证轮询→落库→防抖→推送全链路）。"""

from __future__ import annotations

import datetime

import tests.helpers as helpers
from app.core.monitor.engine import MonitorEngine
from app.core.monitor.rules import Rule
from app.core.notify.manager import NotificationManager


def build_engine(store, target_store, rule_store, monitor_config=None) -> MonitorEngine:
    config = monitor_config or {"interval_seconds": 30}
    notifier = NotificationManager(lambda: {"fake_push": {"enabled": True}})
    return MonitorEngine(
        target_store=target_store,
        rule_store=rule_store,
        store=store,
        notifier=notifier,
        monitor_config_getter=lambda: config,
    )


def add_target(target_store) -> dict:
    return target_store.add(
        {"name": "测试黄金", "source": "fake_test", "symbol": "FAKE_GOLD", "schedule": "always"}
    )


class TestEnginePolling:
    async def test_poll_stores_tick_and_status(self, store, empty_target_store, rule_store):
        target = add_target(empty_target_store)
        helpers.FakeSource.quotes = [
            helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=895.0, prev_close=890.0)
        ]
        engine = build_engine(store, empty_target_store, rule_store)
        result = await engine.refresh_now(target["id"])

        assert result is not None
        assert result["quote"].last == 895.0
        assert result["last_error"] is None
        ticks = store.get_ticks(target["id"])
        assert len(ticks) == 1
        assert ticks[0]["price"] == 895.0

    async def test_poll_error_recorded(self, store, empty_target_store, rule_store):
        target = add_target(empty_target_store)
        helpers.FakeSource.quotes = []  # fetch 会抛 SourceError
        engine = build_engine(store, empty_target_store, rule_store)
        result = await engine.refresh_now(target["id"])
        assert result is not None
        assert result.get("last_error")
        assert result.get("error_count") == 1
        assert store.get_ticks(target["id"]) == []

    async def test_refresh_unknown_target(self, store, empty_target_store, rule_store):
        engine = build_engine(store, empty_target_store, rule_store)
        assert await engine.refresh_now("missing") is None


class TestUnifiedTickStamps:
    async def test_tick_stamps_all_targets_with_same_timestamp(self, store, empty_target_store, rule_store):
        """同一 tick 内所有标的时间戳一致——防 2 倍间隔漂移（>= 临界比较翻转）"""
        add_target(empty_target_store)
        empty_target_store.add(
            {"name": "二号标的", "source": "fake_test", "symbol": "FAKE_GOLD", "schedule": "always"}
        )
        helpers.FakeSource.quotes = [
            helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=890.0),
            helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=891.0),
        ]
        engine = build_engine(store, empty_target_store, rule_store)
        await engine._tick()

        stamps = list(engine._last_poll.values())
        assert len(stamps) == 2
        assert len(set(stamps)) == 1, f"同一 tick 的 last_poll 应一致，实际: {stamps}"

    async def test_manual_refresh_stamps_last_poll(self, store, empty_target_store, rule_store):
        """手动刷新也要打点：30s 内引擎不重复轮询"""
        target = add_target(empty_target_store)
        helpers.FakeSource.quotes = [
            helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=890.0),
            helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=891.0),
        ]
        engine = build_engine(store, empty_target_store, rule_store)
        await engine.refresh_now(target["id"])
        assert target["id"] in engine._last_poll

        # 手动刷新后立刻 _tick：不应重复轮询（quote 已被手动刷新消耗）
        await engine._tick()
        ticks = store.get_ticks(target["id"])
        assert len(ticks) == 1, "手动刷新后 30s 内引擎不应重复轮询"


class TestEngineRules:
    async def test_cross_above_fires_and_pushes(self, store, empty_target_store, rule_store):
        target = add_target(empty_target_store)
        rule_store.add(
            Rule(
                id="r1",
                target_id=target["id"],
                name="金价上穿900",
                type="cross_above",
                threshold=900.0,
                channels=["fake_push"],
            ).as_dict()
        )
        helpers.FakeSource.quotes = [
            helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=905.0, prev_close=890.0)
        ]
        engine = build_engine(store, empty_target_store, rule_store)

        await engine.refresh_now(target["id"])

        assert len(helpers.PUSHED) == 1
        channel, message = helpers.PUSHED[0]
        assert channel == "fake_push"
        assert "上穿" in message.title
        assert "905.00" in message.body

        alerts = store.list_alerts()
        assert len(alerts) == 1
        assert alerts[0]["rule_name"] == "金价上穿900"
        assert alerts[0]["price"] == 905.0

    async def test_condition_not_met_no_push(self, store, empty_target_store, rule_store):
        target = add_target(empty_target_store)
        rule_store.add(
            Rule(
                id="r1",
                target_id=target["id"],
                name="金价上穿900",
                type="cross_above",
                threshold=900.0,
            ).as_dict()
        )
        helpers.FakeSource.quotes = [helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=880.0)]
        engine = build_engine(store, empty_target_store, rule_store)
        await engine.refresh_now(target["id"])
        assert helpers.PUSHED == []
        assert store.list_alerts() == []

    async def test_confirm_count_debounces(self, store, empty_target_store, rule_store):
        target = add_target(empty_target_store)
        rule_store.add(
            Rule(
                id="r1",
                target_id=target["id"],
                name="金价上穿900",
                type="cross_above",
                threshold=900.0,
                confirm_count=3,
                cooldown_minutes=0,
                channels=["fake_push"],
            ).as_dict()
        )
        engine = build_engine(store, empty_target_store, rule_store)

        for price in (905.0, 905.0, 905.0):
            helpers.FakeSource.quotes = [helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=price)]
            await engine.refresh_now(target["id"])

        # 前两次 pending，第三次才触发一次
        assert len(helpers.PUSHED) == 1
        assert len(store.list_alerts()) == 1

        # 触发后 streak 归零：需重新连续确认 3 次才会再次触发
        for price in (906.0, 906.0):
            helpers.FakeSource.quotes = [helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=price)]
            await engine.refresh_now(target["id"])
        assert len(helpers.PUSHED) == 1  # 前两次仍是 pending

        helpers.FakeSource.quotes = [helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=906.0)]
        await engine.refresh_now(target["id"])
        assert len(helpers.PUSHED) == 2  # 冷却为 0，第三次确认后再次触发

    async def test_cooldown_suppresses_refire(self, store, empty_target_store, rule_store):
        target = add_target(empty_target_store)
        rule_store.add(
            Rule(
                id="r1",
                target_id=target["id"],
                name="下穿880",
                type="cross_below",
                threshold=880.0,
                cooldown_minutes=60,
                channels=["fake_push"],
            ).as_dict()
        )
        engine = build_engine(store, empty_target_store, rule_store)

        for price in (875.0, 875.0):
            helpers.FakeSource.quotes = [helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=price)]
            await engine.refresh_now(target["id"])

        # 第一次触发，第二次被 60 分钟冷却压掉
        assert len(helpers.PUSHED) == 1

    async def test_window_rule_uses_history(self, store, empty_target_store, rule_store):
        target = add_target(empty_target_store)
        rule_store.add(
            Rule(
                id="r1",
                target_id=target["id"],
                name="30分钟涨1%",
                type="pct_move_up",
                threshold=1.0,
                window_minutes=30,
                channels=["fake_push"],
            ).as_dict()
        )
        engine = build_engine(store, empty_target_store, rule_store)

        # 第一笔：880.0（成为窗口基准价）
        helpers.FakeSource.quotes = [helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=880.0)]
        await engine.refresh_now(target["id"])
        assert helpers.PUSHED == []

        # 第二笔：890.0 -> +1.14%，触发
        helpers.FakeSource.quotes = [helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=890.0)]
        await engine.refresh_now(target["id"])
        assert len(helpers.PUSHED) == 1
        assert "窗口基准" in helpers.PUSHED[0][1].body


class TestLiveView:
    async def test_live_view_shape(self, store, empty_target_store, rule_store):
        target = add_target(empty_target_store)
        empty_target_store.add(
            {"name": "停用标的", "source": "fake_test", "symbol": "FAKE_GOLD", "enabled": False}
        )
        helpers.FakeSource.quotes = [helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=895.0)]
        engine = build_engine(store, empty_target_store, rule_store)
        await engine.refresh_now(target["id"])

        view = engine.get_live_view()
        assert len(view) == 2
        by_name = {v["target"]["name"]: v for v in view}
        assert by_name["测试黄金"]["quote"]["last"] == 895.0
        assert by_name["停用标的"]["quote"] is None


class TestSourceErrorNotify:
    """源失效推送：连续失败阈值 + 独立重复间隔 + 独立渠道。"""

    @staticmethod
    def _config(**overrides) -> dict:
        cfg = {
            "interval_seconds": 30,
            "source_error_notify": {
                "enabled": True,
                "min_failures": 2,
                "repeat_minutes": 30,
                "channels": ["fake_push"],
            },
        }
        cfg["source_error_notify"].update(overrides)
        return cfg

    async def test_fires_after_consecutive_failures(self, store, empty_target_store, rule_store):
        target = add_target(empty_target_store)
        helpers.FakeSource.quotes = []  # fetch 抛 SourceError
        engine = build_engine(store, empty_target_store, rule_store, self._config())

        await engine.refresh_now(target["id"])  # 失败 1：未达阈值，不推
        assert helpers.PUSHED == []
        await engine.refresh_now(target["id"])  # 失败 2：达标，推送
        assert len(helpers.PUSHED) == 1
        title, msg = helpers.PUSHED[0]
        assert title == "fake_push"
        assert "数据源失效" in msg.title
        assert "测试黄金" in msg.title
        assert "连续 2 次获取失败" in msg.body

        alerts = store.list_alerts(limit=10)
        assert len(alerts) == 1
        assert alerts[0]["rule_id"] == "source_error"
        assert alerts[0]["rule_name"] == "源失效"
        assert alerts[0]["price"] is None

    async def test_repeat_interval_throttles(self, store, empty_target_store, rule_store):
        target = add_target(empty_target_store)
        helpers.FakeSource.quotes = []
        engine = build_engine(
            store, empty_target_store, rule_store, self._config(min_failures=1, repeat_minutes=30)
        )

        await engine.refresh_now(target["id"])
        await engine.refresh_now(target["id"])  # 间隔内：节流
        await engine.refresh_now(target["id"])
        assert len(helpers.PUSHED) == 1

    async def test_repeat_zero_pushes_every_failure(self, store, empty_target_store, rule_store):
        target = add_target(empty_target_store)
        helpers.FakeSource.quotes = []
        engine = build_engine(
            store, empty_target_store, rule_store, self._config(min_failures=1, repeat_minutes=0)
        )

        await engine.refresh_now(target["id"])
        await engine.refresh_now(target["id"])
        assert len(helpers.PUSHED) == 2  # repeat=0 不节流

    async def test_recovery_resets_counter_and_throttle(self, store, empty_target_store, rule_store):
        target = add_target(empty_target_store)
        engine = build_engine(store, empty_target_store, rule_store, self._config())

        helpers.FakeSource.quotes = []
        await engine.refresh_now(target["id"])
        await engine.refresh_now(target["id"])  # 推送 1 次
        assert len(helpers.PUSHED) == 1

        helpers.FakeSource.quotes = [helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=895.0)]
        await engine.refresh_now(target["id"])  # 恢复：error_count 归零、节流重置
        assert engine.get_live_view()[0]["error_count"] == 0

        helpers.FakeSource.quotes = []
        await engine.refresh_now(target["id"])  # 重新失败 1 次：需重新累计
        assert len(helpers.PUSHED) == 1
        await engine.refresh_now(target["id"])  # 失败 2 次：重新达标，再推
        assert len(helpers.PUSHED) == 2

    async def test_independent_channels(self, store, empty_target_store, rule_store):
        """源失效推送只走配置的渠道，不影响规则推送渠道。"""
        target = add_target(empty_target_store)
        # fake_push2 未在 notify 配置中启用 -> send 返回 disabled
        from app.core.notify.manager import NotificationManager

        config = self._config(channels=["fake_push", "fake_push2"])
        notifier = NotificationManager(
            lambda: {"fake_push": {"enabled": True}, "fake_push2": {"enabled": False}}
        )
        engine = MonitorEngine(
            target_store=empty_target_store,
            rule_store=rule_store,
            store=store,
            notifier=notifier,
            monitor_config_getter=lambda: config,
        )
        helpers.FakeSource.quotes = []
        await engine.refresh_now(target["id"])
        await engine.refresh_now(target["id"])
        assert len(helpers.PUSHED) == 1  # 只有 fake_push 成功
        alerts = store.list_alerts(limit=10)
        assert alerts[0]["channels"] == ["fake_push", "fake_push2"]

    async def test_disabled_by_default(self, store, empty_target_store, rule_store):
        target = add_target(empty_target_store)
        helpers.FakeSource.quotes = []
        engine = build_engine(store, empty_target_store, rule_store)  # 无该配置
        for _ in range(5):
            await engine.refresh_now(target["id"])
        assert helpers.PUSHED == []
        assert store.list_alerts(limit=10) == []


class TestBriefingNotify:
    """聚合行情简报：所有标的最新价合并成**一条**推送，全局单一计时。"""

    @staticmethod
    def _config(**overrides) -> dict:
        cfg = {
            "interval_seconds": 30,
            "briefing_notify": {"enabled": True, "interval_days": 1, "channels": ["fake_push"]},
        }
        cfg["briefing_notify"].update(overrides)
        return cfg

    @staticmethod
    def _quote(price: float) -> helpers.Quote:
        return helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=price, prev_close=900.0, unit="元/克")

    async def test_first_success_then_interval(self, store, empty_target_store, rule_store):
        import time

        target = add_target(empty_target_store)
        engine = build_engine(store, empty_target_store, rule_store, self._config())

        helpers.FakeSource.quotes = [self._quote(897.0)]
        await engine.refresh_now(target["id"])  # 首次成功即推（聚合）
        assert len(helpers.PUSHED) == 1
        msg = helpers.PUSHED[0][1]
        assert "价格简报" in msg.title
        assert "1 个标的" in msg.title
        assert "测试黄金  897.00 元/克  -0.33%" in msg.body
        assert msg.body.endswith(" · 每日简报")
        assert "【加密货币" not in msg.body
        alerts = store.list_alerts(limit=10)
        assert alerts[0]["rule_id"] == "briefing" and alerts[0]["price"] is None

        for _ in range(3):
            helpers.FakeSource.quotes = [self._quote(898.0)]
            await engine.refresh_now(target["id"])  # 间隔未到：不推
        assert len(helpers.PUSHED) == 1

        # 时间回拨：上次推送时间改为 1 天前 -> 再推
        engine._brief_sent_at = time.time() - 86400 - 1
        helpers.FakeSource.quotes = [self._quote(900.0)]
        await engine.refresh_now(target["id"])
        assert len(helpers.PUSHED) == 2
        assert "900.00" in helpers.PUSHED[1][1].body

    async def test_all_targets_in_one_message(self, store, empty_target_store, rule_store):
        import time

        t1 = add_target(empty_target_store)
        t2 = empty_target_store.add(
            {"name": "另一个", "source": "fake_test", "symbol": "FAKE_GOLD", "schedule": "always"}
        )
        t3 = empty_target_store.add(
            {"name": "暂无报价", "source": "fake_test", "symbol": "FAKE_GOLD", "schedule": "always"}
        )
        engine = build_engine(store, empty_target_store, rule_store, self._config())

        # 首次成功轮询即推：此刻只有 t1 有报价，消息仅含 1 个标的
        helpers.FakeSource.quotes = [self._quote(895.0), self._quote(896.0), self._quote(897.0)]
        await engine.refresh_now(t1["id"])
        assert len(helpers.PUSHED) == 1
        msg = helpers.PUSHED[0][1]
        assert "1 个标的" in msg.title
        assert "测试黄金" in msg.body and "895.00" in msg.body
        # 其余标的尚未轮询：尾部汇总一句
        assert "另有 2 个标的暂无报价" in msg.body

        await engine.refresh_now(t2["id"])  # 计时未到：不推
        assert len(helpers.PUSHED) == 1

        # 回拨后轮询第 3 个标的：一条消息聚齐全部 3 个报价
        engine._brief_sent_at = time.time() - 86400 - 1
        await engine.refresh_now(t3["id"])
        assert len(helpers.PUSHED) == 2
        body = helpers.PUSHED[1][1].body
        assert "3 个标的" in helpers.PUSHED[1][1].title
        assert all(n in body for n in ("测试黄金", "另一个", "暂无报价"))
        assert "895.00" in body and "896.00" in body and "897.00" in body
        assert "个标的暂无报价" not in body

    async def test_manual_send_ignores_enabled(self, store, empty_target_store, rule_store):
        target = add_target(empty_target_store)
        engine = build_engine(store, empty_target_store, rule_store)  # 未启用简报

        # 无任何报价：手动触发不发
        result = await engine.send_briefing_now()
        assert result["ok"] is False and result["sent"] == 0
        assert helpers.PUSHED == []

        helpers.FakeSource.quotes = [self._quote(893.0)]
        await engine.refresh_now(target["id"])  # enabled=False：周期简报不推
        assert helpers.PUSHED == []

        result = await engine.send_briefing_now()  # 手动触发不著 enabled
        assert result["ok"] is True and result["sent"] == 1
        assert len(helpers.PUSHED) == 1
        assert "手动推送" in helpers.PUSHED[0][1].body

        # 手动发送重置计时器：紧接着的周期检查不会立即再推
        helpers.FakeSource.quotes = [self._quote(894.0)]
        await engine.refresh_now(target["id"])
        assert len(helpers.PUSHED) == 1

    async def test_interval_zero_pushes_every_poll(self, store, empty_target_store, rule_store):
        target = add_target(empty_target_store)
        engine = build_engine(store, empty_target_store, rule_store, self._config(interval_days=0))

        for i in range(3):
            helpers.FakeSource.quotes = [self._quote(895.0 + i)]
            await engine.refresh_now(target["id"])
        assert len(helpers.PUSHED) == 3  # 0 = 每次成功轮询都推
        assert "每次轮询" in helpers.PUSHED[0][1].body

    async def test_failures_do_not_reset_timer(self, store, empty_target_store, rule_store):
        import time

        target = add_target(empty_target_store)
        engine = build_engine(store, empty_target_store, rule_store, self._config())
        tid = target["id"]

        helpers.FakeSource.quotes = [self._quote(895.0)]
        await engine.refresh_now(tid)  # 首推，计时开始
        helpers.FakeSource.quotes = []
        await engine.refresh_now(tid)  # 失败：不影响计时
        engine._brief_sent_at = time.time() - 86400 - 1
        helpers.FakeSource.quotes = [self._quote(896.0)]
        await engine.refresh_now(tid)
        assert len(helpers.PUSHED) == 2

    async def test_independent_channels(self, store, empty_target_store, rule_store):
        from app.core.notify.manager import NotificationManager

        config = self._config(channels=["fake_push", "other"])
        notifier = NotificationManager(lambda: {"fake_push": {"enabled": True}})
        engine = MonitorEngine(
            target_store=empty_target_store,
            rule_store=rule_store,
            store=store,
            notifier=notifier,
            monitor_config_getter=lambda: config,
        )
        target = add_target(empty_target_store)
        helpers.FakeSource.quotes = [self._quote(895.0)]
        await engine.refresh_now(target["id"])
        assert len(helpers.PUSHED) == 1  # 只走 fake_push
        alerts = store.list_alerts(limit=10)
        assert alerts[0]["channels"] == ["fake_push", "other"]

    async def test_concurrent_polls_send_one_briefing(
        self, store, empty_target_store, rule_store, monkeypatch
    ):
        """同一 tick 多个标的并发轮询成功：简报只发一条（回归：同秒连发 3 条）。

        生产事故（2026-10-17）：到期后同一 tick 内 3 个标的并发进入
        _maybe_send_briefing，都通过间隔检查（打点在发送完成后才更新），
        连发 3 条 Bark。修复 = 锁内原子「检查+预打点」，发送在锁外。

        fake 源/渠道原生无 yield 点，任务会串行跑完，竞态无法夏现——
        必须强制交错：fetch 加 sleep(0)，通知渠道加 50ms 延迟，
        让多个任务同时悬浮在发送阶段（旧代码下 = 3 条全过检查）。
        """
        import asyncio

        async def slow_fetch(self, symbol, extra=None):
            await asyncio.sleep(0)
            if not self.quotes:
                raise helpers.SourceError("fake source exhausted")
            return self.quotes.pop(0)

        async def slow_send(self, message, config):
            await asyncio.sleep(0.05)
            helpers.PUSHED.append((self.name, message))
            return helpers.SendResult(self.name, True, "captured")

        monkeypatch.setattr(helpers.FakeSource, "fetch", slow_fetch)
        monkeypatch.setattr(helpers.FakeNotifier, "send", slow_send)

        add_target(empty_target_store)
        empty_target_store.add(
            {"name": "另一个", "source": "fake_test", "symbol": "FAKE_GOLD", "schedule": "always"}
        )
        empty_target_store.add(
            {"name": "第三个", "source": "fake_test", "symbol": "FAKE_GOLD", "schedule": "always"}
        )
        engine = build_engine(store, empty_target_store, rule_store, self._config())

        helpers.FakeSource.quotes = [self._quote(895.0), self._quote(896.0), self._quote(897.0)]
        await engine._tick()  # 3 个标的同 tick 并发轮询成功
        assert len(helpers.PUSHED) == 1  # 只发一条（旧代码：3 条）
        # 先到的协程立刻发送，兄弟协程报价尚未落位：首条可能不含全部标的，
        # 但一定包含首个标的的报价
        assert "895.00" in helpers.PUSHED[0][1].body

        # 后续 tick 间隔未到：不再发
        helpers.FakeSource.quotes = [self._quote(898.0)] * 3
        await engine._tick()
        assert len(helpers.PUSHED) == 1

    async def test_disabled_by_default(self, store, empty_target_store, rule_store):
        target = add_target(empty_target_store)
        engine = build_engine(store, empty_target_store, rule_store)  # 无该配置
        for i in range(5):
            helpers.FakeSource.quotes = [self._quote(895.0 + i)]
            await engine.refresh_now(target["id"])
        assert helpers.PUSHED == []
        assert store.list_alerts(limit=10) == []


class TestMessageLinks:
    """简报/告警消息的链接注入：源自带链接（quote.extra.url）优先，其次标的 extra.link_url。"""

    @staticmethod
    def _brief_config() -> dict:
        return {
            "interval_seconds": 30,
            "briefing_notify": {"enabled": True, "interval_days": 1, "channels": ["fake_push"]},
        }

    async def test_alert_uses_quote_source_url(self, store, empty_target_store, rule_store):
        target = add_target(empty_target_store)
        rule_store.add(
            Rule(
                id="r1",
                target_id=target["id"],
                name="跌破心理价",
                type="cross_below",
                threshold=2300.0,
                channels=["fake_push"],
            ).as_dict()
        )
        helpers.FakeSource.quotes = [
            helpers.Quote(
                symbol="FAKE_GOLD",
                name="测试黄金",
                last=2200.0,
                extra={"url": "https://post.smzdm.com/p/abc/"},
            )
        ]
        engine = build_engine(store, empty_target_store, rule_store)
        await engine.refresh_now(target["id"])
        assert len(helpers.PUSHED) == 1
        assert helpers.PUSHED[0][1].url == "https://post.smzdm.com/p/abc/"  # 源链接直通

    async def test_alert_falls_back_to_target_link_url(self, store, empty_target_store, rule_store):
        target = empty_target_store.add(
            {
                "name": "带链接标的",
                "source": "fake_test",
                "symbol": "FAKE_GOLD",
                "schedule": "always",
                "extra": {"link_url": "https://www.mi.com/buy/detail?product_id=50001315"},
            }
        )
        rule_store.add(
            Rule(
                id="r1",
                target_id=target["id"],
                name="降价提醒",
                type="cross_below",
                threshold=1500.0,
                channels=["fake_push"],
            ).as_dict()
        )
        helpers.FakeSource.quotes = [
            helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=999.0)
        ]
        engine = build_engine(store, empty_target_store, rule_store)
        await engine.refresh_now(target["id"])
        assert len(helpers.PUSHED) == 1
        assert helpers.PUSHED[0][1].url == "https://www.mi.com/buy/detail?product_id=50001315"

    async def test_alert_no_link_by_default(self, store, empty_target_store, rule_store):
        target = add_target(empty_target_store)
        rule_store.add(
            Rule(
                id="r1",
                target_id=target["id"],
                name="上穿",
                type="cross_above",
                threshold=800.0,
                channels=["fake_push"],
            ).as_dict()
        )
        helpers.FakeSource.quotes = [helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=905.0)]
        engine = build_engine(store, empty_target_store, rule_store)
        await engine.refresh_now(target["id"])
        assert helpers.PUSHED[0][1].url == ""

    async def test_briefing_rows_include_links(self, store, empty_target_store, rule_store):
        import time

        t1 = add_target(empty_target_store)  # 源链接
        t2 = empty_target_store.add(
            {
                "name": "自定义链接",
                "source": "fake_test",
                "symbol": "FAKE_GOLD",
                "schedule": "always",
                "extra": {"link_url": "https://example.com/product"},
            }
        )
        t3 = empty_target_store.add(
            {"name": "无链接", "source": "fake_test", "symbol": "FAKE_GOLD", "schedule": "always"}
        )
        engine = build_engine(store, empty_target_store, rule_store, self._brief_config())

        helpers.FakeSource.quotes = [
            helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=895.0, extra={"url": "https://post.smzdm.com/p/xyz/"}),
        ]
        await engine.refresh_now(t1["id"])
        msg = helpers.PUSHED[0][1]
        assert "🔗 https://post.smzdm.com/p/xyz/" in msg.body
        assert msg.url == ""

        engine._brief_sent_at = time.time() - 86400 - 1
        helpers.FakeSource.quotes = [helpers.Quote(symbol="FAKE_GOLD", name="自定义链接", last=896.0)]
        await engine.refresh_now(t2["id"])
        msg2 = helpers.PUSHED[1][1]
        assert "🔗 https://example.com/product" in msg2.body
        assert msg2.url == ""

        engine._brief_sent_at = time.time() - 86400 - 1
        helpers.FakeSource.quotes = [helpers.Quote(symbol="FAKE_GOLD", name="无链接", last=897.0)]
        await engine.refresh_now(t3["id"])
        msg3 = helpers.PUSHED[2][1]
        assert "3 个标的" in msg3.title
        assert msg3.body.count("https://post.smzdm.com/p/xyz/") == 1
        assert msg3.body.count("https://example.com/product") == 1
        assert msg3.url == ""


class TestTickScheduling:
    async def test_disabled_target_not_polled(self, store, empty_target_store, rule_store):
        target = add_target(empty_target_store)
        empty_target_store.update(target["id"], {"enabled": False})
        helpers.FakeSource.quotes = [helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=895.0)]
        engine = build_engine(store, empty_target_store, rule_store)
        await engine._tick()
        assert store.get_ticks(target["id"]) == []

    async def test_sge_schedule_skips_weekend(self, store, empty_target_store, rule_store, monkeypatch):
        import datetime

        target = add_target(empty_target_store)
        empty_target_store.update(target["id"], {"schedule": "sge"})
        helpers.FakeSource.quotes = [helpers.Quote(symbol="FAKE_GOLD", name="测试黄金", last=895.0)]
        engine = build_engine(store, empty_target_store, rule_store)

        # 周六 10:00，非交易时段
        saturday = datetime.datetime(2026, 10, 17, 10, 0)
        monkeypatch.setattr("app.core.monitor.engine.datetime", SimpleDatetime(saturday))
        await engine._tick()
        assert store.get_ticks(target["id"]) == []


class SimpleDatetime:
    """让 engine.datetime.now() 返回固定时间。"""

    def __init__(self, fixed: datetime.datetime) -> None:
        self._fixed = fixed

    def now(self):
        return self._fixed


class TestStockRules:
    """库存类标的（礼品卡补货）：last 是有货面额数，告警文案要显示有货/售罄而非价格。"""

    @staticmethod
    def _stock_quote(in_stock: bool, count: float = 2.0) -> helpers.Quote:
        return helpers.Quote(
            symbol="Apple Gift Card",
            name="苹果礼品卡",
            last=count,
            unit="",
            extra={
                "kind": "stock",
                "url": "https://shop.pockyt.io/goods/Apple%20Gift%20Card/all",
                "in_stock": in_stock,
                "stock_count": int(count),
                "sku_total": 3,
                "summary": "有货：Apple Gift Card_5–500 USD" if in_stock else "全部售罄（3 个面额）",
                "items": [{"name": "Apple Gift Card_5–500 USD"}] if in_stock else [],
            },
        )

    @staticmethod
    def _add_stock_target(target_store) -> dict:
        return target_store.add(
            {
                "name": "Pockyt 苹果礼品卡",
                "source": "fake_test",
                "symbol": "Apple Gift Card",
                "schedule": "always",
            }
        )

    async def test_restock_fires_once_with_stock_message(self, store, empty_target_store, rule_store):
        target = self._add_stock_target(empty_target_store)
        rule_store.add(
            Rule(
                id="r1",
                target_id=target["id"],
                name="补货提醒",
                type="stock_in",
                threshold=0.0,
                channels=["fake_push"],
            ).as_dict()
        )
        engine = build_engine(store, empty_target_store, rule_store)

        # 第一次轮询：无货 -> 不推
        helpers.FakeSource.quotes = [self._stock_quote(False, 0.0)]
        await engine.refresh_now(target["id"])
        assert helpers.PUSHED == []

        # 补货 -> 推一条，标题带 📦，正文列出有货面额与链接
        helpers.FakeSource.quotes = [self._stock_quote(True, 2.0)]
        await engine.refresh_now(target["id"])
        assert len(helpers.PUSHED) == 1
        message = helpers.PUSHED[0][1]
        assert "📦" in message.title
        assert "有货 2/3 个面额" in message.title
        assert "Apple Gift Card_5–500 USD" in message.body
        assert "https://shop.pockyt.io/goods/Apple%20Gift%20Card/all" in message.body
        assert "0.00" not in message.body  # 不能把有货数量当价格展示
        assert message.url.startswith("https://shop.pockyt.io/")

        # 持续有货：不再重复推送（边沿触发）
        for _ in range(3):
            helpers.FakeSource.quotes = [self._stock_quote(True, 3.0)]
            await engine.refresh_now(target["id"])
        assert len(helpers.PUSHED) == 1

        alerts = store.list_alerts()
        assert alerts[0]["rule_name"] == "补货提醒"
        assert alerts[0]["price"] is None  # 计数不是价格

    async def test_restart_preserves_briefing_and_stock_episode(self, store, empty_target_store, rule_store):
        target_id = self._add_stock_target(empty_target_store)["id"]
        rule_store.add(Rule("r1", target_id, "补货", "stock_in", 0, cooldown_minutes=0).as_dict())
        config = {"briefing_notify": {"enabled": True, "interval_days": 1}}

        async def poll_after_restart(count):
            engine = build_engine(store, empty_target_store, rule_store, config)
            engine._restore_notifications()
            helpers.FakeSource.quotes = [self._stock_quote(count > 0, count)]
            await engine.refresh_now(target_id)

        await poll_after_restart(1)
        assert len(helpers.PUSHED) == 2
        await poll_after_restart(2)
        await poll_after_restart(0)
        assert len(helpers.PUSHED) == 2
        await poll_after_restart(1)
        assert len(helpers.PUSHED) == 3 and "有货" in helpers.PUSHED[-1][1].title

    async def test_stock_alert_limits_items_to_two_lines(self, store, empty_target_store, rule_store):
        target = self._add_stock_target(empty_target_store)
        rule_store.add(
            Rule(
                id="r1", target_id=target["id"], name="补货提醒",
                type="stock_in", threshold=0,
            ).as_dict()
        )
        quote = self._stock_quote(True, 5.0)
        quote.extra["items"] = [
            {"name": f"面额{i}", "price": 10.0}
            for i in range(1, 6)
        ]
        helpers.FakeSource.quotes = [quote]
        engine = build_engine(store, empty_target_store, rule_store)
        await engine.refresh_now(target["id"])
        body = helpers.PUSHED[0][1].body
        item_lines = [line for line in body.splitlines() if line.startswith("· ")]
        assert len(item_lines) == 2
        assert "面额1" in item_lines[0] and "面额2" in item_lines[1]
        assert "另有 3 个" in item_lines[-1]
        assert "面额3" not in body

    async def test_sold_out_rule(self, store, empty_target_store, rule_store):
        target = self._add_stock_target(empty_target_store)
        rule_store.add(
            Rule(
                id="r1",
                target_id=target["id"],
                name="售罄提醒",
                type="stock_out",
                threshold=0.0,
                channels=["fake_push"],
            ).as_dict()
        )
        engine = build_engine(store, empty_target_store, rule_store)

        helpers.FakeSource.quotes = [self._stock_quote(True, 1.0)]
        await engine.refresh_now(target["id"])
        assert helpers.PUSHED == []

        helpers.FakeSource.quotes = [self._stock_quote(False, 0.0)]
        await engine.refresh_now(target["id"])
        assert len(helpers.PUSHED) == 1
        assert "🚫" in helpers.PUSHED[0][1].title
        assert "全部售罄（3 个面额）" in helpers.PUSHED[0][1].title

    async def test_alert_uses_source_labels(self, store, empty_target_store, rule_store, monkeypatch):
        target = add_target(empty_target_store)
        monkeypatch.setattr(helpers.FakeSource, "reference_label", "24h 开盘价")
        rule_store.add(
            Rule(id="r1", target_id=target["id"], name="涨", type="cross_above", threshold=1).as_dict()
        )
        helpers.FakeSource.quotes = [helpers.Quote(symbol="FAKE_GOLD", last=100, prev_close=95)]
        engine = build_engine(store, empty_target_store, rule_store)
        await engine.refresh_now(target["id"])
        assert "较24h 开盘价 +5.26%" in helpers.PUSHED[0][1].body

    async def test_alert_with_custom_stock_unit(self, store, empty_target_store, rule_store, monkeypatch):
        target = self._add_stock_target(empty_target_store)
        monkeypatch.setattr(helpers.FakeSource, "kind", "stock")
        monkeypatch.setattr(helpers.FakeSource, "stock_unit", "档位")
        rule_store.add(
            Rule(id="r1", target_id=target["id"], name="补货提醒", type="stock_in", threshold=0).as_dict()
        )
        helpers.FakeSource.quotes = [
            helpers.Quote(
                symbol="FAKE_GOLD", last=2,
                extra={"in_stock": True, "sku_total": 3, "items": [{"name": "演示档位"}]},
            )
        ]
        engine = build_engine(store, empty_target_store, rule_store)
        await engine.refresh_now(target["id"])
        message = helpers.PUSHED[0][1]
        assert "有货 2/3 个档位" in message.title
        assert "· 演示档位" in message.body

    async def test_briefing_row_for_stock_target(self, store, empty_target_store, rule_store, monkeypatch):
        monkeypatch.setattr(helpers.FakeSource, "category", "礼品卡库存")
        target = self._add_stock_target(empty_target_store)
        cfg = {
            "interval_seconds": 30,
            "briefing_notify": {"enabled": True, "interval_days": 1, "channels": ["fake_push"]},
        }
        engine = build_engine(store, empty_target_store, rule_store, cfg)
        helpers.FakeSource.quotes = [self._stock_quote(False, 0.0)]
        await engine.refresh_now(target["id"])

        assert len(helpers.PUSHED) == 1
        body = helpers.PUSHED[0][1].body
        assert "【礼品卡库存】\nPockyt 苹果礼品卡  售罄 0/3" in body
        assert "0.00" not in body

    async def test_mixed_briefing(self, store, empty_target_store, rule_store):
        engine = build_engine(store, empty_target_store, rule_store)
        for source, name, quote in [
            ("pockyt", "礼品卡", self._stock_quote(True, 1)),
            ("smzdm", "相机", helpers.Quote(symbol="cam", last=2000, unit="元", prev_close=2500)),
            ("binance", "比特币", helpers.Quote(symbol="BTC", last=50250, unit="USDT", prev_close=50000)),
            ("sina", "黄金", helpers.Quote(symbol="gold", last=789, unit="元/克")),
        ]:
            target = empty_target_store.add({"name": name, "source": source, "symbol": quote.symbol})
            engine._set_status(target["id"], error=None, quote=quote)

        result = await engine.send_briefing_now()
        assert result["sent"] == 4 and len(helpers.PUSHED) == 1
        msg = helpers.PUSHED[0][1]
        assert msg.body.split("\n\n")[:-1] == [
            "【礼品卡库存】\n礼品卡  有货 1/3\n🔗 https://shop.pockyt.io/goods/Apple%20Gift%20Card/all",
            "【商品价格】\n相机  2,000.00 元  较原价 -20.00%",
            "【加密货币】\n比特币  50,250.00 USDT  24h +0.50%",
            "【市场行情】\n黄金  789.00 元/克",
        ]
        assert msg.body.endswith(" · 手动推送") and not msg.url
        assert "[礼品卡](https://shop.pockyt.io/goods/Apple%20Gift%20Card/all)  有货 1/3" in msg.markdown
        assert msg.markdown.count("https://") == 1 and "🔗" not in msg.markdown
        assert "**加密货币**  \n比特币" in msg.markdown

    async def test_group_from_source_or_target(self, store, empty_target_store, rule_store, monkeypatch):
        engine = build_engine(store, empty_target_store, rule_store)
        monkeypatch.setattr(helpers.FakeSource, "category", "新来源")
        for name, group in [("A", ""), ("B_[1]", "自选"), ("C", "")]:
            target = add_target(empty_target_store)
            empty_target_store.update(target["id"], {"name": name, "briefing_group": group})
            helpers.FakeSource.quotes = [helpers.Quote(symbol=name, last=1, extra={"url": "https://x.test/(p)"})]
            await engine.refresh_now(target["id"])
        await engine.send_briefing_now()
        msg = helpers.PUSHED[0][1]
        assert msg.body.count("【新来源】") == 1
        assert msg.body.index("A  1.00") < msg.body.index("C  1.00") < msg.body.index("【自选】")
        assert r"[B\_\[1\]](https://x.test/%28p%29)" in msg.markdown
        monkeypatch.setattr(helpers.FakeSource, "category", "新分组")
        await engine.send_briefing_now()
        updated = helpers.PUSHED[1][1].body
        assert "【新分组】" in updated and "【自选】" in updated and "【新来源】" not in updated
