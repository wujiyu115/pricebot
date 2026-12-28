"""内置事件源清单，每项拥有独立的开关、轮询周期和去重状态。"""

from .codex_reset import CodexResetSource

EVENT_SOURCES = (CodexResetSource(),)
