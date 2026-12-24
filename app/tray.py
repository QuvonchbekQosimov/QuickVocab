"""System tray controller with HiDPI vector icon, pause badge & theme-aware Uzbek menu."""

from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QMenu, QSystemTrayIcon

from app.icons import render_svg_icon
from app.theme import DARK_PALETTE, ThemePalette, build_menu_qss, create_app_icon


class TrayController(QObject):
    openVocabRequested = pyqtSignal()
    openSettingsRequested = pyqtSignal()
    pauseToggled = pyqtSignal(bool)
    quitRequested = pyqtSignal()

    def __init__(
        self,
        palette: ThemePalette = DARK_PALETTE,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette
        self._paused = False
        self._tray = QSystemTrayIcon(create_app_icon(paused=False), self)
        self._tray.setToolTip("QuickVocab — Tarjimon va Lug'at")

        self._menu = QMenu()

        self._act_vocab = QAction("Lug'at (Vocab)", self._menu)
        self._act_vocab.triggered.connect(self.openVocabRequested.emit)
        self._menu.addAction(self._act_vocab)

        self._act_settings = QAction("Sozlamalar", self._menu)
        self._act_settings.triggered.connect(self.openSettingsRequested.emit)
        self._menu.addAction(self._act_settings)

        self._act_pause = QAction("Vaqtincha pauza", self._menu)
        self._act_pause.setCheckable(True)
        self._act_pause.toggled.connect(self._on_pause_toggled)
        self._menu.addAction(self._act_pause)

        self._menu.addSeparator()

        self._act_quit = QAction("Chiqish", self._menu)
        self._act_quit.triggered.connect(self.quitRequested.emit)
        self._menu.addAction(self._act_quit)

        self._tray.setContextMenu(self._menu)
        self._tray.activated.connect(self._on_activated)
        self.apply_theme(palette)

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self._menu.setStyleSheet(build_menu_qss(palette))
        c = palette.text_secondary
        self._act_vocab.setIcon(render_svg_icon("book", c, 15, active_color="#FFFFFF"))
        self._act_settings.setIcon(render_svg_icon("settings", c, 15, active_color="#FFFFFF"))
        self._act_pause.setIcon(render_svg_icon("pause", c, 15, active_color="#FFFFFF"))
        self._act_quit.setIcon(render_svg_icon("power", palette.danger, 15, active_color="#FFFFFF"))

    def show(self) -> None:
        self._tray.show()

    def reshow(self) -> None:
        """Re-show tray icon cleanly after explorer.exe restarts (TaskbarCreated)."""
        self._tray.hide()
        self._tray.setIcon(create_app_icon(paused=self._paused))
        self._tray.show()

    def notify(self, title: str, message: str, warning: bool = False) -> None:
        icon = (
            QSystemTrayIcon.MessageIcon.Warning
            if warning
            else QSystemTrayIcon.MessageIcon.Information
        )
        self._tray.showMessage(title, message, icon, 4000)

    def _on_pause_toggled(self, checked: bool) -> None:
        self._paused = bool(checked)
        self._tray.setIcon(create_app_icon(paused=self._paused))
        self._tray.setToolTip(
            "QuickVocab — Pauzada" if self._paused else "QuickVocab — Tarjimon va Lug'at"
        )
        self.pauseToggled.emit(self._paused)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.DoubleClick,
            QSystemTrayIcon.ActivationReason.Trigger,
        ):
            self.openVocabRequested.emit()

    def hide(self) -> None:
        self._tray.hide()
