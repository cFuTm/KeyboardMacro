import json
import os
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from .keys import normalize_shortcut
from .models import ACTION_LABELS, Event, Macro, Playlist, Project, MAX_DELAY, MAX_LOOPS, validate_event


def _validate(project):
    ids, shortcuts, numbers = set(), set(), set()
    defaults = project.default_delays
    if not isinstance(defaults, dict) or defaults.keys() != ACTION_LABELS.keys() or any(
        type(value) is not int or not 0 <= value <= MAX_DELAY for value in defaults.values()
    ):
        raise ValueError("项目的动作默认延迟无效。")
    for item in [*project.macros, *project.playlists]:
        if not isinstance(item.id, str) or not item.id.strip() or item.id in ids:
            raise ValueError("项目含有缺失或重复的 ID。")
        ids.add(item.id)
        if not isinstance(item.name, str) or not item.name.strip():
            raise ValueError("宏或播放列表缺少名称。")
    for macro in project.macros:
        if type(macro.number) is not int or macro.number < 1 or macro.number in numbers:
            raise ValueError("项目含有无效或重复的宏编号。")
        numbers.add(macro.number)
        datetime.fromisoformat(macro.created_at)
        datetime.fromisoformat(macro.modified_at)
        macro.shortcut = normalize_shortcut(macro.shortcut)
        if macro.shortcut:
            if macro.shortcut in shortcuts:
                raise ValueError(f"快捷键重复：{macro.shortcut}。")
            shortcuts.add(macro.shortcut)
        for event in macro.events:
            validate_event(event)
    if type(project.next_macro_number) is not int or project.next_macro_number <= max(numbers, default=0):
        raise ValueError("项目的下一个宏编号无效。")
    macro_ids = {macro.id for macro in project.macros}
    for playlist in project.playlists:
        if not isinstance(playlist.macro_ids, list) or any(
            not isinstance(item, str) or item not in macro_ids for item in playlist.macro_ids
        ):
            raise ValueError(f"播放列表「{playlist.name}」包含无效宏 ID。")
        if type(playlist.loop_count) is not int or not 1 <= playlist.loop_count <= MAX_LOOPS:
            raise ValueError("播放列表循环次数无效。")
        if type(playlist.interval_ms) is not int or not 0 <= playlist.interval_ms <= MAX_DELAY:
            raise ValueError("播放列表宏间隔无效。")


def load_project(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] not in (1, 2):
            raise ValueError("项目文件版本无效。")
        version = data["version"]
        if not isinstance(data["macros"], list) or not isinstance(data["playlists"], list):
            raise ValueError("宏与播放列表需要使用数组。")
        macros = []
        for item in data["macros"]:
            if not isinstance(item, dict) or not isinstance(item.get("events"), list):
                raise ValueError("宏的指令需要使用数组。")
            fields = dict(item)
            fields["events"] = [Event(**event) for event in fields["events"]]
            for field in ("id", "created_at", "modified_at"):
                fields[field] = item[field]
            if version == 2:
                fields["number"] = item["number"]
            macros.append(Macro(**fields))
        playlists = []
        for item in data["playlists"]:
            if not isinstance(item, dict) or "id" not in item:
                raise ValueError("播放列表缺少 ID。")
            playlists.append(Playlist(**item))
        if version == 1:
            project = Project(macros, playlists)
        else:
            next_number = data["next_macro_number"]
            if type(next_number) is not int:
                raise ValueError("项目的下一个宏编号无效。")
            project = Project(macros, playlists, data["default_delays"], next_number)
        _validate(project)
        project.renumber_macros()
        return project
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError(f"项目文件无效：{error}") from error


def save_project(path, project):
    _validate(project)
    path = Path(path)
    temp_path = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                dir=path.parent, suffix=".tmp", delete=False) as stream:
            temp_path = Path(stream.name)
            json.dump({"version": 2, **asdict(project)}, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
