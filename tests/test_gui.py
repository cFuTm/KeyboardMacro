import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QLineEdit, QListWidget, QPushButton, QSpinBox, QToolBar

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
            QTest.mouseClick(toolbar.widgetForAction(window.rec_start), Qt.MouseButton.LeftButton)
            window.hook.accept(key, True)
            window.hook.accept(key, False)
            with patch.object(window, "_name", return_value=key):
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
