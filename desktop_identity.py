"""Desktop branding shared by the PAI launcher and Qt window."""

import sys
from pathlib import Path

APP_ID = "Prosenjit.PAI.Desktop"
ICON_PATH = Path(__file__).resolve().parent / "config" / "pai.ico"


def set_windows_app_identity():
    """Give Windows a stable taskbar identity for this application."""
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except (AttributeError, OSError):
            pass


def apply_qt_identity(app):
    from PyQt6.QtGui import QIcon

    app.setApplicationName("PAI")
    app.setApplicationDisplayName("PAI")
    if ICON_PATH.is_file():
        app.setWindowIcon(QIcon(str(ICON_PATH)))
