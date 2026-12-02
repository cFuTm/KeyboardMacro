"""Windows virtual-key names shared by the editor, hook and player."""

KEYS = {
    "Backspace": 0x08, "Tab": 0x09, "Enter": 0x0D, "Pause": 0x13,
    "CapsLock": 0x14, "Esc": 0x1B, "Space": 0x20,
    "PageUp": 0x21, "PageDown": 0x22, "End": 0x23, "Home": 0x24,
    "Left": 0x25, "Up": 0x26, "Right": 0x27, "Down": 0x28,
    "PrintScreen": 0x2C, "Insert": 0x2D, "Delete": 0x2E,
    "LWin": 0x5B, "RWin": 0x5C, "Menu": 0x5D, "Numpad*": 0x6A,
    "Numpad+": 0x6B, "Numpad-": 0x6D, "Numpad.": 0x6E, "Numpad/": 0x6F,
    "NumLock": 0x90, "ScrollLock": 0x91,
    "LShift": 0xA0, "RShift": 0xA1, "LCtrl": 0xA2, "RCtrl": 0xA3,
    "LAlt": 0xA4, "RAlt": 0xA5,
    "OEM_1": 0xBA, "OEM_PLUS": 0xBB, "OEM_COMMA": 0xBC, "OEM_MINUS": 0xBD,
    "OEM_PERIOD": 0xBE, "OEM_2": 0xBF, "OEM_3": 0xC0,
    "OEM_4": 0xDB, "OEM_5": 0xDC, "OEM_6": 0xDD, "OEM_7": 0xDE, "OEM_102": 0xE2,
}
KEYS.update({c: ord(c) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"})
KEYS.update({f"F{i}": 0x6F + i for i in range(1, 25)})
KEYS.update({f"Numpad{i}": 0x60 + i for i in range(10)})
VK_NAMES = {vk: name for name, vk in KEYS.items()}
KEYS["NumpadEnter"] = KEYS["Enter"]
EXTENDED = frozenset(("PageUp", "PageDown", "End", "Home", "Left", "Right",
                      "Up", "Down", "Insert", "Delete", "RAlt", "RCtrl",
                      "LWin", "RWin", "Menu", "NumLock", "PrintScreen",
                      "NumpadEnter", "Numpad/"))
MODIFIERS = {side + name: name for name in ("Ctrl", "Alt", "Shift", "Win")
             for side in ("L", "R")}
DEFAULT_SHORTCUTS = {"F9": "start", "F10": "finish", "F11": "play", "F12": "stop"}


def normalize_shortcut(value):
    if not isinstance(value, str):
        raise ValueError("快捷键必须是文本。")
    if not value.strip():
        return ""
    *modifiers, key = (part.strip() for part in value.split("+"))
    order = ("Ctrl", "Alt", "Shift", "Win")
    lookup = {name.lower(): name for name in order}
    canonical = {lookup.get(part.lower()) for part in modifiers}
    keys = {name.lower(): name for name in KEYS if name not in MODIFIERS and "+" not in name}
    key = keys.get(key.lower())
    if None in canonical or len(canonical) != len(modifiers) or key is None:
        raise ValueError("请输入有效快捷键，例如 Ctrl+Shift+F6。")
    result = "+".join([name for name in order if name in canonical] + [key])
    if key in DEFAULT_SHORTCUTS:
        raise ValueError("F9 至 F12 已分配给全局控制，请选择其他按键。")
    if not canonical and key not in {f"F{i}" for i in range(1, 25)}:
        raise ValueError("普通按键需要搭配 Ctrl、Alt、Shift 或 Win。")
    return result
