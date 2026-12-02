from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import re
from uuid import uuid4

from .keys import KEYS

MAX_DELAY = 2_147_483_647
MAX_LOOPS = 9999
ACTION_LABELS = {"down": "Key Down", "up": "Key Up", "wait": "纯等待"}


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_id():
    return str(uuid4())


@dataclass
class Event:
    key: str | None
    action: str
    delay_ms: int = 0
    delay_enabled: bool = True
    use_default_delay: bool = False


@dataclass
class Macro:
    name: str
    events: list[Event] = field(default_factory=list)
    id: str = field(default_factory=new_id)
    created_at: str = field(default_factory=timestamp)
    modified_at: str = field(default_factory=timestamp)
    shortcut: str = ""
    number: int | None = None


@dataclass
class Playlist:
    name: str
    macro_ids: list[str] = field(default_factory=list)
    loop_count: int = 1
    interval_ms: int = 0
    id: str = field(default_factory=new_id)


@dataclass
class Project:
    macros: list[Macro] = field(default_factory=list)
    playlists: list[Playlist] = field(default_factory=list)
    default_delays: dict[str, int] = field(
        default_factory=lambda: {"down": 0, "up": 0, "wait": 100}
    )
    next_macro_number: int | None = None

    def __post_init__(self):
        if self.next_macro_number is None:
            self.next_macro_number = max((macro.number or 0 for macro in self.macros), default=0) + 1
            for macro in self.macros:
                if macro.number is None:
                    self._assign_number(macro)

    def _assign_number(self, macro):
        macro.number = self.next_macro_number
        self.next_macro_number += 1

    def add_macro(self, macro):
        self._assign_number(macro)
        self.macros.append(macro)

    def macros_in_range(self, text):
        match = re.fullmatch(r"\s*([0-9]{1,15})(?:\s*[-–—－]\s*([0-9]{1,15}))?\s*", text)
        if not match:
            raise ValueError("请输入编号或编号范围，例如 12 或 12-35。")
        start, end = (int(number) for number in (match[1], match[2] or match[1]))
        if not 1 <= start <= end:
            raise ValueError("请输入从小到大排列的正整数编号。")
        macros = sorted((macro for macro in self.macros if start <= macro.number <= end),
                        key=lambda macro: macro.number)
        if not macros:
            raise ValueError("这个编号范围内没有宏。")
        return macros

    def macro(self, macro_id):
        return next((macro for macro in self.macros if macro.id == macro_id), None)

    def remove_macro(self, macro_id):
        self.macros[:] = [macro for macro in self.macros if macro.id != macro_id]
        for playlist in self.playlists:
            playlist.macro_ids[:] = [item for item in playlist.macro_ids if item != macro_id]


def validate_event(event):
    if not isinstance(event.action, str) or event.action not in ACTION_LABELS:
        raise ValueError(f"无效动作：{event.action}")
    if event.action == "wait":
        if event.key is not None:
            raise ValueError("纯等待指令的按键字段应为空。")
    elif not isinstance(event.key, str) or event.key not in KEYS:
        raise ValueError(f"无效按键：{event.key}")
    if type(event.delay_ms) is not int or not 0 <= event.delay_ms <= MAX_DELAY:
        raise ValueError(f"延迟必须为 0 至 {MAX_DELAY} 毫秒之间的整数。")
    if type(event.delay_enabled) is not bool:
        raise ValueError("延迟启用状态必须是布尔值。")
    if type(event.use_default_delay) is not bool:
        raise ValueError("延迟来源状态必须是布尔值。")


def effective_delay(event, default_delays):
    return default_delays[event.action] if event.use_default_delay else event.delay_ms


def edit_delays(events, rows, operation, value=0, default_delays=None):
    for index in set(rows):
        event = events[index]
        if operation in ("enable", "disable"):
            event.delay_enabled = operation == "enable"
        elif operation in ("default", "custom"):
            event.use_default_delay = operation == "default"
        else:
            delay = effective_delay(event, default_delays) + value if operation == "adjust" else value
            event.delay_ms = min(MAX_DELAY, max(0, delay))
            event.use_default_delay = False


@dataclass(frozen=True)
class PlaybackStep:
    name: str
    events: tuple[Event, ...]
    gap_ms: int = 0


@dataclass(frozen=True)
class PlaybackPlan:
    macros: tuple[PlaybackStep, ...]
    loops: int
    interval_ms: int

    def __iter__(self):
        first = True
        for _ in range(self.loops):
            for macro in self.macros:
                yield replace(macro, gap_ms=0 if first else self.interval_ms)
                first = False

    @property
    def event_count(self):
        return sum(len(macro.events) for macro in self.macros) * self.loops

    @property
    def macro_count(self):
        return len(self.macros) * self.loops


def playback_plan(project, target):
    if isinstance(target, Macro):
        macros, loops, interval = [target], 1, 0
    else:
        macros = [project.macro(macro_id) for macro_id in target.macro_ids]
        loops, interval = target.loop_count, target.interval_ms
    if not macros:
        raise ValueError("请先向播放列表添加宏。")
    if None in macros:
        raise ValueError("播放列表引用了已不存在的宏。")
    if (type(loops) is not int or not 1 <= loops <= MAX_LOOPS
            or type(interval) is not int or not 0 <= interval <= MAX_DELAY):
        raise ValueError("播放列表的循环次数或宏间隔无效。")
    snapshots = {}
    for macro in macros:
        if macro.id in snapshots:
            continue
        if not macro.events:
            raise ValueError(f"宏「{macro.name}」没有指令。")
        held = set()
        for index, event in enumerate(macro.events, 1):
            validate_event(event)
            if event.action == "wait":
                continue
            if (event.action == "up") != (event.key in held):
                raise ValueError(f"宏「{macro.name}」第 {index} 条指令的 {event.key} 按下与释放顺序不匹配。")
            if event.action == "down":
                held.add(event.key)
            else:
                held.remove(event.key)
        if held:
            raise ValueError(f"宏「{macro.name}」缺少释放指令：{'、'.join(sorted(held))}。")
        events = tuple(replace(event, delay_ms=effective_delay(event, project.default_delays), use_default_delay=False)
                       for event in macro.events)
        snapshots[macro.id] = PlaybackStep(macro.name, events)
    return PlaybackPlan(tuple(snapshots[macro.id] for macro in macros), loops, interval)
