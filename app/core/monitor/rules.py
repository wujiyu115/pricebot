"""告警规则求值：纯函数，无 IO，全部可单测。

规则类型:
  - cross_above / cross_below : 最新价 >= / <= 阈值
  - pct_move_up / pct_move_down : 窗口内涨/跌幅 >= 阈值(%)
  - price_move_up / price_move_down : 窗口内绝对涨/跌 >= 阈值(元)
  - stock_in / stock_out : 非价格标的（库存类）的**状态翻转**——标的值为
    有货数量（``Quote.last``），> 0 视为有货。stock_in 在「无货 → 有货」
    翻转时触发（补货通知），stock_out 在「有货 → 无货」时触发（售罄通知），
    状态持续期间不重复触发（与价格规则不同，无阈值/窗口概念）。

防抖: 条件需连续 ``confirm_count`` 次轮询成立才触发；触发后进入
``cooldown_minutes`` 冷却。状态机见 :class:`RuleState`。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

RuleType = Literal[
    "cross_above",
    "cross_below",
    "pct_move_up",
    "pct_move_down",
    "price_move_up",
    "price_move_down",
    "stock_in",
    "stock_out",
]

#: 库存类规则：只看状态翻转（False→True 触发一次），阈值/窗口无意义
STOCK_RULE_TYPES = frozenset({"stock_in", "stock_out"})


RULE_TYPES: list[dict[str, Any]] = [
    {"value": "cross_above", "label": "上穿阈值", "hint": "最新价 ≥ 阈值时触发"},
    {"value": "cross_below", "label": "下穿阈值", "hint": "最新价 ≤ 阈值时触发"},
    {"value": "pct_move_up", "label": "窗口涨幅%", "hint": "N 分钟内涨幅 ≥ 阈值(%)", "window": True},
    {"value": "pct_move_down", "label": "窗口跌幅%", "hint": "N 分钟内跌幅 ≥ 阈值(%)", "window": True},
    {
        "value": "price_move_up", "label": "窗口涨额",
        "hint": "N 分钟内涨幅 ≥ 阈值（报价单位）", "window": True,
    },
    {
        "value": "price_move_down", "label": "窗口跌额",
        "hint": "N 分钟内跌幅 ≥ 阈值（报价单位）", "window": True,
    },
    {
        "value": "stock_in",
        "label": "补货通知",
        "hint": "库存类标的：无货→有货时触发一次（无需阈值）",
        "edge": True,
    },
    {
        "value": "stock_out",
        "label": "售罄通知",
        "hint": "库存类标的：有货→无货时触发一次（无需阈值）",
        "edge": True,
    },
]


@dataclass
class Rule:
    id: str
    target_id: str
    name: str
    type: RuleType
    threshold: float
    window_minutes: int = 30
    confirm_count: int = 1
    cooldown_minutes: int = 60
    channels: list[str] = field(default_factory=list)
    enabled: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "target_id": self.target_id,
            "name": self.name,
            "type": self.type,
            "threshold": self.threshold,
            "window_minutes": self.window_minutes,
            "confirm_count": self.confirm_count,
            "cooldown_minutes": self.cooldown_minutes,
            "channels": list(self.channels),
            "enabled": self.enabled,
        }

    @staticmethod
    def from_dict(data: dict[str, Any]) -> Rule:
        # 注意：cooldown_minutes=0（无冷却）是合法值，不能用 `or` 取默认
        def _get(key: str, default: Any) -> Any:
            value = data.get(key)
            return default if value is None else value

        return Rule(
            id=str(data["id"]),
            target_id=str(data["target_id"]),
            name=str(_get("name", "")),
            type=_get("type", "cross_above"),  # type: ignore[arg-type,assignment]
            threshold=float(_get("threshold", 0.0)),
            window_minutes=int(_get("window_minutes", 30)),
            confirm_count=max(1, int(_get("confirm_count", 1))),
            cooldown_minutes=int(_get("cooldown_minutes", 60)),
            channels=[str(c) for c in (_get("channels", []) or [])],
            enabled=bool(_get("enabled", True)),
        )


@dataclass
class RuleState:
    """防抖状态（engine 内存态，不持久化）。

    ``episode_fired`` 仅库存类规则使用：本轮「状态成立」期间已推送过，
    避免持续有货/售罄时反复推送（价格规则不看它，仍按冷却周期复发）。
    """

    streak: int = 0
    last_fired: float | None = None
    last_condition: bool | None = None
    episode_fired: bool = False


@dataclass
class FireDecision:
    """一次轮询后的决策。"""

    fired: bool
    streak: int
    pending: bool  # 条件成立但未达 confirm_count
    cooldown: bool  # 刚触发过，冷却中


def window_base_price(history: list[tuple[float, float]], now: float, window_seconds: float) -> float | None:
    """窗口基准价：窗口起点处（或窗口内最早）的价格。

    ``history`` 是 (epoch, price) 升序列表，只包含窗口附近的点。
    """
    window_start = now - window_seconds
    in_window = [(ts, p) for ts, p in history if ts >= window_start]
    candidates = in_window or history
    if not candidates:
        return None
    return candidates[0][1]


def evaluate_condition(rule: Rule, last: float, history: list[tuple[float, float]], now: float) -> bool:
    """求规则条件当前是否成立（不含防抖/冷却）。"""
    if rule.type == "cross_above":
        return last >= rule.threshold
    if rule.type == "cross_below":
        return last <= rule.threshold
    # 库存类标的值为「有货数量」，> 0 即有货
    if rule.type == "stock_in":
        return last > 0
    if rule.type == "stock_out":
        return last <= 0

    base = window_base_price(history, now, rule.window_minutes * 60)
    if base is None:
        return False
    delta = last - base
    if rule.type == "pct_move_up":
        return base != 0 and (delta / base) * 100.0 >= rule.threshold
    if rule.type == "pct_move_down":
        return base != 0 and (delta / base) * 100.0 <= -rule.threshold
    if rule.type == "price_move_up":
        return delta >= rule.threshold
    if rule.type == "price_move_down":
        return delta <= -rule.threshold
    return False


def describe_condition(
    rule: Rule, last: float, history: list[tuple[float, float]], now: float
) -> dict[str, Any]:
    """供告警文案/前端展示用的条件细节。"""
    detail: dict[str, Any] = {"type": rule.type, "threshold": rule.threshold}
    if rule.type.startswith(("pct_", "price_")):
        base = window_base_price(history, now, rule.window_minutes * 60)
        detail["window_minutes"] = rule.window_minutes
        detail["base_price"] = base
        if base:
            detail["change"] = last - base
            detail["change_pct"] = (last - base) / base * 100.0
    return detail


def update_rule_state(
    rule: Rule,
    state: RuleState,
    condition_true: bool,
    now: float,
) -> FireDecision:
    """推进防抖状态机，返回是否应当触发。

    库存类规则（stock_in / stock_out）是**边沿触发**：状态从「不成立」
    变为「成立」后只推一次，状态持续期间不再重复推送（价格规则则是条件
    持续成立时按 cooldown 周期复发）。
    """
    state.last_condition = condition_true
    if condition_true:
        state.streak += 1
    else:
        state.streak = 0
        state.episode_fired = False  # 状态解除，下一轮成立重新算一次翻转

    if state.streak == 0:
        return FireDecision(fired=False, streak=0, pending=False, cooldown=False)

    # 边沿规则：同一轮「成立」期间已推送过就保持静默（防重复补货/售罄通知）；
    # 注意不能用「上一轮也成立」判断——confirm_count > 1 时会卡在 pending 永不触发
    if rule.type in STOCK_RULE_TYPES and state.episode_fired:
        return FireDecision(fired=False, streak=state.streak, pending=False, cooldown=False)

    if state.streak < rule.confirm_count:
        return FireDecision(fired=False, streak=state.streak, pending=True, cooldown=False)

    if state.last_fired is not None and now - state.last_fired < rule.cooldown_minutes * 60:
        return FireDecision(fired=False, streak=state.streak, pending=False, cooldown=True)

    state.last_fired = now
    state.streak = 0
    state.episode_fired = True
    return FireDecision(fired=True, streak=0, pending=False, cooldown=False)


def rule_type_label(rule_type: str) -> str:
    for item in RULE_TYPES:
        if item["value"] == rule_type:
            return item["label"]
    return rule_type


__all__ = [
    "RULE_TYPES",
    "STOCK_RULE_TYPES",
    "FireDecision",
    "Rule",
    "RuleState",
    "describe_condition",
    "evaluate_condition",
    "rule_type_label",
    "update_rule_state",
    "window_base_price",
]
