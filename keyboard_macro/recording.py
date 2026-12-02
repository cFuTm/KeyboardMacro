from threading import Lock
from time import perf_counter

from .models import Event, MAX_DELAY


class Recorder:
    def __init__(self, clock=perf_counter):
        self._clock = clock
        self._lock = Lock()
        self._state = "idle"
        self._events = []
        self._held = {}
        self._last = None

    def status(self):
        with self._lock:
            return self._state, len(self._events)

    def start(self):
        with self._lock:
            if self._state != "idle":
                return
            self._events = []
            self._last = None
            self._state = "recording"

    def _append(self, key, action, now):
        delay = 0 if self._last is None else round((now - self._last) * 1000)
        self._events.append(Event(key, action, min(MAX_DELAY, max(0, delay))))
        self._last = now

    def feed(self, key, down):
        with self._lock:
            if self._state != "recording" or down == (key in self._held):
                return
            self._append(key, "down" if down else "up", self._clock())
            if down:
                self._held[key] = None
            else:
                del self._held[key]

    def _release_held(self):
        now = self._clock()
        for key in reversed(self._held):
            self._append(key, "up", now)
        self._held.clear()

    def pause(self):
        with self._lock:
            if self._state == "recording":
                self._release_held()
                self._state = "paused"

    def resume(self):
        with self._lock:
            if self._state == "paused":
                self._last = None
                self._state = "recording"

    def stop(self):
        with self._lock:
            if self._state == "idle":
                return []
            self._release_held()
            self._state = "idle"
            events, self._events = self._events, []
            return events
