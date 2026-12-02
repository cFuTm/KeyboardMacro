import ctypes
from ctypes import wintypes
from threading import Lock

from .keys import DEFAULT_SHORTCUTS, EXTENDED, KEYS, MODIFIERS, VK_NAMES

ULONG_PTR = wintypes.WPARAM


class KeyboardInput(ctypes.Structure):
    _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ULONG_PTR)]


class MouseInput(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD),
                ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ULONG_PTR)]


class HardwareInput(ctypes.Structure):
    _fields_ = [("message", wintypes.DWORD), ("low", wintypes.WORD), ("high", wintypes.WORD)]


class InputData(ctypes.Union):
    _fields_ = [("keyboard", KeyboardInput), ("mouse", MouseInput), ("hardware", HardwareInput)]


class Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("data", InputData)]


class WindowsSender:
    def __init__(self):
        self._send = ctypes.WinDLL("user32", use_last_error=True).SendInput
        self._send.argtypes = (wintypes.UINT, ctypes.POINTER(Input), ctypes.c_int)
        self._send.restype = wintypes.UINT

    def __call__(self, key, action):
        flags = int(key in EXTENDED)
        if action == "up":
            flags |= 0x0002
        packet = Input(1, InputData(keyboard=KeyboardInput(KEYS[key], 0, flags, 0, 0)))
        ctypes.set_last_error(0)
        if self._send(1, ctypes.byref(packet), ctypes.sizeof(packet)) != 1:
            code = ctypes.get_last_error()
            raise OSError(f"Windows 拒绝发送 {key}（错误码 {code}）。请检查目标窗口的权限级别。")


class KeyboardHook:
    def __init__(self, recorder, dispatch):
        self._recorder = recorder
        self._dispatch = dispatch
        self._lock = Lock()
        self._shortcuts = {}
        self._context = "idle"
        self._pressed = set()
        self._consumed = {}
        self._pending = None
        self._listener = None

    def start(self):
        from pynput import keyboard

        self._listener = keyboard.Listener(win32_event_filter=self._filter)
        self._listener.start()

    def alive(self):
        return bool(self._listener and self._listener.is_alive())

    def stop(self):
        if self._listener:
            self._listener.stop()

    def configure(self, context, shortcuts):
        with self._lock:
            self._context = context
            self._shortcuts = shortcuts

    def accept(self, key, down):
        """Route a physical event. Return True when the foreground should skip it."""
        with self._lock:
            first_press = key not in self._pressed
            if down:
                self._pressed.add(key)
            else:
                self._pressed.discard(key)
            modifiers = {MODIFIERS[item] for item in self._pressed if item in MODIFIERS}
            if not down and key in self._consumed:
                command = self._consumed.pop(key)
                if command is not None:
                    self._complete_shortcut(command, modifiers)
                return True
            if down and key in self._consumed:
                return True
            if down and first_press:
                command = self._command(key, modifiers)
                if command:
                    if command[0] in ("start", "finish", "stop"):
                        self._dispatch(*command)
                        self._consumed[key] = None
                    else:
                        self._consumed[key] = command
                    return True
            if self._pending and not modifiers:
                self._dispatch(*self._pending)
                self._pending = None
            if self._context == "recording" and (not down or first_press):
                self._recorder.feed(key, down)
            return False

    def _complete_shortcut(self, command, modifiers):
        if modifiers:
            self._pending = command
        else:
            self._dispatch(*command)

    def _command(self, key, modifiers):
        action = DEFAULT_SHORTCUTS.get(key) if not modifiers or key == "F12" else None
        active = {"start": ("idle",), "finish": ("recording", "paused"),
                  "play": ("idle", "playing", "play_paused"), "stop": ("playing", "play_paused")}
        if action and self._context in active[action]:
            return action, ""
        if self._context == "idle":
            shortcut = "+".join([name for name in ("Ctrl", "Alt", "Shift", "Win")
                                 if name in modifiers] + [key])
            if shortcut in self._shortcuts:
                return "macro", self._shortcuts[shortcut]
        return None

    def _filter(self, message, data):
        if data.flags & 0x10 or message not in (0x100, 0x101, 0x104, 0x105):
            return False
        key = VK_NAMES.get(data.vkCode)
        if key == "Enter" and data.flags & 1:
            key = "NumpadEnter"
        if key and self.accept(key, message in (0x100, 0x104)):
            self._listener.suppress_event()
        return False
