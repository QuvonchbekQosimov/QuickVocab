"""Windows 11 Fluent Dark/Light themes, auto-detection, QSS builders & HiDPI vector tray icon."""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ThemePalette:
    name: str
    is_dark: bool
    bg_surface: str
    bg_popup: str
    bg_card: str
    bg_hover: str
    border: str
    border_strong: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_soft: str
    success: str
    success_soft: str
    danger: str
    danger_soft: str
    warning: str
    scrollbar_handle: str
    scrollbar_hover: str
    shimmer_base: str
    shimmer_hi: str
    pill_bg: str
    pill_border: str
    shadow_alpha: int


DARK_PALETTE = ThemePalette(
    name="dark",
    is_dark=True,
    bg_surface="#16161A",
    bg_popup="rgba(22, 22, 26, 236)",
    bg_card="#1E1E24",
    bg_hover="#26262F",
    border="#2A2A32",
    border_strong="#3F3F46",
    text_primary="#F4F4F5",
    text_secondary="#A1A1AA",
    text_muted="#71717A",
    accent="#3B82F6",
    accent_hover="#60A5FA",
    accent_soft="rgba(59, 130, 246, 0.18)",
    success="#22C55E",
    success_soft="rgba(34, 197, 94, 0.15)",
    danger="#EF4444",
    danger_soft="rgba(239, 68, 68, 0.14)",
    warning="#F59E0B",
    scrollbar_handle="#3F3F46",
    scrollbar_hover="#52525B",
    shimmer_base="#22222A",
    shimmer_hi="#343440",
    pill_bg="rgba(30, 30, 36, 242)",
    pill_border="#32323D",
    shadow_alpha=145,
)

LIGHT_PALETTE = ThemePalette(
    name="light",
    is_dark=False,
    bg_surface="#F8FAFC",
    bg_popup="rgba(255, 255, 255, 242)",
    bg_card="#FFFFFF",
    bg_hover="#F1F5F9",
    border="#E2E8F0",
    border_strong="#CBD5E1",
    text_primary="#0F172A",
    text_secondary="#475569",
    text_muted="#64748B",
    accent="#2563EB",
    accent_hover="#1D4ED8",
    accent_soft="rgba(37, 99, 235, 0.12)",
    success="#16A34A",
    success_soft="rgba(22, 163, 74, 0.12)",
    danger="#DC2626",
    danger_soft="rgba(220, 38, 38, 0.10)",
    warning="#D97706",
    scrollbar_handle="#CBD5E1",
    scrollbar_hover="#94A3B8",
    shimmer_base="#E2E8F0",
    shimmer_hi="#F1F5F9",
    pill_bg="rgba(255, 255, 255, 246)",
    pill_border="#CBD5E1",
    shadow_alpha=50,
)

# Backwards-compatible dark color aliases
BG_SURFACE = DARK_PALETTE.bg_surface
BG_CARD = DARK_PALETTE.bg_card
BG_HOVER = DARK_PALETTE.bg_hover
BORDER_SUBTLE = DARK_PALETTE.border
TEXT_PRIMARY = DARK_PALETTE.text_primary
TEXT_SECONDARY = DARK_PALETTE.text_secondary
TEXT_MUTED = DARK_PALETTE.text_muted
ACCENT = DARK_PALETTE.accent
ACCENT_HOVER = DARK_PALETTE.accent_hover
SUCCESS = DARK_PALETTE.success
DANGER = DARK_PALETTE.danger
WARNING = DARK_PALETTE.warning

FONT_FAMILY = '"Segoe UI Variable Text", "Segoe UI Variable", "Segoe UI", sans-serif'


def detect_windows_theme() -> str:
    """Detect Windows 10/11 app theme via registry; falls back to 'dark' safely."""
    if sys.platform != "win32":
        return "dark"
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            0,
            winreg.KEY_READ,
        ) as key:
            val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "light" if int(val) == 1 else "dark"
    except Exception as exc:
        logger.debug("Windows theme detection fell back to dark: %s", exc)
        return "dark"


def resolve_theme(mode: str) -> str:
    m = (mode or "auto").strip().lower()
    if m == "dark":
        return "dark"
    if m == "light":
        return "light"
    return detect_windows_theme()


def get_palette(mode: str = "auto") -> ThemePalette:
    return LIGHT_PALETTE if resolve_theme(mode) == "light" else DARK_PALETTE


