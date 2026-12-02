import sys

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication

from .gui import MainWindow

STYLE = """
QMainWindow, QDialog, QMessageBox { background: #f3f6fa; }
QWidget { color: #192c43; font-size: 13px; }
QWidget:disabled { color: #78889b; }
QLabel[heading="true"] { font-size: 19px; font-weight: 700; padding: 8px 0; }
QToolBar { background: #e5edf6; border: 0; spacing: 6px; padding: 9px; }
QToolButton, QPushButton {
    background: #ffffff; border: 1px solid #ccd9e6; border-radius: 5px; padding: 5px 9px;
}
QToolButton:hover, QPushButton:hover { background: #e3eefc; border-color: #8baad3; }
QToolButton:disabled, QPushButton:disabled { background: #f0f3f8; color: #78889b; }
QPushButton#primary:enabled { background: #2159a3; border-color: #2159a3; color: white; }
QPushButton#primary:hover { background: #174880; }
QListWidget, QTableView {
    background: #ffffff; border: 1px solid #ced9e6; border-radius: 5px;
    alternate-background-color: #f8fafd; selection-background-color: #d7e8ff;
    selection-color: #132c49;
}
QListWidget::item { padding: 6px; }
QHeaderView::section {
    background: #e8eff8; padding: 7px; border: 0; border-bottom: 1px solid #ced9e6;
}
QSplitter::handle { background: #dfe7f1; width: 3px; }
QStatusBar { background: #e5edf6; }
"""


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Keyboard Macro")
    app.setFont(QFont("Microsoft YaHei UI", 9))
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window = MainWindow()
    app.aboutToQuit.connect(window.stop_playback)
    window.show()
    return app.exec()
