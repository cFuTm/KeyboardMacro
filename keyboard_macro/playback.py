from dataclasses import dataclass
from threading import Condition, Thread
from time import perf_counter

from .models import ACTION_LABELS


@dataclass(frozen=True)
class Progress:
    name: str
    macro_index: int
    macro_count: int
    event_index: int
    event_count: int
    instruction: str


class Player:
    def __init__(self, send):
        self._send = send
        self._condition = Condition()
        self._thread = None
        self._state = "idle"
        self._progress = None
        self._error = None

    def status(self):
        with self._condition:
            return self._state, self._progress, self._error

    def start(self, plan, initial_ms=0):
        with self._condition:
            if self._state != "idle":
                raise ValueError("已有播放任务正在执行。")
            self._state = "playing"
            self._error = self._progress = None
            self._thread = Thread(target=self._run, args=(plan, initial_ms), name="Macro playback")
            self._thread.start()

    def pause(self):
        self._transition("paused", "playing")

    def resume(self):
        self._transition("playing", "paused")

    def stop(self):
        self._transition("stopping", "playing", "paused")

    def _transition(self, state, *previous):
        with self._condition:
            if self._state in previous:
                self._state = state
                self._condition.notify_all()

    def join(self, timeout=None):
        thread = self._thread
        if thread:
            thread.join(timeout)
        return thread is None or not thread.is_alive()

    def _wait(self, delay_ms):
        remaining = delay_ms / 1000
        with self._condition:
            while self._state != "stopping":
                if self._state == "paused":
                    self._condition.wait()
                elif remaining <= 0:
                    return True
                else:
                    started = perf_counter()
                    self._condition.wait(min(remaining, 3600))
                    remaining -= perf_counter() - started
            return False

    def _run(self, plan, initial_ms):
        held = {}
        errors = []
        total = plan.event_count
        done = 0
        try:
            if initial_ms:
                with self._condition:
                    self._progress = Progress("", 0, plan.macro_count, 0, total, "请切换到目标窗口")
                if not self._wait(initial_ms):
                    return
            for index, step in enumerate(plan, 1):
                with self._condition:
                    self._progress = Progress(step.name, index, plan.macro_count, done, total, "准备执行")
                if not self._wait(step.gap_ms):
                    return
                for event in step.events:
                    action = ACTION_LABELS[event.action]
                    instruction = f"{event.key} · {action}" if event.key else action
                    with self._condition:
                        self._progress = Progress(step.name, index, plan.macro_count, done, total, instruction)
                    delay = event.delay_ms if event.delay_enabled else 0
                    while self._wait(delay):
                        with self._condition:
                            if self._state == "playing":
                                if event.key is not None:
                                    self._send(event.key, event.action)
                                if event.action == "down":
                                    held[event.key] = None
                                elif event.action == "up":
                                    held.pop(event.key, None)
                                done += 1
                                break
                        delay = 0
                    else:
                        return
        except Exception as error:
            errors.append(str(error))
        finally:
            for key in reversed(held):
                try:
                    self._send(key, "up")
                except Exception as error:
                    errors.append(f"释放 {key} 失败：{error}")
            with self._condition:
                if self._progress:
                    p = self._progress
                    self._progress = Progress(p.name, p.macro_index, p.macro_count, done, total, p.instruction)
                self._error = "\n".join(errors) or None
                self._state = "idle"