def build_scrollbar_qss(p: ThemePalette) -> str:
    return f"""
QScrollArea {{
    background: transparent;
    border: none;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 6px;
    margin: 2px 0 2px 0;
}}
QScrollBar::handle:vertical {{
    background: {p.scrollbar_handle};
    min-height: 24px;
    border-radius: 3px;
}}
QScrollBar::handle:vertical:hover {{
    background: {p.scrollbar_hover};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}
"""


def build_popup_qss(p: ThemePalette) -> str:
    return f"""
QWidget#PopupCard {{
    background-color: {p.bg_popup};
    border: 1px solid {p.border};
    border-radius: 12px;
    font-family: {FONT_FAMILY};
    color: {p.text_primary};
}}
QLabel {{
    color: {p.text_primary};
    font-family: {FONT_FAMILY};
    background: transparent;
}}
QLabel#SourceText {{
    color: {p.text_primary};
    font-size: 13px;
    font-weight: 600;
}}
QLabel#IpaChip {{
    background-color: {p.bg_card};
    border: 1px solid {p.border};
    border-radius: 6px;
    color: {p.text_secondary};
    font-size: 11px;
    padding: 1px 6px;
}}
QLabel#TranslationText {{
    color: {p.text_primary};
    font-size: 16px;
    font-weight: 600;
}}
QLabel#TranslitText {{
    color: {p.text_secondary};
    font-size: 11px;
}}
QLabel#ExampleText {{
    color: {p.text_secondary};
    font-size: 12px;
    font-style: italic;
}}
QLabel#NoticeText {{
    color: {p.warning};
    font-size: 11px;
}}
QLabel#ErrorText {{
    color: {p.danger};
    font-size: 13px;
    font-weight: 500;
}}
QLabel#MetaBadge {{
    color: {p.text_muted};
    font-size: 11px;
}}
QLabel#AltChip {{
    background-color: {p.bg_card};
    border: 1px solid {p.border};
    border-radius: 6px;
    color: {p.text_secondary};
    font-size: 11px;
    padding: 2px 7px;
}}
QFrame#Divider {{
    background-color: {p.border};
    max-height: 1px;
    min-height: 1px;
}}
QPushButton#IconBtn {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    color: {p.text_secondary};
    padding: 3px;
    min-width: 24px;
    min-height: 24px;
}}
QPushButton#IconBtn:hover {{
    background-color: {p.bg_hover};
    border-color: {p.border};
    color: {p.text_primary};
}}
QPushButton#IconBtn:checked {{
    background-color: {p.accent_soft};
    border-color: {p.accent};
    color: {p.accent};
}}
QPushButton#IconBtn:disabled {{
    color: {p.text_muted};
}}
QPushButton#FooterBtn {{
    background-color: {p.bg_card};
    border: 1px solid {p.border};
    border-radius: 7px;
    color: {p.text_primary};
    font-size: 12px;
    font-weight: 500;
    padding: 5px 11px;
}}
QPushButton#FooterBtn:hover {{
    background-color: {p.bg_hover};
    border-color: {p.border_strong};
}}
QPushButton#PrimaryBtn {{
    background-color: {p.accent};
    border: 1px solid {p.accent};
    border-radius: 7px;
    color: #FFFFFF;
    font-size: 12px;
    font-weight: 600;
    padding: 5px 12px;
}}
QPushButton#PrimaryBtn:hover {{
    background-color: {p.accent_hover};
    border-color: {p.accent_hover};
}}
QPushButton#SavedBtn {{
    background-color: {p.success_soft};
    border: 1px solid {p.success};
    border-radius: 7px;
    color: {p.success};
    font-size: 12px;
    font-weight: 600;
    padding: 5px 11px;
}}
{build_scrollbar_qss(p)}
"""


