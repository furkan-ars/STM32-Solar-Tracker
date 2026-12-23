"""Uygulama başlatıcı — HiDPI/Retina desteği ile QApplication kurulumu."""

from __future__ import annotations

import sys

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication

from .main_window import SolarTrackerMainWindow


def main() -> int:
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    app = QApplication(sys.argv)
    app.setApplicationName("STM32F411 Güneş Takip Kontrol İstasyonu")
    window = SolarTrackerMainWindow()
    window.show()
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
