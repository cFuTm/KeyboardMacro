from dataclasses import replace

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QInputDialog, QLabel, QMenu, QPushButton,
    QSpinBox, QStyledItemDelegate, QTableView, QVBoxLayout, QWidget, QHeaderView,
)

from .keys import KEYS
from .models import ACTION_LABELS, Event, MAX_DELAY, edit_delays, effective_delay


class EventTable(QAbstractTableModel):
    edited = Signal()
    headers = ("序号", "按键", "动作", "延迟 (ms)", "启用延迟", "延迟来源")

    def __init__(self):
        super().__init__()
        self.events = []
        self.default_delays = {}

    def bind(self, events, default_delays):
        self.beginResetModel()
        self.events = events
        self.default_delays = default_delays
        self.endResetModel()

    def effective_delay(self, event):
        return effective_delay(event, self.default_delays)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.events)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.headers)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.headers[section]
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row, col = index.row(), index.column()
        event = self.events[row]
        if role == Qt.ItemDataRole.DisplayRole:
            return (row + 1, event.key or "—", ACTION_LABELS[event.action],
                    self.effective_delay(event), None,
                    "动作默认" if event.use_default_delay else "自定义")[col]
        if role == Qt.ItemDataRole.EditRole:
            return (None, event.key, event.action, event.delay_ms, None, event.use_default_delay)[col]
        if col == 4 and role == Qt.ItemDataRole.CheckStateRole:
            return Qt.CheckState.Checked if event.delay_enabled else Qt.CheckState.Unchecked
        if col == 3 and not event.delay_enabled and role == Qt.ItemDataRole.ForegroundRole:
            return QBrush(QColor("#637387"))
        if col == 3 and not event.delay_enabled and role == Qt.ItemDataRole.BackgroundRole:
            return QBrush(QColor("#eaf0f6"))
        if col == 3 and role == Qt.ItemDataRole.ToolTipRole and not event.delay_enabled:
            return "播放时跳过这段等待，原延迟已保留。"
        if col == 3 and role == Qt.ItemDataRole.ToolTipRole and event.use_default_delay:
            return "此处显示动作默认值。切换为自定义后可编辑。"
        return None

    def flags(self, index):
        flags = super().flags(index)
        if not index.isValid():
            return flags
        event = self.events[index.row()]
        col = index.column()
        if (col == 5 or (col in (1, 2) and event.action != "wait")
                or (col == 3 and not event.use_default_delay)):
            flags |= Qt.ItemFlag.ItemIsEditable
        if index.column() == 4:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if not index.isValid():
            return False
        event = self.events[index.row()]
        col = index.column()
        if col == 4 and role == Qt.ItemDataRole.CheckStateRole:
            event.delay_enabled = value in (Qt.CheckState.Checked, Qt.CheckState.Checked.value)
        elif role == Qt.ItemDataRole.EditRole:
            if col == 1 and event.action != "wait" and value in KEYS:
                event.key = value
            elif col == 2 and event.action != "wait" and value in ("down", "up"):
                event.action = value
            elif col == 3 and not event.use_default_delay and type(value) is int and 0 <= value <= MAX_DELAY:
                event.delay_ms = value
            elif col == 5 and type(value) is bool:
                event.use_default_delay = value
            else:
                return False
        else:
            return False
        self.changed([index.row()])
        return True

    def changed(self, rows):
        self.dataChanged.emit(self.index(min(rows), 0), self.index(max(rows), 5), [])
        self.edited.emit()

    def replace_rows(self, events):
        self.beginResetModel()
        self.events[:] = events
        self.endResetModel()
        self.edited.emit()


class EventDelegate(QStyledItemDelegate):
    def createEditor(self, parent, option, index):
        if index.column() == 3:
            editor = QSpinBox(parent)
            editor.setRange(0, MAX_DELAY)
            return editor
        editor = QComboBox(parent)
        if index.column() == 1:
            editor.addItems(sorted(KEYS))
        elif index.column() == 2:
            editor.addItem("Key Down", "down")
            editor.addItem("Key Up", "up")
        else:
            editor.addItem("自定义", False)
            editor.addItem("动作默认", True)
        return editor

    def setEditorData(self, editor, index):
        value = index.data(Qt.ItemDataRole.EditRole)
        if isinstance(editor, QSpinBox):
            editor.setValue(value)
        else:
            editor.setCurrentIndex(editor.findText(value) if index.column() == 1 else editor.findData(value))

    def setModelData(self, editor, model, index):
        if isinstance(editor, QSpinBox):
            value = editor.value()
        else:
            value = editor.currentText() if index.column() == 1 else editor.currentData()
        model.setData(index, value)


