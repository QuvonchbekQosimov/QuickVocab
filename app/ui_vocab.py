"""Lazy-instantiated Personal Vocabulary Manager with List & Flashcards tabs, SVG icons & DWM."""

from __future__ import annotations

from typing import List

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.db import VocabDB, VocabEntry
from app.icons import render_svg_icon
from app.theme import DARK_PALETTE, ThemePalette, build_window_qss, create_app_icon
from app.win_effects import apply_titlebar_theme


class VocabWindow(QWidget):
    """Fluent vocabulary manager with List + SRS Flashcards tabs (no tags, no streaks)."""

    audioRequested = pyqtSignal(str)

    def __init__(
        self,
        vocab_db: VocabDB,
        palette: ThemePalette = DARK_PALETTE,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._db = vocab_db
        self._palette = palette
        self._deck: List[VocabEntry] = []
        self._total_session = 0
        self._flipped = False

        self.setObjectName("MainWindow")
        self.setWindowTitle("QuickVocab — Lug'at (Vocab)")
        self.setWindowIcon(create_app_icon())
        self.resize(800, 540)
        self.setMinimumSize(640, 420)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        # Header
        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("Shaxsiy Lug'at", self)
        title.setObjectName("PageTitle")
        self._count_label = QLabel("0 ta so'z", self)
        self._count_label.setObjectName("SubText")
        title_box.addWidget(title)
        title_box.addWidget(self._count_label)
        header.addLayout(title_box)
        header.addStretch(1)

        self._export_btn = QPushButton("Anki (.csv) eksport", self)
        self._export_btn.setObjectName("AccentBtn")
        self._export_btn.setIconSize(QSize(15, 15))
        self._export_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._export_btn.clicked.connect(self._export_csv)
        header.addWidget(self._export_btn)
        root.addLayout(header)

        # Tabs
        self._tabs = QTabWidget(self)
        self._tabs.currentChanged.connect(self._on_tab_changed)

        # --- Tab 1: List ---
        list_tab = QWidget()
        list_lay = QVBoxLayout(list_tab)
        list_lay.setContentsMargins(0, 10, 0, 0)
        list_lay.setSpacing(10)

        self._search = QLineEdit(list_tab)
        self._search.setPlaceholderText("Qidirish... (Ctrl+F)")
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self.refresh)
        list_lay.addWidget(self._search)

        self._table = QTableWidget(0, 5, list_tab)
        self._table.setHorizontalHeaderLabels(["So'z / Matn", "Tarjima", "IPA", "Misol", ""])
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.verticalHeader().setVisible(False)
        hh = self._table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self._table.setColumnWidth(4, 48)
        list_lay.addWidget(self._table, 1)

        self._tabs.addTab(list_tab, "Ro'yxat")

        # --- Tab 2: Flashcards ---
        fc_tab = QWidget()
        fc_lay = QVBoxLayout(fc_tab)
        fc_lay.setContentsMargins(0, 12, 0, 0)
        fc_lay.setSpacing(14)

        top_row = QHBoxLayout()
        self._fc_progress = QLabel("0 / 0", fc_tab)
        self._fc_progress.setObjectName("SectionTitle")
        top_row.addWidget(self._fc_progress)
        top_row.addStretch(1)
        self._fc_restart_btn = QPushButton("Qaytadan boshlash", fc_tab)
        self._fc_restart_btn.setObjectName("SecondaryBtn")
        self._fc_restart_btn.setIconSize(QSize(14, 14))
        self._fc_restart_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._fc_restart_btn.clicked.connect(self.start_flashcard_session)
        top_row.addWidget(self._fc_restart_btn)
        fc_lay.addLayout(top_row)

        self._card = QFrame(fc_tab)
        self._card.setObjectName("Card")
        self._card.setCursor(Qt.CursorShape.PointingHandCursor)
        self._card.setMinimumHeight(250)
        self._card.mousePressEvent = lambda _e: self.flip_card()  # type: ignore[method-assign]
        c_lay = QVBoxLayout(self._card)
        c_lay.setContentsMargins(28, 28, 28, 28)
        c_lay.setSpacing(12)
        c_lay.addStretch(1)

        self._fc_done_icon = QLabel(self._card)
        self._fc_done_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._fc_done_icon.hide()
        c_lay.addWidget(self._fc_done_icon)

        self._fc_word = QLabel("", self._card)
        self._fc_word.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._fc_word.setWordWrap(True)
        c_lay.addWidget(self._fc_word)

        self._fc_ipa = QLabel("", self._card)
        self._fc_ipa.setAlignment(Qt.AlignmentFlag.AlignCenter)
        c_lay.addWidget(self._fc_ipa)

        self._fc_audio_btn = QPushButton("", self._card)
        self._fc_audio_btn.setObjectName("SecondaryBtn")
        self._fc_audio_btn.setFixedSize(44, 34)
        self._fc_audio_btn.setIconSize(QSize(18, 18))
        self._fc_audio_btn.setToolTip("Talaffuzni tinglash")
        self._fc_audio_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._fc_audio_btn.clicked.connect(self._on_fc_audio)
        c_lay.addWidget(self._fc_audio_btn, 0, Qt.AlignmentFlag.AlignCenter)

        self._fc_answer = QLabel("", self._card)
        self._fc_answer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._fc_answer.setWordWrap(True)
        self._fc_answer.hide()
        c_lay.addWidget(self._fc_answer)

        self._fc_example = QLabel("", self._card)
        self._fc_example.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._fc_example.setWordWrap(True)
        self._fc_example.hide()
        c_lay.addWidget(self._fc_example)

        self._fc_hint = QLabel("Tarjimani ko'rish uchun bosing yoki Space tugmasini bosing", self._card)
        self._fc_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        c_lay.addWidget(self._fc_hint)

        c_lay.addStretch(1)
        fc_lay.addWidget(self._card, 1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(12)
        self._btn_again = QPushButton("1 · Yana takrorlash", fc_tab)
        self._btn_again.setObjectName("SecondaryBtn")
        self._btn_again.setIconSize(QSize(14, 14))
        self._btn_again.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_again.clicked.connect(lambda: self.answer_card(False))
        btn_row.addWidget(self._btn_again, 1)

        self._btn_knew = QPushButton("2 · Bildim", fc_tab)
        self._btn_knew.setObjectName("AccentBtn")
        self._btn_knew.setIconSize(QSize(14, 14))
        self._btn_knew.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_knew.clicked.connect(lambda: self.answer_card(True))
        btn_row.addWidget(self._btn_knew, 1)
        fc_lay.addLayout(btn_row)

        self._tabs.addTab(fc_tab, "Takrorlash (Flashcards)")
        root.addWidget(self._tabs, 1)

        # Shortcuts
        QShortcut(QKeySequence("Ctrl+F"), self).activated.connect(self._focus_search)
        QShortcut(QKeySequence("Space"), self).activated.connect(self._shortcut_flip)
        QShortcut(QKeySequence("1"), self).activated.connect(lambda: self._shortcut_answer(False))
        QShortcut(QKeySequence("2"), self).activated.connect(lambda: self._shortcut_answer(True))

        self.apply_theme(palette)
        self.refresh()

    def apply_theme(self, palette: ThemePalette) -> None:
        self._palette = palette
        self.setStyleSheet(build_window_qss(palette))
        self._export_btn.setIcon(render_svg_icon("download", "#FFFFFF", 15))
        self._fc_restart_btn.setIcon(render_svg_icon("refresh", palette.text_secondary, 14, active_color=palette.text_primary))
        self._fc_audio_btn.setIcon(render_svg_icon("volume", palette.text_primary, 18, active_color=palette.accent))
        self._btn_again.setIcon(render_svg_icon("refresh", palette.text_secondary, 14, active_color=palette.text_primary))
        self._btn_knew.setIcon(render_svg_icon("check", "#FFFFFF", 14))
        self._fc_word.setStyleSheet(f"font-size: 28px; font-weight: 700; color: {palette.text_primary};")
        self._fc_ipa.setStyleSheet(f"font-size: 13px; color: {palette.text_secondary};")
        self._fc_answer.setStyleSheet(f"font-size: 22px; font-weight: 600; color: {palette.accent};")
        self._fc_example.setStyleSheet(f"font-size: 13px; font-style: italic; color: {palette.text_secondary};")
        self._fc_hint.setStyleSheet(f"font-size: 11px; color: {palette.text_muted};")
        self._refresh_delete_icons()
        if self._deck == [] and self._total_session > 0:
            self._fc_done_icon.setPixmap(render_svg_icon("check_circle", palette.success, 42).pixmap(42, 42))
        if self.isVisible():
            apply_titlebar_theme(self, is_dark=palette.is_dark, border_hex=palette.border)

    def _refresh_delete_icons(self) -> None:
        p = self._palette
        icon = render_svg_icon("trash", p.text_muted, 15, active_color=p.danger)
        for row_idx in range(self._table.rowCount()):
            w = self._table.cellWidget(row_idx, 4)
            if isinstance(w, QPushButton):
                w.setIcon(icon)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        apply_titlebar_theme(self, is_dark=self._palette.is_dark, border_hex=self._palette.border)

    def _focus_search(self) -> None:
        self._tabs.setCurrentIndex(0)
        self._search.setFocus()
        self._search.selectAll()

    def _on_tab_changed(self, idx: int) -> None:
        if idx == 1:
            self.start_flashcard_session()

    def _shortcut_flip(self) -> None:
        if self._tabs.currentIndex() == 1 and not self._search.hasFocus():
            self.flip_card()

    def _shortcut_answer(self, knew_it: bool) -> None:
        if self._tabs.currentIndex() == 1 and self._deck:
            self.answer_card(knew_it)

    def start_flashcard_session(self) -> None:
        self._deck = list(self._db.get_due_entries())
        self._total_session = len(self._deck)
        self._flipped = False
        self._render_card()

    def _render_card(self) -> None:
        if not self._deck:
            self._fc_progress.setText(f"{self._total_session} / {self._total_session}")
            if self._total_session == 0:
                self._fc_done_icon.hide()
                self._fc_word.setText("Lug'at bo'sh")
                self._fc_hint.setText("Avval biror so'zni Saqlash tugmasi bilan qo'shing.")
            else:
                self._fc_done_icon.setPixmap(
                    render_svg_icon("check_circle", self._palette.success, 42).pixmap(42, 42)
                )
                self._fc_done_icon.show()
                self._fc_word.setText("Barakalla! Barcha so'zlar takrorlandi")
                self._fc_hint.setText("Yana boshlash uchun yuqoridagi tugmani bosing.")
            self._fc_ipa.hide()
            self._fc_audio_btn.hide()
            self._fc_answer.hide()
            self._fc_example.hide()
            self._btn_again.setEnabled(False)
            self._btn_knew.setEnabled(False)
            return

        self._fc_done_icon.hide()
        done = self._total_session - len(self._deck)
        self._fc_progress.setText(f"{done + 1} / {self._total_session}")
        entry = self._deck[0]
        self._fc_word.setText(entry.source_text)
        self._fc_ipa.setText(entry.ipa)
        self._fc_ipa.setVisible(bool(entry.ipa))
        self._fc_audio_btn.show()
        self._fc_answer.setText(entry.translation)
        self._fc_example.setText(f'“{entry.example}”' if entry.example else "")
        self._fc_answer.setVisible(self._flipped)
        self._fc_example.setVisible(self._flipped and bool(entry.example))
        self._fc_hint.setVisible(not self._flipped)
        self._btn_again.setEnabled(True)
        self._btn_knew.setEnabled(True)

    def flip_card(self) -> None:
        if not self._deck:
            return
        self._flipped = not self._flipped
        self._render_card()

    def answer_card(self, knew_it: bool) -> None:
        if not self._deck:
            return
        entry = self._deck.pop(0)
        self._db.record_review(entry.id, knew_it=knew_it)
        if not knew_it:
            self._deck.append(entry)
        self._flipped = False
        self._render_card()

    def _on_fc_audio(self) -> None:
        if self._deck:
            self.audioRequested.emit(self._deck[0].source_text)

    def refresh(self) -> None:
        query = self._search.text()
        entries = self._db.list_entries(query=query)
        total = self._db.count()
        if query.strip():
            self._count_label.setText(f"{len(entries)} / {total} ta so'z")
        else:
            self._count_label.setText(f"{total} ta so'z")

        del_icon = render_svg_icon("trash", self._palette.text_muted, 15, active_color=self._palette.danger)
        self._table.setRowCount(len(entries))
        for row_idx, entry in enumerate(entries):
            self._table.setItem(row_idx, 0, QTableWidgetItem(entry.source_text))
            self._table.setItem(row_idx, 1, QTableWidgetItem(entry.translation))
            self._table.setItem(row_idx, 2, QTableWidgetItem(entry.ipa))
            self._table.setItem(row_idx, 3, QTableWidgetItem(entry.example))

            del_btn = QPushButton("", self._table)
            del_btn.setObjectName("DangerBtn")
            del_btn.setIcon(del_icon)
            del_btn.setIconSize(QSize(15, 15))
            del_btn.setToolTip("O'chirish")
            del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            del_btn.clicked.connect(lambda _checked=False, eid=entry.id: self._delete_entry(eid))
            self._table.setCellWidget(row_idx, 4, del_btn)
            self._table.setRowHeight(row_idx, 38)

    def _delete_entry(self, entry_id: int) -> None:
        self._db.delete_entry(entry_id)
        self.refresh()

    def _export_csv(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Anki CSV eksport",
            "quickvocab_anki.csv",
            "CSV Files (*.csv)",
        )
        if not path:
            return
        try:
            count = self._db.export_anki_csv(path)
            QMessageBox.information(
                self,
                "Eksport yakunlandi",
                f"{count} ta so'z UTF-8 BOM formatida saqlandi:\n{path}",
            )
        except Exception as exc:
            QMessageBox.warning(self, "Xatolik", f"Eksport qilib bo'lmadi:\n{exc}")

    def closeEvent(self, event) -> None:  # type: ignore[override]
        event.ignore()
        self.hide()
