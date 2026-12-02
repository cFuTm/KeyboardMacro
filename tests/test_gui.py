import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLineEdit, QListWidget, QMenu, QPushButton, QSpinBox, QToolBar

from keyboard_macro.gui import MainWindow
from keyboard_macro.models import Event, Macro, Playlist
from keyboard_macro.storage import load_project
from keyboard_macro.win_keyboard import KeyboardHook
from keyboard_macro.recording import Recorder


class HookTests(unittest.TestCase):
    def test_reserved_controls_are_not_recorded(self):
        calls = []
        recorder = Recorder()
        hook = KeyboardHook(recorder, lambda *args: calls.append(args))
        self.assertTrue(hook.accept("F9", True))
        self.assertTrue(hook.accept("F9", False))
        recorder.start()
        hook.configure("recording", {})
        hook.accept("LCtrl", True)
        hook.accept("A", True)
        hook.accept("A", False)
        hook.accept("LCtrl", False)
        self.assertTrue(hook.accept("F10", True))
        self.assertTrue(hook.accept("F10", False))
        self.assertEqual([action for action, _ in calls], ["start", "finish"])
        self.assertEqual([event.key for event in recorder.stop()], ["LCtrl", "A", "A", "LCtrl"])

    def test_macro_shortcut_waits_for_modifier_release(self):
        calls = []
        hook = KeyboardHook(Recorder(), lambda *args: calls.append(args))
        hook.configure("idle", {"Ctrl+Shift+F6": "one"})
        hook.accept("LCtrl", True)
        hook.accept("RShift", True)
        self.assertTrue(hook.accept("F6", True))
        self.assertTrue(hook.accept("F6", False))
        hook.accept("LCtrl", False)
        self.assertEqual(calls, [])
        hook.accept("RShift", False)
        self.assertEqual(calls, [("macro", "one")])


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_macro_list_reorder_updates_numbers_and_keeps_playlist_ids(self):
        window = MainWindow(lambda *_: None, enable_hook=False)
        self.addCleanup(window.deleteLater)
        a, b, c = Macro("A"), Macro("B"), Macro("C")
        for macro in (a, b, c):
            window._add_macro(macro)
        playlist = Playlist("顺序", [b.id, c.id, a.id])
        window.project.playlists.append(playlist)
        window._refresh_lists(playlist_id=playlist.id)
        item = window.macros.takeItem(2)
        window.macros.insertItem(0, item)
        window.macros.setCurrentItem(item)
        window.macros.reordered.emit()
        self.assertEqual([(macro.name, macro.number) for macro in window.project.macros],
                         [("C", 1), ("A", 2), ("B", 3)])
        self.assertEqual(window.selected_macro().id, c.id)
        self.assertEqual(playlist.macro_ids, [b.id, c.id, a.id])
        self.assertEqual(window.items.item(0).text(), "#3  B")
        with TemporaryDirectory() as folder:
            path = Path(folder) / "project.json"
            self.assertTrue(window._save_to(path))
            self.assertEqual([macro.id for macro in load_project(path).macros], [c.id, a.id, b.id])

    def test_copy_and_paste_instructions_across_macros(self):
        window = MainWindow(lambda *_: None, enable_hook=False)
        self.addCleanup(window.deleteLater)
        window.show()
        source = Macro("源", [Event("A", "down", 12, False, True), Event("A", "up", 24)])
        target = Macro("目标", [Event(None, "wait", 30), Event(None, "wait", 40)])
        window._add_macro(source)
        window._add_macro(target)
        window.macros.setCurrentRow(0)
        editor = window.editor
        editor.table.setFocus()
        self.app.processEvents()
        editor.table.selectAll()
        QTest.keySequence(editor.table, "Ctrl+C")
        window.macros.setCurrentRow(1)
        editor.select_rows([0])
        QTest.keySequence(editor.table, "Ctrl+V")
        self.assertEqual(target.events, [Event(None, "wait", 30), *source.events, Event(None, "wait", 40)])
        self.assertEqual(editor.rows(), [1, 2])
        target.events[1].delay_ms = 999
        self.assertEqual(source.events[0].delay_ms, 12)

    def test_recordings_append_to_selected_macro_or_create_first(self):
        window = MainWindow(lambda *_: None, enable_hook=False)
        self.addCleanup(window.deleteLater)
        window.show()
        window.start_recording()
        for action in (True, False):
            window.hook.accept("A", action)
        with patch.object(window, "_name", return_value="Unexpected") as name:
            window.finish_recording()
            name.assert_not_called()
        first = window.selected_macro()
        other = Macro("其他")
        window._add_macro(other)
        window.macros.setCurrentRow(0)
        window.start_recording()
        for action in (True, False):
            window.hook.accept("B", action)
        with patch.object(window, "_name", return_value="Unexpected"):
            window.finish_recording()
        self.assertEqual(window.project.macros, [first, other])
        self.assertEqual([event.key for event in first.events], ["A", "A", "B", "B"])
        self.assertEqual(first.events[2].delay_ms, 0)
        self.assertEqual(other.events, [])
        self.assertEqual(window.editor.model.rowCount(), 4)

    def test_batch_delay_source_preserves_each_selected_rows_custom_value(self):
        window = MainWindow(lambda *_: None, enable_hook=False)
        self.addCleanup(window.deleteLater)
        window.show()
        project = window.project
        project.default_delays.update(down=10, wait=100)
        macro = Macro("混合指令", [
            Event("A", "down", 42),
            Event("A", "up", 61, use_default_delay=True),
            Event(None, "wait", 123, delay_enabled=False),
        ])
        window._add_macro(macro)
        editor = window.editor
        editor.select_rows([0, 2])
        buttons = {button.text(): button for button in editor.findChildren(QPushButton)}
        QTest.mouseClick(buttons["使用默认延迟"], Qt.MouseButton.LeftButton)
        self.assertEqual([event.use_default_delay for event in macro.events], [True, True, True])
        self.assertEqual([editor.model.data(editor.model.index(row, 3)) for row in (0, 2)], [10, 100])
        self.assertEqual(editor.rows(), [0, 2])

        class SelectCustomMenu(QMenu):
            def exec(self, _position):
                next(action for action in self.actions() if action.text() == "使用自定义延迟").trigger()

        with patch("keyboard_macro.event_editor.QMenu", SelectCustomMenu):
            selected_cell = editor.table.visualRect(editor.model.index(2, 5)).center()
            editor._menu(selected_cell)
        self.assertEqual([event.use_default_delay for event in macro.events], [False, True, False])
        self.assertEqual([event.delay_ms for event in macro.events], [42, 61, 123])
        self.assertEqual([event.delay_enabled for event in macro.events], [True, True, False])

    def test_defaults_wait_and_number_range_through_editor(self):
        window = MainWindow(lambda *_: None, enable_hook=False)
        self.addCleanup(window.deleteLater)
        window.show()
        for key in "ABC":
            window._add_macro(Macro(key, [Event(key, "down", 42), Event(key, "up")]))
        window.macros.setCurrentRow(0)
        model = window.editor.model
        self.assertTrue(model.setData(model.index(0, 5), True))

        def accept_defaults():
            dialog = QApplication.activeModalWidget()
            dialog.findChildren(QSpinBox)[0].setValue(270)
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()

        QTimer.singleShot(0, accept_defaults)
        window.set_default_delays()
        self.assertEqual(model.data(model.index(0, 3)), 270)
        self.assertTrue(model.setData(model.index(0, 5), False))
        self.assertEqual(model.data(model.index(0, 3)), 42)
        with patch("keyboard_macro.event_editor.QInputDialog.getInt", return_value=(123, True)):
            button = next(b for b in window.editor.findChildren(QPushButton) if b.text() == "插入等待")
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.assertEqual(window.selected_macro().events[-1], Event(None, "wait", 123))

        playlist = Playlist("范围")
        window.project.playlists.append(playlist)
        window._refresh_lists(playlist_id=playlist.id)

        def accept_range():
            dialog = QApplication.activeModalWidget()
            dialog.findChild(QLineEdit).setText("2-3")
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()

        QTimer.singleShot(0, accept_range)
        window.add_macros()
        self.assertEqual(playlist.macro_ids, [macro.id for macro in window.project.macros[1:]])
        self.assertEqual(window.items.item(0).text(), "#2  B")

    def test_record_edit_save_and_play_two_of_three_macros(self):
        sent = []
        window = MainWindow(lambda *event: sent.append(event), enable_hook=False)
        window.show()
        self.addCleanup(window.deleteLater)
        toolbar = window.findChild(QToolBar)
        for key in "ABC":
            window._add_macro(Macro(key))
            QTest.mouseClick(toolbar.widgetForAction(window.rec_start), Qt.MouseButton.LeftButton)
            window.hook.accept(key, True)
            window.hook.accept(key, False)
            QTest.mouseClick(toolbar.widgetForAction(window.rec_stop), Qt.MouseButton.LeftButton)
        self.assertEqual([macro.name for macro in window.project.macros], ["A", "B", "C"])

        window.macros.setCurrentRow(0)
        model = window.editor.model
        self.assertTrue(model.setData(model.index(0, 3), 99))
        self.assertTrue(model.setData(model.index(1, 4), Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole))
        window.editor.table.selectAll()
        for label, enabled in [("关闭延迟", False), ("开启延迟", True)]:
            button = next(b for b in window.editor.findChildren(QPushButton) if b.text() == label)
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            self.assertEqual([event.delay_enabled for event in model.events], [enabled, enabled])
            self.assertEqual(model.events[0].delay_ms, 99)

        with patch.object(window, "_name", return_value="A 与 C"):
            window.create_playlist()

        def accept_macros():
            dialog = QApplication.activeModalWidget()
            choices = dialog.findChild(QListWidget)
            choices.item(0).setSelected(True)
            choices.item(2).setSelected(True)
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()

        QTimer.singleShot(0, accept_macros)
        window.add_macros()
        window.items.setCurrentRow(1)
        window.move_item(-1)
        window.loop_count.setValue(2)
        window.interval.setValue(5)
        with TemporaryDirectory() as folder:
            filename = Path(folder) / "project.json"
            self.assertTrue(window._save_to(filename))
            project = load_project(filename)
            window._replace_project(project, filename)
            self.assertEqual([project.macro(i).name for i in project.playlists[0].macro_ids], ["C", "A"])
            with patch.object(window, "isActiveWindow", return_value=False):
                window.play(window.selected_playlist(), hotkey=True)
            self.assertTrue(window.player.join(3))
            self.assertEqual(sent, [(key, action) for key in "CACA" for action in ("down", "up")])
        self.assertTrue(window.close())


if __name__ == "__main__":
    unittest.main()