class EventEditor(QWidget):
    def __init__(self):
        super().__init__()
        self.model = EventTable()
        self.clipboard = []
        self.title = QLabel("指令编辑器")
        self.title.setProperty("heading", True)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setItemDelegateForColumn(1, EventDelegate(self.table))
        self.table.setItemDelegateForColumn(2, EventDelegate(self.table))
        self.table.setItemDelegateForColumn(3, EventDelegate(self.table))
        self.table.setItemDelegateForColumn(5, EventDelegate(self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        for key, callback in ((QKeySequence.StandardKey.Copy, self.copy),
                              (QKeySequence.StandardKey.Paste, self.paste)):
            shortcut = QShortcut(QKeySequence(key), self.table)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            shortcut.activated.connect(callback)

        self.delay_actions = [
            ("开启延迟", "enable", 1), ("关闭延迟", "disable", 1), ("统一设置", "set", 1),
            ("增加延迟", "adjust", 1), ("减少延迟", "adjust", -1),
            ("使用默认延迟", "default", 1), ("使用自定义延迟", "custom", 1),
        ]
        layout = QVBoxLayout(self)
        layout.addWidget(self.title)
        layout.addLayout(self._buttons([
            ("插入按键", self.insert), ("插入等待", self.insert_wait), ("就地复制", self.duplicate),
            ("复制", self.copy), ("粘贴", self.paste), ("删除", self.delete),
            ("上移", lambda: self.move(-1)), ("下移", lambda: self.move(1)), ("全选", self.table.selectAll),
        ]))
        layout.addLayout(self._buttons([
            (label, lambda checked=False, op=op, sign=sign: self.delay(op, sign))
            for label, op, sign in self.delay_actions
        ]))
        layout.addWidget(self.table)

    @staticmethod
    def _buttons(actions):
        bar = QHBoxLayout()
        for label, callback in actions:
            button = QPushButton(label)
            button.clicked.connect(callback)
            bar.addWidget(button)
        bar.addStretch()
        return bar

    def rows(self):
        return sorted(index.row() for index in self.table.selectionModel().selectedRows())

    def select_rows(self, rows):
        selection = self.table.selectionModel()
        selection.clearSelection()
        for row in rows:
            flags = selection.SelectionFlag.Select | selection.SelectionFlag.Rows
            selection.select(self.model.index(row, 0), flags)

    def insert(self):
        index = self._insert_event(Event("A", "down"))
        self.table.edit(self.model.index(index, 1))

    def insert_wait(self):
        initial = self.model.default_delays["wait"]
        delay, ok = QInputDialog.getInt(self, "插入等待", "毫秒", initial, 0, MAX_DELAY)
        if ok:
            self._insert_event(Event(None, "wait", delay))

    def _insert_event(self, event):
        return self._insert_events([event])

    def _insert_events(self, new_events):
        rows = self.rows()
        index = rows[-1] + 1 if rows else len(self.model.events)
        events = self.model.events[:]
        events[index:index] = new_events
        self.model.replace_rows(events)
        self.select_rows(range(index, index + len(new_events)))
        return index

    def _copy_selected(self):
        return [replace(self.model.events[row]) for row in self.rows()]

    def copy(self):
        events = self._copy_selected()
        if events:
            self.clipboard = events

    def paste(self):
        if self.clipboard:
            self._insert_events(list(map(replace, self.clipboard)))

    def duplicate(self):
        events = self._copy_selected()
        if events:
            self._insert_events(events)

    def delete(self):
        rows = set(self.rows())
        if rows:
            self.model.replace_rows([event for row, event in enumerate(self.model.events) if row not in rows])

    def move(self, direction):
        rows = self.rows()
        events = self.model.events[:]
        if not rows or not 0 <= (rows[0] if direction < 0 else rows[-1]) + direction < len(events):
            return
        for row in (rows if direction < 0 else reversed(rows)):
            target = row + direction
            events[row], events[target] = events[target], events[row]
        self.model.replace_rows(events)
        self.select_rows(row + direction for row in rows)

    def delay(self, operation, sign=1):
        rows = self.rows()
        if not rows:
            return
        value = 0
        if operation in ("set", "adjust"):
            initial = self.model.effective_delay(self.model.events[rows[0]]) if operation == "set" else 10
            value, ok = QInputDialog.getInt(self, "批量延迟", "毫秒", initial, 0, MAX_DELAY)
            if not ok:
                return
        edit_delays(self.model.events, rows, operation, value * sign, self.model.default_delays)
        self.model.changed(rows)

    def _menu(self, point):
        index = self.table.indexAt(point)
        if index.isValid() and index.row() not in self.rows():
            self.select_rows([index.row()])
        has_selection = bool(self.rows())
        if not has_selection and not self.clipboard:
            return
        menu = QMenu(self)
        menu.addAction("复制", self.copy).setEnabled(has_selection)
        menu.addAction("粘贴", self.paste).setEnabled(bool(self.clipboard))
        menu.addSeparator()
        for label, op, sign in self.delay_actions:
            action = menu.addAction(label)
            action.setEnabled(has_selection)
            action.triggered.connect(lambda checked=False, op=op, sign=sign: self.delay(op, sign))
        menu.exec(self.table.viewport().mapToGlobal(point))
