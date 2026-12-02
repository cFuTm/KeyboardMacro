from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
    QProgressBar, QPushButton, QSpinBox, QSplitter, QToolBar, QVBoxLayout, QWidget,
)

from .event_editor import EventEditor
from .keys import normalize_shortcut
from .models import ACTION_LABELS, MAX_DELAY, MAX_LOOPS, Macro, Playlist, Project, playback_plan, timestamp
from .playback import Player
from .recording import Recorder
from .storage import load_project, save_project
from .win_keyboard import KeyboardHook, WindowsSender

USER_ROLE = Qt.ItemDataRole.UserRole


class OrderedItems(QListWidget):
    reordered = Signal()

    def __init__(self):
        super().__init__()
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDragDropOverwriteMode(False)

    def dropEvent(self, event):
        super().dropEvent(event)
        self.reordered.emit()


class MainWindow(QMainWindow):
    shortcut = Signal(str, str)

    def __init__(self, sender=None, enable_hook=True):
        super().__init__()
        self.resize(1320, 760)
        self.project = Project()
        self.path = None
        self.dirty = False
        self.target_kind = "macro"
        self.recorder = Recorder()
        self.recording_macro = None
        self.player = Player(sender if sender is not None else WindowsSender())
        self.shortcut.connect(self._shortcut, Qt.ConnectionType.QueuedConnection)
        self.hook = KeyboardHook(self.recorder, self.shortcut.emit)
        self._hook_enabled = enable_hook
        self._last_mode = None
        self._last_error = None

        self._build_menu()
        self._build_toolbar()
        self._build_workspace()
        self.progress = QProgressBar()
        self.progress.setFixedWidth(160)
        self.progress.hide()
        self.statusBar().addPermanentWidget(self.progress)
        if enable_hook:
            self.hook.start()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_state)
        self.timer.start(80)
        self.refresh_state()
        self._set_title()

    def _action(self, parent, label, callback, shortcut=None):
        action = QAction(label, self)
        action.triggered.connect(callback)
        if shortcut:
            action.setShortcut(shortcut)
        parent.addAction(action)
        return action

    def _build_menu(self):
        menu = self.menuBar().addMenu("项目")
        self._action(menu, "新建项目", self.new_project, QKeySequence.StandardKey.New)
        self._action(menu, "打开项目…", self.open_project, QKeySequence.StandardKey.Open)
        self.save_action = self._action(menu, "保存项目", self.save, QKeySequence.StandardKey.Save)
        self._action(menu, "另存为…", self.save_as, QKeySequence.StandardKey.SaveAs)
        menu.addSeparator()
        self._action(menu, "动作默认延迟…", self.set_default_delays)
        menu.addSeparator()
        self._action(menu, "退出", self.close)
        help_menu = self.menuBar().addMenu("帮助")
        self._action(help_menu, "全局快捷键与窗口权限", self.show_help)

    def _build_toolbar(self):
        toolbar = QToolBar("录制与播放")
        toolbar.setMovable(False)
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.addToolBar(toolbar)
        self.rec_start = self._action(toolbar, "开始录制 · F9", self.start_recording)
        self.rec_pause = self._action(toolbar, "暂停录制", self.toggle_recording)
        self.rec_stop = self._action(toolbar, "停止录制 · F10", self.finish_recording)
        toolbar.addSeparator()
        self.play_action = self._action(toolbar, "播放 · F11", self.play_selected)
        self.play_pause = self._action(toolbar, "暂停播放", self.toggle_playback)
        self.play_stop = self._action(toolbar, "停止播放 · F12", self.stop_playback)
        toolbar.addSeparator()
        self.create_macro_action = self._action(toolbar, "新建宏", self.create_macro)
        toolbar.addAction(self.save_action)

    @staticmethod
    def _panel(title):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        label = QLabel(title)
        label.setProperty("heading", True)
        layout.addWidget(label)
        return widget, layout

    @staticmethod
    def _row(layout, actions):
        row = QHBoxLayout()
        for title, callback in actions:
            button = QPushButton(title)
            button.clicked.connect(callback)
            row.addWidget(button)
        row.addStretch()
        layout.addLayout(row)

    def _build_workspace(self):
        splitter = QSplitter()
        splitter.setChildrenCollapsible(False)
        self.macro_panel, left = self._panel("宏库")
        self.macros = OrderedItems()
        self.macros.reordered.connect(self._apply_macro_order)
        self.macros.currentItemChanged.connect(self._show_macro)
        self.macros.itemClicked.connect(lambda: self._choose_target("macro"))
        self.macros.itemDoubleClicked.connect(self.rename_macro)
        left.addWidget(self.macros)
        self._row(left, [("新建", self.create_macro), ("重命名", self.rename_macro), ("复制", self.copy_macro)])
        self._row(left, [("播放宏", lambda: self.play(self.selected_macro())), ("快捷键", self.set_shortcut),
                         ("删除", self.remove_macro)])

        self.editor = EventEditor()
        self.editor.model.edited.connect(self._event_edited)
        self.editor.setEnabled(False)

        self.playlist_panel, right = self._panel("播放列表")
        self.playlists = QListWidget()
        self.playlists.setMaximumHeight(146)
        self.playlists.currentItemChanged.connect(self._show_playlist)
        self.playlists.itemClicked.connect(lambda: self._choose_target("playlist"))
        self.playlists.itemDoubleClicked.connect(self.rename_playlist)
        right.addWidget(self.playlists)
        self._row(right, [("新建", self.create_playlist), ("重命名", self.rename_playlist),
                          ("删除", self.remove_playlist)])
        self.playlist_details = QWidget()
        details = QVBoxLayout(self.playlist_details)
        details.setContentsMargins(0, 4, 0, 0)
        details.addWidget(QLabel("执行顺序"))
        self.items = OrderedItems()
        self.items.itemClicked.connect(lambda: self._choose_target("playlist"))
        self.items.reordered.connect(self._apply_order)
        details.addWidget(self.items)
        self._row(details, [("添加宏", self.add_macros), ("移除", self.remove_item),
                            ("上移", lambda: self.move_item(-1)), ("下移", lambda: self.move_item(1))])
        form = QFormLayout()
        self.loop_count = QSpinBox()
        self.loop_count.setRange(1, MAX_LOOPS)
        self.loop_count.valueChanged.connect(self._update_playlist_options)
        self.interval = QSpinBox()
        self.interval.setRange(0, MAX_DELAY)
        self.interval.setSuffix(" ms")
        self.interval.valueChanged.connect(self._update_playlist_options)
        form.addRow("循环次数", self.loop_count)
        form.addRow("宏间等待", self.interval)
        details.addLayout(form)
        button = QPushButton("播放列表")
        button.setObjectName("primary")
        button.clicked.connect(lambda: self.play(self.selected_playlist()))
        details.addWidget(button)
        right.addWidget(self.playlist_details)
        self.playlist_details.setEnabled(False)

        for panel in (self.macro_panel, self.editor, self.playlist_panel):
            splitter.addWidget(panel)
        splitter.setSizes([250, 650, 345])
        splitter.setStretchFactor(1, 1)
        self.setCentralWidget(splitter)

    def selected_macro(self):
        item = self.macros.currentItem()
        return self.project.macro(item.data(USER_ROLE)) if item else None

    def selected_playlist(self):
        item = self.playlists.currentItem()
        if item:
            return next((p for p in self.project.playlists if p.id == item.data(USER_ROLE)), None)
        return None

    def _choose_target(self, kind):
        self.target_kind = kind
        self.play_action.setToolTip("播放当前宏 (F11)" if kind == "macro" else "播放当前列表 (F11)")

    @staticmethod
    def _macro_label(macro):
        return f"#{macro.number}  {macro.name}"

    @staticmethod
    def _fill_list(widget, objects, selected_id=None):
        widget.blockSignals(True)
        widget.clear()
        selected_row = 0
        for row, obj in enumerate(objects):
            item = QListWidgetItem(obj.name)
            item.setData(USER_ROLE, obj.id)
            if isinstance(obj, Macro):
                item.setText(MainWindow._macro_label(obj))
                if obj.shortcut:
                    item.setText(f"{item.text()}  ·  {obj.shortcut}")
            widget.addItem(item)
            if obj.id == selected_id:
                selected_row = row
        widget.setCurrentRow(selected_row)
        widget.blockSignals(False)

    def _refresh_lists(self, macro_id=None, playlist_id=None):
        current_macro, current_playlist = self.selected_macro(), self.selected_playlist()
        self._fill_list(self.macros, self.project.macros, macro_id or (current_macro.id if current_macro else None))
        self._fill_list(self.playlists, self.project.playlists,
                        playlist_id or (current_playlist.id if current_playlist else None))
        self._show_macro()
        self._show_playlist()
        self.refresh_state()

    def _show_macro(self, *args):
        macro = self.selected_macro()
        self.editor.title.setText(f"指令编辑器 · {self._macro_label(macro)}" if macro else "指令编辑器")
        self.editor.model.bind(macro.events if macro else [], self.project.default_delays)
        self.editor.setEnabled(bool(macro and self._mode() == "idle"))
        if args and macro:
            self._choose_target("macro")

    def _show_playlist(self, *args):
        playlist = self.selected_playlist()
        self.items.clear()
        self.playlist_details.setEnabled(bool(playlist))
        if playlist:
            for macro_id in playlist.macro_ids:
                item = QListWidgetItem(self._macro_label(self.project.macro(macro_id)))
                item.setData(USER_ROLE, macro_id)
                self.items.addItem(item)
            for field, value in ((self.loop_count, playlist.loop_count), (self.interval, playlist.interval_ms)):
                field.blockSignals(True)
                field.setValue(value)
                field.blockSignals(False)
            if args:
                self._choose_target("playlist")

    def _set_title(self):
        self.setWindowTitle(f"键盘宏 · {self.path.name if self.path else '未命名项目'}{' *' if self.dirty else ''}")

    def _mark_dirty(self, macro=None):
        if macro:
            macro.modified_at = timestamp()
        self.dirty = True
        self._set_title()

    def _event_edited(self):
        self._mark_dirty(self.selected_macro())

    def _name(self, title, default):
        name, ok = QInputDialog.getText(self, title, "名称", text=default)
        if ok and not name.strip():
            QMessageBox.warning(self, title, "请输入名称。")
        return name.strip() if ok else ""

    def create_macro(self):
        name = self._name("新建宏", f"宏 {len(self.project.macros) + 1}")
        if name:
            self._add_macro(Macro(name))

    def _add_macro(self, macro):
        self.project.add_macro(macro)
        self._mark_dirty()
        self._refresh_lists(macro_id=macro.id)
        self._choose_target("macro")

    def _apply_macro_order(self):
        by_id = {macro.id: macro for macro in self.project.macros}
        macros = [by_id[self.macros.item(row).data(USER_ROLE)] for row in range(self.macros.count())]
        if macros != self.project.macros:
            self.project.macros[:] = macros
            self.project.renumber_macros()
            self._mark_dirty()
            self._refresh_lists()
            self._choose_target("macro")

    def rename_macro(self):
        macro = self.selected_macro()
        if macro:
            name = self._name("重命名宏", macro.name)
            if name and name != macro.name:
                macro.name = name
                self._mark_dirty(macro)
                self._refresh_lists()

    def copy_macro(self):
        macro = self.selected_macro()
        if macro:
            name = self._name("复制宏", f"{macro.name} 副本")
            if name:
                self._add_macro(Macro(name, list(map(replace, macro.events))))

    def remove_macro(self):
        macro = self.selected_macro()
        if macro:
            count = sum(p.macro_ids.count(macro.id) for p in self.project.playlists)
            message = f"删除宏「{macro.name}」？"
            if count:
                message += f" 将同时移除播放列表中的 {count} 个引用。"
            if QMessageBox.question(self, "删除宏", message) == QMessageBox.StandardButton.Yes:
                self.project.remove_macro(macro.id)
                self._mark_dirty()
                self._refresh_lists()

    def set_shortcut(self):
        macro = self.selected_macro()
        if not macro:
            return
        value, ok = QInputDialog.getText(self, "宏播放快捷键", "例如 Ctrl+Shift+F6，留空可清除",
                                         text=macro.shortcut)
        if ok:
            try:
                value = normalize_shortcut(value)
                if value and any(m.id != macro.id and m.shortcut == value for m in self.project.macros):
                    raise ValueError(f"快捷键 {value} 已用于其他宏。")
            except ValueError as error:
                QMessageBox.warning(self, "快捷键无效", str(error))
                return
            if macro.shortcut != value:
                macro.shortcut = value
                self._mark_dirty(macro)
                self._refresh_lists()

    def set_default_delays(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("动作默认延迟")
        layout = QFormLayout(dialog)
        fields = {}
        for action, label in ACTION_LABELS.items():
            field = QSpinBox()
            field.setRange(0, MAX_DELAY)
            field.setSuffix(" ms")
            field.setValue(self.project.default_delays[action])
            layout.addRow(label, field)
            fields[action] = field
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        if dialog.exec():
            values = {action: field.value() for action, field in fields.items()}
            if values != self.project.default_delays:
                self.project.default_delays = values
                self._mark_dirty()
                self._show_macro()

    def create_playlist(self):
        name = self._name("新建播放列表", f"列表 {len(self.project.playlists) + 1}")
        if name:
            playlist = Playlist(name)
            self.project.playlists.append(playlist)
            self._mark_dirty()
            self._refresh_lists(playlist_id=playlist.id)
            self._choose_target("playlist")

    def rename_playlist(self):
        playlist = self.selected_playlist()
        if playlist:
            name = self._name("重命名播放列表", playlist.name)
            if name and name != playlist.name:
                playlist.name = name
                self._mark_dirty()
                self._refresh_lists()

    def remove_playlist(self):
        playlist = self.selected_playlist()
        if playlist and QMessageBox.question(
            self, "删除播放列表", f"删除播放列表「{playlist.name}」？"
        ) == QMessageBox.StandardButton.Yes:
            self.project.playlists.remove(playlist)
            self._mark_dirty()
            self._refresh_lists()

    def add_macros(self):
        playlist = self.selected_playlist()
        if not playlist:
            return
        if not self.project.macros:
            QMessageBox.information(self, "添加宏", "请先在宏库中新建或录制宏。")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("从宏库添加")
        dialog.resize(350, 380)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("从列表多选，或输入编号范围。"))
        number_range = QLineEdit()
        number_range.setPlaceholderText("输入编号或范围，如 12-35")
        layout.addWidget(number_range)
        choices = QListWidget()
        choices.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._fill_list(choices, self.project.macros)
        layout.addWidget(choices)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        additions = []

        def accept():
            text = number_range.text().strip()
            if text:
                try:
                    additions.extend(macro.id for macro in self.project.macros_in_range(text))
                except ValueError as error:
                    QMessageBox.warning(dialog, "编号范围无效", str(error))
                    return
            else:
                selected = {item.data(USER_ROLE) for item in choices.selectedItems()}
                additions.extend(macro.id for macro in self.project.macros if macro.id in selected)
            dialog.accept()

        buttons.accepted.connect(accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() and additions:
            first_new = len(playlist.macro_ids)
            playlist.macro_ids.extend(additions)
            self._mark_dirty()
            self._show_playlist()
            self.items.setCurrentRow(first_new)

    def remove_item(self):
        playlist, row = self.selected_playlist(), self.items.currentRow()
        if playlist and row >= 0:
            del playlist.macro_ids[row]
            self._mark_dirty()
            self._show_playlist()
            self.items.setCurrentRow(min(row, self.items.count() - 1))

    def move_item(self, direction):
        row = self.items.currentRow()
        if row >= 0 and 0 <= row + direction < self.items.count():
            item = self.items.takeItem(row)
            self.items.insertItem(row + direction, item)
            self.items.setCurrentItem(item)
            self._apply_order()

    def _apply_order(self):
        playlist = self.selected_playlist()
        new_ids = [self.items.item(row).data(USER_ROLE) for row in range(self.items.count())]
        if playlist and playlist.macro_ids != new_ids:
            playlist.macro_ids[:] = new_ids
            self._mark_dirty()

    def _update_playlist_options(self):
        playlist = self.selected_playlist()
        if playlist:
            playlist.loop_count, playlist.interval_ms = self.loop_count.value(), self.interval.value()
            self._mark_dirty()

    def _mode(self):
        rec = self.recorder.status()[0]
        if rec != "idle":
            return rec
        play = self.player.status()[0]
        return "play_paused" if play == "paused" else play

    def refresh_state(self):
        mode = self._mode()
        self.hook.configure(mode, {m.shortcut: m.id for m in self.project.macros if m.shortcut})
        if mode != self._last_mode:
            idle = mode == "idle"
            hook_ready = not self._hook_enabled or self.hook.alive()
            self.rec_start.setEnabled(idle and hook_ready)
            self.rec_pause.setEnabled(mode in ("recording", "paused"))
            self.rec_stop.setEnabled(mode in ("recording", "paused"))
            self.rec_pause.setText("继续录制" if mode == "paused" else "暂停录制")
            self.play_action.setEnabled(idle)
            self.play_pause.setEnabled(mode in ("playing", "play_paused"))
            self.play_pause.setText("继续播放" if mode == "play_paused" else "暂停播放")
            self.play_stop.setEnabled(mode in ("playing", "play_paused"))
            self.create_macro_action.setEnabled(idle)
            self.menuBar().setEnabled(idle)
            self.save_action.setEnabled(idle)
            self.macro_panel.setEnabled(idle)
            self.playlist_panel.setEnabled(idle)
            self.editor.setEnabled(idle and self.selected_macro() is not None)
            self._last_mode = mode
        self.progress.setVisible(mode in ("playing", "play_paused", "stopping"))
        _, progress, error = self.player.status()
        if mode in ("recording", "paused"):
            count = self.recorder.status()[1]
            label = "录制已暂停" if mode == "paused" else "正在录制"
            self.statusBar().showMessage(f"{label}  |  已记录 {count} 条指令")
        elif self.progress.isVisible() and progress:
            self.progress.setRange(0, 1000)
            self.progress.setValue(progress.event_index * 1000 // progress.event_count)
            prefix = {"playing": "正在播放", "play_paused": "播放已暂停", "stopping": "正在停止"}[mode]
            remaining = progress.event_count - progress.event_index
            self.statusBar().showMessage(
                f"{prefix}  |  {progress.name}  {progress.macro_index}/{progress.macro_count}"
                f"  |  {progress.instruction}  |  剩余 {remaining} 条"
            )
        elif mode == "idle":
            macro = self.selected_macro()
            hook_failed = self._hook_enabled and not self.hook.alive()
            self.rec_start.setEnabled(not hook_failed)
            count = len(macro.events) if macro else 0
            if hook_failed:
                message = "全局键盘监听已退出。请重新启动应用。"
            elif progress:
                result = "播放结束" if progress.event_index == progress.event_count else "播放已停止"
                message = f"{result}  |  已执行 {progress.event_index}/{progress.event_count} 条"
            else:
                message = f"就绪  |  {count} 条指令"
            self.statusBar().showMessage(message)
        if error and error != self._last_error:
            self._last_error = error
            QMessageBox.warning(self, "播放中断", error)

    def start_recording(self):
        if self._mode() == "idle":
            self.recording_macro = self.selected_macro() or next(iter(self.project.macros), None)
            self.recorder.start()
            self.refresh_state()

    def toggle_recording(self):
        mode = self._mode()
        if mode == "paused":
            self.recorder.resume()
        elif mode == "recording":
            self.recorder.pause()
        self.refresh_state()

    def finish_recording(self):
        events = self.recorder.stop()
        macro, self.recording_macro = self.recording_macro, None
        if not events:
            self.refresh_state()
            QMessageBox.information(self, "录制结束", "本次录制没有键盘指令。")
            return
        if macro is None:
            self._add_macro(Macro("宏 1", events))
        else:
            macro.events.extend(events)
            self._mark_dirty(macro)
            self._refresh_lists(macro_id=macro.id)
            self._choose_target("macro")

    def play_selected(self, hotkey=False):
        target = self.selected_macro() if self.target_kind == "macro" else self.selected_playlist()
        self.play(target, hotkey)

    def play(self, target, hotkey=False):
        if self._mode() != "idle":
            return
        if target is None:
            QMessageBox.information(self, "播放", "请先选择宏或播放列表。")
            return
        try:
            plan = playback_plan(self.project, target)
            self._last_error = None
            self.player.start(plan, initial_ms=0 if hotkey and not self.isActiveWindow() else 3000)
            self.refresh_state()
        except ValueError as error:
            QMessageBox.warning(self, "请检查指令", str(error))

    def toggle_playback(self):
        if self._mode() == "play_paused":
            self.player.resume()
        else:
            self.player.pause()
        self.refresh_state()

    def stop_playback(self):
        self.player.stop()
        self.refresh_state()

    def _shortcut(self, action, macro_id):
        if QApplication.activeModalWidget():
            return
        mode = self._mode()
        if action == "start" and mode == "idle":
            self.start_recording()
        elif action == "finish" and mode in ("recording", "paused"):
            self.finish_recording()
        elif action == "play":
            if mode == "idle":
                self.play_selected(hotkey=True)
            elif mode in ("playing", "play_paused"):
                self.toggle_playback()
        elif action == "stop":
            self.stop_playback()
        elif action == "macro":
            self.play(self.project.macro(macro_id), hotkey=True)

    def _permit_discard(self):
        if not self.dirty:
            return True
        buttons = QMessageBox.StandardButton
        reply = QMessageBox.question(self, "保存项目", "当前项目有未保存的修改。是否保存？",
                                     buttons.Save | buttons.Discard | buttons.Cancel, buttons.Save)
        return reply == buttons.Discard or (reply == buttons.Save and self.save())

    def _replace_project(self, project, path=None):
        self.project, self.path, self.dirty = project, path, False
        self._choose_target("macro")
        self._refresh_lists()
        self._set_title()

    def new_project(self):
        if self._permit_discard():
            self._replace_project(Project())

    def open_project(self):
        filename, _ = QFileDialog.getOpenFileName(self, "打开项目", filter="键盘宏项目 (*.json)")
        if filename and self._permit_discard():
            try:
                path = Path(filename)
                project = load_project(path)
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, "打开失败", str(error))
                return
            self._replace_project(project, path)

    def save(self):
        return self._save_to(self.path) if self.path else self.save_as()

    def save_as(self):
        filename, _ = QFileDialog.getSaveFileName(self, "保存项目",
                                                  str(self.path or "键盘宏.json"), "键盘宏项目 (*.json)")
        if not filename:
            return False
        path = Path(filename)
        if not path.suffix:
            path = path.with_suffix(".json")
        return self._save_to(path)

    def _save_to(self, path):
        try:
            save_project(path, self.project)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "保存失败", str(error))
            return False
        self.path, self.dirty = path, False
        self._set_title()
        return True

    def show_help(self):
        QMessageBox.information(
            self, "全局快捷键与窗口权限",
            "F9 开始录制，F10 停止录制，F11 播放 / 暂停 / 继续，F12 停止播放。\n\n"
            "从界面发起播放后，请在 3 秒内切换到目标窗口。也可以在目标窗口直接按 F11。\n\n"
            "Windows 按权限级别限制模拟输入。目标程序以管理员身份启动时，请让本工具以相同权限启动。",
        )

    def closeEvent(self, event):
        self.player.stop()
        self.player.join()
        if self.recorder.status()[0] != "idle":
            self.finish_recording()
        if self._permit_discard():
            self.timer.stop()
            self.hook.stop()
            event.accept()
        else:
            event.ignore()