def build_window_qss(p: ThemePalette) -> str:
    return f"""
QWidget#MainWindow {{
    background-color: {p.bg_surface};
    color: {p.text_primary};
    font-family: {FONT_FAMILY};
}}
QLabel {{
    color: {p.text_primary};
    font-family: {FONT_FAMILY};
    background: transparent;
}}
QLabel#PageTitle {{
    font-size: 18px;
    font-weight: 700;
    color: {p.text_primary};
}}
QLabel#SectionTitle {{
    font-size: 12px;
    font-weight: 600;
    color: {p.text_secondary};
}}
QLabel#SubText {{
    font-size: 12px;
    color: {p.text_secondary};
}}
QFrame#Card {{
    background-color: {p.bg_card};
    border: 1px solid {p.border};
    border-radius: 10px;
}}
QLineEdit {{
    background-color: {p.bg_card};
    border: 1px solid {p.border};
    border-radius: 8px;
    color: {p.text_primary};
    font-size: 13px;
    padding: 7px 11px;
}}
QLineEdit:focus {{
    border-color: {p.accent};
}}
QComboBox {{
    background-color: {p.bg_card};
    border: 1px solid {p.border};
    border-radius: 8px;
    color: {p.text_primary};
    font-size: 13px;
    padding: 6px 10px;
}}
QComboBox:hover {{
    border-color: {p.border_strong};
}}
QComboBox QAbstractItemView {{
    background-color: {p.bg_card};
    border: 1px solid {p.border};
    color: {p.text_primary};
    selection-background-color: {p.accent};
    selection-color: #FFFFFF;
}}
QCheckBox {{
    color: {p.text_primary};
    font-size: 13px;
    spacing: 8px;
}}
QCheckBox::indicator {{
    width: 17px;
    height: 17px;
    border-radius: 5px;
    border: 1px solid {p.border_strong};
    background-color: {p.bg_card};
}}
QCheckBox::indicator:checked {{
    background-color: {p.accent};
    border-color: {p.accent};
}}
QPushButton#SecondaryBtn {{
    background-color: {p.bg_card};
    border: 1px solid {p.border};
    border-radius: 8px;
    color: {p.text_primary};
    font-size: 12px;
    font-weight: 500;
    padding: 7px 14px;
}}
QPushButton#SecondaryBtn:hover {{
    background-color: {p.bg_hover};
    border-color: {p.border_strong};
}}
QPushButton#AccentBtn {{
    background-color: {p.accent};
    border: 1px solid {p.accent};
    border-radius: 8px;
    color: #FFFFFF;
    font-size: 12px;
    font-weight: 600;
    padding: 7px 14px;
}}
QPushButton#AccentBtn:hover {{
    background-color: {p.accent_hover};
    border-color: {p.accent_hover};
}}
QPushButton#DangerBtn {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    color: {p.text_muted};
    font-size: 12px;
    padding: 4px 8px;
}}
QPushButton#DangerBtn:hover {{
    background-color: {p.danger_soft};
    border-color: {p.danger};
    color: {p.danger};
}}
QTableWidget {{
    background-color: {p.bg_card};
    border: 1px solid {p.border};
    border-radius: 10px;
    color: {p.text_primary};
    gridline-color: {p.border};
    selection-background-color: {p.accent_soft};
    selection-color: {p.text_primary};
    outline: none;
}}
QTableWidget::item {{
    padding: 6px 8px;
    border-bottom: 1px solid {p.border};
}}
QHeaderView::section {{
    background-color: {p.bg_surface};
    color: {p.text_secondary};
    font-size: 11px;
    font-weight: 600;
    border: none;
    border-bottom: 1px solid {p.border};
    padding: 8px 8px;
}}
QTabWidget::pane {{
    border: none;
    background: transparent;
}}
QTabBar::tab {{
    background: {p.bg_card};
    border: 1px solid {p.border};
    border-radius: 7px;
    color: {p.text_secondary};
    font-size: 13px;
    font-weight: 500;
    padding: 7px 16px;
    margin-right: 6px;
}}
QTabBar::tab:selected {{
    background: {p.accent};
    border-color: {p.accent};
    color: #FFFFFF;
    font-weight: 600;
}}
{build_scrollbar_qss(p)}
"""


def build_spotlight_qss(p: ThemePalette) -> str:
    return f"""
QWidget#SpotCard {{
    background-color: {p.bg_popup};
    border: 1px solid {p.border};
    border-radius: 14px;
    font-family: {FONT_FAMILY};
    color: {p.text_primary};
}}
QLineEdit#SpotInput {{
    background: transparent;
    border: none;
    color: {p.text_primary};
    font-size: 16px;
    font-weight: 500;
    padding: 8px 4px;
}}
QLabel#SpotResult {{
    color: {p.text_primary};
    font-size: 16px;
    font-weight: 600;
    background: transparent;
}}
QLabel#SpotMeta {{
    color: {p.text_muted};
    font-size: 11px;
    background: transparent;
}}
QLabel#SpotBadge {{
    background-color: {p.bg_card};
    border: 1px solid {p.border};
    border-radius: 6px;
    color: {p.text_secondary};
    font-size: 11px;
    padding: 2px 7px;
}}
QFrame#SpotDivider {{
    background-color: {p.border};
    max-height: 1px;
    min-height: 1px;
}}
QPushButton#SpotBtn {{
    background-color: {p.bg_card};
    border: 1px solid {p.border};
    border-radius: 7px;
    color: {p.text_primary};
    font-size: 12px;
    font-weight: 500;
    padding: 5px 11px;
}}
QPushButton#SpotBtn:hover {{
    background-color: {p.bg_hover};
    border-color: {p.accent};
}}
QPushButton#SpotSaved {{
    background-color: {p.success_soft};
    border: 1px solid {p.success};
    border-radius: 7px;
    color: {p.success};
    font-size: 12px;
    font-weight: 600;
    padding: 5px 11px;
}}
"""


def build_menu_qss(p: ThemePalette) -> str:
    return f"""
QMenu {{
    background-color: {p.bg_card};
    border: 1px solid {p.border};
    border-radius: 8px;
    color: {p.text_primary};
    padding: 5px;
    font-family: {FONT_FAMILY};
    font-size: 13px;
}}
QMenu::item {{
    padding: 6px 18px 6px 10px;
    border-radius: 5px;
}}
QMenu::item:selected {{
    background-color: {p.accent};
    color: #FFFFFF;
}}
QMenu::separator {{
    height: 1px;
    background: {p.border};
    margin: 4px 8px;
}}
"""


# Backwards-compatible static QSS exports (Dark)
SCROLLBAR_QSS = build_scrollbar_qss(DARK_PALETTE)
POPUP_QSS = build_popup_qss(DARK_PALETTE)
WINDOW_QSS = build_window_qss(DARK_PALETTE)


def _render_monogram_pixmap(size: int, paused: bool = False) -> QPixmap:
    """Render a crisp geometric vector Q monogram with optional pause badge."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    s = float(size)
    margin = max(1.0, s * 0.04)
    rect = QRectF(margin, margin, s - 2 * margin, s - 2 * margin)

    grad = QLinearGradient(QPointF(0, 0), QPointF(s, s))
    if paused:
        grad.setColorAt(0.0, QColor("#64748B"))
        grad.setColorAt(1.0, QColor("#475569"))
    else:
        grad.setColorAt(0.0, QColor("#3B82F6"))
        grad.setColorAt(1.0, QColor("#1D4ED8"))

    squircle = QPainterPath()
    squircle.addRoundedRect(rect, s * 0.26, s * 0.26)
    painter.fillPath(squircle, grad)

    # Crisp inner subtle highlight border
    border_pen = QPen(QColor(255, 255, 255, 42), max(1.0, s * 0.03))
    painter.setPen(border_pen)
    painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), s * 0.25, s * 0.25)

    # Geometric vector "Q" glyph (ring + diagonal tail) — crisp at 16px to 64px
    stroke_w = max(1.6, s * 0.115)
    pen = QPen(QColor("#FFFFFF"), stroke_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    cx, cy = s * 0.48, s * 0.47
    rx, ry = s * 0.21, s * 0.22
    painter.drawEllipse(QPointF(cx, cy), rx, ry)
    painter.drawLine(QPointF(s * 0.56, s * 0.56), QPointF(s * 0.72, s * 0.72))

    # Muted paused badge (amber pill with two crisp vertical bars) in bottom-right
    if paused:
        bsize = s * 0.42
        bx = s - bsize - margin * 0.3
        by = s - bsize - margin * 0.3
        badge = QRectF(bx, by, bsize, bsize)
        painter.setPen(QPen(QColor("#1E293B"), max(1.0, s * 0.04)))
        painter.setBrush(QColor("#F59E0B"))
        painter.drawEllipse(badge)

        bar_w = max(1.2, bsize * 0.16)
        bar_h = bsize * 0.46
        bar_y = by + (bsize - bar_h) * 0.5
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#0F172A"))
        painter.drawRoundedRect(
            QRectF(bx + bsize * 0.28, bar_y, bar_w, bar_h), bar_w * 0.4, bar_w * 0.4
        )
        painter.drawRoundedRect(
            QRectF(bx + bsize * 0.56, bar_y, bar_w, bar_h), bar_w * 0.4, bar_w * 0.4
        )

    painter.end()
    return pixmap


def create_app_icon(size: int = 64, paused: bool = False) -> QIcon:
    """Create a multi-resolution HiDPI vector QIcon for tray & windows."""
    icon = QIcon()
    if size in (16, 20, 24, 32, 48, 64):
        for s in (16, 20, 24, 32, 48, 64):
            icon.addPixmap(_render_monogram_pixmap(s, paused=paused))
    else:
        icon.addPixmap(_render_monogram_pixmap(size, paused=paused))
    return icon
